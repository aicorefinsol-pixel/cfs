"""No self-review and no self-assignment (approved 16 Oct 2026).

An HR user who is also an employee (Rahul, given the HR role here) may not act on his OWN month,
leave, tasks or plan, through any service or API route; another HR user may, Admin may reopen,
and system runs (actor None) still calculate. Every refusal is audited and writes nothing else.
"""

from datetime import date

import pytest
import time_machine
from django.contrib.auth.models import Group

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.performance import config_services as svc
from apps.performance import review_services as review
from apps.performance import self_review, services
from apps.org.models import Department
from apps.performance.models import (
    ApprovedLeave,
    EmployeeKPIAssignment,
    KPIPlanDefault,
    ManualTaskOverride,
    MonthlyPerformance,
)

from .test_kra_calculation import CLOSE, OCT_8, _feed, _ops
from .test_kra_review import (  # noqa: F401
    _component,
    _deduct,
    _fresh,
    _kpi_id,
    _submitted,
    hr,
    month,
)

pytestmark = pytest.mark.django_db
BASE = "/api/v1/performance"
REFUSED = self_review.AUDIT_ACTION


@pytest.fixture
def rahul_hr(ops):
    """Rahul (an OPS employee) also holds the HR role: he reviews others, never himself."""
    ops["rahul"].groups.add(Group.objects.get(name=roles.HR))
    return ops["rahul"]


def _refused(callable_, **kwargs):
    before = AuditLog.objects.filter(action=REFUSED).count()
    with pytest.raises(self_review.SelfReviewForbidden):
        callable_(**kwargs)
    assert AuditLog.objects.filter(action=REFUSED).count() == before + 1
    return AuditLog.objects.filter(action=REFUSED).latest("id")


def test_every_review_action_on_the_own_month_is_refused_and_writes_nothing(
    month,  # noqa: F811 (shared fixture)
    hr,  # noqa: F811 (shared fixture)
    rahul_hr,
    ops,
    ist,
):
    plan, emp, record = month
    record = _fresh(record)
    version = record.version
    comp = _component(record, "COMPLIANCE").component_id
    common = {"actor": rahul_hr, "performance": record, "version": version}
    attempts = [
        (
            review.enter_manual_score,
            {
                **common,
                "component_id": comp,
                "achievement_pct": "100",
                "reason": "Self score attempt",
            },
        ),
        (
            review.mark_manual_na,
            {**common, "component_id": comp, "reason": "Self N/A attempt, long enough"},
        ),
        (
            review.decide_gap,
            {
                **common,
                "occurrence_id": 999999,
                "decision": "SYSTEM_ISSUE_EXCLUDE",
                "reason": "Self gap attempt",
            },
        ),
        (review.submit, common),
        (
            review.calculate,
            {"actor": rahul_hr, "employee": emp, "year": 2026, "month": 11, "now": ist(*CLOSE)},
        ),
    ]
    for action, kwargs in attempts:
        row = _refused(action, **kwargs)
        assert row.actor_user_id == rahul_hr.pk and row.new_value["refused"] is True
    assert _fresh(record).version == version  # nothing changed

    record = _submitted(record, hr)  # another HR user submits: allowed
    common = {"actor": rahul_hr, "performance": record, "version": record.version}
    accuracy = _kpi_id(record, "ACCURACY")
    for action, kwargs in (
        (review.adjust_kpi, {**common, "kpi_id": accuracy, "points": "3", "reason": "Self"}),
        (
            review.apply_deduction,
            {
                **common,
                "rule_id": plan.deduction_rules.get(code="DATA_INCONSISTENCY").pk,
                "percent": "20",
                "reason": "Self",
            },
        ),
        (review.finalize, common),
        (review.return_for_recalculation, {**common, "reason": "Self"}),
    ):
        _refused(action, **kwargs)
    record = _deduct(record, hr, plan, "DATA_INCONSISTENCY", "20")
    application = record.deduction_applications.get()
    _refused(
        review.reverse_deduction,
        actor=rahul_hr,
        performance=record,
        version=_fresh(record).version,
        application_id=application.pk,
        reason="Self",
    )
    record = _fresh(record)
    record = review.finalize(actor=hr, performance=record, version=record.version)  # another HR
    _refused(
        review.reopen,
        actor=rahul_hr,
        performance=record,
        version=record.version,
        reason="Self reopen",
    )
    assert _fresh(record).status == "FINALIZED"


