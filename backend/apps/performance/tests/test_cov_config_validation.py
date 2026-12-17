"""KRA configuration services: input validation and draft editing of KPIs, plan families, plan
versions, lines, components and deduction rules (config_services). Real services and PostgreSQL;
every refusal is checked by its error code / field, every accepted change by DB state and the
audit row it writes. Synthetic data only."""

from datetime import date, datetime
from decimal import Decimal as D

import pytest
import time_machine

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.core.timeutils import IST
from apps.org.models import Department
from apps.performance import config_services as svc
from apps.performance.models import (
    KPI,
    BandScheme,
    ConfigurationLocked,
    DeductionRule,
    KPIComponent,
    KPIPlanFamily,
    KPIWeight,
    KPIWeightVersion,
    ScoringRule,
)
from apps.recurring.models import Responsibility
from apps.tasks.models import TaskCategory, TaskTemplate

pytestmark = pytest.mark.django_db
START = date(2026, 11, 1)


@pytest.fixture(autouse=True)
def frozen_today():
    with time_machine.travel(datetime(2026, 10, 8, 12, 0, tzinfo=IST), tick=False):
        yield


@pytest.fixture
def hr(make_user):
    return make_user(roles.HR, email="cov-cfg-hr@example.com")


@pytest.fixture
def admin(admin_user):
    return admin_user


def audits(action, **filters):
    return AuditLog.objects.filter(action=f"performance.config.{action}", **filters)


def fields_of(excinfo):
    return excinfo.value.fields


def _kpi(admin, code="COVX_COUNT", **values):
    values.setdefault("unit", "COUNT")
    return svc.create_kpi(actor=admin, code=code, name=f"{code} name", **values)


def _plan(admin, configuration="COVX_KRA", **values):
    return svc.create_plan_version(
        actor=admin,
        configuration=configuration,
        name="Coverage plan",
        effective_from=START,
        **values,
    )


def _category():
    return TaskCategory.objects.get_or_create(code="OPERATIONS", defaults={"name": "Operations"})[0]


def _resp(code, *, template=None, active=True):
    return Responsibility.objects.create(
        code=code,
        name=f"{code} work",
        department=Department.objects.get(code="OPS"),
        category=_category(),
        template=template,
        is_active=active,
    )


def _template(code, *, verification_required=False):
    return TaskTemplate.objects.create(
        code=code,
        name=f"{code} type",
        department=Department.objects.get(code="OPS"),
        verification_required=verification_required,
    )


# --- KPI master ------------------------------------------------------------------------------


def test_create_kpi_stores_every_policy_field_and_audits_it(admin):
    kpi = svc.create_kpi(
        actor=admin,
        code=" covx_rate ",
        name="  Coverage rate ",
        description="  How often ",
        unit="PERCENT",
        direction="LOWER",
        category="Quality",
        evidence_source="MIS sheet",
        metric_code="rm_r10",
    )
    kpi.refresh_from_db()
    assert (kpi.code, kpi.name, kpi.description, kpi.unit, kpi.direction) == (
        "COVX_RATE",
        "Coverage rate",
        "How often",
        "PERCENT",
        "LOWER",
    )
    assert (kpi.category, kpi.evidence_source, kpi.metric_code, kpi.kra_only) == (
        "Quality",
        "MIS sheet",
        "RM_R10",
        True,
    )
    row = audits("kpi_created", entity_id=str(kpi.pk)).get()
    assert row.new_value["metric_code"] == "RM_R10" and row.new_value["unit"] == "PERCENT"
    assert row.context["kpi_id"] == kpi.pk and row.context["hr_plan_version_ids"] == []


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"code": "1BAD"}, "code"),
        ({"code": ""}, "code"),
        ({"name": "   "}, "name"),
        ({"unit": "MILES"}, "unit"),
        ({"direction": "SIDEWAYS"}, "direction"),
        ({"category": "x" * 61}, "category"),
        ({"evidence_source": "x" * 201}, "evidence_source"),
        ({"metric_code": "NOT_A_METRIC"}, "metric_code"),
    ],
)
def test_create_kpi_refuses_invalid_values(admin, values, field):
    kwargs = {"code": "COVX_BAD", "name": "Bad", **values}
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_kpi(actor=admin, **kwargs)
    assert field in fields_of(excinfo)
    assert not KPI.objects.filter(code="COVX_BAD").exists()


def test_create_kpi_refuses_unknown_fields_and_duplicate_codes(admin):
    with pytest.raises(TypeError, match="Unknown KPI fields"):
        svc.create_kpi(actor=admin, code="COVX_X", name="X", colour="red")
    _kpi(admin, "COVX_DUP")
    with pytest.raises(svc.ConfigConflict) as excinfo:
        _kpi(admin, "COVX_DUP")
    assert excinfo.value.code == "kpi_config_conflict"
    assert KPI.objects.filter(code="COVX_DUP").count() == 1


