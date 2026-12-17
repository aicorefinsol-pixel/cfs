"""KRA configuration services: activation readiness, activation / retirement of plans, scoring
rules and band schemes, plan defaults, employee overrides and plan resolution (config_services).
Real services and PostgreSQL; every outcome is checked by its error code, DB state or audit row.
Synthetic data only."""

from datetime import date, datetime
from decimal import Decimal as D

import pytest
import time_machine

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.core.timeutils import IST
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.performance import config_services as svc
from apps.performance.models import (
    KPI,
    Band,
    BandScheme,
    ConfigurationLocked,
    DeductionRule,
    EmployeeKPIAssignment,
    KPIComponent,
    KPIWeightVersion,
    ScoringRule,
)
from apps.recurring.models import Responsibility
from apps.tasks.models import TaskCategory, TaskTemplate

pytestmark = pytest.mark.django_db
TODAY = date(2026, 10, 8)
START = date(2026, 11, 1)
STEPS = [
    {"min_achievement_pct": "100", "score_pct": "100"},
    {"min_achievement_pct": "50", "score_pct": "40"},
]


@pytest.fixture(autouse=True)
def frozen_today():
    with time_machine.travel(datetime(2026, 10, 8, 12, 0, tzinfo=IST), tick=False):
        yield


@pytest.fixture
def admin(admin_user):
    return admin_user


@pytest.fixture
def hr(make_user):
    return make_user(roles.HR, email="cov-life-hr@example.com")


def audits(action, **filters):
    return AuditLog.objects.filter(action=f"performance.config.{action}", **filters)


def _kpi(admin, code, **values):
    existing = KPI.objects.filter(code=code).first()
    if existing is not None:
        return existing
    values.setdefault("unit", "COUNT")
    return svc.create_kpi(actor=admin, code=code, name=f"{code} name", **values)


def _active_rule(admin, code="COVL_RULE", start=START, end=None):
    rule = svc.create_scoring_rule(
        actor=admin,
        code=code,
        name="Benchmark",
        effective_from=start,
        effective_to=end,
        below_min_score_pct="0",
        steps=STEPS,
    )
    return svc.activate_scoring_rule(actor=admin, rule=rule)


def _active_scheme(admin, code="COVL_BANDS", start=START, end=None):
    scheme = svc.create_band_scheme(
        actor=admin,
        code=code,
        name="Bands",
        effective_from=start,
        effective_to=end,
        bands=[{"name": "Good", "min_points": "7"}, {"name": "Low", "min_points": "0"}],
    )
    return svc.activate_band_scheme(actor=admin, scheme=scheme)


@pytest.fixture
def basics(admin):
    return _active_rule(admin), _active_scheme(admin)


def _ready_plan(admin, basics, configuration="COVL_KRA", start=START, end=None):
    rule, scheme = basics
    plan = svc.create_plan_version(
        actor=admin,
        configuration=configuration,
        name="Coverage plan",
        effective_from=start,
        effective_to=end,
        band_scheme=scheme,
    )
    for code, weight in (("COVL_A", "6"), ("COVL_B", "4")):
        line = svc.create_plan_line(
            actor=admin, version=plan, kpi=_kpi(admin, code), weight=weight, scoring_rule=rule
        )
        svc.create_component(actor=admin, line=line, source_type="MANUAL_ENTRY", label=code)
    return plan


def _category():
    return TaskCategory.objects.get_or_create(code="OPERATIONS", defaults={"name": "Operations"})[0]


def _resp(code, *, template=None):
    return Responsibility.objects.create(
        code=code,
        name=code,
        department=Department.objects.get(code="OPS"),
        category=_category(),
        template=template,
    )


def _template(code, *, verification_required=False):
    return TaskTemplate.objects.create(
        code=code,
        name=code,
        department=Department.objects.get(code="OPS"),
        verification_required=verification_required,
    )


def _dept(code="COVD"):
    return Department.objects.get_or_create(code=code, defaults={"name": f"{code} department"})[0]


# --- activation readiness ----------------------------------------------------------------