def test_another_reviewer_admin_and_system_runs_are_not_affected(
    month,  # noqa: F811 (shared fixture)
    hr,  # noqa: F811 (shared fixture)
    rahul_hr,
    ops,
    admin_user,
    ist,
):
    _, emp, record = month
    other = ops["amit_emp"]  # Rahul (HR) may review a colleague
    assert (
        review.calculate(
            actor=rahul_hr, employee=other, year=2026, month=11, now=ist(*CLOSE)
        ).employee
        == other
    )
    again = services.calculate_month(
        actor=None, employee=emp, year=2026, month=11, now=ist(*CLOSE)
    )  # scheduler / command: allowed
    assert again.pk == record.pk
    record = _submitted(_fresh(record), hr)
    record = review.finalize(actor=hr, performance=record, version=record.version)
    reopened = review.reopen(
        actor=admin_user,
        performance=record,
        version=record.version,
        reason="Admin re-check of an HR employee's month",
    )
    assert reopened.status == "UNDER_REVIEW"


def test_own_leave_and_task_exceptions_are_refused(  # noqa: F811 (shared fixture)
    month,
    hr,
    rahul_hr,
    ops,
    work,
    ist,
):
    _, emp, _ = month
    _refused(
        review.record_leave,
        actor=rahul_hr,
        employee=emp,
        start_date=date(2026, 11, 3),
        end_date=date(2026, 11, 4),
        reason="Self leave",
    )
    leave = review.record_leave(
        actor=hr,
        employee=emp,
        start_date=date(2026, 11, 3),
        end_date=date(2026, 11, 4),
        reason="Approved by HR",
    )
    _refused(review.cancel_leave, actor=rahul_hr, leave=leave, reason="Self cancel")
    assert ApprovedLeave.objects.get(pk=leave.pk).cancelled_at is None

    task = work.raise_task(emp, 2026, 11, 20, 10, 0, title="Own manual task")
    _refused(
        review.create_task_override,
        actor=rahul_hr,
        task=task,
        responsibility=_feed(),
        action="EXCLUDE",
        reason="Self exclusion",
    )
    override = review.create_task_override(
        actor=hr, task=task, responsibility=_feed(), action="EXCLUDE", reason="Approved exception"
    )
    _refused(review.remove_task_override, actor=rahul_hr, override=override, reason="Self")
    assert ManualTaskOverride.objects.filter(pk=override.pk).exists()


def test_no_self_assignment_of_a_plan(month, hr, rahul_hr, ops, ist):  # noqa: F811 (shared fixture)
    plan, emp, _ = month
    with time_machine.travel(ist(*OCT_8), tick=False):
        _refused(
            svc.create_override,
            actor=rahul_hr,
            employee=emp,
            version=plan,
            effective_from=date(2026, 12, 1),
            reason="Self override",
        )
        assert not EmployeeKPIAssignment.objects.filter(employee=emp).exists()
        own = svc.create_override(
            actor=hr,
            employee=emp,
            version=plan,
            effective_from=date(2026, 12, 1),
            reason="Set by another HR",
        )
        _refused(svc.end_override, actor=rahul_hr, assignment=own, last_day=date(2026, 12, 31))
        # A department + role default that would apply to Rahul himself (OPS, his HR role)
        _refused(
            svc.create_plan_default,
            actor=rahul_hr,
            department=_ops(),
            role=roles.HR,
            configuration="OPERATIONS_KRA",
            effective_from=date(2026, 12, 1),
        )
        existing = KPIPlanDefault.objects.get(department=_ops(), role__name=roles.EMPLOYEE)
        _refused(
            svc.end_plan_default, actor=rahul_hr, default=existing, last_day=date(2026, 12, 31)
        )
        # ... but defaults that do not apply to him are his to set
        rm = type(_ops()).objects.get(code="RM")
        assert svc.create_plan_default(
            actor=rahul_hr,
            department=rm,
            role=roles.EMPLOYEE,
            configuration="OPERATIONS_KRA",
            effective_from=date(2026, 12, 1),
        ).pk