def test_update_kpi_changes_free_fields_and_audits_old_and_new(admin):
    kpi = _kpi(admin, description="Before")
    updated = svc.update_kpi(actor=admin, kpi=kpi, description="After", category="Ops")
    assert (updated.description, updated.category) == ("After", "Ops")
    row = audits("kpi_updated", entity_id=str(kpi.pk)).get()
    assert row.old_value == {"description": "Before", "category": ""}
    assert row.new_value == {"description": "After", "category": "Ops"}


def test_update_kpi_without_a_change_writes_nothing(admin):
    kpi = _kpi(admin, description="Same")
    assert svc.update_kpi(actor=admin, kpi=kpi, description="  Same ").pk == kpi.pk
    assert not audits("kpi_updated").exists()


def test_update_kpi_refuses_unknown_fields(admin):
    kpi = _kpi(admin)
    with pytest.raises(TypeError, match="Unknown KPI fields"):
        svc.update_kpi(actor=admin, kpi=kpi, code="NEW")


def test_scoring_fields_of_a_kpi_used_by_an_active_plan_are_frozen(admin):
    accuracy = KPI.objects.get(code="ACCURACY")  # a line of the ACTIVE legacy OPERATIONS v1
    with pytest.raises(ConfigurationLocked) as excinfo:
        svc.update_kpi(actor=admin, kpi=accuracy, unit="PERCENT")
    assert excinfo.value.code == "configuration_locked"
    accuracy.refresh_from_db()
    assert accuracy.unit != "PERCENT"
    # the description is not a scoring field: it may still change
    svc.update_kpi(actor=admin, kpi=accuracy, description="Accuracy of processing")
    accuracy.refresh_from_db()
    assert accuracy.description == "Accuracy of processing"


def test_update_kpi_description_audits_only_a_real_change(admin):
    kpi = _kpi(admin, description="Old")
    svc.update_kpi_description(actor=admin, kpi=kpi, description=" Old ")
    assert not audits("kpi_updated").exists()
    svc.update_kpi_description(actor=admin, kpi=kpi, description="New text")
    kpi.refresh_from_db()
    assert kpi.description == "New text"
    row = audits("kpi_updated", entity_id=str(kpi.pk)).get()
    assert (row.old_value, row.new_value) == ({"description": "Old"}, {"description": "New text"})


# --- plan families ---------------------------------------------------------------------------


def test_create_plan_family_for_a_department_is_audited(admin):
    ops = Department.objects.get(code="OPS")
    family = svc.create_plan_family(actor=admin, code="covx_fam", name="Coverage", department=ops)
    assert (family.code, family.department_id, family.is_hr_restricted) == (
        "COVX_FAM",
        ops.pk,
        False,
    )
    row = audits("plan_family_created", entity_id=str(family.pk)).get()
    assert row.new_value == {"code": "COVX_FAM", "name": "Coverage", "department": "OPS"}
    with pytest.raises(svc.ConfigConflict, match="already exists"):
        svc.create_plan_family(actor=admin, code="COVX_FAM", name="Again", department=ops)


def test_create_plan_family_without_department_is_not_hr_restricted(admin):
    family = svc.create_plan_family(actor=admin, code="COVX_NODEPT", name="Shared")
    assert (family.department_id, family.is_hr_restricted) == (None, False)
    assert audits("plan_family_created").get().new_value["department"] is None


def test_hr_department_family_needs_hr_authority(admin, hr):
    hr_dept = Department.objects.get(code="HR")
    with pytest.raises(svc.HrPlanBossOnly) as excinfo:
        svc.create_plan_family(actor=admin, code="COVX_HRFAM", name="HR", department=hr_dept)
    assert excinfo.value.status_code == 403
    refusal = audits("hr_plan_refused").get()
    assert refusal.new_value == {"attempted": "create_plan_family", "refused": True}
    assert refusal.entity_id == "department:HR"
    family = svc.create_plan_family(actor=hr, code="COVX_HRFAM", name="HR", department=hr_dept)
    assert family.is_hr_restricted is True


def test_a_family_already_defaulted_for_another_department_is_refused(admin):
    rm_dept = Department.objects.get(code="RM")
    ops_dept = Department.objects.get(code="OPS")
    svc.KPIPlanDefault.objects.create(
        department=rm_dept,
        role=svc.system_role(roles.RELATIONSHIP_MANAGER),
        configuration="COVX_SHARED",
        effective_from=date(2027, 1, 1),
    )
    with pytest.raises(svc.ConfigConflict, match="another department"):
        svc.create_plan_family(actor=admin, code="COVX_SHARED", name="S", department=ops_dept)
    assert not KPIPlanFamily.objects.filter(code="COVX_SHARED").exists()


# --- plan versions ---------------------------------------------------------------------------


