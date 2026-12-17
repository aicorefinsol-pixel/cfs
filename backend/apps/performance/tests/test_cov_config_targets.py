"""Per-employee KPI target overrides and target history (config_services): proposal validation,
unbound proposals, RM_KRA eligibility of plan overrides, and the read-only target history.
The RM plan is prepared and activated by an Admin (the Boss role is retired). Real services and
PostgreSQL; outcomes are checked by error codes, DB rows and audit rows. Synthetic data only."""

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
    BandScheme,
    EmployeeKPIAssignment,
    EmployeeTargetOverride,
    KPIWeightVersion,
    ScoringRule,
)

pytestmark = pytest.mark.django_db
DEC_1 = date(2026, 12, 1)


def at(*parts):
    return time_machine.travel(datetime(*parts, tzinfo=IST), tick=False)


def audits(action, **filters):
    return AuditLog.objects.filter(action=f"performance.config.{action}", **filters)


@pytest.fixture
def people(make_user):
    rm_dept = Department.objects.get(code="RM")
    return {
        "rm": EmployeeFactory(
            user=make_user(roles.RELATIONSHIP_MANAGER, email="cov-t-rm@example.com"),
            department=rm_dept,
        ),
        "admin": make_user(roles.ADMIN, email="cov-t-admin@example.com"),
        "admin2": make_user(roles.ADMIN, email="cov-t-admin2@example.com"),
        "hr": make_user(roles.HR, email="cov-t-hr@example.com"),
    }


@pytest.fixture
def rm_plan(people):
    """RM_KRA v1 activated by an Admin (placeholders confirmed with a test reference) and the
    RM department default from 1 Dec 2026."""
    admin = people["admin"]
    with at(2026, 10, 18, 12, 0):
        plan = KPIWeightVersion.objects.get(configuration="RM_KRA", version=1)
        svc.activate_scoring_rule(actor=admin, rule=ScoringRule.objects.get(code="RM_BENCHMARK"))
        svc.activate_band_scheme(actor=admin, scheme=BandScheme.objects.get(code="KRA_BANDS"))
        for line in plan.weights.filter(target_is_placeholder=True):
            svc.update_plan_line(
                actor=admin,
                line=line,
                target_is_placeholder=False,
                placeholder_approval_reference="TEST-FIXTURE approval (not a business value)",
            )
        plan = svc.activate_plan_version(actor=admin, version=plan)
        svc.create_plan_default(
            actor=people["hr"],
            department=Department.objects.get(code="RM"),
            role=roles.RELATIONSHIP_MANAGER,
            configuration="RM_KRA",
            effective_from=DEC_1,
        )
    return plan


def _propose(people, kpi="RM_R08", value="12", employee=None, start=DEC_1):
    return svc.create_target_override(
        actor=people["hr"],
        employee=employee or people["rm"],
        kpi=kpi if isinstance(kpi, KPI) else KPI.objects.get(code=kpi),
        target_value=value,
        effective_from=start,
        reason="Agreed ramp-up",
    )


# --- proposal validation ------------------------------------------------------------------


def test_a_proposal_for_an_inactive_employee_or_kpi_is_refused(people, rm_plan):
    with at(2026, 11, 20, 10, 0):
        people["rm"].__class__.objects.filter(pk=people["rm"].pk).update(is_active=False)
        people["rm"].refresh_from_db()
        with pytest.raises(FieldValidationError) as excinfo:
            _propose(people)
        assert excinfo.value.fields == {"employee": ["This employee is not active."]}
        people["rm"].__class__.objects.filter(pk=people["rm"].pk).update(is_active=True)
        people["rm"].refresh_from_db()
        kpi = KPI.objects.get(code="RM_R08")
        KPI.objects.filter(pk=kpi.pk).update(is_active=False)
        kpi.refresh_from_db()
        with pytest.raises(FieldValidationError) as excinfo:
            _propose(people, kpi=kpi)
        assert excinfo.value.fields == {"kpi": ["This KPI is not active."]}
    assert not EmployeeTargetOverride.objects.exists()


@pytest.mark.parametrize(
    ("kpi", "value", "message"),
    [
        ("RM_R08", None, "This field is required."),
        ("RM_R08", "0", "A higher-is-better target must be greater than 0."),
        ("RM_R10", "150", "at most 100"),
        ("RM_R08", "1.23456", "Use at most 4 decimal places."),
    ],
)
def test_a_proposed_target_value_must_fit_the_kpi(people, rm_plan, kpi, value, message):
    with at(2026, 11, 20, 10, 0), pytest.raises(FieldValidationError) as excinfo:
        _propose(people, kpi=kpi, value=value)
    assert message in " ".join(excinfo.value.fields["target_value"])
    assert not EmployeeTargetOverride.objects.exists()


def test_a_kpi_outside_the_employees_plans_is_refused(people, rm_plan):
    with at(2026, 11, 20, 10, 0), pytest.raises(FieldValidationError) as excinfo:
        _propose(people, kpi="ACCURACY", value="5")
    assert excinfo.value.fields == {
        "kpi": ["This KPI is not a measured line of a KRA plan for this employee's department."]
    }