def test_readiness_lists_every_problem_of_an_incomplete_draft(admin):
    draft_rule = svc.create_scoring_rule(
        actor=admin, code="COVL_DRAFT_RULE", name="Draft", effective_from=START
    )
    plan = svc.create_plan_version(
        actor=admin, configuration="COVL_MESS", name="Messy", effective_from=TODAY
    )
    # line A: inactive KPI, no rule, no component
    kpi_a = _kpi(admin, "COVL_MA")
    svc.create_plan_line(actor=admin, version=plan, kpi=kpi_a, weight="3")
    KPI.objects.filter(pk=kpi_a.pk).update(is_active=False)
    # line B: draft rule; a percent metric on a COUNT KPI; no target; an unknown metric
    line_b = svc.create_plan_line(
        actor=admin, version=plan, kpi=_kpi(admin, "COVL_MB"), weight="3", scoring_rule=draft_rule
    )
    svc.create_component(actor=admin, line=line_b, source_type="METRIC", metric_code="RM_R10")
    gone = svc.create_component(
        actor=admin, line=line_b, source_type="METRIC", metric_code="RM_R08"
    )
    KPIComponent.objects.filter(pk=gone.pk).update(metric_code="GONE")
    # line C: measured with a placeholder target
    line_c = svc.create_plan_line(
        actor=admin,
        version=plan,
        kpi=_kpi(admin, "COVL_MC"),
        weight="2",
        target_value="5",
        target_is_placeholder=True,
    )
    svc.create_component(actor=admin, line=line_c, source_type="METRIC", metric_code="RM_R08")
    # line D: two responsibilities matched by the same task type, verification impossible
    line_d = svc.create_plan_line(actor=admin, version=plan, kpi=_kpi(admin, "COVL_MD"), weight="1")
    shared = _template("COVL_TT")
    first, second = _resp("COVL_R1", template=shared), _resp("COVL_R2", template=shared)
    lost = _resp("COVL_R3", template=_template("COVL_TT3"))
    for resp in (first, second, lost):
        svc.create_component(
            actor=admin,
            line=line_d,
            source_type="RESPONSIBILITY_TASKS",
            responsibility=resp,
            task_scope="MANUAL",
            manual_match="TASK_TYPE",
            verification_policy="REQUIRED",
        )
    Responsibility.objects.filter(pk=second.pk).update(is_active=False)
    Responsibility.objects.filter(pk=lost.pk).update(template=None)
    # line E: category matching twice, required verification by category, missing choices
    line_e = svc.create_plan_line(actor=admin, version=plan, kpi=_kpi(admin, "COVL_ME"), weight="2")
    for code, values in (
        (
            "COVL_C1",
            {"task_scope": "BOTH", "manual_match": "CATEGORY", "verification_policy": "REQUIRED"},
        ),
        (
            "COVL_C2",
            {
                "task_scope": "MANUAL",
                "manual_match": "CATEGORY",
                "verification_policy": "NOT_REQUIRED",
            },
        ),
        ("COVL_C3", {}),
        ("COVL_C4", {"task_scope": "MANUAL", "verification_policy": "NOT_REQUIRED"}),
    ):
        template = _template(f"{code}_T", verification_required=True)
        svc.create_component(
            actor=admin,
            line=line_e,
            source_type="RESPONSIBILITY_TASKS",
            responsibility=_resp(code, template=template),
            **values,
        )
    # deduction rules: incomplete, duplicate priority, wrong triggers, ceiling problems
    outsider = _kpi(admin, "COVL_OUT")
    svc.create_deduction_rule(
        actor=admin,
        version=plan,
        code="BARE",
        name="Bare",
        kind="PERCENT_RANGE",
        min_pct=1,
        max_pct=2,
    )
    for code in ("PRIO_A", "PRIO_B"):
        svc.create_deduction_rule(
            actor=admin,
            version=plan,
            code=code,
            name=code,
            kind="PERCENT_RANGE",
            min_pct=1,
            max_pct=1,
            priority=5,
            scope="OVERALL",
            stacking="STACK",
            uncapped=True,
        )
    svc.create_deduction_rule(
        actor=admin,
        version=plan,
        code="TRIG",
        name="Trig",
        kind="PERCENT_RANGE",
        min_pct=1,
        max_pct=3,
        trigger_kpi=outsider,
        trigger_basis="ACTUAL",
        trigger_comparator="LT",
        trigger_threshold="1",
    )
    svc.create_deduction_rule(
        actor=admin,
        version=plan,
        code="CEIL",
        name="Ceil",
        kind="BAND_CEILING",
        trigger_kpi=line_c.kpi,
        trigger_basis="ACTUAL",
        trigger_comparator="GT",
        trigger_threshold="1",
    )
    foreign = svc.create_band_scheme(
        actor=admin,
        code="COVL_OTHER",
        name="O",
        effective_from=START,
        bands=[{"name": "X", "min_points": "0"}],
    )
    wrong = svc.create_deduction_rule(
        actor=admin, version=plan, code="WRONGBAND", name="W", kind="BAND_CEILING"
    )
    DeductionRule.objects.filter(pk=wrong.pk).update(ceiling_band=foreign.bands.get())

    plan.refresh_from_db()
    problems = svc.plan_readiness(plan)
    expected = [
        "The effective date must be in the future.",
        "Choose a band scheme.",
        "Line weights must total exactly 10.00 (they total 11.00).",
        "COVL_MA name: the KPI is inactive.",
        "COVL_MA name: choose a scoring rule.",
        "COVL_MA name: add at least one component.",
        f"COVL_MB name: scoring rule {draft_rule} must be ACTIVE on {TODAY}.",
        "COVL_MB name: set the target.",
        "COVL_MB name: unknown system metric GONE.",
        "COVL_MB name: the KPI unit COUNT does not match the system metric RM_R10 (PERCENT).",
        "COVL_MC name: the target 5.0000 is a placeholder awaiting approval (policy figure marked "
        "for confirmation). Confirm or replace it first.",
        "COVL_MD name: COVL_R2 and COVL_R1 match manual tasks by the same task type.",
        "COVL_MD name / COVL_R2: the responsibility is inactive.",
        "COVL_MD name / COVL_R3: the responsibility has no task type to match.",
        "COVL_MD name / COVL_R1: verification is required, but the responsibility's task type "
        "has no verification step.",
        "COVL_ME name: COVL_C2 and COVL_C1 match manual tasks by the same category and department.",
        "COVL_ME name / COVL_C1: verification is required, so manual tasks cannot be matched by "
        "category (such tasks may have no verification step).",
        "COVL_ME name / COVL_C3: choose the task scope.",
        "COVL_ME name / COVL_C3: choose the verification policy.",
        "COVL_ME name / COVL_C4: choose how manual tasks are matched.",
        "Deduction BARE: choose the scope.",
        "Deduction BARE: choose stacking or non-stacking.",
        "Deduction BARE: set the priority.",
        "Deduction BARE: set a cap or mark it uncapped.",
        "Deduction PRIO_B: priority 5 is also used by PRIO_A.",
        "Deduction TRIG: the trigger KPI is not a line of this plan.",
        "Deduction TRIG: an automatic (triggered) deduction needs one fixed percentage "
        "(minimum = maximum).",
        "Deduction CEIL: a band ceiling cannot be triggered automatically.",
        "Deduction CEIL: choose the ceiling band.",
        "Deduction WRONGBAND: the ceiling band is not in the plan's band scheme.",
        "Choose how stacking deductions combine (deduction stacking method).",
    ]
    missing = [message for message in expected if message not in problems]
    assert missing == [], problems
    # read-only: nothing was activated or audited by the check
    plan.refresh_from_db()
    assert plan.status == "DRAFT"
    assert not audits("plan_activated").exists()