def test_create_plan_version_numbers_within_the_family_and_audits(admin):
    first = _plan(admin)
    second = _plan(admin, month_deduction_cap_pct="40", deduction_stacking_method="ADDITIVE")
    assert (first.version, second.version) == (1, 2)
    assert (second.status, second.calculation_model) == ("DRAFT", "KRA_POINTS")
    assert second.month_deduction_cap_pct == D("40")
    row = audits("plan_created", entity_id=str(second.pk)).get()
    assert row.new_value["version"] == 2 and row.new_value["month_deduction_cap_pct"] == "40"
    assert row.context["plan_version_id"] == second.pk


def test_create_plan_version_in_a_legacy_family_is_refused(admin):
    with pytest.raises(svc.ConfigConflict) as excinfo:
        _plan(admin, configuration="OPERATIONS")
    assert excinfo.value.code == "legacy_configuration"


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"credit_on_time": "1.5"}, "credit_on_time"),
        ({"credit_late": "-0.1"}, "credit_late"),
        ({"credit_overdue": "abc"}, "credit_overdue"),
        ({"credit_late": "0.255"}, "credit_late"),
        ({"deduction_stacking_method": "MAGIC"}, "deduction_stacking_method"),
        ({"month_deduction_cap_pct": "0"}, "month_deduction_cap_pct"),
        ({"month_deduction_cap_pct": "101"}, "month_deduction_cap_pct"),
        ({"effective_to": date(2026, 10, 31)}, "effective_to"),
    ],
)
def test_create_plan_version_refuses_invalid_values(admin, values, field):
    with pytest.raises(FieldValidationError) as excinfo:
        _plan(admin, **values)
    assert field in fields_of(excinfo)
    assert not KPIWeightVersion.objects.filter(configuration="COVX_KRA").exists()


def test_a_retired_band_scheme_cannot_be_chosen(admin):
    scheme = svc.create_band_scheme(
        actor=admin,
        code="COVX_BANDS",
        name="B",
        effective_from=START,
        bands=[{"name": "All", "min_points": "0"}],
    )
    BandScheme.objects.filter(pk=scheme.pk).update(status="RETIRED")
    scheme.refresh_from_db()
    with pytest.raises(FieldValidationError) as excinfo:
        _plan(admin, band_scheme=scheme)
    assert fields_of(excinfo) == {"band_scheme": ["This band scheme is retired."]}


def test_update_plan_version_audits_only_changed_values(admin):
    plan = _plan(admin)
    svc.update_plan_version(actor=admin, version=plan, name="Coverage plan")
    assert not audits("plan_updated").exists()
    svc.update_plan_version(
        actor=admin, version=plan, name="Renamed", effective_to=date(2027, 3, 31)
    )
    plan.refresh_from_db()
    assert (plan.name, plan.effective_to) == ("Renamed", date(2027, 3, 31))
    row = audits("plan_updated", entity_id=str(plan.pk)).get()
    assert row.old_value == {"name": "Coverage plan", "effective_to": None}
    assert row.new_value == {"name": "Renamed", "effective_to": "2027-03-31"}


def test_update_plan_version_refuses_bad_input(admin):
    plan = _plan(admin)
    with pytest.raises(FieldValidationError) as excinfo:
        svc.update_plan_version(actor=admin, version=plan, month_deduction_cap_pct=None)
    assert "month_deduction_cap_pct" in fields_of(excinfo)
    with pytest.raises(FieldValidationError) as excinfo:
        svc.update_plan_version(actor=admin, version=plan, effective_to=date(2026, 1, 1))
    assert "effective_to" in fields_of(excinfo)
    with pytest.raises(TypeError, match="Unknown plan field"):
        svc.update_plan_version(actor=admin, version=plan, colour="red")
    plan.refresh_from_db()
    assert plan.effective_to is None


def test_legacy_and_active_versions_are_not_editable(admin):
    legacy = KPIWeightVersion.objects.get(configuration="OPERATIONS", version=1)
    with pytest.raises(svc.ConfigConflict) as excinfo:
        svc.update_plan_version(actor=admin, version=legacy, name="X")
    assert excinfo.value.code == "legacy_configuration"
    plan = _plan(admin)
    KPIWeightVersion.objects.filter(pk=plan.pk).update(status="ACTIVE")
    with pytest.raises(ConfigurationLocked):
        svc.update_plan_version(actor=admin, version=plan, name="X")
    with pytest.raises(ConfigurationLocked):
        svc.delete_plan_version(actor=admin, version=plan)


def test_delete_plan_version_removes_lines_components_and_rules(admin):
    plan = _plan(admin)
    line = svc.create_plan_line(actor=admin, version=plan, kpi=_kpi(admin), weight="10")
    svc.create_component(actor=admin, line=line, source_type="MANUAL_ENTRY", label="Assessed")
    svc.create_deduction_rule(
        actor=admin,
        version=plan,
        code="LATE",
        name="Late",
        kind="PERCENT_RANGE",
        min_pct=5,
        max_pct=10,
    )
    pk = plan.pk
    svc.delete_plan_version(actor=admin, version=plan)
    assert not KPIWeightVersion.objects.filter(pk=pk).exists()
    assert not KPIWeight.objects.filter(weight_version_id=pk).exists()
    assert not KPIComponent.objects.filter(plan_line_id=line.pk).exists()
    assert not DeductionRule.objects.filter(plan_version_id=pk).exists()
    row = audits("plan_deleted", entity_id=str(pk)).get()
    assert row.old_value["configuration"] == "COVX_KRA" and row.old_value["status"] == "DRAFT"


