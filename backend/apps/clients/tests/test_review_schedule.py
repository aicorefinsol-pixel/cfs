# ruff: noqa: F401, F811  (shared fixtures are imported, then requested by name)
"""RM review schedule: GET /api/v1/clients/review-schedule/ (31 Oct 2026).

The caller's currently assigned ACTIVE clients with the due date of their next portfolio review
(the existing rolling 3-month rule), days overdue by the IST date, the open review and the
allowed action. `counts_in_current_r13_month` must equal R13's own due set. No R13 formula is
touched."""

from datetime import UTC, date, datetime, timedelta

import pytest
import time_machine
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.accounts import roles
from apps.clients.models import Client, PortfolioReview
from apps.core.timeutils import IST
from apps.crm import dashboards
from apps.org.tests.factories import EmployeeFactory
from apps.performance import metrics

pytestmark = pytest.mark.django_db
URL = "/api/v1/clients/review-schedule/"
NOW = datetime(2026, 11, 15, 10, 0, tzinfo=IST)


def at(*parts):
    return time_machine.travel(datetime(*parts, tzinfo=IST), tick=False)


def _client(emp, code, onboarded=datetime(2026, 4, 1, 10, 0, tzinfo=IST), active=True):
    return Client.objects.create(
        client_code=code,
        name=f"Client {code}",
        mobile_raw=code,
        mobile_normalized=code,
        assigned_rm=emp,
        onboarded_at=onboarded,
        is_active=active,
        created_by=emp.user,
    )


def _review(client, status, review_date, admin=None):
    emp = client.assigned_rm
    extra = {}
    if status in ("SUBMITTED", "RECOMMENDED", "APPROVED"):
        extra.update(submitted_by=emp.user, submitted_at=timezone.now())
    if status == "APPROVED":
        extra.update(
            decided_by=admin or emp.user.__class__.objects.filter(groups__name=roles.ADMIN).first(),
            decided_at=timezone.now(),
            decision_remarks="ok",
        )
    return PortfolioReview.objects.create(
        client=client, review_date=review_date, status=status, created_by=emp.user, **extra
    )


@pytest.fixture
def admin(admin_user):
    return admin_user


@pytest.fixture
def scenario(rm_emp, rm2_emp, admin):
    """Clients of rm1 (checked on 2026-11-15) and one of rm2."""
    c = {}
    c["A"] = _client(rm_emp, "SCH-A")  # never reviewed, onboarded Apr 1 -> due Jul 1: overdue
    c["B"] = _client(rm_emp, "SCH-B")  # last approved Aug 20 -> due Nov 20: due this month
    _review(c["B"], "APPROVED", date(2026, 8, 20), admin)
    c["C"] = _client(rm_emp, "SCH-C")  # last approved Sep 20 -> due Dec 20: not due
    _review(c["C"], "APPROVED", date(2026, 9, 20), admin)
    c["D"] = _client(rm_emp, "SCH-D")  # approved Jul 10 and again Nov 5 (this month)
    _review(c["D"], "APPROVED", date(2026, 7, 10), admin)
    _review(c["D"], "APPROVED", date(2026, 11, 5), admin)
    c["E"] = _client(rm_emp, "SCH-E")  # open DRAFT
    _review(c["E"], "DRAFT", date(2026, 11, 10))
    c["F"] = _client(rm_emp, "SCH-F")  # open SUBMITTED (awaiting approval)
    _review(c["F"], "SUBMITTED", date(2026, 11, 11))
    c["G"] = _client(rm_emp, "SCH-G", onboarded=datetime(2026, 10, 20, 10, 0, tzinfo=IST))
    c["H"] = _client(rm_emp, "SCH-H", active=False)  # inactive: not listed
    c["X"] = _client(rm2_emp, "SCH-X")  # another RM's client, overdue
    return c


def _get(client, **params):
    response = client.get(URL, params)
    assert response.status_code == 200, response.content
    return response.json()["results"]


def _by_code(rows):
    return {r["client_code"].removeprefix("SCH-"): r for r in rows}


# --- authorization and scoping ------------------------------------------------------------------


@pytest.mark.parametrize(
    "role",
    [
        roles.HR,
        roles.OPERATIONS_MANAGER,
        roles.EMPLOYEE,
        roles.MIS_EXECUTIVE,
        roles.DIGITAL_MARKETING_EXECUTIVE,
    ],
)
def test_users_without_client_work_permission_are_refused(client_for, make_user, role, scenario):
    user = make_user(role, email=f"{role.replace(' ', '').lower()}@example.com")
    assert client_for(user).get(URL).status_code == 403


def test_the_endpoint_needs_a_login(api_client, scenario):
    assert api_client.get(URL).status_code in (401, 403)


def test_a_boss_is_refused_even_with_inherited_admin_rights(client_for, boss, scenario):
    assert client_for(boss).get(URL).status_code == 403


