"""Round 3 (WS-B, performance 0010): finalized months, their scores and the append-only HR
records cannot be changed by raw SQL; the reopen and the acknowledgement keep working."""

import pytest
from django.db import IntegrityError, connection, transaction

pytestmark = pytest.mark.django_db


def _sql(statement, params=()):
    with connection.cursor() as cur:
        cur.execute(statement, params)
        return cur.rowcount


def _refused(statement, params, match):  # P5: an explicit message (an empty one matches all)
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        _sql(statement, params)


# --- performance 0010 -----------------------------------------------------------------------


@pytest.fixture
def finalized_month(make_user):
    from datetime import date
    from decimal import Decimal

    from apps.org.tests.factories import EmployeeFactory
    from apps.performance.models import (
        KPI,
        DeductionApplication,
        DeductionRule,
        MonthlyKPIScore,
        MonthlyPerformance,
        ScoreAdjustment,
    )

    hr = make_user("HR", email="hr-guard@example.com")
    month = MonthlyPerformance.objects.create(
        employee=EmployeeFactory(),
        year=2026,
        month=9,
        period_start=date(2026, 9, 1),
        period_end=date(2026, 9, 30),
        status="UNDER_REVIEW",
        calculation_model="KRA_POINTS",
    )
    kpi = MonthlyKPIScore.objects.create(
        monthly_performance=month, kpi=KPI.objects.first(), weight=Decimal("1.00"), source="SYSTEM"
    )
    adjustment = ScoreAdjustment.objects.create(
        kpi_score=kpi,
        before_points=Decimal("1"),
        adjustment_points=Decimal("-0.5"),
        after_points=Decimal("0.5"),
        reason="HR adjustment",
        actor=hr,
    )
    deduction = DeductionApplication.objects.create(
        monthly_performance=month,
        rule=DeductionRule.objects.first(),
        percent=Decimal("10"),
        reason="HR deduction",
        applied_by=hr,
    )
    _sql("UPDATE performance_monthly SET status = 'FINALIZED' WHERE id = %s", [month.pk])
    return month, kpi, adjustment, deduction


def test_a_finalized_month_is_frozen_in_the_database(finalized_month):
    month, kpi, *_ = finalized_month
    _refused(
        "UPDATE performance_monthly SET final_total = 9 WHERE id = %s",
        [month.pk],
        "only be reopened",
    )
    _refused("DELETE FROM performance_monthly WHERE id = %s", [month.pk], "cannot be deleted")
    _refused(
        "UPDATE performance_monthly_kpi_score SET final_points = 1 WHERE id = %s",
        [kpi.pk],
        "finalized",
    )
    _refused("DELETE FROM performance_monthly_kpi_score WHERE id = %s", [kpi.pk], "finalized")
    _refused(
        "INSERT INTO performance_monthly_kpi_score (monthly_performance_id, kpi_id, weight, "
        "source, manager_remark, updated_at, name_snapshot, not_applicable, na_reason, "
        "adjustment_points, deduction_points, unit_snapshot, direction_snapshot) "
        "SELECT %s, id, 1, 'SYSTEM', '', now(), '', false, '', 0, 0, '', '' "
        "FROM performance_kpi WHERE id <> %s LIMIT 1",
        [month.pk, kpi.kpi_id],
        "finalized",
    )


def test_the_reopen_and_the_acknowledgement_stay_allowed(finalized_month):
    month, *_ = finalized_month
    assert (
        _sql(
            "UPDATE performance_monthly SET employee_acknowledged_at = now() WHERE id = %s",
            [month.pk],
        )
        == 1
    )
    _refused(
        "UPDATE performance_monthly SET employee_acknowledged_at = clock_timestamp() WHERE id = %s",
        [month.pk],  # once only
        "a finalized performance month can only be reopened \\(audited\\) or acknowledged",
    )
    assert (
        _sql(
            "UPDATE performance_monthly SET status = 'UNDER_REVIEW', "
            "reopen_count = reopen_count + 1, version = version + 1 WHERE id = %s",
            [month.pk],
        )
        == 1
    )
    assert _sql("UPDATE performance_monthly SET final_total = 9 WHERE id = %s", [month.pk]) == 1


def test_adjustments_and_deductions_are_append_only(finalized_month):
    _month, _kpi, adjustment, deduction = finalized_month
    _refused(
        "UPDATE performance_score_adjustment SET reason = 'x' WHERE id = %s",
        [adjustment.pk],
        "append-only",
    )
    _refused(
        "DELETE FROM performance_score_adjustment WHERE id = %s", [adjustment.pk], "append-only"
    )
    _refused(
        "UPDATE performance_deduction_application SET percent = 1 WHERE id = %s",
        [deduction.pk],
        "append-only",
    )
    _refused(
        "DELETE FROM performance_deduction_application WHERE id = %s", [deduction.pk], "append-only"
    )