def test_clone_of_a_legacy_version_is_refused(admin):
    legacy = KPIWeightVersion.objects.get(configuration="OPERATIONS", version=1)
    with pytest.raises(svc.ConfigConflict) as excinfo:
        svc.clone_plan_version(actor=admin, version=legacy)
    assert excinfo.value.code == "legacy_configuration"


def test_plan_readiness_reports_the_state_problems_first(admin):
    legacy = KPIWeightVersion.objects.get(configuration="OPERATIONS", version=1)
    assert svc.plan_readiness(legacy) == ["Legacy weight versions are read-only here."]
    plan = _plan(admin)
    KPIWeightVersion.objects.filter(pk=plan.pk).update(status="ACTIVE")
    plan.refresh_from_db()
    assert svc.plan_readiness(plan) == ["Only a draft plan can be activated."]


# --- plan lines ------------------------------------------------------------------------------


def test_create_plan_line_positions_and_audits(admin):
    plan = _plan(admin)
    first = svc.create_plan_line(actor=admin, version=plan, kpi=_kpi(admin, "COVX_A"), weight="4")
    second = svc.create_plan_line(
        actor=admin,
        version=plan,
        kpi=_kpi(admin, "COVX_B"),
        weight="6",
        display_name="  Second ",
        target_value="25",
        target_basis="PER_WORKING_DAY",
        target_note="Agreed",
        group_label="Core",
        evidence_required=1,
    )
    assert (first.position, second.position) == (1, 2)
    second.refresh_from_db()
    assert (second.display_name, second.target_value, second.target_basis) == (
        "Second",
        D("25"),
        "PER_WORKING_DAY",
    )
    assert (second.group_label, second.evidence_required) == ("Core", True)
    row = audits("line_created", entity_id=str(second.pk)).get()
    assert row.new_value["kpi"] == "COVX_B" and row.new_value["target_value"] == "25"


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"weight": "1.2345"}, "weight"),
        ({"weight": "11"}, "weight"),
        ({"display_name": "x" * 121}, "display_name"),
        ({"target_basis": "PER_WEEK"}, "target_basis"),
        ({"target_value": "-1"}, "target_value"),
        ({"target_value": "0"}, "target_value"),  # higher-is-better COUNT: must be > 0
        ({"target_note": "x" * 201}, "target_note"),
        ({"group_label": "x" * 81}, "group_label"),
    ],
)
def test_create_plan_line_refuses_invalid_values(admin, values, field):
    plan = _plan(admin)
    kwargs = {"weight": "5", **values}
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_plan_line(actor=admin, version=plan, kpi=_kpi(admin), **kwargs)
    assert field in fields_of(excinfo)
    assert not plan.weights.exists()


def test_create_plan_line_refuses_unknown_inactive_duplicate_and_retired(admin):
    plan = _plan(admin)
    kpi = _kpi(admin)
    with pytest.raises(TypeError, match="Unknown line fields"):
        svc.create_plan_line(actor=admin, version=plan, kpi=kpi, weight="1", colour="red")
    inactive = _kpi(admin, "COVX_OFF")
    KPI.objects.filter(pk=inactive.pk).update(is_active=False)
    inactive.refresh_from_db()
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_plan_line(actor=admin, version=plan, kpi=inactive, weight="1")
    assert fields_of(excinfo) == {"kpi": ["This KPI is inactive."]}
    rule = svc.create_scoring_rule(actor=admin, code="COVX_RULE", name="R", effective_from=START)
    ScoringRule.objects.filter(pk=rule.pk).update(status="RETIRED")
    rule.refresh_from_db()
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_plan_line(actor=admin, version=plan, kpi=kpi, weight="1", scoring_rule=rule)
    assert fields_of(excinfo) == {"scoring_rule": ["This scoring rule is retired."]}
    svc.create_plan_line(actor=admin, version=plan, kpi=kpi, weight="1")
    with pytest.raises(svc.ConfigConflict, match="already has a line"):
        svc.create_plan_line(actor=admin, version=plan, kpi=kpi, weight="1")


@pytest.mark.parametrize(
    ("unit", "direction", "metric", "basis", "target", "message"),
    [
        ("PERCENT", "HIGHER", "", "PER_WORKING_DAY", "50", "per-working-day"),
        ("PERCENT", "HIGHER", "", "PER_MONTH", "150", "at most 100"),
        ("PERCENT", "HIGHER", "", "PER_MONTH", "0", "greater than 0 and at most 100"),
        ("PERCENT", "HIGHER", "RM_R05", "PER_MONTH", "0", "it may exceed 100"),
    ],
)
def test_percentage_targets_must_fit_the_kpi(
    admin, unit, direction, metric, basis, target, message
):
    plan = _plan(admin)
    kpi = _kpi(admin, "COVX_PCT", unit=unit, direction=direction, metric_code=metric)
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_plan_line(
            actor=admin, version=plan, kpi=kpi, weight="1", target_value=target, target_basis=basis
        )
    assert message in " ".join(fields_of(excinfo)["target_value"])


