"""Direct unit tests of the Insurance access guards (apps/insurance/guards.py).

Only check_role_change is wired into the accounts service; the other checks are a documented,
unwired contract. Each is exercised as a unit against real users, employees and departments.
"""

import pytest
from django.contrib.auth.models import AnonymousUser

from apps.accounts import roles, services
from apps.accounts.services import BossAuthorityRequired
from apps.audit.models import AuditLog
from apps.insurance import guards
from apps.insurance.errors import InsuranceGrantAuthorityRequired, SelfInsuranceChangeRefused
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin(make_user):
    return make_user(roles.ADMIN, email="cov.admin@example.com")


@pytest.fixture
def hr_user(make_user):
    return make_user(roles.HR, email="cov.hr@example.com")


@pytest.fixture
def boss(make_user):
    return make_user(roles.BOSS, email="cov.boss@example.com")


@pytest.fixture
def plain(make_user):
    return make_user(roles.EMPLOYEE, email="cov.plain@example.com")


@pytest.fixture
def other_department(db):
    return Department.objects.create(code="ZCOV", name="Coverage Dept")


def _raises_refusal(call, **kwargs):
    with pytest.raises(SelfInsuranceChangeRefused) as caught:
        call(**kwargs)
    return caught.value


def _raises_authority(call, **kwargs):
    with pytest.raises(InsuranceGrantAuthorityRequired) as caught:
        call(**kwargs)
    return caught.value


# --- refuse / authority helpers ---------------------------------------------------------------


def test_refuse_raises_403_error_carrying_audit_details(admin):
    error = _raises_refusal(
        guards.refuse, actor=admin, entity_type="user", entity_id=7, attempted="x"
    )

    assert error.status_code == 403
    assert error.code == "self_insurance_change_refused"
    assert error.audit_details == {
        "action": guards.REFUSED_ACTION,
        "entity_type": "user",
        "entity_id": 7,
        "actor": admin,
        "new": {"attempted": "x", "refused": True},
    }


def test_grant_authority_is_held_only_by_user_management_permission(admin, hr_user, boss, plain):
    assert guards._has_grant_authority(admin) is True
    # HR and Boss hold no accounts.manage_users: Boss "adds no user-management power".
    assert not guards._has_grant_authority(hr_user)
    assert not guards._has_grant_authority(boss)
    assert not guards._has_grant_authority(plain)
    assert not guards._has_grant_authority(None)
    assert not guards._has_grant_authority(AnonymousUser())


def test_require_grant_authority_passes_for_admin_and_carries_details_otherwise(admin, hr_user):
    guards._require_grant_authority(actor=admin, target_id=1, attempted="a")

    error = _raises_authority(
        guards._require_grant_authority, actor=hr_user, target_id=5, attempted="grant"
    )
    assert error.status_code == 403
    assert error.code == "insurance_grant_authority_required"
    assert error.audit_details["action"] == guards.AUTHORITY_REFUSED_ACTION
    assert error.audit_details["entity_type"] == "user"
    assert error.audit_details["entity_id"] == 5
    assert error.audit_details["actor"] == hr_user
    assert error.audit_details["new"] == {"attempted": "grant", "refused": True}


def test_require_grant_authority_labels_a_new_user_target(hr_user):
    error = _raises_authority(
        guards._require_grant_authority, actor=hr_user, target_id=None, attempted="create"
    )
    assert error.audit_details["entity_id"] == "new"


def test_holds_insurance_role(make_user):
    assert guards.holds_insurance_role(None) is False
    assert not guards.holds_insurance_role(make_user(roles.EMPLOYEE, email="no.ins@example.com"))
    assert guards.holds_insurance_role(make_user(roles.INSURANCE, email="has.ins@example.com"))