def test_readiness_reports_an_inactive_band_scheme_and_no_lines(admin):
    scheme = svc.create_band_scheme(
        actor=admin,
        code="COVL_DRAFTB",
        name="B",
        effective_from=START,
        bands=[{"name": "Z", "min_points": "0"}],
    )
    plan = svc.create_plan_version(
        actor=admin, configuration="COVL_KRA", name="P", effective_from=START, band_scheme=scheme
    )
    problems = svc.plan_readiness(plan)
    assert f"Band scheme {scheme} must be ACTIVE on {START}." in problems
    assert "Add the KPI lines." in problems


def test_readiness_reports_overlapping_active_and_retired_versions(admin, basics):
    active = svc.activate_plan_version(actor=admin, version=_ready_plan(admin, basics))
    draft = svc.clone_plan_version(actor=admin, version=active)
    problems = svc.plan_readiness(draft)
    assert f"{active} is ACTIVE for part of this period; retire it first." in problems
    svc.retire_plan_version(actor=admin, version=active, last_day=date(2026, 11, 30), reason="Ends")
    active.refresh_from_db()
    problems = svc.plan_readiness(draft)
    assert (
        f"{active} (retired) still applies until 2026-11-30; start this version after that day."
        in problems
    )
    svc.update_plan_version(actor=admin, version=draft, effective_from=date(2026, 12, 1))
    draft.refresh_from_db()
    assert svc.plan_readiness(draft) == []


# --- plan activation and retirement -------------------------------------------------------


def test_activation_writes_status_and_audit_and_is_once_only(admin, basics):
    plan = svc.activate_plan_version(actor=admin, version=_ready_plan(admin, basics))
    plan.refresh_from_db()
    assert (plan.status, plan.activated_by_id) == ("ACTIVE", admin.pk)
    row = audits("plan_activated", entity_id=str(plan.pk)).get()
    assert row.old_value == {"status": "DRAFT"} and row.new_value["status"] == "ACTIVE"
    with pytest.raises(svc.ConfigConflict, match="Only a draft plan"):
        svc.activate_plan_version(actor=admin, version=plan)
    with pytest.raises(ConfigurationLocked):
        svc.create_plan_line(actor=admin, version=plan, kpi=_kpi(admin, "COVL_C"), weight="1")


def test_activation_of_an_incomplete_plan_is_refused_with_the_problems(admin, basics):
    plan = _ready_plan(admin, basics)
    svc.update_plan_line(actor=admin, line=plan.weights.get(kpi__code="COVL_B"), weight="3")
    with pytest.raises(FieldValidationError) as excinfo:
        svc.activate_plan_version(actor=admin, version=plan)
    assert excinfo.value.fields == {
        "activation": ["Line weights must total exactly 10.00 (they total 9.00)."]
    }
    plan.refresh_from_db()
    assert plan.status == "DRAFT"


def test_activation_needs_an_active_account_with_the_approval_permission(admin, hr, basics):
    plan = _ready_plan(admin, basics)
    with pytest.raises(svc.ActivationAuthorityForbidden) as excinfo:
        svc.activate_plan_version(actor=hr, version=plan)
    assert (excinfo.value.status_code, excinfo.value.code) == (403, "kpi_activation_forbidden")
    with pytest.raises(svc.ActivationAuthorityForbidden):
        svc.activate_plan_version(actor=None, version=plan)
    plan.refresh_from_db()
    assert plan.status == "DRAFT"