@pytest.mark.parametrize(
    ("direction", "metric", "target"),
    [("LOWER", "", "0"), ("HIGHER", "RM_R05", "150"), ("HIGHER", "", "100")],
)
def test_valid_percentage_targets_are_accepted(admin, direction, metric, target):
    plan = _plan(admin)
    kpi = _kpi(admin, "COVX_PCT", unit="PERCENT", direction=direction, metric_code=metric)
    line = svc.create_plan_line(actor=admin, version=plan, kpi=kpi, weight="1", target_value=target)
    line.refresh_from_db()
    assert line.target_value == D(target)


def test_clearing_a_placeholder_needs_an_approval_reference_and_a_target(admin):
    plan = _plan(admin)
    line = svc.create_plan_line(
        actor=admin, version=plan, kpi=_kpi(admin), weight="1", target_is_placeholder=True
    )
    with pytest.raises(FieldValidationError) as excinfo:
        svc.update_plan_line(
            actor=admin, line=line, target_is_placeholder=False, placeholder_approval_reference="ok"
        )
    assert "placeholder_approval_reference" in fields_of(excinfo)
    with pytest.raises(FieldValidationError) as excinfo:
        svc.update_plan_line(
            actor=admin,
            line=line,
            target_is_placeholder=False,
            placeholder_approval_reference="Board minute 2026-10",
        )
    assert fields_of(excinfo) == {
        "target_value": ["Set the approved target before clearing the placeholder."]
    }
    line.refresh_from_db()
    assert line.target_is_placeholder is True


def test_clearing_a_placeholder_is_audited_twice_with_the_reference(admin):
    plan = _plan(admin)
    line = svc.create_plan_line(
        actor=admin,
        version=plan,
        kpi=_kpi(admin),
        weight="1",
        target_value="20",
        target_is_placeholder=True,
    )
    svc.update_plan_line(
        actor=admin,
        line=line,
        target_value="30",
        target_is_placeholder=False,
        placeholder_approval_reference="  Board minute 2026-10  ",
    )
    line.refresh_from_db()
    assert (line.target_value, line.target_is_placeholder) == (D("30"), False)
    updated = audits("line_updated", entity_id=str(line.pk)).get()
    assert updated.context["placeholder_approval_reference"] == "Board minute 2026-10"
    assert updated.new_value == {"target_value": "30", "target_is_placeholder": False}
    cleared = audits("line_placeholder_cleared", entity_id=str(line.pk)).get()
    assert cleared.old_value == {"target_is_placeholder": True, "target_value": "20.0000"}
    assert cleared.new_value["target_value"] == "30"
    assert cleared.context["kpi"] == "COVX_COUNT"


def test_update_plan_line_without_change_and_target_problems(admin):
    plan = _plan(admin)
    line = svc.create_plan_line(actor=admin, version=plan, kpi=_kpi(admin), weight="2")
    svc.update_plan_line(actor=admin, line=line, display_name="")
    assert not audits("line_updated").exists()
    with pytest.raises(FieldValidationError) as excinfo:
        svc.update_plan_line(actor=admin, line=line, target_value="0")
    assert "greater than 0" in fields_of(excinfo)["target_value"][0]
    with pytest.raises(TypeError, match="Unknown line field"):
        svc.update_plan_line(actor=admin, line=line, colour="red")


def test_delete_plan_line_removes_its_components_and_audits(admin):
    plan = _plan(admin)
    line = svc.create_plan_line(actor=admin, version=plan, kpi=_kpi(admin), weight="2")
    component = svc.create_component(actor=admin, line=line, source_type="MANUAL_ENTRY", label="A")
    svc.delete_plan_line(actor=admin, line=line)
    assert not KPIWeight.objects.filter(pk=line.pk).exists()
    assert not KPIComponent.objects.filter(pk=component.pk).exists()
    row = audits("line_deleted", entity_id=str(line.pk)).get()
    assert row.old_value["kpi"] == "COVX_COUNT" and row.context["plan_version_id"] == plan.pk


# --- components ------------------------------------------------------------------------------


@pytest.fixture
def line(admin):
    return svc.create_plan_line(actor=admin, version=_plan(admin), kpi=_kpi(admin), weight="10")


def test_metric_component_takes_the_registered_label(admin, line):
    component = svc.create_component(
        actor=admin, line=line, source_type="METRIC", metric_code=" rm_r08 "
    )
    assert (component.metric_code, component.position) == ("RM_R08", 1)
    assert component.label.startswith("R08 Outbound calls")
    row = audits("component_created", entity_id=str(component.pk)).get()
    assert row.new_value["metric_code"] == "RM_R08"
    assert row.context["plan_version_id"] == line.weight_version_id


