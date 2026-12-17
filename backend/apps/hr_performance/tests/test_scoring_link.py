"""How an approval touches the KRA calculation of the same month (without building a full plan)."""

from datetime import date

import pytest

from apps.core.errors import ConflictError
from apps.hr_performance import services
from apps.performance.models import (
    KPI,
    KPIWeight,
    KPIWeightVersion,
    MonthlyPerformance,
    PerformanceStatus,
    ScoreSource,
)

pytestmark = pytest.mark.django_db


def month_with_plan(employee, year, month, status, metric_code="HR_H05"):
    kpi = KPI.objects.create(
        code=f"T_{metric_code}",
        name="T",
        score_source=ScoreSource.SYSTEM,
        metric_code=metric_code,
        kra_only=True,
    )
    version = KPIWeightVersion.objects.create(
        configuration="T", version=1, name="T", effective_from=date(2026, 1, 1)
    )
    KPIWeight.objects.create(weight_version=version, kpi=kpi, weight="0.125")
    return MonthlyPerformance.objects.create(
        employee=employee,
        year=year,
        month=month,
        period_start=date(year, month, 1),
        period_end=date(year, month, 28),
        weight_version=version,
        status=status,
    )


def test_not_affected_when_the_plan_has_no_hr_line(approved):
    month = approved.month
    month_with_plan(
        month.employee, month.year, month.month, PerformanceStatus.CALCULATED, metric_code="RM_R01"
    )
    assert services._refresh_stale_calculation(None, month, approved)["state"] == "NOT_AFFECTED"


def test_under_review_month_is_reported_stale_not_recalculated(approved):
    month = approved.month
    month_with_plan(month.employee, month.year, month.month, PerformanceStatus.UNDER_REVIEW)
    result = services._refresh_stale_calculation(None, month, approved)
    assert result["state"] == "STALE_UNDER_REVIEW"
    assert (
        MonthlyPerformance.objects.get(employee=month.employee).status
        == PerformanceStatus.UNDER_REVIEW
    )


def test_calculated_month_attempts_recalculation_and_never_undoes_the_approval(
    hr, submitted, verifier, monkeypatch
):
    month = submitted.month
    month_with_plan(month.employee, month.year, month.month, PerformanceStatus.CALCULATED)
    called = {}

    def fake(**kwargs):
        called.update(kwargs)

    from apps.performance import kra_engine

    monkeypatch.setattr(kra_engine, "calculate_kra_month", fake)
    result = services.decide(verifier, submitted.pk, "APPROVE")
    assert result["recalculation"]["state"] == "RECALCULATED"
    assert called["employee"].pk == month.employee_id and called["year"] == month.year
    submitted.refresh_from_db()
    assert submitted.state == "APPROVED"


def test_failed_recalculation_keeps_the_approval(submitted, verifier):
    """No resolvable KRA plan for this employee in the test data: the engine refuses, the approval
    stands."""
    month = submitted.month
    month_with_plan(month.employee, month.year, month.month, PerformanceStatus.CALCULATED)
    result = services.decide(verifier, submitted.pk, "APPROVE")
    assert result["recalculation"]["state"] == "RECALCULATION_FAILED"
    submitted.refresh_from_db()
    assert submitted.state == "APPROVED"


def test_finalized_month_cannot_take_a_new_baseline(submitted, verifier):
    month = submitted.month
    month_with_plan(month.employee, month.year, month.month, PerformanceStatus.FINALIZED)
    with pytest.raises(ConflictError) as err:
        services.decide(verifier, submitted.pk, "APPROVE")
    assert err.value.code == "month_finalized"
    submitted.refresh_from_db()
    assert submitted.state == "SUBMITTED"
    services.decide(verifier, submitted.pk, "REJECT", "Month already closed; resubmit next cycle.")
