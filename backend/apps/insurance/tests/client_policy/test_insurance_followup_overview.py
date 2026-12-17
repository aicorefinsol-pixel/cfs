"""Combined Insurance Follow-ups view (4 Nov 2026, approved correction 2).

GET /api/v1/insurance/follow-ups/overview/ lists, from their ORIGINAL records:
prospect follow-ups (scheduled, and next follow-ups noted on contacts), client call log
follow-up dates and renewal follow-ups. Covers the three sources and their links, de-duplication,
sorting (overdue, today, upcoming, then done/cancelled), the source / status / date filters,
Insurance access, and that the view is read only and creates no task, reminder or notification
(client call follow-up dates are information only)."""

import re
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest

from apps.accounts import roles
from apps.core.timeutils import IST
from apps.insurance import renewal_services as rs
from apps.insurance import services
from apps.insurance.models import (
    InsuranceClientCall,
    InsuranceContact,
    InsuranceFollowUp,
    InsurancePolicyTerm,
    RenewalCase,
    RenewalFollowUp,
    RenewalReminder,
)
from apps.notifications.models import Notification
from apps.org.models import Employee
from apps.tasks.models import Task

from .support import CLIENTS, TODAY

pytestmark = pytest.mark.django_db

OVERVIEW = "/api/v1/insurance/follow-ups/overview/"


def at(day: date, hour=9, minute=0):
    return datetime.combine(day, time(hour, minute), tzinfo=IST)


@pytest.fixture
def rita(make_member):
    return Employee.objects.get(user=make_member("rita@example.com", full_name="Rita Renewals"))


