"""The redemption OUTFLOW ledger (Phase 5, package 4): READ-ONLY and derived from the verified
redemption executions - one execution is one ledger row, so an outflow can never be counted twice,
and nothing here writes a PortfolioValue, deducts from AUM or touches a holding. The Flow Report
(crm.flows.report) calls `build` / `period_figures` only while REDEMPTIONS_ENABLED is on.

Rules
- Only VERIFIED executions of the configured portfolio-update categories (default LUMPSUM_MF, PMS,
  AIF, BONDS) are outflows: the verified execution amount, rupees only.
- The period is the execution's business date (`execution_date`, an IST date) - the same kind of
  business date the inflows use (`transaction_date`) - so both sides of Net Flow share a basis.
- The RM is the FROZEN RM of the redemption request (never the client's current RM); the client and
  the execution reference stay on every row.
- Current view: status VERIFIED. As-of view (a cutoff): verified_at <= cutoff and not voided by it
  (voided_at empty or after the cutoff). A voided execution keeps both timestamps, so history is
  never rewritten and the as-of rule is exact; a void leaves the current totals at once.
- Coverage (OUTFLOW_RECORDING_START, default 6 Nov 2026): a period that ends before it is
  NOT_RECORDED (no figure, never zero); one that starts on or after it is RECORDED (zero is a real
  zero); one that crosses it is PARTIAL (only the recorded part exists - nothing is invented).
- Net Flow = verified investment inflows - verified eligible redemption outflows, over the same
  dates and filters; the inflows counted are those of the same categories as the outflows.
- Visibility is the transaction list's: view-all / verify roles see all, department verifiers see
  the KPI buckets of their department, an RM sees only the redemptions of their own (frozen) RM.
"""

from decimal import Decimal

from django.db.models import Q

from apps.clients import confidentiality
from apps.crm import flows
from apps.crm import perms as crm_perms
from apps.crm import selectors as crm_selectors
from apps.crm.verifiers import verify_buckets

from .executions import recording_start
from .models import ExecutionStatus, RedemptionExecution
from .portfolio_updates import eligible_categories

RECORDED, PARTIAL, NOT_RECORDED = "RECORDED", "PARTIAL", "NOT_RECORDED"
AVAILABLE, UNAVAILABLE = "AVAILABLE", "UNAVAILABLE"
ZERO = Decimal("0")
LIST_LIMIT = flows.TRANSACTION_LIST_LIMIT


def coverage(start_date, end_date) -> str:
    """Whether outflows were recorded for the whole period, part of it, or none of it."""
    cutoff = recording_start()
    if end_date < cutoff:
        return NOT_RECORDED
    if start_date >= cutoff:
        return RECORDED
    return PARTIAL


def scoped_executions(user):
    """The executions the user may read (the transaction list's own scoping rules)."""
    qs = confidentiality.hide(RedemptionExecution.objects.all(), user, "request__client_id")
    if (
        not user.has_perm(crm_perms.VIEW_ALL_ACTIVITIES)
        and not user.has_perm(crm_perms.VERIFY_TRANSACTION)
        and verify_buckets(user)
    ):
        return qs.filter(request__product_category__kpi_bucket__in=verify_buckets(user))
    return crm_selectors._scoped(user, qs, rm_field="request__rm")


def ledger_rows(
    user, *, start_date, end_date, client=None, rm=None, category=None, as_of=None
) -> list[dict]:
    """The outflow rows of the period as plain dicts (ONE query), oldest first."""
    qs = scoped_executions(user).filter(
        request__product_category__code__in=eligible_categories(),
        execution_date__gte=start_date,
        execution_date__lte=end_date,
    )
    if client:
        qs = qs.filter(request__client_id=client)
    if rm:
        qs = qs.filter(request__rm_id=rm)
    if category:
        qs = qs.filter(request__product_category__code=category)
    cutoff = flows.as_of_cutoff(as_of)
    if cutoff is None:
        qs = qs.filter(status=ExecutionStatus.VERIFIED)
    else:  # what was known at the cutoff; nothing is mutated
        qs = qs.filter(
            status__in=(ExecutionStatus.VERIFIED, ExecutionStatus.VOIDED), verified_at__lte=cutoff
        ).filter(Q(voided_at__isnull=True) | Q(voided_at__gt=cutoff))
    return [
        {
            "id": r["id"],
            "request": r["request_id"],
            "client_id": r["request__client_id"],
            "client__client_code": r["request__client__client_code"],
            "client__name": r["request__client__name"],
            "rm_id": r["request__rm_id"],
            "rm__full_name": r["request__rm__full_name"],
            "product_category__code": r["request__product_category__code"],
            "product_category__name": r["request__product_category__name"],
            "execution_date": r["execution_date"],
            "amount": r["amount"],
            "reference": r["reference"],
            "verified_at": r["verified_at"],
            "voided_at": r["voided_at"],
            "status": r["status"],
        }
        for r in qs.order_by("execution_date", "id").values(
            "id",
            "request_id",
            "request__client_id",
            "request__client__client_code",
            "request__client__name",
            "request__rm_id",
            "request__rm__full_name",
            "request__product_category__code",
            "request__product_category__name",
            "execution_date",
            "amount",
            "reference",
            "verified_at",
            "voided_at",
            "status",
        )
    ]


