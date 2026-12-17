"""Batch 1 (11 Oct 2026): an Admin can change a user's email (the login identifier) through the
existing Edit User API. Normalised (trimmed, lower case); a duplicate in any letter case is a 409;
the linked Employee's email follows in the same transaction (rule Q3); old and new values are
audited; the protected system account is refused; nothing else about the user changes."""

from unittest import mock

import pytest

from apps.accounts import roles
from apps.accounts import services as account_services
from apps.accounts.models import User
from apps.accounts.tests.factories import DEFAULT_PASSWORD
from apps.audit import actions
from apps.audit.models import AuditLog
from apps.audit.tests.bootstrap_events import application_rows
from apps.org.models import Employee
from apps.org.tests.factories import EmployeeFactory
from apps.recurring.generator import SCHEDULER_EMAIL

USERS = "/api/v1/users/"
LOGIN = "/api/v1/auth/login/"
pytestmark = pytest.mark.django_db


def _patch(client, user, **body):
    return client.patch(f"{USERS}{user.pk}/", body, format="json")


@pytest.fixture
def ravi(make_user):
    return make_user(
        roles.EMPLOYEE,
        roles.OPERATIONS_MANAGER,
        email="ravi@example.com",
        first_name="Ravi",
        last_name="Sharma",
    )


@pytest.fixture
def ravi_employee(ravi):
    return EmployeeFactory(user=ravi, email=ravi.email, full_name="Ravi Sharma")


def test_admin_changes_email_normalised_and_audited(admin_client, admin_user, ravi):
    response = _patch(admin_client, ravi, email="  Ravi.Sharma@Example.COM ")
    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "ravi.sharma@example.com"
    # Nothing else changes as a side effect.
    assert (body["first_name"], body["last_name"], body["roles"], body["is_active"]) == (
        "Ravi",
        "Sharma",
        ["Employee", "Operations Manager"],
        True,
    )
    ravi.refresh_from_db()
    assert ravi.email == "ravi.sharma@example.com"
    row = AuditLog.objects.get(action=actions.USER_UPDATED)
    assert row.actor_user == admin_user and row.entity_id == str(ravi.pk)
    assert row.old_value == {"email": "ravi@example.com"}
    assert row.new_value == {"email": "ravi.sharma@example.com"}
    assert not AuditLog.objects.filter(action=actions.USER_ROLE_CHANGED).exists()


def test_login_uses_the_new_email_and_an_existing_session_survives(
    admin_client, api_client, client_for, ravi
):
    signed_in = client_for(ravi)
    assert signed_in.get("/api/v1/auth/me/").status_code == 200
    assert _patch(admin_client, ravi, email="ravi.new@example.com").status_code == 200
    assert signed_in.get("/api/v1/auth/me/").json()["email"] == "ravi.new@example.com"
    old = api_client.post(LOGIN, {"email": "ravi@example.com", "password": DEFAULT_PASSWORD})
    assert old.status_code in (400, 401)
    new = api_client.post(LOGIN, {"email": "RAVI.NEW@example.com", "password": DEFAULT_PASSWORD})
    assert new.status_code == 200


def test_combined_change_writes_one_user_updated_row(admin_client, ravi):
    response = _patch(admin_client, ravi, email="ravi2@example.com", first_name="Ravindra")
    assert response.status_code == 200
    row = AuditLog.objects.get(action=actions.USER_UPDATED)
    assert row.old_value == {"email": "ravi@example.com", "first_name": "Ravi"}
    assert row.new_value == {"email": "ravi2@example.com", "first_name": "Ravindra"}


@pytest.mark.parametrize("same", ["ravi@example.com", " RAVI@Example.com "])
def test_unchanged_email_writes_nothing(admin_client, ravi, same):
    response = _patch(admin_client, ravi, email=same)
    assert response.status_code == 200 and response.json()["email"] == "ravi@example.com"
    assert application_rows().count() == 0


@pytest.mark.parametrize("taken", ["hr.one@example.com", "HR.One@EXAMPLE.com"])
def test_duplicate_user_email_in_any_case_is_a_409(admin_client, make_user, ravi, taken):
    make_user(email="hr.one@example.com")
    response = _patch(admin_client, ravi, email=taken, first_name="Changed")
    assert response.status_code == 409
    assert response.json()["code"] == "email_taken"
    assert response.json()["fields"]["email"] == ["A user with this email already exists."]
    ravi.refresh_from_db()
    assert (ravi.email, ravi.first_name) == ("ravi@example.com", "Ravi")  # nothing applied
    assert application_rows().count() == 0


def test_duplicate_employee_email_is_a_409_and_nothing_changes(admin_client, ravi, ravi_employee):
    other = EmployeeFactory(email="someone.else@example.com")  # no login of its own
    response = _patch(admin_client, ravi, email="Someone.Else@example.com")
    assert response.status_code == 409
    assert response.json()["code"] == "email_taken"
    assert "email" in response.json()["fields"]
    ravi.refresh_from_db()
    ravi_employee.refresh_from_db()
    other.refresh_from_db()
    assert ravi.email == ravi_employee.email == "ravi@example.com"
    assert other.email == "someone.else@example.com"
    assert application_rows().count() == 0


