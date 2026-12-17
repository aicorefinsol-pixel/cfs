"""Data-blind KRA acknowledgement, for users who may not see KRA information (Digital Marketing
access, apps.clients.confidentiality).

The performance policy expects an employee to acknowledge a finalized month. Such a user gets
the identity of the months waiting for it - record id, year, month, nothing else - and may
acknowledge one, which returns nothing. The acknowledgement itself is the existing service
(actuals.acknowledge): same checks, same append-only record and audit row with the same actor.
No score, status, calculation or finalization is changed, and only the identity columns are read
to build the list."""

from django.http import Http404

from . import actuals
from .employee_performance import employee_for
from .models import CalculationModel, MonthlyPerformance, PerformanceStatus

# The only columns read for the list: identity, and what says whether this finalization round
# has been acknowledged. No score, band or comment column.
_COLUMNS = (
    "id",
    "year",
    "month",
    "reopen_count",
    "employee_acknowledged_at",
    "finalized_at",
)


def _own_finalized(user):
    return MonthlyPerformance.objects.filter(
        employee=employee_for(user),
        calculation_model=CalculationModel.KRA_POINTS,
        status=PerformanceStatus.FINALIZED,
    )


def pending(user) -> list[dict]:
    """The caller's OWN finalized months not yet acknowledged, newest first."""
    months = _own_finalized(user).only(*_COLUMNS).order_by("-year", "-month")
    return [
        {"id": m.pk, "year": m.year, "month": m.month}
        for m in months
        if actuals.current_acknowledgement(m) is None
    ]


def acknowledge(user, pk: int) -> None:
    """Acknowledge one own finalized month. A missing month, another person's and one that is not
    finalized all answer the same 404. Repeating it changes nothing."""
    month = _own_finalized(user).filter(pk=pk).first()
    if month is None:
        raise Http404
    actuals.acknowledge(actor=user, performance=month)