def test_an_rm_sees_only_their_own_active_clients(client_for, rm_emp, rm2_emp, scenario):
    with at(2026, 11, 15, 10, 0):
        mine = _by_code(_get(client_for(rm_emp.user)))
        theirs = _by_code(_get(client_for(rm2_emp.user)))
    assert set(mine) == {"A", "B", "C", "D", "E", "F", "G"}  # H is inactive, X is rm2's
    assert set(theirs) == {"X"}
    assert all(r["assigned_rm"] == rm_emp.pk for r in mine.values())


def test_an_rm_cannot_widen_the_scope_with_the_rm_filter(client_for, rm_emp, rm2_emp, scenario):
    with at(2026, 11, 15, 10, 0):
        rows = _get(client_for(rm_emp.user), rm=rm2_emp.pk)
    assert "X" not in _by_code(rows) and len(rows) == 7


def test_an_admin_sees_every_rm_and_may_filter_by_rm(client_for, admin, rm_emp, rm2_emp, scenario):
    with at(2026, 11, 15, 10, 0):
        everyone = _by_code(_get(client_for(admin)))
        only_rm2 = _by_code(_get(client_for(admin), rm=rm2_emp.pk))
        only_rm1 = _by_code(_get(client_for(admin), rm=rm_emp.pk))
    assert "X" in everyone and "A" in everyone
    assert set(only_rm2) == {"X"}
    assert set(only_rm1) == {"A", "B", "C", "D", "E", "F", "G"}


def test_a_reassigned_client_moves_to_the_new_rm_only(client_for, rm_emp, rm2_emp, admin, scenario):
    from apps.clients import services

    services.reassign(
        actor=admin, client_id=scenario["A"].pk, rm_id=rm2_emp.pk, reason="Territory change"
    )
    with at(2026, 11, 15, 10, 0):
        assert "A" not in _by_code(_get(client_for(rm_emp.user)))
        assert "A" in _by_code(_get(client_for(rm2_emp.user)))


# --- content ------------------------------------------------------------------------------------


def test_due_dates_states_and_actions(client_for, rm_emp, scenario):
    with at(2026, 11, 15, 10, 0):
        rows = _by_code(_get(client_for(rm_emp.user)))
    today = date(2026, 11, 15)
    expected = {  # code: (due_on, state, allowed_action, open_review_status)
        "A": (date(2026, 7, 1), "overdue", "start", ""),
        "B": (date(2026, 11, 20), "due", "start", ""),
        "C": (date(2026, 12, 20), "not_due", "start", ""),
        "D": (date(2027, 2, 5), "not_due", "start", ""),
        "E": (date(2026, 7, 1), "in_progress", "resume", "DRAFT"),
        "F": (date(2026, 7, 1), "submitted", "view", "SUBMITTED"),
        "G": (date(2027, 1, 20), "not_due", "start", ""),
    }
    for code, (due_on, state, action, open_status) in expected.items():
        row = rows[code]
        assert (row["due_on"], row["state"], row["allowed_action"], row["open_review_status"]) == (
            due_on.isoformat(),
            state,
            action,
            open_status,
        ), code
        assert row["days_overdue"] == max(0, (today - due_on).days), code
    assert rows["A"]["last_approved_review_date"] is None
    assert rows["B"]["last_approved_review_date"] == "2026-08-20"
    assert rows["D"]["last_approved_review_date"] == "2026-11-05"
    assert rows["E"]["open_review"] is not None and rows["A"]["open_review"] is None
    assert rows["A"]["client_name"] == "Client SCH-A"
    assert [r["due_on"] for r in sorted(rows.values(), key=lambda r: r["due_on"])] == sorted(
        r["due_on"] for r in rows.values()
    )


def test_the_list_is_ordered_by_due_date(client_for, rm_emp, scenario):
    with at(2026, 11, 15, 10, 0):
        rows = _get(client_for(rm_emp.user))
    assert [r["due_on"] for r in rows] == sorted(r["due_on"] for r in rows)


def test_a_returned_review_is_in_progress_and_a_recommended_one_is_submitted(
    client_for, rm_emp, scenario
):
    PortfolioReview.objects.filter(client=scenario["E"]).update(
        status="RETURNED", submitted_by=rm_emp.user, submitted_at=timezone.now()
    )
    PortfolioReview.objects.filter(client=scenario["F"]).update(status="RECOMMENDED")
    with at(2026, 11, 15, 10, 0):
        rows = _by_code(_get(client_for(rm_emp.user)))
    assert (rows["E"]["state"], rows["E"]["allowed_action"]) == ("in_progress", "resume")
    assert (rows["F"]["state"], rows["F"]["allowed_action"]) == ("submitted", "view")


def test_an_admin_can_start_for_a_client_but_only_view_someone_elses_draft(
    client_for, admin, scenario
):
    with at(2026, 11, 15, 10, 0):
        rows = _by_code(_get(client_for(admin)))
    assert rows["A"]["allowed_action"] == "start"
    assert rows["E"]["allowed_action"] == "view"  # not the assigned RM: no resume


