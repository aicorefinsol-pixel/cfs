"""The four access conditions, each tested on its own, at the rule and at every endpoint."""

import pytest
from django.contrib.auth.models import AnonymousUser, Group, Permission
from rest_framework.test import APIClient

from apps.accounts import roles
from apps.insurance.access import check_access, has_insurance_access, is_insurance_manager

pytestmark = pytest.mark.django_db

ENDPOINTS = [
    ("get", "/api/v1/insurance/options/"),
    ("get", "/api/v1/insurance/responsible-options/"),
    ("get", "/api/v1/insurance/prospects/"),
    ("post", "/api/v1/insurance/prospects/"),
    ("get", "/api/v1/insurance/prospects/{id}/"),
    ("patch", "/api/v1/insurance/prospects/{id}/"),
    ("get", "/api/v1/insurance/prospects/{id}/history/"),
]


def _call(client, method, path, prospect_id):
    return getattr(client, method)(path.format(id=prospect_id), {}, format="json")


def test_a_fully_qualified_user_meets_all_four_conditions(ins_user):
    result = check_access(ins_user)
    assert result.as_dict() == {
        "authenticated": True,
        "user_active": True,
        "employee_active": True,
        "has_insurance_role": True,
        "in_insurance_department": True,
        "granted": True,
    }


def test_condition_1_anonymous_is_refused():
    assert check_access(AnonymousUser()).granted is False
    assert check_access(None).granted is False


def test_condition_2_inactive_login_is_refused(make_member):
    user = make_member(user_active=False)
    result = check_access(user)
    assert result.user_active is False and result.granted is False


def test_condition_3a_no_employee_record_is_refused(make_member):
    user = make_member(with_employee=False)
    result = check_access(user)
    assert result.employee_active is False
    assert result.in_insurance_department is False
    assert result.granted is False


def test_condition_3b_inactive_employee_record_is_refused(make_member):
    user = make_member(employee_active=False)
    result = check_access(user)
    assert result.employee_active is False
    assert result.in_insurance_department is True
    assert result.granted is False


def test_condition_4a_without_the_insurance_role_is_refused(make_member):
    user = make_member(held=(roles.EMPLOYEE,))
    result = check_access(user)
    assert result.has_insurance_role is False
    assert result.in_insurance_department is True
    assert result.granted is False


def test_insurance_role_allows_active_employee_outside_ins_department(make_member, ops_department):
    user = make_member(department=ops_department)
    result = check_access(user)

    assert result.has_insurance_role is True
    assert result.in_insurance_department is False
    assert result.granted is True


def test_the_role_must_carry_the_permission(ins_user):
    group = Group.objects.get(name=roles.INSURANCE)
    group.permissions.clear()
    assert has_insurance_access(ins_user) is False


def test_a_permission_granted_outside_the_role_does_not_count(make_member):
    user = make_member(held=(roles.EMPLOYEE,))
    user.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="insurance",
            codename="access_prospects",
        )
    )
    assert user.has_perm("insurance.access_prospects")
    assert has_insurance_access(user) is False


@pytest.mark.parametrize("role", [roles.ADMIN, roles.HR])
@pytest.mark.parametrize("department_code", ["OPS", "INS"])
def test_admin_and_hr_without_the_insurance_role_are_refused(make_member, role, department_code):
    from apps.org.models import Department

    user = make_member(
        email=f"{role.lower()}@example.com",
        held=(role,),
        department=Department.objects.get(code=department_code),
    )
    assert has_insurance_access(user) is False


def test_admin_holding_the_insurance_role_in_ins_has_no_extra_but_no_less_access(
    make_member,
):
    user = make_member(
        email="admin.ins@example.com",
        held=(roles.ADMIN, roles.INSURANCE),
    )
    assert has_insurance_access(user) is True


# --- API: every endpoint ----------------------------------------------------------------------


@pytest.fixture
def prospect_id(make_prospect):
    return make_prospect()["id"]


@pytest.mark.parametrize(("method", "path"), ENDPOINTS)
def test_unauthenticated_requests_get_401(method, path, prospect_id):
    assert _call(APIClient(), method, path, prospect_id).status_code == 401


DENIED = {
    "no_role": {"held": (roles.EMPLOYEE,)},
    "no_employee": {"with_employee": False},
    "inactive_employee": {"employee_active": False},
    "admin_only": {"held": (roles.ADMIN,)},
    "hr_only": {"held": (roles.HR,)},
    "boss_only": {"held": (roles.BOSS,)},
    # The manager role is effective only together with the Insurance role.
    "manager_role_without_insurance": {"held": (roles.INSURANCE_MANAGER,)},
    "loan_only": {"held": (roles.LOAN,)},
}


@pytest.mark.parametrize("case", sorted(DENIED))
@pytest.mark.parametrize(("method", "path"), ENDPOINTS)
def test_signed_in_users_failing_a_condition_get_403(
    case, method, path, prospect_id, make_member, client_for
):
    from apps.org.models import Department

    kwargs = dict(DENIED[case])
    if "department" in kwargs:
        kwargs["department"] = Department.objects.get(code=kwargs["department"])

    user = make_member(email=f"denied.{case}@example.com", **kwargs)
    response = _call(client_for(user), method, path, prospect_id)

    assert response.status_code == 403, response.content
    assert response.json()["code"] == "permission_denied"


def test_an_inactive_login_cannot_even_hold_a_session(make_member, client_for, prospect_id):
    user = make_member(email="gone@example.com", user_active=False)
    assert client_for(user).get("/api/v1/insurance/prospects/").status_code == 401


