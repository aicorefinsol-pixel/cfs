"""Dec 2026: Login History. Real logins through the real endpoint are recorded (successful,
failed and
sign-out) and then read back through the permissioned Login History API."""

from datetime import datetime

import pytest
import time_machine
from rest_framework.test import APIClient

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.audit.services import record
from apps.core.timeutils import IST

pytestmark = pytest.mark.django_db
LOGIN = "/api/v1/auth/login/"
LOGOUT = "/api/v1/auth/logout/"
HISTORY = "/api/v1/login-history/"


def _rows(response):
    assert response.status_code == 200, response.content
    return response.json()["results"]


@pytest.fixture
def staffer(make_user):
    return make_user(roles.EMPLOYEE, email="priya@example.com")


def test_a_successful_login_a_failed_login_and_a_sign_out_are_recorded_and_visible(
    admin_client, staffer, password
):
    anon = APIClient()
    assert (
        anon.post(LOGIN, {"email": "priya@example.com", "password": "wrong-password"}).status_code
        == 400
    )
    assert (
        anon.post(LOGIN, {"email": "nobody@example.com", "password": "wrong-password"}).status_code
        == 400
    )
    assert anon.post(LOGIN, {"email": "priya@example.com", "password": password}).status_code == 200
    assert anon.post(LOGOUT).status_code == 204

    rows = _rows(admin_client.get(HISTORY))
    by_outcome = {}
    for row in rows:
        by_outcome.setdefault(row["outcome"], []).append(row)
    assert len(by_outcome["SUCCESS"]) == 1 and len(by_outcome["FAILED"]) == 2
    assert len(by_outcome["SIGN_OUT"]) == 1
    success = by_outcome["SUCCESS"][0]
    assert success["email"] == "priya@example.com" and success["user_id"] == staffer.pk
    assert success["occurred_at"]
    failed_emails = {row["email"] for row in by_outcome["FAILED"]}
    assert failed_emails == {"priya@example.com", "nobody@example.com"}
    # the unknown email has no account behind it
    unknown = next(r for r in by_outcome["FAILED"] if r["email"] == "nobody@example.com")
    assert unknown["user_id"] is None
    # the events really are persisted in the database, not only in the response
    assert AuditLog.objects.filter(action="auth.login", entity_id=str(staffer.pk)).count() == 1
    assert AuditLog.objects.filter(action="auth.login_failed").count() == 2
    assert AuditLog.objects.filter(action="auth.logout").count() == 1


def test_no_password_or_session_secret_is_ever_returned(admin_client, staffer, password):
    APIClient().post(LOGIN, {"email": "priya@example.com", "password": "Sup3r-secret-attempt"})
    APIClient().post(LOGIN, {"email": "priya@example.com", "password": password})
    text = admin_client.get(HISTORY).content.decode()
    assert "Sup3r-secret-attempt" not in text and password not in text
    for row in _rows(admin_client.get(HISTORY)):
        assert set(row) == {"id", "occurred_at", "outcome", "email", "user_id", "ip", "user_agent"}


def test_filters_by_outcome_email_and_ist_day(admin_client, staffer, password):
    with time_machine.travel(datetime(2026, 12, 10, 23, 30, tzinfo=IST), tick=False):
        APIClient().post(LOGIN, {"email": "priya@example.com", "password": password})
    with time_machine.travel(datetime(2026, 12, 11, 0, 30, tzinfo=IST), tick=False):
        APIClient().post(LOGIN, {"email": "priya@example.com", "password": "bad-password-1"})
    only_failed = _rows(admin_client.get(HISTORY, {"outcome": "failed"}))
    assert [r["outcome"] for r in only_failed] == ["FAILED"]
    assert len(_rows(admin_client.get(HISTORY, {"email": "PRIYA"}))) == 2
    assert _rows(admin_client.get(HISTORY, {"email": "someone-else"})) == []
    # IST day boundaries: the 23:30 login belongs to 10 Dec, the 00:30 failure to 11 Dec
    day10 = _rows(
        admin_client.get(HISTORY, {"from": "2026-12-10", "to": "2026-12-10", "email": "priya"})
    )
    assert [r["outcome"] for r in day10] == ["SUCCESS"]
    day11 = _rows(
        admin_client.get(HISTORY, {"from": "2026-12-11", "to": "2026-12-11", "email": "priya"})
    )
    assert [r["outcome"] for r in day11] == ["FAILED"]
    assert admin_client.get(HISTORY, {"outcome": "nonsense"}).status_code == 400
    assert admin_client.get(HISTORY, {"from": "not-a-date"}).status_code == 400


def test_the_list_is_paged_newest_first(admin_client, staffer):
    # (the login endpoint is throttled, so the 30 rows are written the way a login writes them)
    for _ in range(30):
        record(action="auth.login", entity_type="user", entity_id=staffer.pk, actor=staffer)
    first = admin_client.get(HISTORY).json()
    assert first["count"] >= 30 and len(first["results"]) == 25 and first["next"]
    stamps = [r["occurred_at"] for r in first["results"]]
    assert stamps == sorted(stamps, reverse=True)
    second = admin_client.get(HISTORY, {"page": 2}).json()
    assert {r["id"] for r in first["results"]}.isdisjoint({r["id"] for r in second["results"]})


@pytest.mark.parametrize(
    "role", [roles.EMPLOYEE, roles.OPERATIONS_MANAGER, roles.RELATIONSHIP_MANAGER]
)
def test_roles_without_audit_access_are_refused(role, client_for, make_user):
    assert client_for(make_user(role)).get(HISTORY).status_code == 403


def test_anonymous_is_refused(api_client):
    assert api_client.get(HISTORY).status_code in (401, 403)


def test_hr_and_admin_may_read_and_the_endpoint_is_read_only(client_for, make_user, admin_client):
    hr = client_for(make_user(roles.HR))
    assert hr.get(HISTORY).status_code == 200
    assert admin_client.post(HISTORY, {}, format="json").status_code == 405