def test_legacy_version_cannot_be_activated(admin):
    legacy = KPIWeightVersion.objects.get(configuration="OPERATIONS", version=1)
    with pytest.raises(svc.ConfigConflict) as excinfo:
        svc.activate_plan_version(actor=admin, version=legacy)
    assert excinfo.value.code == "legacy_configuration"


def test_retire_plan_version_checks_the_state_and_the_last_day(admin, basics):
    draft = _ready_plan(admin, basics, end=date(2027, 3, 31))
    with pytest.raises(svc.ConfigConflict, match="Only an active version"):
        svc.retire_plan_version(actor=admin, version=draft, last_day=START, reason="x")
    plan = svc.activate_plan_version(actor=admin, version=draft)
    with pytest.raises(FieldValidationError) as excinfo:
        svc.retire_plan_version(actor=admin, version=plan, last_day=TODAY, reason="x")
    assert excinfo.value.fields == {"last_day": ["Cannot end before it starts."]}
    with pytest.raises(FieldValidationError) as excinfo:
        svc.retire_plan_version(actor=admin, version=plan, last_day=date(2027, 4, 1), reason="x")
    assert "last_day" in excinfo.value.fields
    with pytest.raises(FieldValidationError) as excinfo:
        svc.retire_plan_version(actor=admin, version=plan, last_day=START, reason="  ")
    assert "reason" in excinfo.value.fields
    retired = svc.retire_plan_version(
        actor=admin, version=plan, last_day=date(2027, 1, 31), reason="  Replaced  "
    )
    retired.refresh_from_db()
    assert (retired.status, retired.effective_to, retired.retire_reason) == (
        "RETIRED",
        date(2027, 1, 31),
        "Replaced",
    )
    row = audits("plan_retired", entity_id=str(plan.pk)).get()
    assert row.old_value == {"status": "ACTIVE", "effective_to": "2027-03-31"}
    assert row.new_value == {
        "status": "RETIRED",
        "effective_to": "2027-01-31",
        "reason": "Replaced",
    }
    assert row.context["calculation_model"] == "KRA_POINTS"


def test_retire_refuses_while_an_override_runs_past_the_last_day(admin, basics, staff):
    plan = svc.activate_plan_version(actor=admin, version=_ready_plan(admin, basics))
    _, employee = staff(roles.EMPLOYEE)
    svc.create_override(
        actor=admin, employee=employee, version=plan, effective_from=START, reason="Pilot"
    )
    with pytest.raises(svc.ConfigConflict, match="Employee overrides"):
        svc.retire_plan_version(actor=admin, version=plan, last_day=START, reason="x")
    plan.refresh_from_db()
    assert plan.status == "ACTIVE"


def test_legacy_operations_version_can_be_retired_by_admin(admin):
    legacy = KPIWeightVersion.objects.get(configuration="OPERATIONS", version=1)
    retired = svc.retire_plan_version(
        actor=admin, version=legacy, last_day=date(2026, 10, 31), reason="Replaced by the KRA plan"
    )
    assert (retired.status, retired.effective_to) == ("RETIRED", date(2026, 10, 31))
    row = audits("plan_retired", entity_id=str(legacy.pk)).get()
    assert row.context["calculation_model"] == "LEGACY_WEIGHTED"


def test_clone_copies_lines_components_and_deductions(admin, basics):
    plan = _ready_plan(admin, basics)
    svc.create_deduction_rule(
        actor=admin,
        version=plan,
        code="LATE",
        name="Late",
        kind="PERCENT_RANGE",
        min_pct=5,
        max_pct=10,
    )
    copy = svc.clone_plan_version(actor=admin, version=plan)
    assert (copy.version, copy.status, copy.band_scheme_id) == (2, "DRAFT", plan.band_scheme_id)
    assert [(w.kpi.code, w.weight) for w in copy.weights.order_by("position")] == [
        ("COVL_A", D("6.000")),
        ("COVL_B", D("4.000")),
    ]
    assert KPIComponent.objects.filter(plan_line__weight_version=copy).count() == 2
    assert list(copy.deduction_rules.values_list("code", flat=True)) == ["LATE"]
    row = audits("plan_cloned", entity_id=str(copy.pk)).get()
    assert row.context["source_version_id"] == plan.pk


# --- scoring rules -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"method": "RANDOM"}, "method"),
        ({"steps": [{"min_achievement_pct": "50"}]}, "steps.0"),
        (
            {"steps": [{"min_achievement_pct": "50", "score_pct": "1"}] * 2},
            "steps.1.min_achievement_pct",
        ),
        (
            {"steps": [{"min_achievement_pct": "101", "score_pct": "1"}]},
            "steps.0.min_achievement_pct",
        ),
        ({"below_min_score_pct": "-1"}, "below_min_score_pct"),
        ({"effective_to": date(2026, 10, 1)}, "effective_to"),
    ],
)
def test_create_scoring_rule_refuses_invalid_values(admin, values, field):
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_scoring_rule(
            actor=admin, code="COVL_BAD", name="Bad", effective_from=START, **values
        )
    assert field in excinfo.value.fields
    assert not ScoringRule.objects.filter(code="COVL_BAD").exists()