def test_a_session_loses_access_as_soon_as_the_employee_is_deactivated(ins_client, ins_user):
    assert ins_client.get("/api/v1/insurance/prospects/").status_code == 200

    employee = ins_user.employee
    employee.is_active = False
    employee.save()

    assert ins_client.get("/api/v1/insurance/prospects/").status_code == 403


def test_access_endpoint_reports_the_conditions_of_the_caller_only(
    make_member, client_for, ops_department
):
    user = make_member(email="ops.person@example.com", department=ops_department)
    body = client_for(user).get("/api/v1/insurance/access/").json()

    assert body["granted"] is True
    assert body["in_insurance_department"] is False
    assert body["has_insurance_role"] is True
    assert APIClient().get("/api/v1/insurance/access/").status_code == 401


def test_me_reports_the_menu_flag(ins_client, admin_client):
    assert ins_client.get("/api/v1/auth/me/").json()["insurance_access"] is True
    assert admin_client.get("/api/v1/auth/me/").json()["insurance_access"] is False


# --- Boss, superuser, direct permission, the three roles (no feature flag) --------------------


def test_boss_and_superuser_never_count_even_with_an_active_employee(make_member):
    boss = make_member(email="boss.ins@example.com", held=(roles.BOSS,))
    assert has_insurance_access(boss) is False

    superuser = make_member(email="super.ins@example.com", held=())
    superuser.is_superuser = True
    superuser.is_staff = True
    superuser.save()
    assert superuser.has_perm("insurance.access_prospects")
    assert has_insurance_access(superuser) is False
    assert is_insurance_manager(superuser) is False


def test_a_superuser_gets_403_at_every_endpoint(make_member, client_for, prospect_id):
    superuser = make_member(email="super2.ins@example.com", held=())
    superuser.is_superuser = True
    superuser.save()
    client = client_for(superuser)
    for method, path in ENDPOINTS:
        assert _call(client, method, path, prospect_id).status_code == 403, path


def test_a_directly_granted_manager_permission_does_not_make_a_manager(make_member):
    user = make_member(email="direct.mgr@example.com")
    user.user_permissions.add(
        Permission.objects.get(content_type__app_label="insurance", codename="manage_renewals")
    )
    assert user.has_perm("insurance.manage_renewals")
    assert has_insurance_access(user) is True
    assert is_insurance_manager(user) is False


def test_the_three_roles_and_what_each_one_gives(make_member):
    plain = make_member(email="role.ins@example.com")
    manager = make_member(
        email="role.mgr@example.com",
        held=(roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER),
    )
    manager_only = make_member(
        email="role.mgr.only@example.com", held=(roles.EMPLOYEE, roles.INSURANCE_MANAGER)
    )
    loan = make_member(email="role.loan@example.com", held=(roles.EMPLOYEE, roles.LOAN))

    assert (has_insurance_access(plain), is_insurance_manager(plain)) == (True, False)
    assert (has_insurance_access(manager), is_insurance_manager(manager)) == (True, True)
    # Insurance Manager alone adds nothing: it needs the Insurance role beside it.
    assert (has_insurance_access(manager_only), is_insurance_manager(manager_only)) == (
        False,
        False,
    )
    # Loan is a separate module role: no Insurance entrance, no manager rights.
    assert (has_insurance_access(loan), is_insurance_manager(loan)) == (False, False)


def test_the_manager_flag_is_reported_by_the_access_endpoint(
    ins_client, manager_client, client_for, make_member
):
    assert ins_client.get("/api/v1/insurance/access/").json()["renewal_manager"] is False
    assert manager_client.get("/api/v1/insurance/access/").json()["renewal_manager"] is True
    manager_only = make_member(
        email="mgr.only2@example.com", held=(roles.EMPLOYEE, roles.INSURANCE_MANAGER)
    )
    body = client_for(manager_only).get("/api/v1/insurance/access/").json()
    assert body["granted"] is False and body["renewal_manager"] is False


def test_a_session_loses_manager_rights_when_the_employee_is_deactivated(
    manager_client, ins_manager
):
    assert manager_client.get("/api/v1/insurance/unassigned-clients/").status_code == 200
    employee = ins_manager.employee
    employee.is_active = False
    employee.save()
    assert manager_client.get("/api/v1/insurance/unassigned-clients/").status_code == 403


def test_manager_only_endpoints_refuse_ordinary_insurance_users(ins_client, manager_client):
    assert ins_client.get("/api/v1/insurance/unassigned-clients/").status_code == 403
    assert (
        ins_client.post(
            "/api/v1/insurance/clients/1/assign/",
            {"version": 1, "responsible_employee": 1},
            format="json",
        ).status_code
        == 403
    )
    assert manager_client.get("/api/v1/insurance/unassigned-clients/").status_code == 200


def test_the_insurance_menu_flag_on_me_follows_the_role_not_the_manager_role(
    make_member, client_for
):
    manager_only = make_member(
        email="mgr.only3@example.com", held=(roles.EMPLOYEE, roles.INSURANCE_MANAGER)
    )
    loan = make_member(email="loan.menu@example.com", held=(roles.EMPLOYEE, roles.LOAN))
    assert client_for(manager_only).get("/api/v1/auth/me/").json()["insurance_access"] is False
    assert client_for(loan).get("/api/v1/auth/me/").json()["insurance_access"] is False