def _row(r) -> dict:
    return {
        "id": r["id"],
        "request": r["request"],
        "client": r["client_id"],
        "client_code": r["client__client_code"],
        "rm": r["rm_id"],
        "rm_name": r["rm__full_name"],
        "category": r["product_category__code"],
        "category_name": r["product_category__name"],
        "execution_date": r["execution_date"].isoformat(),
        "amount": str(r["amount"]),
        "reference": r["reference"],
        "status": r["status"],
        "verified_at": r["verified_at"].isoformat() if r["verified_at"] else None,
        "voided_at": r["voided_at"].isoformat() if r["voided_at"] else None,
    }


def _total(rows) -> Decimal:
    return sum((r["amount"] for r in rows), ZERO)


def _outflows(rows, status, start_date, end_date) -> dict:
    cutoff = recording_start()
    base = {"status": status, "recording_start": cutoff.isoformat()}
    if status == NOT_RECORDED:
        return {
            **base,
            "label": "Not recorded",
            "total": None,
            "count": None,
            "by_category": [],
            "by_client": [],
            "by_rm": [],
            "transactions": [],
            "transactions_truncated": False,
            "note": (
                f"Redemption outflows are recorded from {cutoff:%d %b %Y}. This period "
                "ends before that, so no outflow figure exists - this is not zero."
            ),
        }
    label, note = (
        ("Recorded", "Verified redemptions of the period. Not portfolio valuation.")
        if status == RECORDED
        else (
            "Partially recorded",
            f"Outflows are recorded from {cutoff:%d %b %Y}; this period starts earlier, "
            "so the outflow total and Net Flow are incomplete.",
        )
    )
    return {
        **base,
        "label": label,
        "note": note,
        "total": str(_total(rows)),
        "count": len(rows),
        "by_category": flows._public(
            flows._group(
                rows,
                lambda r: r["product_category__code"],
                lambda r: {
                    "category": r["product_category__code"],
                    "category_name": r["product_category__name"],
                },
            )
        ),
        "by_client": flows._public(
            flows._group(
                rows,
                lambda r: r["client_id"],
                lambda r: {
                    "client": r["client_id"],
                    "client_code": r["client__client_code"],
                    "client_name": r["client__name"],
                },
            )
        ),
        "by_rm": flows._public(
            flows._group(
                rows,
                lambda r: r["rm_id"],
                lambda r: {"rm": r["rm_id"], "rm_name": r["rm__full_name"]},
            )
        ),
        "transactions": [_row(r) for r in rows[:LIST_LIMIT]],
        "transactions_truncated": len(rows) > LIST_LIMIT,
    }


def _comparable_inflow(inflow_rows) -> Decimal:
    """The inflows of the SAME categories as the outflows (so the two sides share a basis)."""
    codes = set(eligible_categories())
    return _total([r for r in inflow_rows if r["product_category__code"] in codes])


def _net_flow(inflow_rows, rows, status) -> dict:
    inflows = _comparable_inflow(inflow_rows)
    base = {
        "categories": sorted(eligible_categories()),
        "inflows": str(inflows),
        "basis": "verified investment inflows - verified eligible redemption outflows",
    }
    if status == NOT_RECORDED:
        return {
            **base,
            "status": UNAVAILABLE,
            "label": "Unavailable — outflows not recorded for this period",
            "value": None,
            "outflows": None,
        }
    outflows = _total(rows)
    value = str(inflows - outflows)
    if status == PARTIAL:
        return {
            **base,
            "status": PARTIAL,
            "label": "Partial — outflows recorded only from the recording start date",
            "value": value,
            "outflows": str(outflows),
        }
    return {
        **base,
        "status": AVAILABLE,
        "label": "Net Flow",
        "value": value,
        "outflows": str(outflows),
    }


def build(
    user, *, start_date, end_date, inflow_rows, client=None, rm=None, category=None, as_of=None
) -> tuple[dict, dict, list[dict]]:
    """(outflows, net_flow, ledger rows) for the Flow Report. `inflow_rows` are the report's own
    investment-inflow rows, so the inflow side is exactly what the report already shows."""
    status = coverage(start_date, end_date)
    rows = (
        []
        if status == NOT_RECORDED
        else ledger_rows(
            user,
            start_date=start_date,
            end_date=end_date,
            client=client,
            rm=rm,
            category=category,
            as_of=as_of,
        )
    )
    return (
        _outflows(rows, status, start_date, end_date),
        _net_flow(inflow_rows, rows, status),
        rows,
    )


def period_figures(rows, inflow_rows, start_date, end_date) -> dict:
    """The outflow / Net Flow figures of one period bucket of a month / quarter series."""
    status = coverage(start_date, end_date)
    bucket = [r for r in rows if start_date <= r["execution_date"] <= end_date]
    inflows = [r for r in inflow_rows if start_date <= r["transaction_date"] <= end_date]
    net = _net_flow(inflows, bucket, status)
    return {
        "outflows": {
            "status": status,
            "total": None if status == NOT_RECORDED else str(_total(bucket)),
            "count": None if status == NOT_RECORDED else len(bucket),
        },
        "net_flow": {"status": net["status"], "value": net["value"]},
    }