def test_manual_actual_component_drops_a_metric_code_and_needs_a_label(admin, line):
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_component(actor=admin, line=line, source_type="MANUAL_ACTUAL")
    assert fields_of(excinfo) == {"label": ["Name the actual MIS enters."]}
    component = svc.create_component(
        actor=admin, line=line, source_type="MANUAL_ACTUAL", label="Calls", metric_code="RM_R08"
    )
    assert (component.metric_code, component.label) == ("", "Calls")


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"source_type": "BOGUS"}, "source_type"),
        ({"source_type": ""}, "source_type"),
        ({"source_type": "METRIC", "metric_code": "NOPE"}, "metric_code"),
        ({"source_type": "METRIC", "metric_code": "RM_R08", "task_scope": "MANUAL"}, "source_type"),
        ({"source_type": "MANUAL_ENTRY"}, "label"),
        ({"source_type": "MANUAL_ENTRY", "label": "A", "task_scope": "MANUAL"}, "source_type"),
        ({"source_type": "MANUAL_ENTRY", "label": "A", "metric_code": "RM_R08"}, "metric_code"),
        ({"source_type": "RESPONSIBILITY_TASKS"}, "responsibility"),
        (
            {"source_type": "MANUAL_ENTRY", "label": "A", "contribution_share": "0"},
            "contribution_share",
        ),
        ({"source_type": "MANUAL_ENTRY", "label": "A", "task_scope": "SOMETIMES"}, "task_scope"),
        (
            {"source_type": "MANUAL_ENTRY", "label": "A", "direction": "UP", "target_value": "5"},
            "direction",
        ),
        ({"source_type": "MANUAL_ENTRY", "label": "A", "direction": "LOWER"}, "target_value"),
        ({"source_type": "MANUAL_ENTRY", "label": "A", "target_value": "0"}, "target_value"),
    ],
)
def test_component_values_are_validated(admin, line, values, field):
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_component(actor=admin, line=line, **values)
    assert field in fields_of(excinfo)
    assert not line.components.exists()


def test_component_benchmark_needs_its_own_target(admin, line):
    rule = svc.create_scoring_rule(actor=admin, code="COVX_RULE", name="R", effective_from=START)
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_component(
            actor=admin, line=line, source_type="MANUAL_ENTRY", label="A", scoring_rule=rule
        )
    assert fields_of(excinfo) == {"scoring_rule": ["A benchmark needs the component target."]}
    component = svc.create_component(
        actor=admin,
        line=line,
        source_type="MANUAL_ENTRY",
        label="A",
        scoring_rule=rule,
        target_value="12.5",
        direction="lower",
    )
    assert (component.target_value, component.direction, component.scoring_rule_id) == (
        D("12.5"),
        "LOWER",
        rule.pk,
    )


def test_manual_entry_component_cannot_have_a_responsibility(admin, line):
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_component(
            actor=admin,
            line=line,
            source_type="MANUAL_ENTRY",
            label="A",
            responsibility=_resp("COVX_R1"),
        )
    assert "responsibility" in fields_of(excinfo)


def test_responsibility_component_rules(admin, line):
    inactive = _resp("COVX_OFF", active=False)
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_component(
            actor=admin, line=line, source_type="RESPONSIBILITY_TASKS", responsibility=inactive
        )
    assert fields_of(excinfo) == {"responsibility": ["This responsibility is inactive."]}
    plain = _resp("COVX_PLAIN")
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_component(
            actor=admin,
            line=line,
            source_type="RESPONSIBILITY_TASKS",
            responsibility=plain,
            task_scope="SCHEDULED",
            manual_match="CATEGORY",
        )
    assert "manual_match" in fields_of(excinfo)
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_component(
            actor=admin,
            line=line,
            source_type="RESPONSIBILITY_TASKS",
            responsibility=plain,
            task_scope="MANUAL",
            manual_match="TASK_TYPE",
        )
    assert fields_of(excinfo) == {
        "manual_match": ["This responsibility has no task type to match."]
    }
    component = svc.create_component(
        actor=admin,
        line=line,
        source_type="RESPONSIBILITY_TASKS",
        responsibility=plain,
        task_scope="SCHEDULED",
        manual_match="NONE",
    )
    assert (component.task_scope, component.manual_match) == ("SCHEDULED", "")
    with pytest.raises(svc.ConfigConflict, match="already a component"):
        svc.create_component(
            actor=admin, line=line, source_type="RESPONSIBILITY_TASKS", responsibility=plain
        )