def test_update_scoring_rule_replaces_steps_and_audits(admin):
    rule = svc.create_scoring_rule(
        actor=admin, code="COVL_UPD", name="Rule", effective_from=START, steps=STEPS
    )
    svc.update_scoring_rule(actor=admin, rule=rule, name="Rule")
    assert not audits("scoring_rule_updated").exists()
    svc.update_scoring_rule(
        actor=admin,
        rule=rule,
        name="Renamed",
        below_min_score_pct="5",
        effective_to=date(2027, 12, 31),
        method="PROPORTIONAL",
        steps=[{"min_achievement_pct": "80", "score_pct": "70"}],
    )
    rule.refresh_from_db()
    assert (rule.name, rule.below_min_score_pct, rule.method) == ("Renamed", D("5"), "PROPORTIONAL")
    assert [(s.min_achievement_pct, s.score_pct) for s in rule.steps.all()] == [(D("80"), D("70"))]
    row = audits("scoring_rule_updated", entity_id=str(rule.pk)).get()
    assert row.old_value["steps"] == [["100.00", "100.00"], ["50.00", "40.00"]]
    assert row.new_value["steps"] == [["80.00", "70.00"]]
    with pytest.raises(TypeError, match="Unknown scoring rule field"):
        svc.update_scoring_rule(actor=admin, rule=rule, colour="red")


def test_active_scoring_rule_is_locked_and_cloned_instead(admin):
    rule = _active_rule(admin)
    with pytest.raises(ConfigurationLocked):
        svc.update_scoring_rule(actor=admin, rule=rule, name="X")
    with pytest.raises(svc.ConfigConflict, match="Only a draft scoring rule"):
        svc.activate_scoring_rule(actor=admin, rule=rule)
    copy = svc.clone_scoring_rule(actor=admin, rule=rule)
    assert (copy.code, copy.version, copy.status) == ("COVL_RULE", 2, "DRAFT")
    assert copy.steps.count() == 2
    row = audits("scoring_rule_cloned", entity_id=str(copy.pk)).get()
    assert row.context["source_rule_id"] == rule.pk


def test_scoring_rule_activation_problems(admin):
    _active_rule(admin, code="COVL_CLASH")
    bare = svc.create_scoring_rule(
        actor=admin, code="COVL_CLASH", name="Bare", effective_from=TODAY
    )
    with pytest.raises(FieldValidationError) as excinfo:
        svc.activate_scoring_rule(actor=admin, rule=bare)
    problems = excinfo.value.fields["activation"]
    assert "The effective date must be in the future." in problems
    assert "Add the benchmark steps." in problems
    assert "Set the score below the lowest step." in problems
    assert any(p.startswith("Scoring rule ") and "retire it first" in p for p in problems)
    proportional = svc.create_scoring_rule(
        actor=admin, code="COVL_PROP", name="Prop", effective_from=START, method="PROPORTIONAL"
    )
    activated = svc.activate_scoring_rule(actor=admin, rule=proportional)
    assert activated.status == "ACTIVE"
    assert audits("scoring_rule_activated", entity_id=str(proportional.pk)).exists()


def test_retire_scoring_rule_rules(admin, basics):
    rule, _ = basics
    plan = svc.activate_plan_version(actor=admin, version=_ready_plan(admin, basics))
    with pytest.raises(svc.ConfigConflict) as excinfo:
        svc.retire_scoring_rule(actor=admin, rule=rule, last_day=date(2026, 12, 31), reason="Old")
    assert str(plan) in str(excinfo.value)
    with pytest.raises(FieldValidationError) as excinfo:
        svc.retire_scoring_rule(actor=admin, rule=rule, last_day=TODAY, reason="Old")
    assert excinfo.value.fields == {"last_day": ["Cannot end before it starts."]}
    with pytest.raises(FieldValidationError):
        svc.retire_scoring_rule(actor=admin, rule=rule, last_day=START, reason="")
    draft = svc.create_scoring_rule(actor=admin, code="COVL_D", name="D", effective_from=START)
    with pytest.raises(svc.ConfigConflict, match="Only an active version"):
        svc.retire_scoring_rule(actor=admin, rule=draft, last_day=START, reason="x")
    ended = _active_rule(admin, code="COVL_END", end=date(2027, 1, 31))
    with pytest.raises(FieldValidationError) as excinfo:
        svc.retire_scoring_rule(actor=admin, rule=ended, last_day=date(2027, 2, 1), reason="x")
    assert excinfo.value.fields == {"last_day": ["Must be on or before the current last day."]}
    retired = svc.retire_scoring_rule(actor=admin, rule=ended, last_day=START, reason=" Done ")
    assert (retired.status, retired.effective_to, retired.retire_reason) == (
        "RETIRED",
        START,
        "Done",
    )
    row = audits("scoring_rule_retired", entity_id=str(ended.pk)).get()
    assert row.new_value == {"status": "RETIRED", "effective_to": "2026-11-01", "reason": "Done"}


