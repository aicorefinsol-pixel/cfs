"""RM dashboards (own) and the Boss / Admin overview of every RM (crm.view_rm_dashboards).

The KPI preview runs the same metric functions the KRA engine uses (one source of truth), so
the numbers an RM sees during the month are the numbers the month will be calculated from.
A preview is NOT a score: targets, weights and bands live on the (draft/active) plan.

Item K (23 Oct 2026): a month that has not started yet answers 200 with period_state FUTURE and
no metrics (nothing can have happened in it yet), instead of a 400 from the calendar. A month in
progress is CURRENT (provisional, measured up to now); a past month is CLOSED."""

from datetime import datetime
from fractions import Fraction

from django.utils import timezone

from apps.clients import confidentiality
from apps.core.timeutils import IST
from apps.performance import metrics as registry

from .models import BusinessTransaction, Opportunity, OpportunityStage, TransactionStatus

PERIOD_FUTURE = "FUTURE"
PERIOD_CURRENT = "CURRENT"
PERIOD_CLOSED = "CLOSED"


def month_context(employee, year: int, month: int, now=None):
    import calendar
    from datetime import date

    now = now or timezone.now()
    start = datetime(year, month, 1, tzinfo=IST)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=IST)
    period_end = date(year, month, calendar.monthrange(year, month)[1])
    return registry.MetricContext(
        employee=employee,
        period_start=start.date(),
        period_end=period_end,
        start=start,
        end=end,
        cutoff=min(now, end),
        now=now,
    )


def period_state(year: int, month: int, now=None) -> str:
    now = now or timezone.now()
    start = datetime(year, month, 1, tzinfo=IST)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=IST)
    if now < start:
        return PERIOD_FUTURE
    return PERIOD_CURRENT if now < end else PERIOD_CLOSED


def _num(value):
    if value is None:
        return None
    return str(round(float(Fraction(value)), 4))


def _evidence(detail: dict, restricted: bool) -> dict:
    """The metric detail as shown. The dashboard views already refuse a Digital Marketing
    holder (AggregateAccess); as a second layer, record-id lists are also left out for one."""
    kinds = (int, str, float, bool) if restricted else (int, str, float, bool, list)
    return {k: v for k, v in detail.items() if isinstance(v, kinds) or v is None}


def _open_opportunities(employee, viewer) -> int:
    rows = Opportunity.objects.filter(rm=employee, stage=OpportunityStage.OPEN)
    return confidentiality.hide(rows, viewer).count()


def rm_summary(employee, year: int, month: int, viewer=None) -> dict:
    restricted = confidentiality.is_restricted_viewer(viewer)
    now = timezone.now()
    state = period_state(year, month, now)
    if state == PERIOD_FUTURE:
        return {
            "employee": employee.pk,
            "employee_name": employee.full_name,
            "year": year,
            "month": month,
            "period_state": state,
            "metrics": [],
            "transactions": {s: 0 for s in TransactionStatus.values},
            "open_opportunities": _open_opportunities(employee, viewer),
            "note": "This month has not started yet, so there is nothing to measure.",
        }
    ctx = month_context(employee, year, month, now=now)
    from apps.performance import kra_preview

    rows = []
    for item in registry.catalogue():
        if not item["code"].startswith("RM_"):
            continue
        value = registry.compute(item["code"], ctx)
        rows.append(
            {
                "code": item["code"],
                "label": item["label"],
                "unit": item["unit"],
                "actual": _num(value.actual),
                "na_reason": value.na_reason,
                "detail": _evidence(value.detail, restricted),
            }
        )
    txns = confidentiality.hide(
        BusinessTransaction.objects.filter(
            rm=employee,
            transaction_date__gte=ctx.period_start,
            transaction_date__lte=ctx.period_end,
        ),
        viewer,
    )
    return {
        "employee": employee.pk,
        "employee_name": employee.full_name,
        "year": year,
        "month": month,
        "period_state": state,
        "metrics": rows,
        "transactions": {s: txns.filter(status=s).count() for s in TransactionStatus.values},
        "open_opportunities": _open_opportunities(employee, viewer),
        "note": "Preview of the month's measured actuals; the KRA score is calculated from the "
        "active plan's targets and bands.",
        # 29 Oct 2026: the live KRA preview of every KPI line (same engine, never official).
        "kra": kra_preview.month_preview(employee, year, month, now=now),
    }


def rms_overview(year: int, month: int, viewer=None) -> list[dict]:
    from apps.leads import perms as lead_perms
    from apps.org.models import Employee

    rows = []
    for emp in Employee.objects.filter(is_active=True, user__isnull=False).select_related("user"):
        if emp.user.is_active and emp.user.has_perm(lead_perms.WORK_OWN_LEADS):
            rows.append(rm_summary(emp, year, month, viewer=viewer))
    return rows
