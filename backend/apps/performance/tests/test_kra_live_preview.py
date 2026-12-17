# ruff: noqa: F401, F811  (the shared `people` fixture is imported, then requested by name)
"""Live KRA preview on the RM dashboard (29 Oct 2026): actual, effective target, achievement,
score and points per KPI line from the KRA engine itself; never official; placeholders and an
unresolved plan are shown as such, never scored."""

from datetime import date
from decimal import Decimal

import pytest

from apps.crm import services as crm
from apps.performance import kra_preview, services
from apps.performance.models import KPIWeight, KPIWeightVersion, MonthlyPerformance
from apps.performance.tests.test_rm_metrics import _client, _verified_txn
from apps.performance.tests.test_rm_plan_end_to_end import (
    _activate_rm_plan,
    _activate_rm_plan_with_placeholder,
    at,
    ist,
    people,
)

pytestmark = pytest.mark.django_db
D = Decimal


def _lines(preview):
    return {row["metric_code"]: row for row in preview["lines"]}


def _december_activity(people):
    client = _client(people, "9180000001", when=(2026, 11, 20, 10, 0))
    _verified_txn(people, client, "SIP", "50000", date(2026, 12, 3), frequency="MONTHLY")
    with at(2026, 12, 4, 11, 0):
        crm.log_activity(
            actor=people["rm"].user,
            client_id=client.pk,
            kind="MEETING_EXISTING",
            mode="IN_PERSON",
            purpose="Review",
            outcome="OK",
        )
    return client


def test_without_a_resolved_plan_nothing_is_scored_and_placeholders_stay_hidden(people):
    _december_activity(people)  # RM_KRA v1 is still DRAFT and no RM default exists
    preview = kra_preview.month_preview(people["rm"], 2026, 12, now=ist(2026, 12, 10, 12, 0))
    assert preview["official"] is False
    assert preview["plan"]["state"] == "NO_PLAN"
    assert preview["plan"]["reference"]["configuration"] == "RM_KRA"
    assert preview["plan"]["reference"]["status"] == "DRAFT"
    lines = _lines(preview)
    assert len(lines) == 16
    assert {row["status"] for row in lines.values()} == {kra_preview.PLAN_NOT_RESOLVED}
    assert all(
        row[k] is None for row in lines.values() for k in ("achievement_pct", "score_pct", "points")
    )
    # Approved seed target shown for reference; a placeholder's value is never shown.
    assert lines["RM_R01"]["target"]["value"] == "200000.0000"
    assert lines["RM_R01"]["actual"] == "50000.0"
    for code in (
        "RM_R05",
        "RM_R06",
        "RM_R08",
        "RM_R09",
        "RM_R10",
        "RM_R11",
        "RM_R14",
        "RM_R15",
        "RM_R16",
    ):
        assert lines[code]["target"]["placeholder"] is True
        assert lines[code]["target"]["value"] is None and lines[code]["target"]["effective"] is None
    assert preview["total"]["state"] == kra_preview.TOTAL_UNAVAILABLE
    # Nothing was written and no placeholder flag changed.
    assert not MonthlyPerformance.objects.exists()
    assert (
        KPIWeight.objects.filter(
            weight_version__configuration="RM_KRA", target_is_placeholder=True
        ).count()
        == 9
    )


def test_resolved_plan_preview_equals_the_engine_calculation(people):
    _activate_rm_plan(people)
    _december_activity(people)
    now = ist(2027, 1, 2, 9, 0)
    preview = kra_preview.month_preview(people["rm"], 2026, 12, now=now)
    record = services.calculate_month(
        actor=None, employee=people["rm"], year=2026, month=12, now=now
    )
    stored = {
        s.kpi.metric_code: s
        for s in MonthlyPerformance.objects.get(pk=record.pk).kpi_scores.select_related("kpi")
    }
    lines = _lines(preview)
    assert preview["plan"]["state"] == "RESOLVED" and preview["official"] is False
    for code, row in lines.items():
        score = stored[code]
        if score.not_applicable:
            assert row["status"] == kra_preview.NOT_APPLICABLE and row["points"] is None
            continue
        assert row["status"] == kra_preview.SCORED
        assert D(row["points"]) == score.auto_points, code
        assert D(row["score_pct"]) == score.benchmark_pct, code
        assert D(row["actual"]).quantize(D("0.0001")) == score.actual_value, code
    r01 = lines["RM_R01"]
    assert (r01["target"]["state"], r01["target"]["effective"], r01["achievement_pct"]) == (
        "APPROVED",
        "200000.0",
        "25.0",
    )
    r08 = lines["RM_R08"]  # per working day x eligible working days
    days = r08["target"]["eligible_working_days"]
    assert r08["basis"] == "PER_WORKING_DAY" and days > 0
    assert D(r08["target"]["effective"]) == D("20") * days
    assert lines["RM_R06"]["direction"] == "LOWER"
    total = preview["total"]
    assert total["state"] == kra_preview.TOTAL_PREVIEW
    assert D(total["points_before_deductions"]) == record.auto_total


def test_a_placeholder_line_is_never_scored_and_withholds_the_total(people):
    # State prepared for the test: a placeholder line inside a resolved plan (set while the plan
    # was still a DRAFT; the database no longer lets an ACTIVE plan's lines be edited).
    _activate_rm_plan_with_placeholder(people, "RM_R11")
    _december_activity(people)
    preview = kra_preview.month_preview(people["rm"], 2026, 12, now=ist(2026, 12, 20, 12, 0))
    r11 = _lines(preview)["RM_R11"]
    assert r11["status"] == kra_preview.TARGET_AWAITING_APPROVAL
    assert r11["target"]["value"] is None and r11["points"] is None
    assert r11["actual"] == "1.0"
    assert preview["total"]["state"] == kra_preview.TOTAL_PENDING
    assert preview["total"]["points_before_deductions"] is None


def test_the_dashboard_api_carries_the_preview_for_the_rm(people, client_for):
    _december_activity(people)
    with at(2026, 12, 10, 12, 0):
        body = (
            client_for(people["rm"].user).get("/api/v1/crm/dashboard/me/?year=2026&month=12").json()
        )
    assert body["kra"]["official"] is False
    assert len(body["kra"]["lines"]) == 16
    assert body["kra"]["plan"]["state"] == "NO_PLAN"


def test_joining_mid_month_reduces_the_per_working_day_target(people):
    _activate_rm_plan(people)
    rm = people["rm"]
    full = kra_preview.month_preview(rm, 2026, 12, now=ist(2027, 1, 2, 9, 0))
    rm.date_of_joining = date(2026, 12, 15)
    rm.save(update_fields=["date_of_joining"])
    joined = kra_preview.month_preview(rm, 2026, 12, now=ist(2027, 1, 2, 9, 0))
    before = _lines(full)["RM_R11"]["target"]["eligible_working_days"]
    after = _lines(joined)["RM_R11"]["target"]["eligible_working_days"]
    assert 0 < after < before
    assert D(_lines(joined)["RM_R11"]["target"]["effective"]) == D("2") * after
    assert KPIWeightVersion.objects.get(configuration="RM_KRA", version=1).status == "ACTIVE"