def test_update_component_changes_and_audits(admin, line):
    first = svc.create_component(actor=admin, line=line, source_type="MANUAL_ENTRY", label="A")
    svc.update_component(actor=admin, component=first, label="A")
    assert not audits("component_updated").exists()
    updated = svc.update_component(actor=admin, component=first, label="Renamed", position="7")
    assert (updated.label, updated.position) == ("Renamed", 7)
    row = audits("component_updated", entity_id=str(first.pk)).get()
    assert row.old_value == {"label": "A", "position": 1}
    assert row.new_value == {"label": "Renamed", "position": 7}
    with pytest.raises(TypeError, match="Unknown component fields"):
        svc.update_component(actor=admin, component=first, colour="red")


def test_update_component_refuses_a_duplicate_responsibility(admin, line):
    one, two = _resp("COVX_ONE"), _resp("COVX_TWO")
    svc.create_component(
        actor=admin, line=line, source_type="RESPONSIBILITY_TASKS", responsibility=one
    )
    second = svc.create_component(
        actor=admin, line=line, source_type="RESPONSIBILITY_TASKS", responsibility=two
    )
    with pytest.raises(svc.ConfigConflict, match="already a component"):
        svc.update_component(actor=admin, component=second, responsibility=one)
    second.refresh_from_db()
    assert second.responsibility_id == two.pk


def test_delete_component_is_audited(admin, line):
    component = svc.create_component(actor=admin, line=line, source_type="MANUAL_ENTRY", label="A")
    svc.delete_component(actor=admin, component=component)
    assert not KPIComponent.objects.filter(pk=component.pk).exists()
    row = audits("component_deleted", entity_id=str(component.pk)).get()
    assert (
        row.old_value["label"] == "A" and row.context["plan_version_id"] == line.weight_version_id
    )


# --- deduction rules -------------------------------------------------------------------------


@pytest.fixture
def plan(admin):
    return _plan(admin)


def _rule(admin, plan, code="LATE", **values):
    values.setdefault("name", "Late work")
    values.setdefault("kind", "PERCENT_RANGE")
    if values["kind"] == "PERCENT_RANGE":
        values.setdefault("min_pct", "5")
        values.setdefault("max_pct", "10")
    return svc.create_deduction_rule(actor=admin, version=plan, code=code, **values)


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"kind": "UNKNOWN"}, "kind"),
        ({"trigger_kpi": "KPI", "trigger_basis": "SOMETHING"}, "trigger_basis"),
        (
            {"trigger_kpi": "KPI", "trigger_basis": "ACTUAL", "trigger_comparator": "EQ"},
            "trigger_comparator",
        ),
        (
            {"trigger_kpi": "KPI", "trigger_basis": "ACTUAL", "trigger_comparator": "LT"},
            "trigger_threshold",
        ),
        ({"trigger_basis": "ACTUAL"}, "trigger_kpi"),
        ({"trigger_threshold": "5"}, "trigger_kpi"),
        ({"kind": "SCORE_CAP"}, "cap_points"),
        ({"kind": "SCORE_CAP", "cap_points": "6", "min_pct": "5"}, "kind"),
        ({"cap_points": "6"}, "cap_points"),
        ({"min_pct": None}, "min_pct"),
        ({"min_pct": "20", "max_pct": "10"}, "max_pct"),
        ({"kind": "BAND_CEILING", "min_pct": "5", "max_pct": "10"}, "min_pct"),
        ({"cap_pct": "10", "uncapped": True}, "cap_pct"),
        ({"cap_pct": "0"}, "cap_pct"),
        ({"priority": 0}, "priority"),
        ({"name": ""}, "name"),
        ({"scope": "GLOBAL"}, "scope"),
        ({"stacking": "MAYBE"}, "stacking"),
    ],
)
def test_deduction_rule_values_are_validated(admin, plan, values, field):
    if values.get("trigger_kpi") == "KPI":
        values = {**values, "trigger_kpi": _kpi(admin, "COVX_TRIG")}
    with pytest.raises(FieldValidationError) as excinfo:
        _rule(admin, plan, **values)
    assert field in fields_of(excinfo)
    assert not plan.deduction_rules.exists()


def test_deduction_rule_band_must_belong_to_the_plan_scheme(admin, plan):
    scheme = svc.create_band_scheme(
        actor=admin,
        code="COVX_B2",
        name="B",
        effective_from=START,
        bands=[{"name": "Z", "min_points": "0"}],
    )
    band = scheme.bands.get()
    with pytest.raises(FieldValidationError) as excinfo:
        _rule(admin, plan, kind="PERCENT_RANGE", ceiling_band=band)
    assert "ceiling_band" in fields_of(excinfo)
    with pytest.raises(FieldValidationError) as excinfo:
        _rule(admin, plan, kind="BAND_CEILING", ceiling_band=band)
    assert fields_of(excinfo) == {"ceiling_band": ["Choose a band of the plan's band scheme."]}