def test_the_linked_employee_follows_in_the_same_transaction(
    admin_client, admin_user, ravi, ravi_employee
):
    version, department_id = ravi_employee.version, ravi_employee.department_id
    assert _patch(admin_client, ravi, email="ravi.s@example.com").status_code == 200
    ravi_employee.refresh_from_db()
    assert ravi_employee.email == "ravi.s@example.com"
    assert ravi_employee.version == version + 1
    assert (ravi_employee.department_id, ravi_employee.full_name, ravi_employee.user_id) == (
        department_id,
        "Ravi Sharma",
        ravi.pk,
    )
    row = AuditLog.objects.get(action="employee.updated")
    assert row.actor_user == admin_user and row.entity_id == str(ravi_employee.pk)
    assert (row.old_value, row.new_value) == (
        {"email": "ravi@example.com"},
        {"email": "ravi.s@example.com"},
    )
    assert row.context["department_id"] == ravi_employee.department_id
    # Rule Q3 still holds, so the employee record stays editable through its own API.
    assert Employee.objects.get(pk=ravi_employee.pk).email == User.objects.get(pk=ravi.pk).email


def test_a_user_without_an_employee_record_changes_alone(admin_client, ravi):
    unrelated = EmployeeFactory(email="unrelated@example.com")
    assert _patch(admin_client, ravi, email="ravi.solo@example.com").status_code == 200
    unrelated.refresh_from_db()
    assert unrelated.email == "unrelated@example.com"
    assert not AuditLog.objects.filter(action="employee.updated").exists()


def test_a_failure_after_the_employee_write_rolls_everything_back(
    admin_client, ravi, ravi_employee
):
    with mock.patch.object(account_services, "record", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError):
            account_services.update_user(actor=ravi, user=ravi, email="rolled.back@example.com")
    ravi.refresh_from_db()
    ravi_employee.refresh_from_db()
    assert ravi.email == ravi_employee.email == "ravi@example.com"
    assert ravi_employee.version == 1
    assert application_rows().count() == 0


def test_the_system_account_email_is_protected(admin_client):
    scheduler = User.objects.get(email=SCHEDULER_EMAIL)
    response = _patch(admin_client, scheduler, email="scheduler@example.com")
    assert response.status_code == 400
    assert response.json()["code"] == "protected_account"
    assert "email" in response.json()["fields"]
    scheduler.refresh_from_db()
    assert scheduler.email == SCHEDULER_EMAIL
    assert application_rows().count() == 0


@pytest.mark.parametrize("bad", ["", "   ", "not-an-email", "a@"])
def test_blank_or_invalid_email_is_a_400(admin_client, ravi, bad):
    response = _patch(admin_client, ravi, email=bad)
    assert response.status_code == 400 and "email" in response.json()["fields"]
    ravi.refresh_from_db()
    assert ravi.email == "ravi@example.com"


@pytest.mark.parametrize("role", [roles.HR, roles.OPERATIONS_MANAGER, roles.EMPLOYEE])
def test_only_admin_may_change_email(client_for, make_user, ravi, role):
    response = _patch(client_for(make_user(role)), ravi, email="hacked@example.com")
    assert response.status_code == 403
    ravi.refresh_from_db()
    assert ravi.email == "ravi@example.com"


def test_a_user_cannot_change_their_own_email_without_admin(client_for, ravi):
    response = _patch(client_for(ravi), ravi, email="self@example.com")
    assert response.status_code == 403


def test_a_linked_employee_that_already_has_the_new_email_is_left_alone(admin_client, ravi):
    """Legacy data: the linked employee already carries the new address (Q3 was out of step).
    The login catches up; the employee is not rewritten and gets no audit row."""
    employee = EmployeeFactory(user=ravi, email="ravi.sharma@example.com")
    assert _patch(admin_client, ravi, email="ravi.sharma@example.com").status_code == 200
    employee.refresh_from_db()
    assert employee.version == 1 and employee.email == "ravi.sharma@example.com"
    assert not AuditLog.objects.filter(action="employee.updated").exists()
    assert AuditLog.objects.get(action=actions.USER_UPDATED).new_value == {
        "email": "ravi.sharma@example.com"
    }


def test_a_race_on_the_same_email_is_a_409_and_rolls_back(
    admin_client, make_user, ravi, ravi_employee
):
    """Another request takes the address between the duplicate check and the save: the database
    constraint refuses it, the answer is the same 409, and the employee change is rolled back."""
    make_user(email="taken.later@example.com")
    unchecked = mock.MagicMock()
    unchecked.exclude.return_value.exists.return_value = False  # the check "misses" the rival
    with mock.patch.object(User.objects, "filter", return_value=unchecked):
        response = _patch(admin_client, ravi, email="taken.later@example.com")
    assert response.status_code == 409 and response.json()["code"] == "email_taken"
    ravi.refresh_from_db()
    ravi_employee.refresh_from_db()
    assert ravi.email == ravi_employee.email == "ravi@example.com"
    assert ravi_employee.version == 1
    assert application_rows().count() == 0