def test_admin_can_manage_only_the_hr_department_hr_kra_default(
    admin_user, client_for
):
    department = Department.objects.get(code="HR")
    assert admin_user.groups.filter(name=roles.ADMIN).exists()
    assert admin_user.has_perm(roles.PERM_CONFIGURE_KPIS)
    assert admin_user.has_perm(roles.PERM_APPROVE_KPI_CONFIG)
    assert not admin_user.has_perm(roles.PERM_CONFIGURE_HR_KPIS)

    client = client_for(admin_user)
    response = client.post(
        f"{BASE}/plan-defaults/",
        {
            "department": department.pk,
            "role": roles.HR,
            "configuration": "HR_KRA",
            "effective_from": "2027-01-01",
        },
        format="json",
    )
    assert response.status_code == 201, response.content
    default = KPIPlanDefault.objects.get(pk=response.json()["id"])
    assert default.created_by_id == admin_user.pk
    assert default.department_id == department.pk
    assert default.role.name == roles.HR
    assert default.configuration == "HR_KRA"
    assert AuditLog.objects.filter(
        action="performance.config.default_created",
        entity_type="kpi_plan_default",
        entity_id=str(default.pk),
        actor_user_id=admin_user.pk,
    ).exists()

    ended = client.post(
        f"{BASE}/plan-defaults/{default.pk}/end/",
        {"last_day": "2027-01-31"},
        format="json",
    )
    assert ended.status_code == 200, ended.content
    default.refresh_from_db()
    assert default.effective_to == date(2027, 1, 31)
    assert default.ended_by_id == admin_user.pk

    # The exception cannot be used for other families or HR plan-definition changes.
    with pytest.raises(svc.HrPlanBossOnly):
        svc.create_plan_default(
            actor=admin_user,
            department=department,
            role=roles.HR,
            configuration="OPERATIONS_KRA",
            effective_from=date(2027, 2, 1),
        )
    with pytest.raises(svc.HrPlanBossOnly):
        svc.require_family_authority(
            admin_user, "HR_KRA", action="edit_plan_definition"
        )


def test_api_returns_403_and_flags_the_own_month(  # noqa: F811 (shared fixture)
    month,
    hr,
    rahul_hr,
    client_for,
    ist,
):
    _, _, record = month
    own_client = client_for(rahul_hr)
    detail = own_client.get(f"{BASE}/months/{record.pk}/").json()
    assert detail["is_own_month"] is True and detail["employee_name"]
    assert client_for(hr).get(f"{BASE}/months/{record.pk}/").json()["is_own_month"] is False
    response = own_client.post(
        f"{BASE}/months/{record.pk}/submit/", {"version": _fresh(record).version}, format="json"
    )
    assert response.status_code == 403 and response.json()["code"] == "self_review_forbidden"
    assert MonthlyPerformance.objects.get(pk=record.pk).status == "CALCULATED"


