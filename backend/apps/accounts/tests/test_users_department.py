"""User Management departments (27 Oct 2026, with N4): an Admin creates a user together with its
employee record in any department (Insurance and Loan included), changes the department of a
linked user, and sees the persisted department in the user and profile endpoints. Department
access is derived from that persisted value only."""

import pytest

from apps.accounts import roles
from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.org.models import Department, Employee
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db
USERS = "/api/v1/users/"
PASSWORD = "Str0ng-and-l0ng-pass!"


def _dept(code):
    return Department.objects.get(code=code)


def _create(api, email, department, **extra):
    body = {
        "email": email,
        "first_name": "Isha",
        "last_name": "Rao",
        "roles": [roles.EMPLOYEE],
        "password": PASSWORD,
        "department": department,
        **extra,
    }
    return api.post(USERS, body, format="json")


def test_the_insurance_and_loan_departments_exist_for_assignment():
    names = dict(
        Department.objects.filter(code__in=["OPS", "INS", "LOAN", "HR"]).values_list("code", "name")
    )
    assert set(names) == {"OPS", "INS", "LOAN", "HR"}


@pytest.mark.parametrize("code", ["INS", "LOAN", "OPS"])
def test_admin_creates_a_user_in_a_department_and_it_is_persisted(code, admin_client):
    response = _create(admin_client, f"{code.lower()}.user@example.com", _dept(code).pk)
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["department"]["code"] == code and body["employee_id"]
    employee = Employee.objects.get(pk=body["employee_id"])
    assert employee.department.code == code and employee.user_id == body["id"]
    assert employee.full_name == "Isha Rao" and employee.email == f"{code.lower()}.user@example.com"
    assert admin_client.get(f"{USERS}{body['id']}/").json()["department"]["code"] == code
    assert AuditLog.objects.filter(action="employee.created", entity_id=str(employee.pk)).exists()


def test_create_without_a_department_keeps_the_old_behaviour(admin_client):
    response = admin_client.post(
        USERS, {"email": "plain@example.com", "roles": [], "password": PASSWORD}, format="json"
    )
    assert response.status_code == 201
    assert response.json()["department"] is None and response.json()["employee_id"] is None
    assert not Employee.objects.filter(email="plain@example.com").exists()


def test_create_is_all_or_nothing_when_the_employee_cannot_be_created(admin_client):
    EmployeeFactory(email="taken@example.com", department=_dept("OPS"))
    response = _create(admin_client, "taken@example.com", _dept("INS").pk)
    assert response.status_code in (400, 409)
    assert not User.objects.filter(email="taken@example.com").exists()  # rolled back


def test_create_needs_a_name_and_a_valid_department(admin_client):
    assert (
        _create(
            admin_client, "noname@example.com", _dept("INS").pk, first_name="", last_name=""
        ).status_code
        == 400
    )
    bad = _create(admin_client, "baddept@example.com", 999999)
    assert bad.status_code == 400 and "department" in bad.json()["fields"]
    assert not User.objects.filter(email__in=["noname@example.com", "baddept@example.com"])


def test_admin_moves_a_linked_user_between_insurance_and_loan(admin_client, make_user):
    user = make_user(roles.EMPLOYEE, email="mover@example.com")
    employee = EmployeeFactory(user=user, email="mover@example.com", department=_dept("INS"))
    response = admin_client.patch(
        f"{USERS}{user.pk}/", {"department": _dept("LOAN").pk}, format="json"
    )
    assert response.status_code == 200, response.content
    assert response.json()["department"]["code"] == "LOAN"
    employee.refresh_from_db()
    assert employee.department.code == "LOAN"
    assert AuditLog.objects.filter(action="employee.updated", entity_id=str(employee.pk)).exists()


def test_department_access_follows_the_persisted_department(admin_client, make_user, client_for):
    user = make_user(roles.EMPLOYEE, email="switch@example.com")
    EmployeeFactory(user=user, email="switch@example.com", department=_dept("INS"))
    me = client_for(user).get("/api/v1/auth/me/").json()
    assert me["department"]["code"] == "INS" and me["transaction_verify_buckets"] == ["INSURANCE"]
    admin_client.patch(f"{USERS}{user.pk}/", {"department": _dept("LOAN").pk}, format="json")
    me = client_for(user).get("/api/v1/auth/me/").json()
    assert me["department"]["code"] == "LOAN" and me["transaction_verify_buckets"] == ["LOAN"]


def test_nobody_changes_their_own_department(admin_user, admin_client):
    EmployeeFactory(user=admin_user, email=admin_user.email, department=_dept("HR"))
    response = admin_client.patch(
        f"{USERS}{admin_user.pk}/", {"department": _dept("OPS").pk}, format="json"
    )
    assert response.status_code == 403
    assert response.json()["code"] == "department_change_not_allowed"
    assert Employee.objects.get(user=admin_user).department.code == "HR"


def test_a_login_without_an_employee_record_is_explained(admin_client, make_user):
    user = make_user(roles.EMPLOYEE, email="unlinked@example.com")
    response = admin_client.patch(
        f"{USERS}{user.pk}/", {"department": _dept("INS").pk}, format="json"
    )
    assert response.status_code == 400 and response.json()["code"] == "no_employee_record"


def test_only_user_managers_reach_the_users_api(make_user, client_for):
    hr = client_for(make_user(roles.HR, email="hr-users@example.com"))
    assert _create(hr, "hr-made@example.com", _dept("INS").pk).status_code == 403
    assert not User.objects.filter(email="hr-made@example.com").exists()


def test_users_can_be_listed_by_department(admin_client, make_user):
    for code in ("INS", "LOAN"):
        user = make_user(roles.EMPLOYEE, email=f"list-{code.lower()}@example.com")
        EmployeeFactory(user=user, email=user.email, department=_dept(code))
    emails = [u["email"] for u in admin_client.get(f"{USERS}?department=INS").json()["results"]]
    assert emails == ["list-ins@example.com"]


def test_nobody_moves_reactivates_or_links_their_own_employee_record(make_user, client_for):
    """Independent review (27 Oct 2026): the Employees API must not bypass the self rule, since
    the department decides department-wide verifier powers."""
    hr = make_user(roles.HR, email="hr-self@example.com")
    own = EmployeeFactory(user=hr, email=hr.email, department=_dept("HR"))
    api = client_for(hr)
    moved = api.patch(
        f"/api/v1/employees/{own.pk}/",
        {"version": own.version, "department": _dept("OPS").pk},
        format="json",
    )
    assert moved.status_code == 403 and moved.json()["code"] == "own_record_change_not_allowed"
    assert Employee.objects.get(pk=own.pk).department.code == "HR"
    assert client_for(hr).get("/api/v1/auth/me/").json()["department_capabilities"] == []


def test_an_admin_cannot_link_their_own_login_to_an_employee_record(admin_user, admin_client):
    ops = EmployeeFactory(email=admin_user.email, department=_dept("OPS"))
    linked = admin_client.post(
        f"/api/v1/employees/{ops.pk}/link-login/",
        {"version": ops.version, "user": admin_user.pk},
        format="json",
    )
    assert linked.status_code == 403 and linked.json()["code"] == "own_record_change_not_allowed"
    assert Employee.objects.get(pk=ops.pk).user_id is None
