# ruff: noqa: F401, F811  (the shared `people` fixture is imported, then requested by name)
"""Official KRA month (29 Oct 2026): the stored actual, effective target, unit, direction and
basis of each measured KPI next to its achievement, benchmark and points - for the employee's
own month (PROVISIONAL / FINALIZED only, as approved) and for the HR / Admin review view. Read
from the stored results, never recomputed; finalized figures never move."""

from datetime import date
from decimal import Decimal

import pytest

from apps.performance import review_services as review
from apps.performance import services
from apps.performance.models import MonthlyPerformance
from apps.performance.tests.test_kra_live_preview import _december_activity
from apps.performance.tests.test_rm_plan_end_to_end import _activate_rm_plan, at, ist, people

pytestmark = pytest.mark.django_db
D = Decimal


def _kpis(body):
    return {k.get("code") or k["name"]: k for k in body["kpis"]}


def test_the_employee_sees_stored_actual_and_target_for_a_provisional_month(people, client_for):
    _activate_rm_plan(people)
    _december_activity(people)
    record = services.calculate_month(
        actor=None, employee=people["rm"], year=2026, month=12, now=ist(2026, 12, 20, 12, 0)
    )
    with at(2026, 12, 20, 13, 0):
        body = (
            client_for(people["rm"].user)
            .get(f"/api/v1/performance/my/kra-months/{record.pk}/")
            .json()
        )
    assert body["state"] == "PROVISIONAL"
    r01 = next(k for k in body["kpis"] if k["name"].startswith("R01"))
    assert (
        r01["actual_value"],
        r01["target_value"],
        r01["unit"],
        r01["direction"],
        r01["target_basis"],
        r01["target_source"],
    ) == ("50000.0000", "200000.0000", "INR", "HIGHER", "PER_MONTH", "PLAN")
    assert r01["achievement_pct"] == "25.000000" and r01["benchmark_pct"] == "10.000000"
    r08 = next(k for k in body["kpis"] if k["name"].startswith("R08"))
    assert r08["target_basis"] == "PER_WORKING_DAY" and r08["eligible_working_days"] > 0
    assert D(r08["target_value"]) == D("20") * r08["eligible_working_days"]


def test_a_month_under_review_shows_the_employee_no_numbers(people, client_for):
    _activate_rm_plan(people)
    _december_activity(people)
    record = services.calculate_month(
        actor=None, employee=people["rm"], year=2026, month=12, now=ist(2027, 1, 2, 9, 0)
    )
    with at(2027, 1, 2, 10, 0):
        body = (
            client_for(people["rm"].user)
            .get(f"/api/v1/performance/my/kra-months/{record.pk}/")
            .json()
        )
    assert body["state"] == "PENDING_REVIEW" and "kpis" not in body


def test_review_view_and_finalized_employee_view_show_the_same_stored_figures(people, client_for):
    _activate_rm_plan(people)
    _december_activity(people)
    record = services.calculate_month(
        actor=None, employee=people["rm"], year=2026, month=12, now=ist(2027, 1, 2, 9, 0)
    )
    stored = {s.kpi.code: s for s in record.kpi_scores.select_related("kpi")}
    with at(2027, 1, 2, 10, 0):
        record = review.submit(actor=people["hr"], performance=record, version=record.version)
        hr_body = client_for(people["boss"]).get(f"/api/v1/performance/months/{record.pk}/").json()
        record = review.finalize(actor=people["hr"], performance=record, version=record.version)
        own = (
            client_for(people["rm"].user)
            .get(f"/api/v1/performance/my/kra-months/{record.pk}/")
            .json()
        )
    rows = _kpis(hr_body)
    assert rows["RM_R01"]["actual_value"] == "50000.0000"
    assert rows["RM_R06"]["direction"] == "LOWER"
    for code, score in stored.items():
        assert rows[code]["actual_value"] == (
            None if score.actual_value is None else f"{score.actual_value:.4f}"
        )
        assert rows[code]["target_value"] == (
            None if score.target_value is None else f"{score.target_value:.4f}"
        )
    assert own["state"] == "FINALIZED" and own["band"] == record.band_name
    assert {k["actual_value"] for k in own["kpis"]} == {r["actual_value"] for r in rows.values()}
    # A later booking never moves the finalized month.
    from apps.performance.tests.test_rm_metrics import _client, _verified_txn

    client = _client(people, "9180000099", when=(2026, 12, 1, 10, 0))
    _verified_txn(people, client, "SIP", "90000", date(2026, 12, 30), frequency="MONTHLY")
    again = MonthlyPerformance.objects.get(pk=record.pk)
    assert again.status == "FINALIZED"
    assert again.kpi_scores.get(kpi__code="RM_R01").actual_value == D("50000.0000")