def test_triggered_score_cap_rule_is_stored_and_audited(admin, plan):
    kpi = _kpi(admin, "COVX_TRIG")
    rule = _rule(
        admin,
        plan,
        code="cap_low",
        kind="SCORE_CAP",
        cap_points="6",
        trigger_kpi=kpi,
        trigger_basis="ACHIEVEMENT",
        trigger_comparator="LT",
        trigger_threshold="50.5",
        trigger_group="  G1 ",
        priority="2",
        scope="OVERALL",
        stacking="STACK",
        description="  Low achievement ",
        is_active=False,
    )
    rule.refresh_from_db()
    assert (rule.code, rule.kind, rule.cap_points, rule.trigger_threshold) == (
        "CAP_LOW",
        "SCORE_CAP",
        D("6"),
        D("50.5"),
    )
    assert (rule.trigger_group, rule.priority, rule.description, rule.is_active) == (
        "G1",
        2,
        "Low achievement",
        False,
    )
    row = audits("deduction_rule_created", entity_id=str(rule.pk)).get()
    assert row.new_value["trigger_kpi"] == "COVX_TRIG" and row.new_value["cap_points"] == "6"


def test_deduction_rule_codes_are_unique_and_fields_known(admin, plan):
    _rule(admin, plan)
    with pytest.raises(svc.ConfigConflict, match="already has a deduction rule"):
        _rule(admin, plan)
    with pytest.raises(TypeError, match="Unknown deduction fields"):
        _rule(admin, plan, code="OTHER", colour="red")
    rule = plan.deduction_rules.get()
    with pytest.raises(TypeError, match="Unknown deduction fields"):
        svc.update_deduction_rule(actor=admin, rule=rule, colour="red")


def test_update_and_delete_deduction_rule_are_audited(admin, plan):
    rule = _rule(admin, plan)
    svc.update_deduction_rule(actor=admin, rule=rule, name="Late work")
    assert not audits("deduction_rule_updated").exists()
    svc.update_deduction_rule(actor=admin, rule=rule, max_pct="15", uncapped=True)
    rule.refresh_from_db()
    assert (rule.max_pct, rule.uncapped) == (D("15"), True)
    row = audits("deduction_rule_updated", entity_id=str(rule.pk)).get()
    assert row.old_value == {"max_pct": "10.00", "uncapped": False}
    assert row.new_value == {"max_pct": "15", "uncapped": True}
    svc.delete_deduction_rule(actor=admin, rule=rule)
    assert not DeductionRule.objects.filter(pk=rule.pk).exists()
    assert (
        audits("deduction_rule_deleted", entity_id=str(rule.pk)).get().old_value["code"] == "LATE"
    )


# --- authority edge cases and remaining plan / line fields ------------------------------------


def test_a_family_defaulted_for_the_hr_department_is_hr_restricted(admin, hr):
    svc.KPIPlanDefault.objects.create(
        department=Department.objects.get(code="HR"),
        role=svc.system_role(roles.HR),
        configuration="COVX_HRDEF",
        effective_from=date(2027, 1, 1),
    )
    assert svc.family_is_hr_restricted("COVX_HRDEF") is True
    with pytest.raises(svc.HrPlanBossOnly):
        _plan(admin, configuration="COVX_HRDEF")
    refusal = audits("hr_plan_refused").get()
    assert refusal.entity_id == "COVX_HRDEF"
    assert refusal.new_value == {"attempted": "create_plan_version", "refused": True}
    assert _plan(hr, configuration="COVX_HRDEF").configuration == "COVX_HRDEF"


def test_system_seeding_without_an_actor_skips_the_department_check():
    hr_dept = Department.objects.get(code="HR")
    family = svc.create_plan_family(actor=None, code="COVX_SYS", name="System", department=hr_dept)
    assert family.is_hr_restricted is True
    assert audits("plan_family_created", entity_id=str(family.pk)).get().actor_user_id is None


def test_annual_band_scheme_is_stored_with_the_plan(admin):
    scheme = svc.create_band_scheme(
        actor=admin,
        code="COVX_ANNUAL",
        name="Annual",
        effective_from=START,
        bands=[{"name": "All", "min_points": "0"}],
    )
    plan = _plan(admin, annual_band_scheme=scheme)
    plan.refresh_from_db()
    assert plan.annual_band_scheme_id == scheme.pk
    created = audits("plan_created", entity_id=str(plan.pk)).get()
    assert created.new_value["annual_band_scheme_id"] == scheme.pk


def test_line_metric_params_must_be_an_object(admin):
    plan = _plan(admin)
    with pytest.raises(FieldValidationError) as excinfo:
        svc.create_plan_line(
            actor=admin,
            version=plan,
            kpi=_kpi(admin),
            weight="1",
            metric_params=["not", "an", "object"],
        )
    assert "metric_params" in fields_of(excinfo)
    assert not plan.weights.exists()


def test_update_plan_line_moves_the_position(admin):
    plan = _plan(admin)
    line = svc.create_plan_line(actor=admin, version=plan, kpi=_kpi(admin), weight="1")
    svc.update_plan_line(actor=admin, line=line, position="5")
    line.refresh_from_db()
    assert line.position == 5
    row = audits("line_updated", entity_id=str(line.pk)).get()
    assert (row.old_value, row.new_value) == ({"position": 1}, {"position": 5})