@pytest.fixture
def world(frozen_today, ins_client, ins_user, rita, make_prospect, make_client, make_policy):
    """Records of all three sources, "today" = Tue 10 Nov 2026, 12:00 IST."""
    w = {}
    # --- prospects ----------------------------------------------------------------------------
    prospect = make_prospect(name="Anita Prospect")
    w["prospect"] = prospect
    w["pf_overdue"] = services.create_insurance_followup(
        actor=ins_user, prospect_id=prospect["id"], scheduled_at=at(TODAY - timedelta(days=2))
    )
    w["pf_upcoming"] = services.create_insurance_followup(
        actor=ins_user, prospect_id=prospect["id"], scheduled_at=at(TODAY + timedelta(days=3))
    )
    completed = services.create_insurance_followup(
        actor=ins_user, prospect_id=prospect["id"], scheduled_at=at(TODAY - timedelta(days=1))
    )
    # Completing with a next date creates a contact (next_followup_at) AND a new scheduled
    # follow-up at the same time: the overview must show it once.
    services.complete_insurance_followup(
        actor=ins_user,
        followup_id=completed.pk,
        contact_data={
            "contacted_at": at(TODAY, 10),
            "mode": "CALL",
            "outcome": "INTERESTED",
            "notes": "Wants a quote.",
            "next_followup_at": at(TODAY + timedelta(days=5), 11),
        },
    )
    w["pf_completed"] = completed
    w["pf_next"] = InsuranceFollowUp.objects.get(scheduled_at=at(TODAY + timedelta(days=5), 11))
    other = make_prospect(name="Bharat Prospect")
    w["other_prospect"] = other
    w["pc_open"] = services.create_insurance_contact(
        actor=ins_user,
        prospect_id=other["id"],
        data={
            "contacted_at": at(TODAY, 9),
            "mode": "CALL",
            "outcome": "CALLBACK_REQUIRED",
            "notes": "Call back at 3 pm.",
            "next_followup_at": at(TODAY, 15),
        },
    )
    third = make_prospect(name="Chetan Prospect")
    w["pc_superseded"] = services.create_insurance_contact(
        actor=ins_user,
        prospect_id=third["id"],
        data={
            "contacted_at": at(TODAY - timedelta(days=4)),
            "mode": "CALL",
            "outcome": "NO_ANSWER",
            "notes": "No answer.",
            "next_followup_at": at(TODAY - timedelta(days=3)),
        },
    )
    services.create_insurance_contact(
        actor=ins_user,
        prospect_id=third["id"],
        data={
            "contacted_at": at(TODAY - timedelta(days=3)),
            "mode": "CALL",
            "outcome": "CONNECTED",
            "notes": "Spoke.",
            "next_followup_at": None,
        },
    )
    # --- client calls -------------------------------------------------------------------------
    kavita = make_client(name="Kavita Sharma", mobile="98765 43210")
    rohit = make_client(name="Rohit Verma", mobile="91234 56789", email="")
    w["kavita"], w["rohit"] = kavita, rohit
    calls = f"{CLIENTS}{kavita['id']}/calls/"
    first = ins_client.post(
        calls,
        {
            "call_type": "OUTGOING",
            "contact_person": "Kavita Sharma",
            "notes": "Asked for documents.",
            "outcome": "CONNECTED",
            "next_follow_up_on": "2026-11-12",
        },
        format="json",
    )
    assert first.status_code == 201, first.content
    w["call_open"] = InsuranceClientCall.objects.get(pk=first.json()["id"])
    old = ins_client.post(
        f"{CLIENTS}{rohit['id']}/calls/",
        {
            "call_type": "INCOMING",
            "contact_person": "Mrs Verma",
            "notes": "Travelling.",
            "outcome": "CALL_BACK_REQUESTED",
            "next_follow_up_on": "2026-11-10",
        },
        format="json",
    )
    assert old.status_code == 201, old.content
    # Recorded earlier: called on 3 Nov with a follow-up on 8 Nov (overdue now).
    InsuranceClientCall.objects.filter(pk=old.json()["id"]).update(
        called_at=at(date(2026, 11, 3)), next_follow_up_on=date(2026, 11, 8)
    )
    w["call_overdue"] = InsuranceClientCall.objects.get(pk=old.json()["id"])
    # --- renewals -----------------------------------------------------------------------------
    policy = make_policy(
        kavita,
        policy_number="RN-77",
        start_date=(TODAY + timedelta(days=20) - timedelta(days=364)).isoformat(),
        expiry_date=(TODAY + timedelta(days=20)).isoformat(),
        responsible_employee=rita.pk,
    )
    rs.run_renewal_schedule(at(TODAY))
    case = RenewalCase.objects.get(
        term=InsurancePolicyTerm.objects.get(policy_id=policy["id"], sequence=1)
    )
    w["case"] = case
    w["rf_today"] = rs.schedule_follow_up(
        actor=rita.user,
        case_id=case.pk,
        version=case.version,
        data={"scheduled_on": TODAY.isoformat(), "notes": "Share the renewal quote."},
    )
    case.refresh_from_db()
    w["rf_overdue"] = rs.schedule_follow_up(
        actor=rita.user,
        case_id=case.pk,
        version=case.version,
        data={"scheduled_on": TODAY.isoformat()},
    )
    RenewalFollowUp.objects.filter(pk=w["rf_overdue"].pk).update(
        scheduled_on=TODAY - timedelta(days=1)
    )
    return w


def rows(api, **params):
    response = api.get(OVERVIEW, {"page_size": 200, **params})
    assert response.status_code == 200, response.content
    return response.json()["results"]


def ids(result):
    return [row["id"] for row in result]


# --- sources, links, de-duplication -----------------------------------------------------------