# --- band schemes --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("bands", "field"),
    [
        ([{"name": "", "min_points": "0"}], "bands.0.name"),
        ([{"name": "A"}], "bands.0.min_points"),
        ([{"name": "A", "min_points": "11"}], "bands.0.min_points"),
        ([{"name": "A", "min_points": "0"}, {"name": "a", "min_points": "5"}], "bands.1"),
        ([{"name": "A", "min_points": "0"}, {"name": "B", "min_points": "0"}], "bands.1"),
    ],
)
def test_band_values_are_validated(admin, bands, field):
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_band_scheme(
            actor=admin, code="COVL_BB", name="B", effective_from=START, bands=bands
        )
    assert field in excinfo.value.fields
    assert not BandScheme.objects.filter(code="COVL_BB").exists()


def test_update_band_scheme_replaces_bands_and_audits(admin):
    scheme = svc.create_band_scheme(
        actor=admin,
        code="COVL_UB",
        name="B",
        effective_from=START,
        bands=[{"name": "A", "min_points": "0"}],
    )
    svc.update_band_scheme(actor=admin, scheme=scheme, name="B")
    assert not audits("band_scheme_updated").exists()
    svc.update_band_scheme(
        actor=admin,
        scheme=scheme,
        name="Renamed",
        effective_to=date(2027, 12, 31),
        bands=[
            {"name": "Top", "min_points": "8", "position": 1},
            {"name": "Rest", "min_points": "0"},
        ],
    )
    scheme.refresh_from_db()
    assert scheme.name == "Renamed"
    assert sorted((b.name, b.min_points, b.position) for b in scheme.bands.all()) == [
        ("Rest", D("0.00"), 2),
        ("Top", D("8.00"), 1),
    ]
    row = audits("band_scheme_updated", entity_id=str(scheme.pk)).get()
    assert row.old_value["bands"] == [["A", "0.00", 1]]
    with pytest.raises(TypeError, match="Unknown band scheme field"):
        svc.update_band_scheme(actor=admin, scheme=scheme, colour="red")


def test_bands_used_as_a_deduction_ceiling_cannot_be_replaced(admin):
    scheme = svc.create_band_scheme(
        actor=admin,
        code="COVL_CB",
        name="B",
        effective_from=START,
        bands=[{"name": "A", "min_points": "0"}],
    )
    plan = svc.create_plan_version(
        actor=admin, configuration="COVL_KRA", name="P", effective_from=START, band_scheme=scheme
    )
    svc.create_deduction_rule(
        actor=admin,
        version=plan,
        code="CEIL",
        name="Ceil",
        kind="BAND_CEILING",
        ceiling_band=scheme.bands.get(),
    )
    with pytest.raises(svc.ConfigConflict, match="ceiling"):
        svc.update_band_scheme(actor=admin, scheme=scheme, bands=[{"name": "N", "min_points": "0"}])
    assert list(Band.objects.filter(scheme=scheme).values_list("name", flat=True)) == ["A"]


def test_band_scheme_activation_problems_lock_clone_and_retire(admin, basics):
    empty = svc.create_band_scheme(actor=admin, code="COVL_EMPTY", name="E", effective_from=START)
    with pytest.raises(FieldValidationError) as excinfo:
        svc.activate_band_scheme(actor=admin, scheme=empty)
    assert excinfo.value.fields == {"activation": ["Add the bands."]}
    no_zero = svc.create_band_scheme(
        actor=admin,
        code="COVL_NZ",
        name="N",
        effective_from=START,
        bands=[{"name": "A", "min_points": "5"}],
    )
    with pytest.raises(FieldValidationError) as excinfo:
        svc.activate_band_scheme(actor=admin, scheme=no_zero)
    assert excinfo.value.fields == {
        "activation": ["One band must start at 0 so that every total has a band."]
    }
    _, scheme = basics
    with pytest.raises(ConfigurationLocked):
        svc.update_band_scheme(actor=admin, scheme=scheme, name="X")
    with pytest.raises(svc.ConfigConflict, match="Only a draft band scheme"):
        svc.activate_band_scheme(actor=admin, scheme=scheme)
    copy = svc.clone_band_scheme(actor=admin, scheme=scheme)
    assert (copy.version, copy.status, copy.bands.count()) == (2, "DRAFT", 2)
    assert (
        audits("band_scheme_cloned", entity_id=str(copy.pk)).get().context["source_scheme_id"]
        == scheme.pk
    )
    plan = svc.activate_plan_version(actor=admin, version=_ready_plan(admin, basics))
    with pytest.raises(svc.ConfigConflict) as excinfo:
        svc.retire_band_scheme(actor=admin, scheme=scheme, last_day=START, reason="Old")
    assert str(plan) in str(excinfo.value)
    other = _active_scheme(admin, code="COVL_FREE")
    retired = svc.retire_band_scheme(actor=admin, scheme=other, last_day=START, reason="Unused")
    assert retired.status == "RETIRED"
    assert audits("band_scheme_retired", entity_id=str(other.pk)).exists()


