"""R13 safeguard (29 Oct 2026): a portfolio review never changes a FINALIZED KRA month.

R13 counts an APPROVED review whose `review_date` falls in the month, also when the approval
itself comes later (approval lag never counts against the RM). A review dated in a month whose
KRA record is already FINALIZED would therefore change that month on any later reopen and
recalculation. clients.portfolio refuses such a review when it is created and again when it is
approved (the month may have been finalized in between); rejecting is never blocked.

"Relevant" follows R13's own attribution exactly: the finalized record must be a KRA-points
month (calculation model KRA_POINTS, status FINALIZED) of an RM who held the client, while the
client was active, at that record's cutoff - decided by metrics.rm._clients_held_at (assignment
and activation history), never by the client's current owner - and the record must contain the
R13 metric. A finalized month of an unrelated RM never blocks a review.
"""

from datetime import date, datetime

from django.db.models import Q

from apps.core.timeutils import IST

R13_METRIC_CODE = "RM_R13"


def month_end(day: date) -> datetime:
    """The exclusive end (next month's first instant, IST) of the month containing `day`; the
    same convention as crm.dashboards.month_context."""
    nxt = date(day.year + (day.month == 12), day.month % 12 + 1, 1)
    return datetime(nxt.year, nxt.month, 1, tzinfo=IST)


def finalized_r13_month(client, review_date: date):
    """The FINALIZED KRA-points MonthlyPerformance whose R13 would count a review of `client`
    dated `review_date`, or None. The cutoff is the one the finalized record was calculated with
    (`cutoff_at`; the month end when absent)."""
    from apps.clients.models import ClientAssignment
    from apps.performance.metrics.rm import _clients_held_at
    from apps.performance.models import CalculationModel, MonthlyPerformance, PerformanceStatus

    candidates = set(
        ClientAssignment.objects.filter(client_id=client.pk).values_list("rm_id", flat=True)
    )
    candidates.add(client.assigned_rm_id)
    # Lock the candidates' records of that month (callers run inside a transaction): a
    # finalization running at the same moment waits for this review decision, or this check
    # sees it finalized - never both missing each other.
    locked = list(
        MonthlyPerformance.objects.select_for_update()
        .filter(employee_id__in=candidates, year=review_date.year, month=review_date.month)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    if not locked:
        return None
    records = (
        MonthlyPerformance.objects.filter(
            pk__in=locked,
            status=PerformanceStatus.FINALIZED,
            calculation_model=CalculationModel.KRA_POINTS,
        )
        .filter(
            Q(kpi_scores__kpi__metric_code=R13_METRIC_CODE)
            | Q(kpi_scores__component_results__component__metric_code=R13_METRIC_CODE)
        )
        .select_related("employee")
        .distinct()
        .order_by("pk")
    )
    for record in records:
        at = record.cutoff_at or month_end(review_date)
        if client.pk in _clients_held_at(record.employee, at):
            return record
    return None