def test_all_three_sources_appear_with_their_details_and_links(ins_client, ins_user, world):
    result = rows(ins_client)  # default: open follow-ups
    by_id = {row["id"]: row for row in result}
    assert {row["source"] for row in result} == {"PROSPECT", "CLIENT_CALL", "RENEWAL"}

    pf = by_id[f"PROSPECT_FOLLOW_UP-{world['pf_overdue'].pk}"]
    assert pf["source_label"] == "Prospect" and pf["name"] == "Anita Prospect"
    assert (
        pf["reference"].startswith("IP-") and pf["assigned_to_name"] == ins_user.employee.full_name
    )
    assert pf["link"] == {"kind": "prospect", "id": world["prospect"]["id"]}
    assert pf["actionable"] is True and pf["state"] == "OPEN"

    pc = by_id[f"PROSPECT_CONTACT-{world['pc_open'].pk}"]
    assert pc["name"] == "Bharat Prospect" and pc["outcome_label"] == "Callback required"
    assert pc["notes"] == "Call back at 3 pm." and pc["actionable"] is False
    assert pc["link"] == {"kind": "prospect", "id": world["other_prospect"]["id"]}

    call = by_id[f"CLIENT_CALL-{world['call_open'].pk}"]
    assert call["source_label"] == "Client call" and call["name"] == "Kavita Sharma"
    assert call["contact_person"] == "Kavita Sharma" and call["outcome_label"] == "Connected"
    assert call["notes"] == "Asked for documents." and call["due_on"] == "2026-11-12"
    assert call["context_at"] is not None and call["actionable"] is False
    assert call["link"] == {"kind": "client", "id": world["kavita"]["id"]}
    assert "information only" in call["record_label"]

    rf = by_id[f"RENEWAL_FOLLOW_UP-{world['rf_today'].pk}"]
    assert rf["source_label"] == "Renewal" and rf["name"] == "Kavita Sharma"
    assert rf["policy_number"] == "RN-77" and rf["insurer"] == "Star Health"
    assert rf["renewal_due_date"] == (TODAY + timedelta(days=20)).isoformat()
    assert rf["case_status_label"] == "Pending" and rf["notes"] == "Share the renewal quote."
    assert rf["link"] == {"kind": "renewal_case", "id": world["case"].pk}


def test_each_follow_up_appears_once(ins_client, world):
    everything = rows(ins_client, status="all")
    assert len(ids(everything)) == len(set(ids(everything)))
    # The contact written when completing a follow-up with a next date is NOT listed: the
    # scheduled follow-up it created is (same prospect, same date and time).
    world["pf_completed"].refresh_from_db()
    completion_contact = InsuranceContact.objects.get(pk=world["pf_completed"].completed_contact_id)
    assert f"PROSPECT_CONTACT-{completion_contact.pk}" not in ids(everything)
    assert f"PROSPECT_FOLLOW_UP-{world['pf_next'].pk}" in ids(everything)
    # Every source record is represented exactly once.
    expected = (
        InsuranceFollowUp.objects.count()
        + InsuranceContact.objects.filter(next_followup_at__isnull=False).count()
        - 1
        + InsuranceClientCall.objects.filter(next_follow_up_on__isnull=False).count()
        + RenewalFollowUp.objects.count()
    )
    assert len(everything) == expected


# --- sorting and status -------------------------------------------------------------------------


def test_open_rows_are_sorted_overdue_today_upcoming(ins_client, world):
    result = rows(ins_client)
    timings = [row["timing"] for row in result]
    order = {"OVERDUE": 0, "TODAY": 1, "UPCOMING": 2}
    assert [order[t] for t in timings] == sorted(order[t] for t in timings)
    assert [row["due_on"] for row in result] == sorted(row["due_on"] for row in result)
    by_id = {row["id"]: row for row in result}
    assert by_id[f"CLIENT_CALL-{world['call_overdue'].pk}"]["timing"] == "OVERDUE"
    assert by_id[f"RENEWAL_FOLLOW_UP-{world['rf_overdue'].pk}"]["timing"] == "OVERDUE"
    assert by_id[f"RENEWAL_FOLLOW_UP-{world['rf_today'].pk}"]["timing"] == "TODAY"
    assert by_id[f"PROSPECT_CONTACT-{world['pc_open'].pk}"]["timing"] == "TODAY"  # 15:00 > now
    assert by_id[f"PROSPECT_FOLLOW_UP-{world['pf_upcoming'].pk}"]["timing"] == "UPCOMING"
    assert result[0]["due_on"] == "2026-11-08"  # oldest overdue first