@pytest.mark.parametrize("actor_kind", ["none", "anonymous", "other", "self"])
def test_is_self(plain, make_user, actor_kind):
    actor = {
        "none": None,
        "anonymous": AnonymousUser(),
        "other": make_user(roles.EMPLOYEE, email="cov.other@example.com"),
        "self": plain,
    }[actor_kind]

    assert guards._is_self(actor, plain.pk) is (actor_kind == "self")


def test_is_self_is_false_without_a_target_id(plain):
    assert guards._is_self(plain, None) is False


# --- check_new_user_roles ---------------------------------------------------------------------


@pytest.mark.parametrize("new_roles", [None, [], [roles.EMPLOYEE], [roles.INSURANCE_MANAGER]])
def test_new_user_without_the_insurance_role_needs_no_authority(hr_user, new_roles):
    guards.check_new_user_roles(actor=hr_user, new_roles=new_roles)
    guards.check_new_user_roles(actor=None, new_roles=new_roles, email="a@example.com")


def test_new_insurance_user_refused_without_user_management_permission(hr_user):
    error = _raises_authority(
        guards.check_new_user_roles,
        actor=hr_user,
        new_roles=[roles.EMPLOYEE, roles.INSURANCE],
    )

    assert error.audit_details["entity_id"] == "new"
    assert error.audit_details["new"]["attempted"] == "create_insurance_user"


def test_new_insurance_user_refused_for_a_missing_actor():
    _raises_authority(guards.check_new_user_roles, actor=None, new_roles=[roles.INSURANCE])


def test_new_insurance_user_refused_for_boss_alone(boss):
    _raises_authority(guards.check_new_user_roles, actor=boss, new_roles=[roles.INSURANCE])


def test_new_insurance_user_permitted_for_admin(admin):
    guards.check_new_user_roles(actor=admin, new_roles=[roles.INSURANCE])


# --- check_password_reset ---------------------------------------------------------------------


def test_password_reset_of_a_non_insurance_user_needs_no_authority(hr_user, plain):
    guards.check_password_reset(actor=hr_user, user=plain)


def test_password_reset_of_an_insurance_user_refused_without_authority(hr_user, make_user):
    target = make_user(roles.INSURANCE, email="cov.ins.target@example.com")

    error = _raises_authority(guards.check_password_reset, actor=hr_user, user=target)

    assert error.audit_details["entity_id"] == target.pk
    assert error.audit_details["new"]["attempted"] == "reset_insurance_user_password"


def test_password_reset_of_an_insurance_user_permitted_for_admin(admin, make_user):
    target = make_user(roles.INSURANCE, email="cov.ins.target2@example.com")

    guards.check_password_reset(actor=admin, user=target)


# --- check_role_change ------------------------------------------------------------------------


def test_role_change_without_a_role_list_is_ignored(admin):
    guards.check_role_change(actor=admin, user=admin, new_roles=None)


@pytest.mark.parametrize("held", [False, True])
def test_nobody_toggles_their_own_insurance_manager_role(make_user, held):
    held_roles = [roles.ADMIN] + ([roles.INSURANCE_MANAGER] if held else [])
    me = make_user(*held_roles, email="cov.self.mgr@example.com")
    new_roles = [roles.ADMIN] + ([] if held else [roles.INSURANCE_MANAGER])

    error = _raises_refusal(guards.check_role_change, actor=me, user=me, new_roles=new_roles)

    assert error.audit_details["new"]["attempted"] == "own_insurance_manager_role"
    assert error.audit_details["entity_id"] == me.pk


def test_admin_may_change_another_users_insurance_manager_role(admin, make_user):
    target = make_user(roles.EMPLOYEE, email="cov.target.mgr@example.com")

    guards.check_role_change(
        actor=admin, user=target, new_roles=[roles.EMPLOYEE, roles.INSURANCE_MANAGER]
    )