# --- filters ------------------------------------------------------------------------------------


def test_the_four_filters(client_for, rm_emp, scenario):
    with at(2026, 11, 15, 10, 0):
        c = client_for(rm_emp.user)  # logged in inside the frozen time (the session is dated now)
        codes = {
            s: set(_by_code(_get(c, state=s)))
            for s in ("due", "overdue", "in_progress", "submitted")
        }
    assert codes["due"] == {"B"}  # due on or before this month's end, not yet overdue
    assert codes["overdue"] == {"A", "E", "F"}  # the due date has passed (open reviews included)
    assert codes["in_progress"] == {"E"}  # DRAFT / RETURNED
    assert codes["submitted"] == {"F"}  # SUBMITTED / RECOMMENDED


def test_an_unknown_state_is_a_validation_error(client_for, rm_emp, scenario):
    assert client_for(rm_emp.user).get(URL, {"state": "nonsense"}).status_code == 400


# --- IST date boundaries --------------------------------------------------------------------------


def test_days_overdue_follow_the_ist_date_not_utc(client_for, rm_emp, admin):
    client = _client(rm_emp, "SCH-A")
    _review(client, "APPROVED", date(2026, 8, 30), admin)  # due 2026-11-30
    with time_machine.travel(datetime(2026, 11, 30, 18, 20, tzinfo=UTC), tick=False):
        c = client_for(rm_emp.user)
        row = _get(c)[0]  # 23:50 IST on 30 Nov: the due day itself
        assert (row["due_on"], row["days_overdue"], row["state"]) == ("2026-11-30", 0, "due")
        assert _get(c, state="overdue") == []
    with time_machine.travel(datetime(2026, 11, 30, 18, 40, tzinfo=UTC), tick=False):
        c = client_for(rm_emp.user)
        row = _get(c)[0]  # 00:10 IST on 1 Dec: one day overdue (UTC is still 30 Nov)
        assert (row["days_overdue"], row["state"]) == (1, "overdue")
        assert len(_get(c, state="overdue")) == 1


def test_the_month_end_boundary_decides_what_counts_this_month(client_for, rm_emp, admin):
    client = _client(rm_emp, "SCH-A")
    _review(client, "APPROVED", date(2026, 8, 31), admin)  # due 2026-11-30
    with at(2026, 11, 30, 23, 50):
        assert _get(client_for(rm_emp.user))[0]["counts_in_current_r13_month"] is True
    _review2 = _client(rm_emp, "SCH-B")
    _review(_review2, "APPROVED", date(2026, 9, 1), admin)  # due 2026-12-01: next month
    with at(2026, 11, 30, 23, 50):
        rows = _by_code(_get(client_for(rm_emp.user)))
        assert rows["B"]["counts_in_current_r13_month"] is False
        assert rows["B"]["state"] == "not_due"


# --- R13 consistency ------------------------------------------------------------------------------


def test_counts_in_current_r13_month_equals_the_r13_due_set(client_for, rm_emp, scenario):
    with at(2026, 11, 15, 10, 0):
        rows = _by_code(_get(client_for(rm_emp.user)))
        ctx = dashboards.month_context(rm_emp, 2026, 11)
        value = metrics.compute("RM_R13", ctx)
    counted = {r["client"] for r in rows.values() if r["counts_in_current_r13_month"]}
    assert counted == set(value.detail["due_client_ids"])
    assert counted == {scenario[k].pk for k in "ABDEF"}
    reviewed = {r["client"] for r in rows.values() if r["reviewed_this_month"]}
    assert reviewed == set(value.detail["reviewed_client_ids"]) == {scenario["D"].pk}


# --- performance ----------------------------------------------------------------------------------


def _query_count(client_for, user):
    with at(2026, 11, 15, 10, 0):
        c = client_for(user)
        with CaptureQueriesContext(connection) as ctx:
            assert c.get(URL).status_code == 200
    return [q["sql"] for q in ctx.captured_queries]


def test_the_number_of_queries_does_not_grow_with_the_number_of_clients(
    client_for, rm_emp, admin, scenario
):
    small = _query_count(client_for, rm_emp.user)
    for i in range(12):
        extra = _client(rm_emp, f"SCH-N{i}")
        _review(extra, "APPROVED", date(2026, 8, 1) + timedelta(days=i), admin)
        if i % 3 == 0:
            _review(extra, "DRAFT", date(2026, 11, 12))
    large = _query_count(client_for, rm_emp.user)
    import re
    from collections import Counter

    def shape(queries):  # the same statement with other ids / values counts as one shape
        return Counter(re.sub(r"'[^']*'|\d+", "N", q)[:160] for q in queries)

    grown = {k: v for k, v in (shape(large) - shape(small)).items()}
    assert len(large) == len(small), grown
