"""N7 (27 Oct 2026): KRA governance indicators for the reviewer. INFORMATIONAL ONLY.

Nothing here blocks, recalculates, reopens or writes; finalize behaviour is unchanged (decision
register N7-1..N7-3; blocking and automatic reopen remain paused for the owner):
- pending_items (N7-1): work of the month still waiting for someone else's decision - business
  transactions not yet verified, portfolio reviews not yet decided, lead closure requests not
  yet decided, IAP sessions HR has not decided yet;
- source_changes (N7-2): for a month not yet finalized, what a recalculation NOW would give for
  each system-measured or MIS-entered component, compared with the stored figure. Computed with
  the engine's own write-free `kra_engine.evaluate`, so it can never disagree with a real
  recalculation;
- post_finalize_changes (N7-3): for a finalized month, business transactions whose status
  changed after finalization - counted ones (stored evidence ids) that are no longer VERIFIED,
  and ones dated in the month that were verified only after finalization (not counted).
"""

from django.conf import settings
from django.utils import timezone

from .models import (
    CalculationModel,
    ComponentSource,
    MonthlyComponentResult,
    PerformanceStatus,
)

MEASURED = (ComponentSource.METRIC, ComponentSource.MANUAL_ACTUAL)


def pending_items(performance) -> list[dict]:
    from apps.clients.models import PENDING_DECISION_STATUSES, PortfolioReview
    from apps.crm.models import BusinessTransaction, IapSession, TransactionStatus
    from apps.leads.models import ClosureStatus, LeadClosureRequest

    employee, start, end = performance.employee, performance.period_start, performance.period_end
    found = []

    def add(kind, ids, message):
        if ids:
            found.append({"kind": kind, "count": len(ids), "ids": ids, "message": message})

    add(
        "TRANSACTION_UNVERIFIED",
        list(
            BusinessTransaction.objects.filter(
                rm=employee,
                status=TransactionStatus.SUBMITTED,
                transaction_date__gte=start,
                transaction_date__lte=end,
            )
            .order_by("pk")
            .values_list("pk", flat=True)
        ),
        "Business transactions dated in the month are still waiting for verification.",
    )
    add(
        "PORTFOLIO_REVIEW_UNDECIDED",
        list(
            PortfolioReview.objects.filter(
                # Release B: submitted, recommended or returned - not yet finally decided by the
                # Admin.
                client__assigned_rm=employee,
                status__in=PENDING_DECISION_STATUSES,
                review_date__gte=start,
                review_date__lte=end,
            )
            .order_by("pk")
            .values_list("pk", flat=True)
        ),
        "Portfolio reviews of the month are still waiting for a decision.",
    )
    if employee.user_id is not None:
        add(
            "LEAD_CLOSURE_UNDECIDED",
            list(
                LeadClosureRequest.objects.filter(
                    requested_by_id=employee.user_id, status=ClosureStatus.PENDING
                )
                .order_by("pk")
                .values_list("pk", flat=True)
            ),
            "Lead closure requests raised by the employee are still waiting for a decision.",
        )
    add(
        "IAP_SESSION_UNDECIDED",
        list(
            IapSession.objects.filter(
                engagement__rm=employee, held_on__gte=start, held_on__lte=end, decision__isnull=True
            )
            .order_by("pk")
            .values_list("pk", flat=True)
        ),
        "IAP sessions of the month have not been verified by HR yet.",
    )
    return found