def test_a_kpi_of_another_rm_family_is_proposed_unbound(people, rm_plan):
    """The KPI is a measured line of a family registered for the RM department, but not of the
    plan resolved for the employee: the proposal is accepted, bound to no plan version."""
    admin = people["admin"]
    with at(2026, 10, 20, 10, 0):
        svc.create_plan_family(
            actor=admin,
            code="COVT_RM_EXTRA",
            name="Extra RM plan",
            department=Department.objects.get(code="RM"),
        )
        kpi = svc.create_kpi(actor=admin, code="COVT_CALLS", name="Extra calls", unit="COUNT")
        plan = svc.create_plan_version(
            actor=admin, configuration="COVT_RM_EXTRA", name="Extra", effective_from=DEC_1
        )
        line = svc.create_plan_line(actor=admin, version=plan, kpi=kpi, weight="10")
        svc.create_component(actor=admin, line=line, source_type="METRIC", metric_code="RM_R08")
    with at(2026, 11, 20, 10, 0):
        row = _propose(people, kpi=kpi, value="40")
    assert (row.status, row.plan_version_id, row.bound_target_basis) == ("PROPOSED", None, "")
    created = audits("target_override_created", entity_id=str(people["rm"].pk)).get()
    assert created.new_value["binding"] == "UNBOUND"
    assert created.new_value["plan_version_id"] is None


def test_a_bound_proposal_records_the_resolved_plan(people, rm_plan):
    with at(2026, 11, 20, 10, 0):
        row = _propose(people)
    assert (row.plan_version_id, row.target_value) == (rm_plan.pk, D("12"))
    created = audits("target_override_created", entity_id=str(people["rm"].pk)).get()
    assert created.new_value["binding"] == "BOUND"


# --- RM_KRA plan overrides ------------------------------------------------------------------


def test_rm_plan_override_for_an_employee_outside_rm(people, rm_plan, staff):
    _, ops_employee = staff(roles.EMPLOYEE)
    with at(2026, 11, 20, 10, 0):
        # HR prepares overrides but cannot authorise the exception, even with a reason
        with pytest.raises(svc.RmPlanDepartmentMismatch) as excinfo:
            svc.create_override(
                actor=people["hr"],
                employee=ops_employee,
                version=rm_plan,
                effective_from=DEC_1,
                reason="Cover",
                rm_exception_reason="Temporary cover",
            )
        assert excinfo.value.code == "rm_plan_department_mismatch"
        refusal = audits("rm_plan_override_refused", entity_id=str(ops_employee.pk)).get()
        assert refusal.new_value == {"department": "OPS", "active": True, "refused": True}
        # an Admin without a reason is refused too
        with pytest.raises(svc.RmPlanDepartmentMismatch):
            svc.create_override(
                actor=people["admin"],
                employee=ops_employee,
                version=rm_plan,
                effective_from=DEC_1,
                reason="Cover",
            )
        assert not EmployeeKPIAssignment.objects.filter(employee=ops_employee).exists()
        row = svc.create_override(
            actor=people["admin"],
            employee=ops_employee,
            version=rm_plan,
            effective_from=DEC_1,
            reason="Cover",
            rm_exception_reason="  Temporary cover for leave  ",
        )
    created = audits("override_created", entity_id=str(ops_employee.pk)).get()
    assert created.new_value["assignment_id"] == row.pk
    assert created.new_value["rm_plan_exception"] == "Temporary cover for leave"


def test_rm_plan_override_for_an_active_rm_employee_needs_no_exception(people, rm_plan):
    with at(2026, 11, 20, 10, 0):
        row = svc.create_override(
            actor=people["hr"],
            employee=people["rm"],
            version=rm_plan,
            effective_from=DEC_1,
            reason="Explicit plan",
        )
    assert row.weight_version_id == rm_plan.pk
    assert "rm_plan_exception" not in audits("override_created").get().new_value
    assert not audits("rm_plan_override_refused").exists()


# --- target history ------------------------------------------------------------------------


def test_target_history_lists_versions_target_events_and_override_counts(people, rm_plan):
    admin = people["admin"]
    kpi = KPI.objects.get(code="RM_R08")
    with at(2026, 10, 20, 10, 0):
        draft = svc.clone_plan_version(actor=admin, version=rm_plan)
        r08 = draft.weights.get(kpi=kpi)
        svc.update_plan_line(actor=admin, line=r08, display_name="Calls made")  # not a target
        svc.update_plan_line(actor=admin, line=r08, target_value="300")
        svc.delete_plan_line(actor=admin, line=draft.weights.get(kpi__code="RM_R16"))
    with at(2026, 11, 20, 10, 0):
        _propose(people)

    history = svc.target_history("RM_KRA", kpi)
    assert (history["configuration"], history["kpi"], history["unit"]) == (
        "RM_KRA",
        "RM_R08",
        "COUNT",
    )
    assert [(v["version"], v["status"], v["in_plan"]) for v in history["versions"]] == [
        (1, "ACTIVE", True),
        (2, "DRAFT", True),
    ]
    assert history["versions"][1]["target_value"] == D("300")
    actions = [(e["action"], e["version"]) for e in history["events"]]
    assert ("line_updated", 2) in actions and ("line_placeholder_cleared", 1) in actions
    v2_updates = [
        e for e in history["events"] if e["action"] == "line_updated" and e["version"] == 2
    ]
    assert len(v2_updates) == 1  # the display-name edit is not a target change
    assert v2_updates[0]["new"] == {"target_value": "300"}
    cleared = next(e for e in history["events"] if e["action"] == "line_placeholder_cleared")
    assert cleared["approval_reference"] == "TEST-FIXTURE approval (not a business value)"
    assert history["overrides"]["PROPOSED"] == 1 and history["overrides"]["APPROVED"] == 0

    r16 = svc.target_history("RM_KRA", KPI.objects.get(code="RM_R16"))
    assert [(v["version"], v["in_plan"], v["target_value"]) for v in r16["versions"]] == [
        (1, True, r16["versions"][0]["target_value"]),
        (2, False, None),
    ]
