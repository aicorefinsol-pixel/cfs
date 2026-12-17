"""Phase 5, package 3: the portfolio-updates API and the Action Center card - server-side scoping
(the responsible RM, the escalation recipients, view-all roles and the Operations handlers; HR and
plain employees see nothing), the Unable to Assess action (the responsible RM only, a reason and a
future follow-up date), and the module / Action Center switches."""

from datetime import date, datetime, timedelta

import pytest
import time_machine
from django.utils import timezone

from apps.accounts import roles
from apps.action_center import cards
from apps.audit.models import AuditLog
from apps.calendars import services as calendar
from apps.clients.models import PortfolioReview, PortfolioValue
from apps.core.timeutils import IST
from apps.org.models import Department, Employee
from apps.org.tests.factories import EmployeeFactory
from apps.redemptions import portfolio_reminders as reminders
from apps.redemptions import portfolio_updates
from apps.redemptions.models import PortfolioUpdateItem, PortfolioUpdateObligation
from apps.redemptions.tests.exec_helpers import void
from apps.redemptions.tests.pu_helpers import at, item_of, verified_execution

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("open_recording")]
LIST = "/api/v1/portfolio-updates/"
CARD = "/api/v1/action-center/portfolio-updates/"


@pytest.fixture
def handlers(ops_a, ops_b, ops_c):
    return ops_a, ops_b, ops_c


@pytest.fixture
def enabled(settings):
    settings.REDEMPTIONS_ENABLED = True
    settings.ACTION_CENTER_ENABLED = True


@pytest.fixture
def obligation(kyc_client, rm_emp, handlers):
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR AP1", amount="40000"))
    return item.obligation


@pytest.fixture
def manager(make_user, rm_emp):
    employee = EmployeeFactory(
        user=make_user(roles.EMPLOYEE, email="manager@example.com"),
        email="manager@example.com",
        full_name="Manager Mona",
    )
    Employee.objects.filter(pk=rm_emp.pk).update(reporting_manager=employee)
    return employee


def _later(days=3):
    """A working day about `days` ahead (a weekend or holiday date would be moved by the policy)."""
    day = timezone.localdate() + timedelta(days=days)
    return (day if calendar.is_working_day(day) else calendar.next_working_day(day)).isoformat()


def _url(obligation, action=""):
    return f"{LIST}{obligation.pk}/{action}"


def ist(year, month, day, hour=10):
    return datetime(year, month, day, hour, tzinfo=IST)


# --- the switch ------------------------------------------------------------------------------


def test_the_api_does_not_exist_while_the_module_is_switched_off(obligation, rm_emp, client_for):
    api = client_for(rm_emp.user)
    assert api.get(LIST).status_code == 404
    assert api.get(_url(obligation)).status_code == 404
    assert (
        api.post(
            _url(obligation, "unable/"),
            {"reason": "x", "next_followup_on": _later()},
            format="json",
        ).status_code
        == 404
    )


def test_the_card_does_not_exist_while_the_action_center_is_switched_off(
    obligation, rm_emp, client_for, settings
):
    settings.REDEMPTIONS_ENABLED = True
    assert client_for(rm_emp.user).get(CARD).status_code == 404


def test_anonymous_callers_are_refused(obligation, enabled):
    from rest_framework.test import APIClient

    assert APIClient().get(LIST).status_code in (401, 403)


# --- who sees what ---------------------------------------------------------------------------


def _ids(response):
    assert response.status_code == 200, response.content
    return [row["id"] for row in response.json()["results"]]


def test_the_responsible_rm_sees_the_obligation_and_another_rm_does_not(
    obligation, rm_emp, rm2_emp, client_for, enabled
):
    assert _ids(client_for(rm_emp.user).get(LIST)) == [obligation.pk]
    other = client_for(rm2_emp.user)
    assert _ids(other.get(LIST)) == []
    assert other.get(_url(obligation)).status_code == 404  # not even its existence is revealed


