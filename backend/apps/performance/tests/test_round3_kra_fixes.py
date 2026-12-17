"""Round 3 (WS-A) regression tests for the KRA defects found in the 19 Oct readiness audit.

G-01: an HR input on a line that mixes measured components (METRIC / MANUAL_ACTUAL) with an
      HR-scored component must not wipe the measured results or the MIS blocker.
G-02: an inactive deduction rule (a proposed rule awaiting the owner's decision) is never
      applicable and is not offered on the review screen.
G-26: a constraint race while creating a scoring rule is a 409, never a server error.
G-29: ending an override of the HR-restricted plan needs the same (Boss) authority as creating it.
G-12: "finalized before the month cap" compares with the plan's own cap, not a fixed 50%.
Every test here fails on the Round 2 code."""

from datetime import date
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

import pytest
from django.db import IntegrityError

from apps.accounts import roles
from apps.core.errors import FieldValidationError
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.performance import actuals, kra_engine, review_services, services, settlement
from apps.performance import config_services as svc
from apps.performance.models import (
    DeductionRule,
    EmployeeKPIAssignment,
    KPIWeightVersion,
    MonthlyPerformance,
    ScoringRule,
)
from apps.performance.tests.hr_authority_support import strip_hr_authority

from .test_rm_plan_end_to_end import _activate_rm_plan, _rm_plan, at, ist, people  # noqa: F401

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def mixed_line(people):  # noqa: F811
    """R16 carries its seeded METRIC component, plus an MIS-entered actual and an HR score."""
    with at(2026, 10, 18, 12, 0):
        line = _rm_plan().weights.get(kpi__code="RM_R16")
        mis_part = svc.create_component(
            actor=people["boss"], line=line, source_type="MANUAL_ACTUAL", label="MIS audit"
        )
        hr_part = svc.create_component(
            actor=people["boss"], line=line, source_type="MANUAL_ENTRY", label="HR spot check"
        )
    _activate_rm_plan(people)
    return people, mis_part, hr_part


def _calculate(rm):
    record = services.calculate_month(
        actor=None, employee=rm, year=2026, month=12, now=ist(2027, 1, 2, 10, 0)
    )
    return MonthlyPerformance.objects.get(pk=record.pk)


def _result(record, component):
    return record.kpi_scores.get(kpi__code="RM_R16").component_results.get(component=component)


def test_an_hr_score_on_a_mixed_line_keeps_the_mis_actual(mixed_line):
    ppl, mis_part, hr_part = mixed_line
    rm = ppl["rm"]
    with at(2027, 1, 2, 9, 0):
        actuals.enter_actual(
            actor=ppl["mis"],
            employee=rm,
            year=2026,
            month=12,
            component_id=mis_part.pk,
            actual_value="76",
            evidence_ref="MIS audit sheet Dec-26",
        )
    record = _calculate(rm)
    before = _result(record, mis_part)
    assert before.applicable and before.achievement_pct == D("80.000000")  # 76 / 95
    metric = record.kpi_scores.get(kpi__code="RM_R16").component_results.get(
        component__source_type="METRIC"
    )
    metric_before = (metric.applicable, metric.na_reason, metric.achievement_pct)
    with at(2027, 1, 3, 9, 0):
        review_services.enter_manual_score(
            actor=ppl["hr"],
            performance=record,
            version=record.version,
            component_id=hr_part.pk,
            achievement_pct="60",
            reason="HR spot check done",
        )
    record.refresh_from_db()
    after = _result(record, mis_part)
    assert after.applicable is True and after.na_reason == ""  # Round 2: N/A (NO_APPLICABLE_TASKS)
    assert after.achievement_pct == before.achievement_pct
    assert after.actual_value == D("76.0000") and after.evidence_ref == "MIS audit sheet Dec-26"
    metric.refresh_from_db()
    assert (metric.applicable, metric.na_reason, metric.achievement_pct) == metric_before
    score = record.kpi_scores.get(kpi__code="RM_R16")
    expected = kra_engine.kpi_achievement(
        [
            (
                r.component_id,
                r.share_snapshot,
                None
                if not r.applicable
                else (
                    Fraction(80)
                    if r.component_id == mis_part.pk
                    else Fraction(60)
                    if r.component_id == hr_part.pk
                    else Fraction(r.achievement_pct)
                ),
            )
            for r in score.component_results.all()
        ]
    )[0]
    assert score.achievement_pct == review_services._points(expected)