def test_a_self_attempt_is_refused_before_any_input_check(  # noqa: F811 (shared fixture)
    month,
    hr,
    rahul_hr,
    ops,
):
    """Review finding: the self-review refusal (and its audit row) comes before validation, so a
    self-attempt with bad input is still refused and audited, never answered with a 400."""
    _, emp, record = month
    record = _fresh(record)
    comp = _component(record, "COMPLIANCE").component_id
    common = {"actor": rahul_hr, "performance": record, "version": record.version}
    for action, kwargs in (
        (review.mark_manual_na, {**common, "component_id": comp, "reason": "x"}),
        (
            review.enter_manual_score,
            {**common, "component_id": comp, "achievement_pct": "500", "reason": ""},
        ),
        (review.decide_gap, {**common, "occurrence_id": 1, "decision": "BAD", "reason": ""}),
        (
            review.record_leave,
            {
                "actor": rahul_hr,
                "employee": emp,
                "start_date": date(2026, 11, 5),
                "end_date": date(2026, 11, 1),
                "reason": "",
            },
        ),
    ):
        _refused(action, **kwargs)


def test_every_api_route_refuses_a_malformed_self_attempt_before_validating_it(
    month,  # noqa: F811 (shared fixture)
    hr,  # noqa: F811 (shared fixture)
    rahul_hr,
    ops,
    work,
    client_for,
    ist,
):
    """Review finding: the API views check self-review BEFORE validating the body, so even a
    malformed self-attempt gets 403 self_review_forbidden and one audit row, never a 400; another
    reviewer still gets the usual 400 for the same malformed body."""
    plan, emp, record = month
    leave = review.record_leave(
        actor=hr,
        employee=emp,
        start_date=date(2026, 11, 3),
        end_date=date(2026, 11, 4),
        reason="Approved by HR",
    )
    task = work.raise_task(emp, 2026, 11, 20, 10, 0, title="Own manual task")
    override = review.create_task_override(
        actor=hr, task=task, responsibility=_feed(), action="EXCLUDE", reason="Approved exception"
    )
    with time_machine.travel(ist(*OCT_8), tick=False):
        assignment = svc.create_override(
            actor=hr, employee=emp, version=plan, effective_from=date(2026, 12, 1), reason="By HR"
        )
    default = KPIPlanDefault.objects.get(department=_ops(), role__name=roles.EMPLOYEE)
    m = f"{BASE}/months/{record.pk}"
    routes = [  # (path, malformed body)
        (f"{BASE}/months/calculate/", {"employee": emp.pk}),
        (f"{m}/submit/", {}),
        (f"{m}/return/", {"version": "x"}),
        (f"{m}/finalize/", {}),
        (f"{m}/reopen/", {}),
        (f"{m}/kpis/{_kpi_id(record, 'ACCURACY')}/adjust/", {"points": "abc"}),
        (f"{m}/deductions/", {"rule": "abc"}),
        (f"{m}/deductions/1/reverse/", {}),
        (f"{m}/gap-decisions/", {"occurrence": "x"}),
        (
            f"{m}/components/{_component(record, 'COMPLIANCE').component_id}/manual-entry/",
            {"achievement_pct": "lots"},
        ),
        (f"{m}/components/{_component(record, 'COMPLIANCE').component_id}/mark-na/", {}),
        (f"{BASE}/approved-leave/", {"employee": emp.pk, "start_date": "bad"}),
        (f"{BASE}/approved-leave/{leave.pk}/cancel/", {}),
        (f"{BASE}/task-overrides/", {"task": task.pk}),
        (f"{BASE}/task-overrides/{override.pk}/remove/", {}),
        (f"{BASE}/assignments/", {"employee": emp.pk}),
        (f"{BASE}/assignments/{assignment.pk}/end/", {}),
        (f"{BASE}/plan-defaults/", {"department": _ops().pk, "role": roles.EMPLOYEE}),
        (f"{BASE}/plan-defaults/{default.pk}/end/", {}),
    ]
    own, other = client_for(rahul_hr), client_for(hr)
    for path, body in routes:
        before = AuditLog.objects.filter(action=REFUSED).count()
        response = own.post(path, body, format="json")
        assert response.status_code == 403, (path, response.status_code, response.content[:200])
        assert response.json()["code"] == "self_review_forbidden", path
        assert AuditLog.objects.filter(action=REFUSED).count() == before + 1, path
        assert other.post(path, body, format="json").status_code == 400, path  # unchanged
    assert _fresh(record).status == "CALCULATED"