@pytest.mark.parametrize(
    "who, sees",
    [
        ("manager", True),  # the reporting manager (an escalation recipient)
        ("designated", True),  # the configured designated Operations Manager
        ("handler", True),  # an Operations handler of redemptions
        ("admin", True),  # holds clients.view_all_clients
        ("hr", False),
        ("employee", False),
    ],
)
def test_scoping_by_role(
    obligation, client_for, enabled, settings, make_user, manager, ops_a, admin_user, who, sees
):
    if who == "designated":
        settings.REDEMPTION_PORTFOLIO_OPS_MANAGER_EMAIL = "designated@example.com"
        user = make_user(roles.EMPLOYEE, email="designated@example.com")
        EmployeeFactory(user=user, email="designated@example.com")
    elif who == "hr":
        user = make_user(roles.HR, email="hr@example.com")
        EmployeeFactory(user=user, email="hr@example.com")
    elif who == "employee":  # outside the protected Operations department (the factory default)
        user = make_user(roles.EMPLOYEE, email="plain@example.com")
        EmployeeFactory(
            user=user, email="plain@example.com", department=Department.objects.get(code="INS")
        )
    else:
        user = {"manager": manager.user, "handler": ops_a, "admin": admin_user}[who]
    api = client_for(user)
    assert _ids(api.get(LIST)) == ([obligation.pk] if sees else [])
    assert api.get(_url(obligation)).status_code == (200 if sees else 404)


def test_the_list_is_paginated_and_filterable(obligation, rm_emp, client_for, enabled):
    api = client_for(rm_emp.user)
    body = api.get(LIST + "?open=1").json()
    assert set(body) >= {"count", "results"} and body["count"] == 1
    assert api.get(LIST + "?status=UNABLE").json()["count"] == 0
    assert api.get(LIST + "?kind=CORRECTION").json()["count"] == 0
    assert api.get(LIST + f"?client={obligation.client_id}").json()["count"] == 1
    assert api.get(LIST + "?status=BOGUS").status_code == 400
    assert api.get(LIST + "?client=abc").status_code == 400


def test_the_detail_shows_items_events_progress_and_who_may_act(
    obligation, rm_emp, manager, client_for, enabled
):
    body = client_for(rm_emp.user).get(_url(obligation)).json()
    assert body["status"] == "OPEN" and body["pending_items"] == 1
    assert body["outstanding_amount"] == "40000.00"
    assert [i["reference"] for i in body["items"]] == ["UTR AP1"]
    assert body["items"][0]["frozen_rm_name"] == rm_emp.full_name
    assert [e["action"] for e in body["events"]] == ["pu.opened", "pu.item_added"]
    assert body["can_mark_unable"] is True and body["can_resume"] is False
    assert body["anchor_date"] == "2026-11-20"
    seen_by_manager = client_for(manager.user).get(_url(obligation)).json()
    assert seen_by_manager["can_mark_unable"] is False  # may read, may not act


# --- Unable to Assess ------------------------------------------------------------------------


def _unable(api, obligation, **body):
    payload = {"reason": "Client is travelling until next week", "next_followup_on": _later()}
    payload.update(body)
    return api.post(_url(obligation, "unable/"), payload, format="json")


def test_the_rm_can_mark_the_obligation_unable_with_a_reason_and_a_follow_up_date(
    obligation, rm_emp, client_for, enabled
):
    response = _unable(client_for(rm_emp.user), obligation)
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "UNABLE" and body["next_followup_on"] == _later()
    assert body["unable_reason"].startswith("Client is travelling") and body["version"] == 2
    ob = PortfolioUpdateObligation.objects.get(pk=obligation.pk)
    assert ob.status == "UNABLE" and ob.closed_at is None  # still active: the marker stays
    event = ob.events.get(action="pu.unable")
    assert (event.from_status, event.to_status) == ("OPEN", "UNABLE")
    assert AuditLog.objects.filter(action="redemption.portfolio_update_unable").count() == 1
    listing = client_for(rm_emp.user).get(LIST + "?open=1").json()
    assert [r["id"] for r in listing["results"]] == [obligation.pk]  # still listed as outstanding


def test_unable_to_assess_is_not_a_review_and_changes_nothing_else(
    obligation, rm_emp, client_for, enabled
):
    before = (
        PortfolioReview.objects.count(),
        PortfolioValue.objects.count(),
        list(PortfolioUpdateItem.objects.values_list("pk", "status")),
    )
    assert _unable(client_for(rm_emp.user), obligation).status_code == 200
    assert (
        PortfolioReview.objects.count(),
        PortfolioValue.objects.count(),
        list(PortfolioUpdateItem.objects.values_list("pk", "status")),
    ) == before