def source_changes(performance, now=None) -> dict:
    """Stored vs current figures of measured components (months not finalized only)."""
    from . import kra_engine

    if performance.status not in (PerformanceStatus.CALCULATED, PerformanceStatus.UNDER_REVIEW):
        return {
            "checked": False,
            "reason": "Only calculated or under-review months are compared.",
            "changes": [],
        }
    from . import config_services

    # The plan a real recalculation would use (kra_engine.calculate_kra_month resolves it on the
    # month's last day), not necessarily the one stored with the month.
    resolution = config_services.resolve_plan(performance.employee, performance.period_end)
    version = resolution.version
    if resolution.state != config_services.ResolutionState.RESOLVED or version is None:
        return {
            "checked": False,
            "changes": [],
            "reason": f"A recalculation would not run: {resolution.reason or resolution.state}",
        }
    if version.calculation_model != CalculationModel.KRA_POINTS:
        return {
            "checked": False,
            "changes": [],
            "reason": "The plan that now applies is calculated by the legacy engine.",
        }
    now = now or timezone.now()
    _start, end = kra_engine._period_window(performance.period_start, performance.period_end)
    try:
        results = kra_engine.evaluate(
            performance.employee,
            version,
            performance.period_start,
            performance.period_end,
            min(now, end),
            kra_engine._previous_manual(performance),
            now,
        )
    except kra_engine.PerformanceError as error:
        return {"checked": False, "reason": str(error), "changes": []}
    current = {}
    for item in results:
        for outcome in item["outcomes"]:
            if outcome.component.source_type in MEASURED:
                measured = outcome.measured or {}
                current[outcome.component.pk] = (
                    kra_engine._q4(measured.get("actual")),
                    "" if outcome.applicable else outcome.na_reason,
                )
    changes = []
    stored = (
        MonthlyComponentResult.objects.filter(
            kpi_score__monthly_performance=performance, component__source_type__in=MEASURED
        )
        .select_related("component")
        .order_by("id")
    )
    for result in stored:
        if result.component_id not in current:
            continue
        now_actual, now_na = current[result.component_id]
        if (now_actual, now_na) != (result.actual_value, result.na_reason):
            changes.append(
                {
                    "component_id": result.component_id,
                    "component": result.label_snapshot,
                    "stored_actual": result.actual_value,
                    "current_actual": now_actual,
                    "stored_na_reason": result.na_reason,
                    "current_na_reason": now_na,
                }
            )
    return {
        "checked": True,
        "reason": "",
        "changes": changes,
        "calculated_at": performance.calculated_at,
    }


def post_finalize_changes(performance) -> list[dict]:
    from apps.crm.models import BusinessTransaction, TransactionStatus

    if performance.status != PerformanceStatus.FINALIZED or performance.finalized_at is None:
        return []
    counted = set()
    for detail in MonthlyComponentResult.objects.filter(
        kpi_score__monthly_performance=performance, component__source_type=ComponentSource.METRIC
    ).values_list("metric_detail", flat=True):
        counted.update(int(pk) for pk in (detail or {}).get("transaction_ids", []) or [])
    rows = [
        {
            "kind": "COUNTED_NO_LONGER_VERIFIED",
            "transaction_id": txn.pk,
            "status": txn.status,
            "external_ref": txn.external_ref,
            "transaction_date": txn.transaction_date,
        }
        for txn in BusinessTransaction.objects.filter(pk__in=counted)
        .exclude(status=TransactionStatus.VERIFIED)
        .order_by("pk")
    ]
    rows += [
        {
            "kind": "VERIFIED_AFTER_FINALIZATION",
            "transaction_id": txn.pk,
            "status": txn.status,
            "external_ref": txn.external_ref,
            "transaction_date": txn.transaction_date,
        }
        for txn in BusinessTransaction.objects.filter(
            rm=performance.employee,
            status=TransactionStatus.VERIFIED,
            transaction_date__gte=performance.period_start,
            transaction_date__lte=performance.period_end,
            verified_at__gt=performance.finalized_at,
        )
        .exclude(pk__in=counted)
        .order_by("pk")
    ]
    return rows


def r12_shadow(performance) -> dict | None:
    """P1 (27 Oct 2026): the interim R12 mode next to the VERIFIED_ONLY shadow, from the figures
    STORED at the month's last calculation (nothing is recalculated). None when the month has no
    R12 component or was calculated before the shadow existed."""
    result = (
        MonthlyComponentResult.objects.filter(
            kpi_score__monthly_performance=performance,
            metric_detail__has_key="shadow_verified_only",
        )
        .order_by("id")
        .first()
    )
    if result is None:
        return None
    detail = result.metric_detail
    shadow = detail.get("shadow_verified_only") or {}
    counted = detail.get("counted_session_ids") or []
    return {
        "component": result.label_snapshot,
        "mode": detail.get("counting_mode", ""),
        "count": len(counted),
        "verified_only_count": shadow.get("count", 0),
        "difference": shadow.get("count", 0) - len(counted),
        "not_counted_under_verified_only": sorted(
            set(counted) - set(shadow.get("session_ids") or [])
        ),
        # P6 (owner decision, 27 Oct 2026): when the shadow is reviewed. Informational only:
        # the mode never switches by itself (crm.E012 requires a recorded approval).
        "review_due_on": getattr(settings, "IAP_R12_REVIEW_DUE_ON", None) or None,
    }


def month_governance(performance, now=None) -> dict:
    from .review_services import NotKraMonth

    if performance.calculation_model != CalculationModel.KRA_POINTS:
        raise NotKraMonth()
    return {
        "status": performance.status,
        "pending_items": pending_items(performance),
        "source_changes": source_changes(performance, now),
        "post_finalize_changes": post_finalize_changes(performance),
        "r12_shadow": r12_shadow(performance),
    }