def test_self_change_that_keeps_both_insurance_roles_is_allowed(make_user):
    me = make_user(
        roles.ADMIN, roles.INSURANCE, roles.INSURANCE_MANAGER, email="cov.keep@example.com"
    )

    guards.check_role_change(
        actor=me,
        user=me,
        new_roles=[roles.ADMIN, roles.INSURANCE, roles.INSURANCE_MANAGER],
    )


@pytest.mark.parametrize("held", [False, True])
def test_nobody_toggles_their_own_insurance_role(make_user, held):
    held_roles = [roles.ADMIN] + ([roles.INSURANCE] if held else [])
    me = make_user(*held_roles, email="cov.self.ins@example.com")
    new_roles = [roles.ADMIN] + ([] if held else [roles.INSURANCE])

    error = _raises_refusal(guards.check_role_change, actor=me, user=me, new_roles=new_roles)

    assert error.audit_details["new"]["attempted"] == "own_insurance_role"


def test_granting_insurance_to_another_user_needs_authority(hr_user, plain):
    error = _raises_authority(
        guards.check_role_change,
        actor=hr_user,
        user=plain,
        new_roles=[roles.EMPLOYEE, roles.INSURANCE],
    )

    assert error.audit_details["entity_id"] == plain.pk
    assert error.audit_details["new"]["attempted"] == "grant_insurance_role"


def test_granting_insurance_with_no_actor_is_refused(plain):
    _raises_authority(guards.check_role_change, actor=None, user=plain, new_roles=[roles.INSURANCE])


def test_admin_may_grant_insurance_to_another_user(admin, plain):
    guards.check_role_change(actor=admin, user=plain, new_roles=[roles.EMPLOYEE, roles.INSURANCE])


def test_removing_insurance_from_another_user_is_not_an_escalation(hr_user, make_user):
    target = make_user(roles.EMPLOYEE, roles.INSURANCE, email="cov.rm.ins@example.com")

    guards.check_role_change(actor=hr_user, user=target, new_roles=[roles.EMPLOYEE])


# --- check_employee_change --------------------------------------------------------------------


def _employee_for(user, department, *, is_active=True):
    return EmployeeFactory(user=user, email=user.email, department=department, is_active=is_active)


def test_employee_change_by_someone_else_is_ignored(admin, plain, ins_department):
    employee = _employee_for(plain, ins_department)

    guards.check_employee_change(
        actor=admin, employee=employee, changes={"department": employee.department}
    )


def test_employee_change_for_an_unlinked_employee_is_ignored(admin, ops_department):
    employee = EmployeeFactory(user=None, department=ops_department)

    guards.check_employee_change(actor=admin, employee=employee, changes={"is_active": True})


@pytest.mark.parametrize("direction", ["into", "out_of"])
def test_nobody_moves_their_own_employee_record_into_or_out_of_insurance(
    plain, ins_department, other_department, direction
):
    start, target = (
        (other_department, ins_department)
        if direction == "into"
        else (ins_department, other_department)
    )
    employee = _employee_for(plain, start)

    error = _raises_refusal(
        guards.check_employee_change,
        actor=plain,
        employee=employee,
        changes={"department": target},
    )

    assert error.audit_details["entity_type"] == "employee"
    assert error.audit_details["entity_id"] == employee.pk
    assert error.audit_details["new"]["attempted"] == "own_department_insurance"


def test_own_move_between_two_non_insurance_departments_is_allowed(
    plain, ops_department, other_department
):
    employee = _employee_for(plain, ops_department)

    guards.check_employee_change(
        actor=plain, employee=employee, changes={"department": other_department}
    )


def test_own_change_that_keeps_the_department_or_omits_it_is_allowed(plain, ins_department):
    employee = _employee_for(plain, ins_department)

    guards.check_employee_change(
        actor=plain, employee=employee, changes={"department": ins_department}
    )
    guards.check_employee_change(actor=plain, employee=employee, changes={})