@pytest.mark.parametrize(
    "body",
    [
        {"reason": ""},
        {"reason": "   "},
        {"next_followup_on": None},
        {"next_followup_on": "soon"},
        {"next_followup_on": "2020-01-01"},
        {"next_followup_on": "TODAY"},
    ],
)
def test_unable_needs_a_real_reason_and_a_future_date(
    obligation, rm_emp, client_for, enabled, body
):
    response = _unable(client_for(rm_emp.user), obligation, **body)
    assert response.status_code == 400, response.content
    assert PortfolioUpdateObligation.objects.get(pk=obligation.pk).status == "OPEN"


def test_today_is_not_a_future_follow_up_date(obligation, rm_emp, client_for, enabled):
    response = _unable(
        client_for(rm_emp.user), obligation, next_followup_on=timezone.localdate().isoformat()
    )
    assert response.status_code == 400
    assert "next_followup_on" in str(response.json())


def test_only_the_responsible_rm_may_mark_it_unable(
    obligation, rm_emp, rm2_emp, manager, client_for, enabled, admin_user
):
    assert _unable(client_for(rm2_emp.user), obligation).status_code == 404  # cannot see it
    assert _unable(client_for(manager.user), obligation).status_code == 403  # can see, may not act
    assert _unable(client_for(admin_user), obligation).status_code == 403
    assert PortfolioUpdateObligation.objects.get(pk=obligation.pk).status == "OPEN"


def test_a_stale_version_is_refused(obligation, rm_emp, client_for, enabled):
    api = client_for(rm_emp.user)
    assert _unable(api, obligation, version=99).status_code == 409
    assert _unable(api, obligation, version=obligation.version).status_code == 200
    assert _unable(api, obligation, version=obligation.version).status_code == 409  # now stale


def test_a_reassessment_replaces_the_reason_and_date_and_can_be_resumed(
    obligation, rm_emp, client_for, enabled
):
    api = client_for(rm_emp.user)
    assert _unable(api, obligation).status_code == 200
    again = _unable(api, obligation, reason="Still unreachable", next_followup_on=_later(10))
    assert again.status_code == 200 and again.json()["unable_reason"] == "Still unreachable"
    assert (
        PortfolioUpdateObligation.objects.get(pk=obligation.pk)
        .events.filter(action="pu.unable")
        .count()
        == 2
    )
    resumed = api.post(_url(obligation, "resume/"), {}, format="json")
    assert resumed.status_code == 200 and resumed.json()["status"] == "OPEN"
    assert resumed.json()["next_followup_on"] is None and resumed.json()["unable_reason"] == ""
    assert api.post(_url(obligation, "resume/"), {}, format="json").status_code == 409


def test_resuming_is_the_responsible_rms_alone(obligation, rm_emp, manager, client_for, enabled):
    assert _unable(client_for(rm_emp.user), obligation).status_code == 200
    assert (
        client_for(manager.user).post(_url(obligation, "resume/"), {}, format="json").status_code
        == 403
    )


def test_a_closed_obligation_cannot_be_marked_unable(
    obligation, rm_emp, handlers, client_for, enabled
):
    with at(1):
        void(handlers[1], item_of_execution(obligation))  # the only item is voided: CANCELLED
    assert PortfolioUpdateObligation.objects.get(pk=obligation.pk).status == "CANCELLED"
    assert _unable(client_for(rm_emp.user), obligation).status_code == 409


def item_of_execution(obligation):
    return obligation.items.get().execution


# --- the Action Center card ------------------------------------------------------------------


def test_the_card_lists_only_my_outstanding_portfolio_updates(
    obligation, rm_emp, rm2_emp, client_for, enabled
):
    with at(0.5):  # the obligation was opened at the base instant; judge it then, not today
        body = client_for(rm_emp.user).get(CARD).json()
    assert body["counts"] == {"total": 1, "overdue": 0, "unable": 0, "no_recipient": 0}
    row = body["results"][0]
    assert row["id"] == obligation.pk and row["pending_items"] == 1
    assert row["client"]["code"] == obligation.client.client_code
    assert row["outstanding_amount"] == "40000.00" and row["status"] == "OPEN"
    assert client_for(rm2_emp.user).get(CARD).json()["results"] == []