def test_an_hr_score_on_a_mixed_line_keeps_the_mis_blocker(mixed_line):
    ppl, mis_part, hr_part = mixed_line
    record = _calculate(ppl["rm"])
    assert [
        b["kind"] for b in kra_engine.finalization_blockers(record) if b["kind"] == "ACTUAL_MISSING"
    ] == ["ACTUAL_MISSING"]
    with at(2027, 1, 3, 9, 0):
        review_services.enter_manual_score(
            actor=ppl["hr"],
            performance=record,
            version=record.version,
            component_id=hr_part.pk,
            achievement_pct="60",
            reason="HR spot check done",
        )
    record.refresh_from_db()
    waiting = _result(record, mis_part)
    assert not waiting.applicable and waiting.na_reason == "AWAITING_MIS_ENTRY"
    # Round 2 cleared this blocker, so the month could be finalized without the MIS actual.
    assert "ACTUAL_MISSING" in [b["kind"] for b in kra_engine.finalization_blockers(record)]


def test_an_inactive_rule_is_never_applied_or_offered(people):  # noqa: F811
    _activate_rm_plan(people)
    record = _calculate(people["rm"])
    hr = people["hr"]
    with at(2027, 1, 3, 9, 0):
        record = review_services.submit(actor=hr, performance=record, version=record.version)
        inactive = DeductionRule.objects.get(
            plan_version=record.weight_version, code="DENIED_NO_EVIDENCE_L1"
        )
        assert inactive.is_active is False
        with pytest.raises(FieldValidationError) as exc:
            review_services.apply_deduction(
                actor=hr,
                performance=record,
                version=record.version,
                rule_id=inactive.pk,
                reason="Lead closed without proof",
                percent="10",
            )
        assert "inactive" in " ".join(exc.value.fields["rule"])
    offered = {r["code"] for r in review_services.month_detail(record)["deduction_rules"]}
    assert "DENIED_NO_EVIDENCE_L1" not in offered and "NON_COMPLIANT_CONTENT" not in offered
    assert "CRM_NOT_UPDATED" in offered  # active rules are still listed
    assert not record.deduction_applications.exists()


def test_a_race_while_creating_a_scoring_rule_is_a_conflict(make_user, monkeypatch):
    hr = make_user(roles.HR, email="hr-race@example.com")

    def boom(*args, **kwargs):
        raise IntegrityError("duplicate key value violates unique constraint")

    monkeypatch.setattr(ScoringRule.objects, "create", boom)
    with pytest.raises(svc.ConfigConflict):
        svc.create_scoring_rule(
            actor=hr,
            code="RACE_RULE",
            name="Race",
            effective_from=date(2027, 1, 1),
            steps=[{"min_achievement_pct": "100", "score_pct": "100"}],
        )


def test_ending_an_hr_plan_override_needs_boss(make_user):
    strip_hr_authority()  # accounts 0030 gave HR the authority; pin the refusal without it
    hr = make_user(roles.HR, email="hr-end@example.com")
    boss = make_user(roles.ADMIN, roles.BOSS, email="boss-end@example.com")
    employee = EmployeeFactory(department=Department.objects.get(code="OPS"))
    hr_plan = KPIWeightVersion.objects.get(configuration="HR_KRA", version=1)
    # Created directly: only the end path is under test (the create path already checks).
    row = EmployeeKPIAssignment.objects.create(
        employee=employee, weight_version=hr_plan, effective_from=date(2026, 12, 1), reason="test"
    )
    with pytest.raises(svc.HrPlanBossOnly):  # Round 2: HR could end it
        svc.end_override(actor=hr, assignment=row, last_day=date(2026, 12, 31), reason="x")
    ended = svc.end_override(
        actor=boss, assignment=row, last_day=date(2026, 12, 31), reason="Boss ends it"
    )
    assert ended.effective_to == date(2026, 12, 31)


@pytest.mark.parametrize(
    "cap_pct, deducted, before_cap",
    [
        ("50", "5.0", False),
        ("50", "5.000001", True),  # every 50% plan: unchanged
        ("60", "5.5", False),  # Round 2 called this "before the cap"
        ("40", "4.5", True),
    ],
)
def test_finalized_before_cap_uses_the_plans_cap(cap_pct, deducted, before_cap):
    month = SimpleNamespace(
        status="FINALIZED",
        deduction_total=D(deducted),
        auto_total=D("10"),
        adjustment_total=D("0"),
        cap_reduction_total=D("0"),
        weight_version_id=1,
        weight_version=SimpleNamespace(month_deduction_cap_pct=D(cap_pct)),
    )
    assert settlement.finalized_before_cap(month) is before_cap
