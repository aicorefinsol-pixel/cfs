"""Read-only, own-current-responsibility access for the Digital Marketing Executive and the
Relationship Manager (both held on top of Employee). Nothing here may widen HR, Admin,
Operations Manager or plain Employee behaviour."""

from datetime import date, datetime

import pytest
import time_machine
from django.contrib.auth.models import Group

from apps.accounts import roles
from apps.core.timeutils import IST
from apps.org.tests.factories import EmployeeFactory
from apps.recurring import perms, selectors
from apps.recurring.models import RecurringSchedule, Responsibility, ResponsibilityOwner

pytestmark = pytest.mark.django_db
RESP = "/api/v1/responsibilities/"
SCHED = "/api/v1/recurring-schedules/"
OCC = "/api/v1/schedule-occurrences/"
TODAY = date(2026, 10, 14)
OWN_FIELDS = {
    "id",
    "code",
    "name",
    "description",
    "department",
    "category",
    "priority",
    "is_active",
    "my_effective_from",
}
FORBIDDEN_KEYS = {
    "current_owner",
    "owners",
    "active_schedule_count",
    "schedules",
    "can_manage",
    "can_manage_owner",
    "can_manage_deadline",
    "deadline_minutes",
    "template",
    "version",
    "assigned_by",
    "superseded_at",
    "effective_to",
}


@pytest.fixture(autouse=True)
def frozen_today():
    with time_machine.travel(datetime(2026, 10, 14, 12, 0, tzinfo=IST), tick=False):
        yield


@pytest.fixture(params=[roles.DIGITAL_MARKETING_EXECUTIVE, roles.RELATIONSHIP_MANAGER])
def me(request, make_user):
    user = make_user(roles.EMPLOYEE, request.param)
    return user, EmployeeFactory(user=user, full_name="Own User")


@pytest.fixture
def other():
    return EmployeeFactory(full_name="Someone Else")


@pytest.fixture
def make_resp():
    def _make(code, **kw):
        base = Responsibility.objects.get(code="FEED_UPLOAD")
        return Responsibility.objects.create(
            code=code, name=f"Duty {code}", department=base.department, category=base.category, **kw
        )

    return _make


@pytest.fixture
def give(admin_user):
    def _give(responsibility, employee, start=date(2026, 1, 1), end=None, superseded=False):
        row = ResponsibilityOwner.objects.create(
            responsibility=responsibility,
            employee=employee,
            effective_from=start,
            effective_to=end,
            assigned_by=admin_user,
        )
        if superseded:
            ResponsibilityOwner.objects.filter(pk=row.pk).update(superseded_at=datetime.now(IST))
        return row

    return _give


def codes(client):
    r = client.get(RESP)
    assert r.status_code == 200, r.content
    return {x["code"] for x in r.json()}


# ---------- visibility ----------
def test_sees_only_own_current_responsibilities(me, other, client_for, make_resp, give):
    user, emp = me
    mine, theirs = make_resp("MINE"), make_resp("THEIRS")
    give(mine, emp)
    give(theirs, other)
    c = client_for(user)
    assert codes(c) == {"MINE"}
    assert c.get(f"{RESP}{mine.pk}/").status_code == 200
    assert c.get(f"{RESP}{theirs.pk}/").status_code == 404  # same as missing: no existence leak
    assert c.get(f"{RESP}999999/").status_code == 404


@pytest.mark.parametrize(
    "start,end,superseded,visible",
    [
        (date(2026, 10, 14), None, False, True),  # starts today
        (date(2026, 10, 15), None, False, False),  # starts tomorrow
        (date(2026, 1, 1), date(2026, 10, 14), False, True),  # ends today (inclusive)
        (date(2026, 1, 1), date(2026, 10, 13), False, False),  # ended yesterday
        (date(2026, 1, 1), None, True, False),  # superseded correction row
    ],
)
def test_effective_dates_and_superseded(
    me, client_for, make_resp, give, start, end, superseded, visible
):
    user, emp = me
    give(make_resp("X"), emp, start=start, end=end, superseded=superseded)
    assert (codes(client_for(user)) == {"X"}) is visible


def test_inactive_responsibility_hidden(me, client_for, make_resp, give):
    user, emp = me
    give(make_resp("OFF", is_active=False), emp)
    assert codes(client_for(user)) == set()


def test_inactive_employee_sees_nothing(me, client_for, make_resp, give):
    user, emp = me
    give(make_resp("X"), emp)
    emp.is_active = False
    emp.save()
    assert codes(client_for(user)) == set()


def test_login_without_employee_record_sees_nothing(make_user, client_for, make_resp):
    user = make_user(roles.EMPLOYEE, roles.RELATIONSHIP_MANAGER)
    assert codes(client_for(user)) == set()