def test_the_card_is_for_relationship_managers_only(
    obligation, manager, admin_user, client_for, enabled
):
    assert client_for(admin_user).get(CARD).status_code == 403
    assert client_for(manager.user).get(CARD).status_code == 403


def test_the_card_shows_overdue_stage_and_follow_up_facts(obligation, rm_emp, enabled):
    """The HTTP session middleware expires sessions across a long time jump, so the time-dependent
    facts are read from the card builder the view calls, at explicit instants."""
    row = cards.portfolio_updates(rm_emp.user, now=ist(2026, 11, 24))["results"][0]
    assert row["overdue"] is True and row["business_days_elapsed"] == 3
    assert row["stage_due"] == "reminder" and row["oldest_outstanding_since"].isoformat() == (
        "2026-11-20"
    )
    with time_machine.travel(ist(2026, 11, 23), tick=False):
        portfolio_updates.record_unable(
            actor=rm_emp.user,
            obligation_id=obligation.pk,
            reason="Client is travelling",
            next_followup_on=date(2026, 11, 30),
        )
    unable = cards.portfolio_updates(rm_emp.user, now=ist(2026, 11, 24))
    row = unable["results"][0]
    assert row["status"] == "UNABLE" and row["next_followup_on"].isoformat() == "2026-11-30"
    assert unable["counts"]["unable"] == 1 and row["overdue"] is False


def test_the_card_exposes_an_unresolved_no_recipient(obligation, rm_emp, enabled):
    reminders.run_portfolio_update_reminders(now=ist(2026, 11, 30))  # nobody to escalate to
    body = cards.portfolio_updates(rm_emp.user, now=ist(2026, 11, 30))
    assert body["counts"]["no_recipient"] == 1
    assert body["results"][0]["no_recipient"] is True
    assert body["results"][0]["last_stage"].startswith("esc:1:")


# --- follow-up date policy over HTTP (relative to the real date, so weekday-independent) ------


def test_the_follow_up_horizon_over_http_is_thirty_days_from_today(
    obligation, rm_emp, client_for, enabled
):
    api = client_for(rm_emp.user)
    today = timezone.localdate()
    last = (today + timedelta(days=30)).isoformat()
    beyond = (today + timedelta(days=31)).isoformat()
    refused = _unable(api, obligation, next_followup_on=beyond)
    assert refused.status_code == 400 and "30 days" in str(refused.json())
    assert PortfolioUpdateObligation.objects.get(pk=obligation.pk).status == "OPEN"
    assert _unable(api, obligation, next_followup_on=last).status_code == 200


def test_a_weekend_follow_up_date_is_moved_to_the_next_working_day_over_http(
    obligation, rm_emp, client_for, enabled
):
    sunday = timezone.localdate() + timedelta(days=1)
    while sunday.weekday() != 6:  # the next Sunday: never a working day
        sunday += timedelta(days=1)
    response = _unable(client_for(rm_emp.user), obligation, next_followup_on=sunday.isoformat())
    assert response.status_code == 200, response.content
    assert response.json()["next_followup_on"] == calendar.next_working_day(sunday).isoformat()


# --- reassignment ----------------------------------------------------------------------------


def test_after_a_reassignment_the_old_rm_gets_404_and_the_new_rm_may_mark_it_unable(
    obligation, kyc_client, rm_emp, rm2_emp, admin_user, client_for, enabled
):
    from apps.clients import services as client_services

    client_services.reassign(
        actor=admin_user, client_id=kyc_client.pk, rm_id=rm2_emp.pk, reason="Territory change"
    )
    assert _unable(client_for(rm_emp.user), obligation).status_code == 404  # no longer theirs
    response = _unable(client_for(rm2_emp.user), obligation)
    assert response.status_code == 200, response.content
    assert response.json()["responsible_rm"] == {"name": rm2_emp.full_name}
    event = PortfolioUpdateObligation.objects.get(pk=obligation.pk).events.get(action="pu.unable")
    assert event.actor_id == rm2_emp.user.pk
    assert PortfolioUpdateItem.objects.get(obligation=obligation).frozen_rm_id == rm_emp.pk