def test_done_and_cancelled_rows_follow_the_open_ones(ins_client, ins_user, world):
    services.cancel_insurance_followup(actor=ins_user, followup_id=world["pf_upcoming"].pk)
    result = rows(ins_client, status="all")
    states = [row["state"] for row in result]
    first_closed = states.index(next(s for s in states if s != "OPEN"))
    assert all(s == "OPEN" for s in states[:first_closed])
    assert all(s != "OPEN" for s in states[first_closed:])
    closed = result[first_closed:]
    assert [r["due_on"] for r in closed] == sorted((r["due_on"] for r in closed), reverse=True)
    by_id = {row["id"]: row for row in result}
    assert by_id[f"PROSPECT_FOLLOW_UP-{world['pf_completed'].pk}"]["state"] == "DONE"
    assert by_id[f"PROSPECT_FOLLOW_UP-{world['pf_upcoming'].pk}"]["state"] == "CANCELLED"
    superseded = by_id[f"PROSPECT_CONTACT-{world['pc_superseded'].pk}"]
    assert superseded["state"] == "DONE"
    assert superseded["state_detail"] == "A later contact was logged"


def test_a_later_call_marks_an_earlier_call_follow_up_done(ins_client, world):
    later = ins_client.post(
        f"{CLIENTS}{world['rohit']['id']}/calls/",
        {
            "call_type": "OUTGOING",
            "contact_person": "Mrs Verma",
            "notes": "Back in town.",
            "outcome": "CONNECTED",
        },
        format="json",
    )
    assert later.status_code == 201, later.content
    row = next(
        r
        for r in rows(ins_client, status="all")
        if r["id"] == f"CLIENT_CALL-{world['call_overdue'].pk}"
    )
    assert row["state"] == "DONE" and row["state_detail"] == "A later call was logged"
    assert f"CLIENT_CALL-{world['call_overdue'].pk}" not in ids(rows(ins_client))
    world["call_overdue"].refresh_from_db()
    assert world["call_overdue"].next_follow_up_on == date(2026, 11, 8)  # record unchanged


# --- filters --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "source,expected",
    [
        ("prospect", {"PROSPECT"}),
        ("client_call", {"CLIENT_CALL"}),
        ("renewal", {"RENEWAL"}),
    ],
)
def test_source_filter(ins_client, world, source, expected):
    result = rows(ins_client, source=source, status="all")
    assert result and {row["source"] for row in result} == expected


def test_status_filters(ins_client, world):
    overdue = rows(ins_client, status="overdue")
    assert overdue and all(r["timing"] == "OVERDUE" for r in overdue)
    today = rows(ins_client, status="today")
    assert today and all(r["due_on"] == TODAY.isoformat() and r["state"] == "OPEN" for r in today)
    upcoming = rows(ins_client, status="upcoming")
    assert upcoming and all(r["due_on"] > TODAY.isoformat() for r in upcoming)
    done = rows(ins_client, status="done")
    assert done and all(r["state"] == "DONE" for r in done)
    assert rows(ins_client, status="cancelled") == []
    open_ids = set(ids(rows(ins_client)))
    assert set(ids(overdue)) | set(ids(today)) | set(ids(upcoming)) == open_ids


def test_date_filters(ins_client, world):
    result = rows(ins_client, status="all", date_from="2026-11-10", date_to="2026-11-12")
    assert result and all("2026-11-10" <= r["due_on"] <= "2026-11-12" for r in result)
    assert {
        f"RENEWAL_FOLLOW_UP-{world['rf_today'].pk}",
        f"CLIENT_CALL-{world['call_open'].pk}",
        f"PROSPECT_CONTACT-{world['pc_open'].pk}",
    } <= set(ids(result))
    assert f"CLIENT_CALL-{world['call_overdue'].pk}" not in ids(result)