def test_nobody_reactivates_their_own_insurance_employee_record(plain, ins_department):
    employee = _employee_for(plain, ins_department, is_active=False)

    error = _raises_refusal(
        guards.check_employee_change,
        actor=plain,
        employee=employee,
        changes={"is_active": True},
    )

    assert error.audit_details["new"]["attempted"] == "own_reactivation_insurance"


def test_own_reactivation_is_allowed_outside_insurance_or_when_already_active(
    make_user, ins_department, ops_department
):
    outside = make_user(roles.EMPLOYEE, email="cov.react.out@example.com")
    outside_employee = _employee_for(outside, ops_department, is_active=False)
    guards.check_employee_change(
        actor=outside, employee=outside_employee, changes={"is_active": True}
    )

    inside = make_user(roles.EMPLOYEE, email="cov.react.in@example.com")
    inside_employee = _employee_for(inside, ins_department, is_active=True)
    guards.check_employee_change(
        actor=inside, employee=inside_employee, changes={"is_active": True}
    )


# --- check_login_link -------------------------------------------------------------------------


def test_linking_someone_elses_login_is_not_a_self_change(admin, plain, ins_department):
    employee = EmployeeFactory(user=None, department=ins_department)

    guards.check_login_link(actor=admin, employee=employee, user=plain)


def test_nobody_links_their_own_login_to_an_insurance_employee(plain, ins_department):
    employee = EmployeeFactory(user=None, department=ins_department)

    error = _raises_refusal(guards.check_login_link, actor=plain, employee=employee, user=plain)

    assert error.audit_details["entity_type"] == "employee"
    assert error.audit_details["entity_id"] == employee.pk
    assert error.audit_details["new"]["attempted"] == "own_login_link_insurance"


def test_linking_own_login_to_a_non_insurance_employee_is_allowed(plain, ops_department):
    employee = EmployeeFactory(user=None, department=ops_department)

    guards.check_login_link(actor=plain, employee=employee, user=plain)


# --- the wired path: accounts.services.update_user --------------------------------------------


def test_update_user_audits_a_refused_own_insurance_manager_change(admin):
    with pytest.raises(SelfInsuranceChangeRefused):
        services.update_user(actor=admin, user=admin, roles=[roles.ADMIN, roles.INSURANCE_MANAGER])

    row = AuditLog.objects.get(action=guards.REFUSED_ACTION)
    assert row.actor_user == admin
    assert row.entity_id == str(admin.pk)
    assert row.new_value == {"attempted": "own_insurance_manager_role", "refused": True}
    assert roles.INSURANCE_MANAGER not in admin.role_names


def test_update_user_lets_an_admin_change_another_users_insurance_roles(admin, plain):
    services.update_user(
        actor=admin,
        user=plain,
        roles=[roles.EMPLOYEE, roles.INSURANCE],
    )

    assert roles.INSURANCE in plain.role_names
    # Insurance Manager is no longer granted here: only an executed role-grant request does it
    # (accounts.role_grants; the direct grant is refused as a validation error).
    from apps.core.errors import FieldValidationError

    with pytest.raises(FieldValidationError):
        services.update_user(
            actor=admin,
            user=plain,
            roles=[roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER],
        )
    assert roles.INSURANCE_MANAGER not in plain.role_names
    assert not AuditLog.objects.filter(action=guards.REFUSED_ACTION).exists()
    assert not AuditLog.objects.filter(action=guards.AUTHORITY_REFUSED_ACTION).exists()


def test_insurance_guards_do_not_widen_the_boss_admin_separation(admin, plain):
    """Admin still cannot grant Boss; the Insurance guard neither replaces nor bypasses it."""
    with pytest.raises(BossAuthorityRequired):
        services.update_user(actor=admin, user=plain, roles=[roles.EMPLOYEE, roles.BOSS])

    assert roles.BOSS not in plain.role_names
    assert AuditLog.objects.filter(action="user.boss_authority_refused").exists()
    assert not AuditLog.objects.filter(action=guards.REFUSED_ACTION).exists()