# --- plan defaults -------------------------------------------------------------------------


def test_plan_default_inputs_are_validated(admin, basics):
    dept = _dept()
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_plan_default(
            actor=admin, department=dept, role="Wizard", configuration="X", effective_from=START
        )
    assert "role" in excinfo.value.fields
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_plan_default(
            actor=admin,
            department=dept,
            role=roles.EMPLOYEE,
            configuration="NO_SUCH",
            effective_from=START,
        )
    assert excinfo.value.fields == {"configuration": ["No KRA plan has this code."]}
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_plan_default(
            actor=admin,
            department=dept,
            role=roles.EMPLOYEE,
            configuration="OPERATIONS",
            effective_from=START,
        )
    assert excinfo.value.fields == {
        "configuration": ["A legacy configuration cannot be a plan default."]
    }


def test_rm_plan_default_only_for_the_rm_department(admin):
    with pytest.raises(svc.RmPlanDepartmentMismatch) as excinfo:
        svc.create_plan_default(
            actor=admin,
            department=_dept(),
            role=roles.RELATIONSHIP_MANAGER,
            configuration="RM_KRA",
            effective_from=START,
        )
    assert (excinfo.value.status_code, excinfo.value.code) == (409, "rm_plan_department_mismatch")
    refusal = audits("rm_plan_default_refused").get()
    assert refusal.entity_id == str(_dept().pk) and refusal.new_value == {"refused": True}


def test_plan_default_create_overlap_and_end(admin, basics):
    _ready_plan(admin, basics)
    dept = _dept()
    row = svc.create_plan_default(
        actor=admin,
        department=dept,
        role=roles.EMPLOYEE,
        configuration="covl_kra",
        effective_from=START,
    )
    assert (row.configuration, row.role.name, row.effective_to) == (
        "COVL_KRA",
        roles.EMPLOYEE,
        None,
    )
    assert (
        audits("default_created", entity_id=str(row.pk)).get().new_value["configuration"]
        == "COVL_KRA"
    )
    with pytest.raises(svc.ConfigConflict, match="already have a plan default"):
        svc.create_plan_default(
            actor=admin,
            department=dept,
            role=roles.EMPLOYEE,
            configuration="COVL_KRA",
            effective_from=date(2027, 1, 1),
        )
    with pytest.raises(FieldValidationError) as excinfo:
        svc.end_plan_default(actor=admin, default=row, last_day=TODAY)
    assert excinfo.value.fields == {"last_day": ["Cannot end before it starts."]}
    ended = svc.end_plan_default(actor=admin, default=row, last_day=date(2027, 1, 31))
    assert (ended.effective_to, ended.ended_by_id) == (date(2027, 1, 31), admin.pk)
    audit = audits("default_ended", entity_id=str(row.pk)).get()
    assert (audit.old_value, audit.new_value) == (
        {"effective_to": None},
        {"effective_to": "2027-01-31"},
    )
    with pytest.raises(svc.ConfigConflict, match="already ends"):
        svc.end_plan_default(actor=admin, default=ended, last_day=date(2027, 2, 28))


# --- employee overrides --------------------------------------------------------------------


def test_override_validation_and_lifecycle(admin, basics, staff):
    _, employee = staff(roles.EMPLOYEE)
    draft = _ready_plan(admin, basics, end=date(2027, 6, 30))
    with pytest.raises(svc.ConfigConflict, match="Only an active plan version"):
        svc.create_override(
            actor=admin, employee=employee, version=draft, effective_from=START, reason="r"
        )
    plan = svc.activate_plan_version(actor=admin, version=draft)
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_override(
            actor=admin, employee=employee, version=plan, effective_from=TODAY, reason="r"
        )
    assert "effective_from" in excinfo.value.fields
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_override(
            actor=admin, employee=employee, version=plan, effective_from=START, reason="r"
        )
    assert excinfo.value.fields == {"effective_to": ["Must end by the version's last day."]}
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_override(
            actor=admin,
            employee=employee,
            version=plan,
            effective_from=START,
            effective_to=date(2027, 6, 30),
            reason="  ",
        )
    assert "reason" in excinfo.value.fields
    row = svc.create_override(
        actor=admin,
        employee=employee,
        version=plan,
        effective_from=START,
        effective_to=date(2027, 6, 30),
        reason=" Pilot ",
    )
    assert (row.reason, row.assigned_by_id) == ("Pilot", admin.pk)
    created = audits("override_created", entity_id=str(employee.pk)).get()
    assert (
        created.new_value["assignment_id"] == row.pk
        and "rm_plan_exception" not in created.new_value
    )
    with pytest.raises(svc.ConfigConflict, match="already has an override"):
        svc.create_override(
            actor=admin,
            employee=employee,
            version=plan,
            effective_from=date(2027, 1, 1),
            effective_to=date(2027, 2, 1),
            reason="Again",
        )
    with pytest.raises(FieldValidationError):
        svc.end_override(actor=admin, assignment=row, last_day=TODAY)
    with pytest.raises(svc.ConfigConflict, match="already ends"):
        svc.end_override(actor=admin, assignment=row, last_day=date(2027, 6, 30))
    ended = svc.end_override(
        actor=admin, assignment=row, last_day=date(2026, 12, 31), reason=" Moved "
    )
    assert ended.effective_to == date(2026, 12, 31)
    audit = audits("override_ended", entity_id=str(employee.pk)).get()
    assert audit.new_value == {"assignment_id": row.pk, "effective_to": "2026-12-31"}
    assert audit.context["reason"] == "Moved"