@pytest.mark.parametrize(
    "params,field",
    [
        ({"source": "email"}, "source"),
        ({"status": "late"}, "status"),
        ({"date_from": "10-11-2026"}, "date_from"),
        ({"date_from": "2026-11-12", "date_to": "2026-11-10"}, "date_to"),
    ],
)
def test_invalid_filters_are_refused(ins_client, world, params, field):
    response = ins_client.get(OVERVIEW, params)
    assert response.status_code == 400 and field in response.json()["fields"]


def test_pagination(ins_client, world):
    first = ins_client.get(OVERVIEW, {"status": "all", "page_size": 2}).json()
    assert first["count"] == len(rows(ins_client, status="all")) and len(first["results"]) == 2
    assert first["next"]


# --- access and safety ----------------------------------------------------------------------------


def test_requires_insurance_access(client_for, make_user, make_member, world):
    outsiders = [
        make_user(roles.EMPLOYEE),
        make_member("hr@example.com", held=(roles.HR,)),
        make_member("noemp@example.com", with_employee=False),
        make_member("inactive@example.com", employee_active=False),
        make_member("mgr-only@example.com", held=(roles.INSURANCE_MANAGER,)),
    ]
    for user in outsiders:
        assert client_for(user).get(OVERVIEW).status_code == 403


def test_the_view_is_read_only_and_creates_nothing(ins_client, world):
    models = (
        Task,
        Notification,
        RenewalReminder,
        InsuranceFollowUp,
        RenewalFollowUp,
        InsuranceContact,
        InsuranceClientCall,
    )
    before = {m.__name__: m.objects.count() for m in models}
    for status in ("open", "all", "overdue", "today"):
        rows(ins_client, status=status)
    for method in ("post", "put", "patch", "delete"):
        assert getattr(ins_client, method)(OVERVIEW, {}, format="json").status_code == 405
    assert {m.__name__: m.objects.count() for m in models} == before


def test_client_call_follow_up_dates_create_no_task_reminder_or_notification(ins_client, world):
    """Confirmation 8: a call follow-up date due today or overdue creates nothing, not even when
    the renewal scheduler runs (the only Insurance job that sends reminders)."""
    before = {m.__name__: m.objects.count() for m in (Task, Notification, RenewalReminder)}
    response = ins_client.post(
        f"{CLIENTS}{world['kavita']['id']}/calls/",
        {
            "call_type": "OUTGOING",
            "contact_person": "Kavita Sharma",
            "notes": "Due today.",
            "outcome": "BUSY",
            "next_follow_up_on": TODAY.isoformat(),
        },
        format="json",
    )
    assert response.status_code == 201
    rows(ins_client)
    rs.run_renewal_schedule(at(TODAY, 12, 30))  # renewal reminders only; idempotent for the case
    after = {m.__name__: m.objects.count() for m in (Task, Notification, RenewalReminder)}
    assert after == before
    assert not Notification.objects.filter(body__icontains="Due today.").exists()
    # No code outside the call log itself and this read-only view uses the call model.
    apps_dir = Path(__file__).resolve().parents[3]
    users = sorted(
        path.relative_to(apps_dir).as_posix()
        for path in apps_dir.rglob("*.py")
        if "tests" not in path.parts
        and "migrations" not in path.parts
        and re.search(r"\bInsuranceClientCall\b(?!\w)", path.read_text(encoding="utf-8-sig"))
    )
    assert users == [
        "insurance/api/serializers.py",
        "insurance/client_call_services.py",
        "insurance/followup_overview.py",
        "insurance/models.py",
        "insurance/scope.py",
    ]  # scope.py: the call-log visibility rule


def test_the_overview_shows_only_the_callers_own_scope(client_for, rita, world):
    """Assigned-only: Rita holds the policy / renewal case only, so she sees the renewal
    follow-ups and none of the manager's prospects or client call follow-ups."""
    result = rows(client_for(rita.user), status="all")
    assert {row["source"] for row in result} == {"RENEWAL"}
    assert not [r for r in result if r["name"] in ("Anita Prospect", "Bharat Prospect")]