def test_today_uses_the_ist_business_date(me, client_for, make_resp, give):
    user, emp = me
    give(make_resp("X"), emp, start=date(2026, 10, 14))
    # 01:30 IST on the 14th is still the 13th in UTC: the IST date decides.
    with time_machine.travel(datetime(2026, 10, 14, 1, 30, tzinfo=IST), tick=False):
        assert codes(client_for(user)) == {"X"}
    with time_machine.travel(datetime(2026, 10, 13, 23, 30, tzinfo=IST), tick=False):
        assert codes(client_for(user)) == set()


# ---------- no disclosure ----------
def test_response_has_no_history_or_schedule_metadata(me, other, client_for, make_resp, give):
    user, emp = me
    r = make_resp("MINE")
    give(r, other, start=date(2026, 1, 1), end=date(2026, 6, 30))  # previous owner (history)
    give(r, emp, start=date(2026, 7, 1))
    RecurringSchedule.objects.create(
        responsibility=r,
        title="t",
        frequency="DAILY",
        run_time="10:00",
        effective_from=date(2026, 7, 1),
    )
    c = client_for(user)
    row = c.get(RESP).json()[0]
    assert set(row) == OWN_FIELDS and not (set(row) & FORBIDDEN_KEYS)
    assert row["my_effective_from"] == "2026-07-01"
    detail = c.get(f"{RESP}{r.pk}/").json()
    assert set(detail) == OWN_FIELDS
    assert "Someone Else" not in c.get(RESP).content.decode()  # previous owner never named


# ---------- API denial ----------
def test_all_other_endpoints_and_writes_denied(me, client_for, make_resp, give):
    user, emp = me
    r = make_resp("MINE")
    give(r, emp)
    sched = RecurringSchedule.objects.create(
        responsibility=r,
        title="t",
        frequency="DAILY",
        run_time="10:00",
        effective_from=date(2026, 7, 1),
    )
    c = client_for(user)
    n = Responsibility.objects.count()
    calls = [
        ("get", f"{RESP}{r.pk}/owners/", None),
        ("post", f"{RESP}{r.pk}/owners/", {"employee": emp.pk, "effective_from": "2026-10-14"}),
        ("post", f"{RESP}{r.pk}/end-ownership/", {}),
        ("post", f"{RESP}setup/", {}),
        ("post", RESP, {"code": "NEW", "name": "n"}),
        ("patch", f"{RESP}{r.pk}/", {"version": 1, "name": "hack"}),
        ("get", SCHED, None),
        ("get", f"{SCHED}{sched.pk}/", None),
        ("post", SCHED, {"responsibility": r.pk}),
        ("patch", f"{SCHED}{sched.pk}/", {"version": 1, "title": "x"}),
        ("get", OCC, None),
        ("get", f"{OCC}1/", None),
    ]
    for method, url, body in calls:
        resp = (
            getattr(c, method)(url, body, format="json")
            if body is not None
            else getattr(c, method)(url)
        )
        assert resp.status_code == 403, (method, url, resp.status_code)
    assert Responsibility.objects.count() == n
    assert Responsibility.objects.get(pk=r.pk).name == "Duty MINE"
    assert c.delete(f"{RESP}{r.pk}/").status_code in (403, 405)


def test_own_permission_is_not_a_general_view_permission(me):
    user, _ = me
    assert user.has_perm(perms.VIEW_OWN_RESPONSIBILITIES)
    assert not selectors.can_view_any(user) and selectors.is_own_only(user)
    for p in (
        perms.VIEW_ALL_RESPONSIBILITIES,
        perms.MANAGE_TEAM_RESPONSIBILITIES,
        perms.MANAGE_ALL_RESPONSIBILITIES,
        perms.MANAGE_SCHEDULES,
    ):
        assert not user.has_perm(p)


# ---------- existing roles unchanged ----------
def test_existing_roles_keep_their_behaviour(client_for, make_user, ops):
    hr = client_for(make_user(roles.HR))
    body = hr.get(RESP).json()
    assert body and {"current_owner", "active_schedule_count", "can_manage", "version"} <= set(
        body[0]
    )
    assert hr.get(SCHED).status_code == 200 and hr.get(OCC).status_code == 200
    admin = client_for(make_user(roles.ADMIN))
    assert admin.get(RESP).status_code == 200 and admin.get(SCHED).status_code == 200
    manager = client_for(ops["manager"])
    assert "FEED_UPLOAD" in codes(manager)
    assert "current_owner" in manager.get(RESP).json()[0]
    assert manager.get(SCHED).status_code == 200
    assert client_for(ops["rahul"]).get(RESP).status_code == 403  # plain Employee still denied


def test_employee_without_dme_or_rm_role_not_own_only(make_user):
    assert not selectors.is_own_only(make_user(roles.EMPLOYEE))
    assert (
        not Group.objects.get(name=roles.EMPLOYEE)
        .permissions.filter(codename="view_own_responsibilities")
        .exists()
    )