def test_end_override_without_reason_records_no_reason(admin, basics, staff):
    _, employee = staff(roles.EMPLOYEE)
    plan = svc.activate_plan_version(actor=admin, version=_ready_plan(admin, basics))
    row = svc.create_override(
        actor=admin, employee=employee, version=plan, effective_from=START, reason="r"
    )
    svc.end_override(actor=admin, assignment=row, last_day=date(2026, 11, 30))
    audit = audits("override_ended", entity_id=str(employee.pk)).get()
    assert "reason" not in audit.context
    assert EmployeeKPIAssignment.objects.get(pk=row.pk).effective_to == date(2026, 11, 30)


# --- plan resolution -----------------------------------------------------------------------


def test_resolution_without_a_login(admin):
    employee = EmployeeFactory(user=None, department=_dept())
    result = svc.resolve_plan(employee, START)
    assert (result.state, result.source, result.version) == ("NO_PLAN", None, None)
    assert "no login" in result.reason


def test_resolution_without_a_default(staff):
    _, employee = staff(roles.EMPLOYEE, department=_dept().code)
    result = svc.resolve_plan(employee, START)
    assert (result.state, result.roles) == ("NO_PLAN", [roles.EMPLOYEE])
    assert result.reason.startswith("No plan default")


def test_resolution_through_a_default_and_its_failure_modes(admin, basics, make_user):
    dept = _dept()
    draft = _ready_plan(admin, basics)
    user = make_user(roles.EMPLOYEE, roles.MIS_EXECUTIVE)
    employee = EmployeeFactory(user=user, email=user.email, department=dept)
    default = svc.create_plan_default(
        actor=admin,
        department=dept,
        role=roles.EMPLOYEE,
        configuration="COVL_KRA",
        effective_from=START,
    )
    result = svc.resolve_plan(employee, START)
    assert (result.state, result.source, result.default) == ("NO_PLAN", "DEFAULT", default)
    assert "No ACTIVE version of COVL_KRA" in result.reason

    plan = svc.activate_plan_version(actor=admin, version=draft)
    result = svc.resolve_plan(employee, date(2026, 11, 15))
    assert (result.state, result.source, result.version) == ("RESOLVED", "DEFAULT", plan)
    assert result.matching_defaults == [default]

    second = svc.clone_plan_version(actor=admin, version=plan)
    KPIWeightVersion.objects.filter(pk=second.pk).update(status="ACTIVE")  # bad dates (test data)
    result = svc.resolve_plan(employee, date(2026, 11, 15))
    assert (result.state, result.version) == ("NO_PLAN", None)
    assert "Several versions of COVL_KRA cover this day" in result.reason

    svc.create_plan_default(
        actor=admin,
        department=dept,
        role=roles.MIS_EXECUTIVE,
        configuration="COVL_KRA",
        effective_from=START,
    )
    result = svc.resolve_plan(employee, START)
    assert result.state == "AMBIGUOUS_ROLE" and len(result.matching_defaults) == 2


def test_resolution_through_an_override(admin, basics, staff):
    _, employee = staff(roles.EMPLOYEE, department=_dept().code)
    plan = svc.activate_plan_version(actor=admin, version=_ready_plan(admin, basics))
    row = svc.create_override(
        actor=admin, employee=employee, version=plan, effective_from=START, reason="r"
    )
    result = svc.resolve_plan(employee, START)
    assert (result.state, result.source, result.override, result.version) == (
        "RESOLVED",
        "OVERRIDE",
        row,
        plan,
    )
    assert svc.resolve_plan(employee, TODAY).state == "NO_PLAN"


def test_activation_without_a_band_scheme_is_refused(admin):
    plan = svc.create_plan_version(
        actor=admin, configuration="COVL_NOBANDS", name="No bands", effective_from=START
    )
    with pytest.raises(FieldValidationError) as excinfo:
        svc.activate_plan_version(actor=admin, version=plan)
    assert "Choose a band scheme." in excinfo.value.fields["activation"]
    plan.refresh_from_db()
    assert (plan.status, plan.activated_by_id) == ("DRAFT", None)
