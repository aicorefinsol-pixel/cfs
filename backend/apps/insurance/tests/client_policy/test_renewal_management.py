"""Insurance renewal management (3 Nov 2026): one case per policy term, opened 30 days before
expiry and assigned to the policy's responsible employee; reminders at 60/30/15/7/1/0 days
(the 30-day one is the case notification); idempotent scheduler with catch-up; manual outcomes;
reassignment; follow-ups; overdue flag; KPIs and dashboard; permissions; audit; triggers."""

from datetime import date, datetime, time, timedelta

import pytest
import time_machine
from django.db import IntegrityError, transaction

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.timeutils import IST
from apps.insurance import client_policy_services as cps
from apps.insurance import renewal_reports as reports
from apps.insurance import renewal_services as rs
from apps.insurance.models import (
    InsurancePolicy,
    InsurancePolicyEvent,
    InsurancePolicyTerm,
    RenewalCase,
    RenewalCaseEvent,
    RenewalFollowUp,
    RenewalReminder,
)
from apps.notifications.models import Notification
from apps.org.models import Employee
from apps.tasks import services as task_services
from apps.tasks.models import Task, TaskAssignment

from .support import POLICIES, TODAY, client_reached

pytestmark = pytest.mark.django_db

CASES = "/api/v1/insurance/renewal-cases/"
FOLLOW_UPS = "/api/v1/insurance/renewal-follow-ups/"
DASHBOARD = "/api/v1/insurance/renewals/dashboard/"
KPIS = "/api/v1/insurance/renewals/kpis/"
ASSIGNEES = "/api/v1/insurance/renewals/assignees/"


def at(day: date, hour=9, minute=0):
    return datetime.combine(day, time(hour, minute), tzinfo=IST)


def run(day: date, hour=9, minute=0):
    when = at(day, hour, minute)
    with time_machine.travel(when, tick=False):
        return rs.run_renewal_schedule(when)


@pytest.fixture
def rm(make_member):
    user = make_member("rita@example.com", full_name="Rita Renewals")
    return Employee.objects.get(user=user)


@pytest.fixture
def other(make_member):
    user = make_member("omar@example.com", full_name="Omar Other")
    return Employee.objects.get(user=user)


@pytest.fixture
def manager(ins_user):
    """The acting Insurance Manager (ins_user): owner of every client these tests create, so the
    assigned-only scope lets them see and reassign every case below (a manager sees no more)."""
    return Employee.objects.get(user=ins_user)


@pytest.fixture
def as_user(client_for):
    return lambda employee: client_for(employee.user)


def _general_type():
    from .. import cov_b_support

    return cov_b_support.general_type()


@pytest.fixture
def policy_due(ins_client, make_client, make_policy, frozen_today, rm):
    """make_policy with an expiry `days` after 10 Nov 2026 and Rita as responsible employee."""
    clients = {}
    counter = iter(range(1, 1000))

    def _make(days, *, responsible=rm, premium="24,000", name="Kavita Sharma"):
        if name not in clients:
            clients[name] = make_client(name=name, mobile=f"98{len(clients):08d}")
        expiry = TODAY + timedelta(days=days)
        policy = make_policy(
            clients[name],
            # 19 Dec 2026: a General policy (no grace); Health has 15 days, Life 30
            insurance_type=_general_type().pk,
            policy_number=f"RN-{next(counter)}",
            start_date=(expiry - timedelta(days=364)).isoformat(),
            expiry_date=expiry.isoformat(),
            responsible_employee=responsible.pk if responsible else None,
            premium_amount=premium,
        )
        if responsible is None:  # the API defaults to the caller: clear it, as an unowned policy
            InsurancePolicy.objects.filter(pk=policy["id"]).update(responsible_employee=None)
        return policy

    return _make


def _case(policy):
    term = InsurancePolicyTerm.objects.get(policy_id=policy["id"], sequence=1)
    return RenewalCase.objects.get(term=term)


def _notes(kind, user=None):
    qs = Notification.objects.filter(kind=kind)
    if user is not None:
        qs = qs.filter(recipient=user)
    return qs


# --- case generation --------------------------------------------------------------------------


def test_case_opens_30_days_before_expiry_with_task_and_notification(policy_due, rm):
    policy = policy_due(31)
    assert run(TODAY)["cases_created"] == 0
    assert not RenewalCase.objects.exists()
    result = run(TODAY + timedelta(days=1))  # 30 days before expiry
    assert result["cases_created"] == 1
    case = _case(policy)
    assert case.status == "PENDING" and case.assigned_to == rm
    assert case.due_date == TODAY + timedelta(days=31)
    task = Task.objects.get(pk=case.task_id)
    assert task.assigned_to == rm and task.department.code == "INS"
    assert task.category.code == "INSURANCE_RENEWAL"
    assert "Kavita" not in task.title  # no client data in the task module
    assert _notes("INS_RENEWAL_CASE", rm.user).count() == 1
    # The case notification IS the 30-day reminder: no second notification that day.
    assert RenewalReminder.objects.get(term=case.term, milestone=30).outcome == "SENT"
    # Only the 60-day advance notice (sent by the catch-up the day before) exists.
    assert list(_notes("INS_RENEWAL_DUE").values_list("dedup_key", flat=True)) == [
        f"ins-renewal-due:{case.term_id}:60"
    ]
    # Reruns (same minute, later the same day, next day) never duplicate anything.
    for _ in range(3):
        run(TODAY + timedelta(days=1), 9, 1)
    run(TODAY + timedelta(days=2))
    assert RenewalCase.objects.count() == 1 and Task.objects.count() == 1
    assert _notes("INS_RENEWAL_CASE").count() == 1
    assert _notes("INS_RENEWAL_DUE").count() == 1
    assert RenewalCaseEvent.objects.filter(case=case, event_type="CREATED").count() == 1


def test_the_workflow_starts_at_ist_midnight_not_utc(policy_due):
    policy = policy_due(31)  # expires 11 Dec 2026
    run(TODAY, 23, 59)  # 10 Nov 23:59 IST: 31 days left
    assert not RenewalCase.objects.exists()
    run(TODAY + timedelta(days=1), 0, 0)  # 11 Nov 00:00 IST (10 Nov 18:30 UTC): 30 days
    assert _case(policy).status == "PENDING"


def test_six_reminders_each_once_with_the_60_day_advance_notice(policy_due, rm):
    policy = policy_due(60)
    for offset in range(0, 63):
        run(TODAY + timedelta(days=offset), 8)
        run(TODAY + timedelta(days=offset), 18)  # second run the same day: no effect
    case = _case(policy)
    ledger = dict(
        RenewalReminder.objects.filter(term=case.term).values_list("milestone", "outcome")
    )
    assert ledger == {60: "SENT", 30: "SENT", 15: "SENT", 7: "SENT", 1: "SENT", 0: "SENT"}
    due = _notes("INS_RENEWAL_DUE", rm.user)
    assert sorted(due.values_list("dedup_key", flat=True)) == sorted(
        f"ins-renewal-due:{case.term_id}:{m}" for m in (60, 15, 7, 1, 0)
    )
    assert due.filter(title__startswith="Advance notice").count() == 1
    assert _notes("INS_RENEWAL_CASE", rm.user).count() == 1  # the 30-day one
    assert Notification.objects.filter(recipient=rm.user).count() == 6


def test_missed_runs_send_only_the_latest_milestone(policy_due, rm):
    policy = policy_due(10)  # the scheduler never ran before: 60, 30 and 15 all passed
    result = run(TODAY)
    case = _case(policy)
    assert result["cases_created"] == 1
    ledger = dict(
        RenewalReminder.objects.filter(term=case.term).values_list("milestone", "outcome")
    )
    assert ledger == {60: "SKIPPED", 30: "SKIPPED", 15: "SENT"}  # 15 = the case notification
    assert _notes("INS_RENEWAL_DUE").count() == 0
    run(TODAY + timedelta(days=5))  # 5 days left: the 7-day reminder
    assert _notes("INS_RENEWAL_DUE", rm.user).count() == 1
    assert RenewalReminder.objects.get(term=case.term, milestone=7).outcome == "SENT"


def test_no_responsible_employee_flags_managers_until_assigned(policy_due, manager, rm, as_user):
    policy = policy_due(20, responsible=None)
    result = run(TODAY)
    case = _case(policy)
    assert case.assigned_to is None and case.task_id is None
    assert result["cases_unassigned"] == 1
    assert _notes("INS_RENEWAL_FLAG", manager.user).count() == 1
    run(TODAY)  # no second flag
    assert _notes("INS_RENEWAL_FLAG").count() == 1
    client = as_user(manager)
    assert rm.pk in [row["id"] for row in client.get(ASSIGNEES).json()]
    response = client.post(
        f"{CASES}{case.pk}/reassign/",
        {"version": case.version, "employee": rm.pk, "reason": "Rita handles this client"},
        format="json",
    )
    assert response.status_code == 200, response.content
    case.refresh_from_db()
    assert case.assigned_to == rm and Task.objects.get(pk=case.task_id).assigned_to == rm
    event = case.events.get(event_type="ASSIGNED")
    assert event.changes["previous"] is None and event.changes["new"]["id"] == rm.pk
    assert _notes("INS_RENEWAL_CASE", rm.user).count() == 1


def test_an_inactive_or_non_insurance_responsible_employee_is_not_assigned(policy_due, rm, manager):
    policy = policy_due(20)
    Employee.objects.filter(pk=rm.pk).update(is_active=False)
    run(TODAY)
    case = _case(policy)
    assert case.assigned_to is None
    assert "inactive" in case.events.get(event_type="CREATED").changes["unassigned_reason"]


def test_cancelled_and_renewed_policies_get_no_new_case_or_reminder(ins_client, policy_due, rm):
    cancelled = policy_due(25)
    ins_client.post(f"{POLICIES}{cancelled['id']}/cancel/", {"version": 1}, format="json")
    renewed = policy_due(45)
    response = ins_client.post(
        f"{POLICIES}{renewed['id']}/renew/",
        {
            "version": renewed["version"],
            "premium_amount": "25,000",
            "premium_frequency": "ANNUAL",
            "start_date": (TODAY + timedelta(days=46)).isoformat(),
            "expiry_date": (TODAY + timedelta(days=410)).isoformat(),
        },
        format="json",
    )
    assert response.status_code == 200, response.content
    for offset in range(0, 50, 5):
        run(TODAY + timedelta(days=offset))
    assert not RenewalCase.objects.filter(policy_id=cancelled["id"]).exists()
    cases = RenewalCase.objects.filter(policy_id=renewed["id"])
    assert [c.status for c in cases] == ["RENEWED"]  # the old term only, closed at renewal
    assert not RenewalReminder.objects.filter(term__policy_id=cancelled["id"]).exists()
    assert (
        not _notes("INS_RENEWAL_DUE")
        .exclude(dedup_key__contains=f":{_case(renewed).term_id}:60")
        .exists()
    )


def test_cancelling_a_policy_closes_its_open_case_as_cancelled(ins_client, policy_due):
    policy = policy_due(20)
    run(TODAY)
    response = ins_client.post(f"{POLICIES}{policy['id']}/cancel/", {"version": 1}, format="json")
    assert response.status_code == 200, response.content
    case = _case(policy)
    assert case.status == "CANCELLED" and case.closed_at is not None
    assert case.outcome_owner is None
    assert response.json()["renewal_status"] == "NOT_APPLICABLE"


# --- employee actions, permissions -----------------------------------------------------------


def test_staff_see_only_their_own_cases_and_only_the_assignee_or_a_manager_changes_it(
    policy_due, rm, other, manager, as_user, make_member, client_for
):
    policy = policy_due(20)
    run(TODAY)
    case = _case(policy)
    # Assigned-only: a colleague with no link to the case sees nothing of it, and every direct
    # request answers 404 exactly like a missing id (never 403).
    stranger = as_user(other)
    assert stranger.get(CASES).json()["results"] == []
    assert stranger.get(f"{CASES}{case.pk}/").status_code == 404
    assert stranger.get(f"{CASES}999999/").status_code == 404
    refused = stranger.post(
        f"{CASES}{case.pk}/contact/", {"version": 1, "client_response": "INTERESTED"}, format="json"
    )
    assert refused.status_code == 404
    assert (
        stranger.post(
            f"{CASES}{case.pk}/follow-ups/",
            {"version": 1, "scheduled_on": TODAY.isoformat()},
            format="json",
        ).status_code
        == 404
    )
    listed = as_user(rm).get(CASES).json()
    assert [row["id"] for row in listed["results"]] == [case.pk]
    assert listed["results"][0]["can_update"] is True
    assert as_user(rm).get(CASES, {"scope": "mine"}).json()["count"] == 1
    ok = as_user(rm).post(
        f"{CASES}{case.pk}/contact/",
        {"version": 1, "client_response": "INTERESTED", "note": "Called, wants a quote"},
        format="json",
    )
    assert ok.status_code == 200, ok.content
    body = ok.json()
    assert body["status"] == "CONTACTED" and body["client_response"] == "INTERESTED"
    assert body["last_contact_at"] is not None and body["can_update"] is True
    assert (
        as_user(manager)
        .patch(
            f"{CASES}{case.pk}/",
            {"version": body["version"], "remarks": "Priority client"},
            format="json",
        )
        .status_code
        == 200
    )
    # Nobody without Insurance access reaches any renewal endpoint.
    outsider = make_member("x@example.com", held=(roles.EMPLOYEE,))
    for url in (CASES, f"{CASES}{case.pk}/", DASHBOARD, KPIS):
        assert client_for(outsider).get(url).status_code == 403


def test_status_transitions_are_validated_on_the_backend(policy_due, rm, as_user):
    policy = policy_due(20)
    run(TODAY)
    case = _case(policy)
    client = as_user(rm)
    no_amount = client.patch(
        f"{CASES}{case.pk}/", {"version": 1, "status": "QUOTATION_SENT"}, format="json"
    )
    assert no_amount.status_code == 400 and "quotation_amount" in no_amount.json()["fields"]
    sent = client.patch(
        f"{CASES}{case.pk}/",
        {"version": 1, "status": "QUOTATION_SENT", "quotation_amount": "26,500"},
        format="json",
    )
    assert sent.status_code == 200, sent.content
    assert sent.json()["quotation_amount"] == "26500.00"
    back = client.patch(
        f"{CASES}{case.pk}/",
        {"version": sent.json()["version"], "status": "PENDING"},
        format="json",
    )
    assert back.status_code == 409  # no way back to Pending
    renewed = client.patch(
        f"{CASES}{case.pk}/",
        {"version": sent.json()["version"], "status": "RENEWED"},
        format="json",
    )
    assert renewed.status_code == 400  # Renewed only through the policy renewal
    stale = client.patch(f"{CASES}{case.pk}/", {"version": 1, "remarks": "x"}, format="json")
    assert stale.status_code == 409
    events = list(case.events.values_list("event_type", flat=True))
    assert "QUOTATION_RECORDED" in events and "STATUS_CHANGED" in events


def test_manual_outcomes_need_a_reason_and_not_applicable_is_manager_only(
    ins_client, policy_due, rm, manager, as_user
):
    declined, lost, excluded = policy_due(20), policy_due(21), policy_due(22)
    run(TODAY)
    d, lo, ex = _case(declined), _case(lost), _case(excluded)
    client = as_user(rm)
    assert (
        client.post(
            f"{CASES}{d.pk}/close/",
            {"version": 1, "outcome": "DECLINED", "reason": " "},
            format="json",
        ).status_code
        == 400
    )
    # Without a documented contact the decline is refused and the case stays open.
    refused = client.post(
        f"{CASES}{d.pk}/close/",
        {"version": 1, "outcome": "DECLINED", "reason": "Premium too high"},
        format="json",
    )
    assert refused.status_code == 400 and "outcome" in refused.json()["fields"]
    client_reached(declined["id"])
    response = client.post(
        f"{CASES}{d.pk}/close/",
        {"version": 1, "outcome": "DECLINED", "reason": "Premium too high"},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert response.json()["outcome_owner"]["id"] == rm.pk
    # The policy and the case agree: same Patch 1 decline event, renewal refused until reopened.
    assert (
        InsurancePolicyEvent.objects.filter(
            policy_id=declined["id"], event_type="RENEWAL_DECLINED"
        ).count()
        == 1
    )
    policy = ins_client.get(f"{POLICIES}{declined['id']}/").json()
    assert policy["renewal_status"] == "DECLINED" and policy["renewal_declined"] is not None
    assert (
        client.post(
            f"{CASES}{lo.pk}/close/",
            {"version": 1, "outcome": "LOST", "reason": "Went to agent"},
            format="json",
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"{CASES}{ex.pk}/close/",
            {"version": 1, "outcome": "NOT_APPLICABLE", "reason": "Single premium"},
            format="json",
        ).status_code
        == 403
    )
    assert (
        as_user(manager)
        .post(
            f"{CASES}{ex.pk}/close/",
            {"version": 1, "outcome": "NOT_APPLICABLE", "reason": "Single premium"},
            format="json",
        )
        .status_code
        == 200
    )
    # Reopen: declined by the assignee (policy event too), not-applicable by a manager only.
    d.refresh_from_db()
    reopened = client.post(
        f"{CASES}{d.pk}/reopen/",
        {"version": d.version, "reason": "Client called back"},
        format="json",
    )
    assert reopened.status_code == 200 and reopened.json()["status"] == "PENDING"
    assert (
        InsurancePolicyEvent.objects.filter(
            policy_id=declined["id"], event_type="RENEWAL_REOPENED"
        ).count()
        == 1
    )
    ex.refresh_from_db()
    assert (
        client.post(
            f"{CASES}{ex.pk}/reopen/", {"version": ex.version, "reason": "x"}, format="json"
        ).status_code
        == 403
    )


def test_policy_page_decline_and_reopen_keep_the_case_in_step(ins_client, policy_due, rm, as_user):
    policy = policy_due(50)  # no case yet: the decline opens and closes one
    client_reached(policy["id"])
    response = as_user(rm).post(
        f"{POLICIES}{policy['id']}/decline-renewal/",
        {"version": policy["version"], "reason": "Moving abroad"},
        format="json",
    )
    assert response.status_code == 200, response.content
    case = _case(policy)
    assert case.status == "DECLINED" and case.close_reason == "Moving abroad"
    body = as_user(rm).post(
        f"{POLICIES}{policy['id']}/reopen-renewal/",
        {"version": response.json()["version"], "reason": "Stayed"},
        format="json",
    )
    assert body.status_code == 200, body.content
    case.refresh_from_db()
    assert case.status == "PENDING"


def test_reassignment_moves_case_task_and_follow_ups_without_duplicates(
    policy_due, rm, other, manager, as_user
):
    policy = policy_due(20)
    run(TODAY)
    case = _case(policy)
    as_user(rm).post(
        f"{CASES}{case.pk}/follow-ups/",
        {"version": 1, "scheduled_on": (TODAY + timedelta(days=2)).isoformat()},
        format="json",
    )
    case.refresh_from_db()
    assert (
        as_user(rm)
        .post(
            f"{CASES}{case.pk}/reassign/",
            {"version": case.version, "employee": other.pk, "reason": "Leave"},
            format="json",
        )
        .status_code
        == 403
    )
    client = as_user(manager)
    assert (
        client.post(
            f"{CASES}{case.pk}/reassign/",
            {"version": case.version, "employee": other.pk, "reason": ""},
            format="json",
        ).status_code
        == 400
    )
    response = client.post(
        f"{CASES}{case.pk}/reassign/",
        {"version": case.version, "employee": other.pk, "reason": "Rita on leave"},
        format="json",
    )
    assert response.status_code == 200, response.content
    case.refresh_from_db()
    event = case.events.get(event_type="REASSIGNED")
    assert event.changes == {
        "previous": {"id": rm.pk, "name": "Rita Renewals"},
        "new": {"id": other.pk, "name": "Omar Other"},
        "reason": "Rita on leave",
    }
    assert event.actor == manager.user
    assert Task.objects.count() == 1
    task = Task.objects.get(pk=case.task_id)
    assert task.assigned_to == other
    assert TaskAssignment.objects.filter(task=task, from_employee=rm, to_employee=other).exists()
    assert RenewalFollowUp.objects.get(case=case).assigned_to == other
    assert _notes("INS_RENEWAL_CASE", other.user).count() == 1
    same = client.post(
        f"{CASES}{case.pk}/reassign/",
        {"version": case.version, "employee": other.pk, "reason": "again"},
        format="json",
    )
    assert same.status_code == 400
    # Rita can no longer change it; Omar can.
    assert (
        as_user(rm)
        .patch(f"{CASES}{case.pk}/", {"version": case.version, "remarks": "x"}, format="json")
        .status_code
        == 403
    )
    assert (
        as_user(other)
        .patch(f"{CASES}{case.pk}/", {"version": case.version, "remarks": "x"}, format="json")
        .status_code
        == 200
    )


# --- completion -------------------------------------------------------------------------------


def _renew_body(policy, **extra):
    expiry = date.fromisoformat(policy["current_term"]["expiry_date"])
    body = {
        "version": policy["version"],
        "premium_amount": "27,000",
        "premium_frequency": "ANNUAL",
        "policy_number": "RN-NEW-" + str(policy["id"]),
        "start_date": (expiry + timedelta(days=1)).isoformat(),
        "expiry_date": (expiry + timedelta(days=365)).isoformat(),
    }
    body.update(extra)
    return body


def test_renewal_completes_the_case_with_its_details_and_keeps_the_old_term(
    ins_client, policy_due, rm, other, as_user
):
    policy, untouched = policy_due(20), policy_due(25)
    run(TODAY)
    case = _case(policy)
    old_term = case.term
    future = as_user(rm).post(
        f"{POLICIES}{policy['id']}/renew/",
        _renew_body(policy, renewed_on=(TODAY + timedelta(days=1)).isoformat()),
        format="json",
    )
    assert future.status_code == 400 and "renewed_on" in future.json()["fields"]
    assert (
        as_user(other)
        .post(f"{POLICIES}{policy['id']}/renew/", _renew_body(policy), format="json")
        .status_code
        == 404
    )  # outside their scope
    response = as_user(rm).post(
        f"{POLICIES}{policy['id']}/renew/",
        _renew_body(policy, renewed_on=(TODAY - timedelta(days=2)).isoformat()),
        format="json",
    )
    assert response.status_code == 200, response.content
    case.refresh_from_db()
    assert case.status == "RENEWED" and case.renewed_on == TODAY - timedelta(days=2)
    assert case.renewal_term.policy_number == f"RN-NEW-{policy['id']}"
    assert case.outcome_owner == rm and case.closed_by == rm.user
    old_term.refresh_from_db()
    assert old_term.expiry_date == TODAY + timedelta(days=20) and old_term.superseded_at
    assert response.json()["current_term"]["renewed_on"] == (TODAY - timedelta(days=2)).isoformat()
    assert _case(untouched).status == "PENDING"  # other policies never affected
    assert list(case.events.values_list("event_type", flat=True))[-2:] == [
        "RENEWED",
        "TERM_CREATED",
    ]
    # A closed case cannot be renewed again; the new term has no case yet.
    assert RenewalCase.objects.filter(policy_id=policy["id"]).count() == 1


def test_completing_the_task_never_renews_the_policy(policy_due, rm):
    policy = policy_due(20)
    run(TODAY)
    case = _case(policy)
    task = Task.objects.get(pk=case.task_id)
    task = task_services.start_task(actor=rm.user, task=task, version=task.version)
    task_services.complete_task(
        actor=rm.user, task=task, version=task.version, work_response="Called the client"
    )
    case.refresh_from_db()
    assert case.status == "PENDING" and case.renewal_term is None
    assert InsurancePolicyTerm.objects.filter(policy_id=policy["id"]).count() == 1


# --- follow-ups and overdue -------------------------------------------------------------------


def test_follow_ups_schedule_complete_cancel_and_missed(policy_due, rm, as_user):
    policy = policy_due(20)
    run(TODAY)
    case = _case(policy)
    client = as_user(rm)
    past = client.post(
        f"{CASES}{case.pk}/follow-ups/",
        {"version": 1, "scheduled_on": (TODAY - timedelta(days=1)).isoformat()},
        format="json",
    )
    assert past.status_code == 400
    first = client.post(
        f"{CASES}{case.pk}/follow-ups/",
        {"version": 1, "scheduled_on": TODAY.isoformat(), "notes": "Call at 11"},
        format="json",
    )
    assert first.status_code == 201, first.content
    second = client.post(
        f"{CASES}{case.pk}/follow-ups/",
        {
            "version": first.json()["version"],
            "scheduled_on": (TODAY + timedelta(days=3)).isoformat(),
        },
        format="json",
    )
    assert second.json()["next_follow_up_on"] == TODAY.isoformat()
    assert client.get(DASHBOARD).json()["cards"]["follow_ups_due_today"] == 1
    ids = [f["id"] for f in second.json()["follow_ups"]]
    done = client.post(
        f"{FOLLOW_UPS}{ids[0]}/complete/", {"outcome": "Quote shared"}, format="json"
    )
    assert done.status_code == 200, done.content
    assert done.json()["next_follow_up_on"] == (TODAY + timedelta(days=3)).isoformat()
    with time_machine.travel(at(TODAY + timedelta(days=5)), tick=False):
        assert client.get(CASES, {"follow_up": "missed"}).json()["count"] == 1
        assert client.get(DASHBOARD).json()["cards"]["follow_ups_missed"] == 1
        cancelled = client.post(
            f"{FOLLOW_UPS}{ids[1]}/cancel/", {"reason": "Client travelling"}, format="json"
        )
        assert cancelled.status_code == 200
        assert cancelled.json()["next_follow_up_on"] is None


def test_overdue_is_a_flag_set_once_and_the_status_is_unchanged(policy_due, rm, as_user):
    policy = policy_due(5)
    run(TODAY)
    case = _case(policy)
    run(TODAY + timedelta(days=5))  # expiry day: not overdue yet
    case.refresh_from_db()
    assert case.overdue_at is None
    for _ in range(2):
        run(TODAY + timedelta(days=6))
    case.refresh_from_db()
    assert case.overdue_at is not None and case.status == "PENDING"
    assert case.events.filter(event_type="OVERDUE_FLAGGED").count() == 1
    with time_machine.travel(at(TODAY + timedelta(days=6)), tick=False):
        row = as_user(rm).get(f"{CASES}{case.pk}/").json()
        assert row["is_overdue"] is True and row["days_to_expiry"] == -1
        assert as_user(rm).get(DASHBOARD).json()["cards"]["overdue_renewals"] == 1


# --- KPIs -------------------------------------------------------------------------------------


def _close(client, case, outcome, reason="r"):
    case.refresh_from_db()
    response = client.post(
        f"{CASES}{case.pk}/close/",
        {"version": case.version, "outcome": outcome, "reason": reason},
        format="json",
    )
    assert response.status_code == 200, response.content


def test_kpi_denominator_cohort_rates_and_status(ins_client, policy_due, rm, manager, as_user):
    # Seven policies due in November 2026 (cohort 2026-11), premiums 10k..70k.
    p = [
        policy_due(d, premium=f"{(i + 1) * 10},000")
        for i, d in enumerate((12, 13, 14, 15, 16, 17, 18))
    ]
    run(TODAY)
    cases = [_case(x) for x in p]
    rita, meera = as_user(rm), as_user(manager)
    # 0: renewed on time; 1: renewed late (completed in December, stays in November);
    # 2: declined; 3: lost; 4: open (pending); 5: not applicable; 6: policy cancelled.
    assert (
        rita.post(f"{POLICIES}{p[0]['id']}/renew/", _renew_body(p[0]), format="json").status_code
        == 200
    )
    client_reached(p[2]["id"])
    _close(rita, cases[2], "DECLINED")
    _close(rita, cases[3], "LOST")
    _close(meera, cases[5], "NOT_APPLICABLE")
    assert (
        ins_client.post(
            f"{POLICIES}{p[6]['id']}/cancel/", {"version": p[6]["version"]}, format="json"
        ).status_code
        == 200
    )
    late_day = TODAY + timedelta(days=22)  # 2 Dec 2026, after the 23 Nov expiry
    # Services directly: the test login session does not survive a 22-day jump.
    with time_machine.travel(at(late_day), tick=False):
        body = _renew_body(p[1])
        body.pop("version")
        for key in ("start_date", "expiry_date"):
            body[key] = date.fromisoformat(body[key])
        cps.renew_policy(
            actor=rm.user,
            policy_id=p[1]["id"],
            version=InsurancePolicy.objects.get(pk=p[1]["id"]).version,
            data=body,
        )
        kpi = reports.kpis(actor=manager.user, params={"cohort": "2026-11"})
        assert (
            reports.kpis(actor=manager.user, params={"cohort": "2026-12"})["total"]["renewed"] == 0
        )
    total = kpi["total"]
    assert (
        total["eligible"],
        total["renewed"],
        total["declined"],
        total["lost"],
        total["open"],
    ) == (5, 2, 1, 1, 1)
    assert kpi["excluded"] == 2  # not applicable + cancelled only
    assert total["conversion_rate"] == 40.0
    assert total["on_time_rate"] == 50.0
    assert total["overdue"] == 1  # the open case is past its 26 Nov expiry on 2 Dec
    # Premium: expiring-term premium of renewed (10k + 20k) / eligible (10+20+30+40+50k).
    assert total["premium_due"] == "150000.00" and total["premium_renewed"] == "30000.00"
    assert total["premium_retention_rate"] == 20.0
    assert total["premium_renewed_new_terms"] == "54000.00"
    assert kpi["status"] == "provisional" and kpi["provisional_reasons"]
    # Close the last case: the November cohort becomes final (month over, all closed).
    with time_machine.travel(at(late_day), tick=False):
        cases[4].refresh_from_db()
        rs.close_case(
            actor=rm.user,
            case_id=cases[4].pk,
            version=cases[4].version,
            outcome="LOST",
            reason="No reply",
        )
        final = reports.kpis(actor=manager.user, params={"cohort": "2026-11"})
    assert final["status"] == "final" and final["total"]["eligible"] == 5


def test_kpi_zero_denominator_and_attribution_without_double_counting(
    policy_due, rm, other, manager, as_user
):
    empty = as_user(manager).get(KPIS, {"cohort": "2027-03"}).json()
    assert empty["total"]["eligible"] == 0 and empty["total"]["conversion_rate"] is None
    assert empty["total"]["premium_retention_rate"] is None
    first, second = policy_due(12), policy_due(14)
    run(TODAY)
    c1, c2 = _case(first), _case(second)
    _close(as_user(rm), c1, "LOST")  # closed while Rita owned it: stays Rita's
    meera = as_user(manager)
    for case in (c1, c2):
        case.refresh_from_db()
    assert (
        meera.post(
            f"{CASES}{c2.pk}/reassign/",
            {"version": c2.version, "employee": other.pk, "reason": "Load"},
            format="json",
        ).status_code
        == 200
    )
    kpi = meera.get(KPIS, {"cohort": "2026-11"}).json()
    rows = {r["employee_name"]: r for r in kpi["employees"]}
    assert rows["Rita Renewals"]["eligible"] == 1 and rows["Rita Renewals"]["lost"] == 1
    assert rows["Omar Other"]["eligible"] == 1 and rows["Omar Other"]["open"] == 1
    assert sum(r["eligible"] for r in kpi["employees"]) == kpi["total"]["eligible"] == 2
    # Staff see only their own row.
    own = as_user(rm).get(KPIS, {"cohort": "2026-11"}).json()
    assert [r["employee_name"] for r in own["employees"]] == ["Rita Renewals"]
    assert own["is_manager"] is False


def test_dashboard_cards_and_pipeline(policy_due, rm, other, manager, as_user):
    policy_due(10)
    policy_due(40)
    policy_due(70)
    policy_due(45, responsible=other)
    run(TODAY)
    body = as_user(rm).get(DASHBOARD).json()
    assert body["cards"]["my_renewals"] == 1
    # Assigned-only: Rita's cards cover only her own policies, never Omar's 45-day policy.
    assert body["cards"]["upcoming_renewals"] == 1  # the 40-day policy, no case yet
    assert body["pipeline"] == {"overdue": 0, "days_0_30": 1, "days_31_60": 1, "days_61_90": 1}
    # The acting manager owns every client here, so their own scope holds all four policies.
    everything = as_user(manager).get(DASHBOARD).json()
    assert everything["cards"]["upcoming_renewals"] == 2  # 40 and 45 days, no case yet
    assert everything["pipeline"] == {
        "overdue": 0,
        "days_0_30": 1,
        "days_31_60": 2,
        "days_61_90": 1,
    }
    mine = as_user(rm).get(DASHBOARD, {"scope": "mine"}).json()
    assert mine["pipeline"] == {"overdue": 0, "days_0_30": 1, "days_31_60": 1, "days_61_90": 1}
    assert as_user(rm).get(DASHBOARD, {"scope": "bad"}).status_code == 400


# --- audit and database protection -------------------------------------------------------------


def test_actions_are_audited_without_personal_data(policy_due, rm, as_user):
    policy = policy_due(20)
    run(TODAY)
    case = _case(policy)
    as_user(rm).post(
        f"{CASES}{case.pk}/contact/",
        {"version": 1, "client_response": "NO_RESPONSE", "note": "Kavita did not pick up"},
        format="json",
    )
    rows = AuditLog.objects.filter(entity_type="insurance_renewal_case", entity_id=str(case.pk))
    actions = set(rows.values_list("action", flat=True))
    assert {
        "insurance.renewal_created",
        "insurance.renewal_task_created",
        "insurance.renewal_contact_recorded",
    } <= actions
    assert all("Kavita" not in str(r.new_value or "") + str(r.context or "") for r in rows)


def test_history_and_ledger_rows_cannot_be_changed_or_deleted(policy_due):
    policy = policy_due(20)
    run(TODAY)
    case = _case(policy)
    event = case.events.first()
    with pytest.raises(IntegrityError), transaction.atomic():
        RenewalCaseEvent.objects.filter(pk=event.pk).update(changes={})
    with pytest.raises(IntegrityError), transaction.atomic():
        RenewalCaseEvent.objects.filter(pk=event.pk).delete()
    with pytest.raises(IntegrityError), transaction.atomic():
        RenewalCase.objects.filter(pk=case.pk).delete()
    with pytest.raises(IntegrityError), transaction.atomic():
        RenewalReminder.objects.filter(term=case.term).delete()
    with pytest.raises(IntegrityError), transaction.atomic():
        RenewalReminder.objects.create(term=case.term, milestone=30, outcome="SENT")


def test_only_the_insurance_manager_role_makes_a_renewal_manager(manager, rm):
    from django.contrib.auth.models import Permission

    assert rs.is_renewal_manager(manager.user)
    perm = Permission.objects.get(content_type__app_label="insurance", codename="manage_renewals")
    rm.user.user_permissions.add(perm)  # a direct permission does not count
    assert not rs.is_renewal_manager(rm.user)


# --- history from before renewal management ---------------------------------------------------


def test_a_patch1_decline_is_carried_over_when_the_case_opens(policy_due, rm, ins_user):
    from apps.insurance.models import InsurancePolicyEvent as Event

    policy = policy_due(20)
    term = InsurancePolicyTerm.objects.get(policy_id=policy["id"])
    Event.objects.create(
        policy_id=policy["id"],
        term=term,
        event_type="RENEWAL_DECLINED",
        actor=ins_user,
        changes={"reason": "Declined before cases existed"},
    )
    run(TODAY)
    case = _case(policy)
    assert case.status == "DECLINED" and case.close_reason == "Declined before cases existed"
    assert case.task_id is None and not _notes("INS_RENEWAL_CASE").exists()


def test_backfill_is_a_dry_run_by_default_and_additive(ins_client, policy_due, rm):
    from io import StringIO

    from django.core.management import call_command

    policy = policy_due(50)
    response = ins_client.post(
        f"{POLICIES}{policy['id']}/renew/", _renew_body(policy), format="json"
    )
    assert response.status_code == 200
    assert RenewalCase.objects.count() == 1
    # Simulate history from before renewal management: a renewed term with no case.
    old = policy_due(45, name="Arun Mehta")
    term = InsurancePolicyTerm.objects.get(policy_id=old["id"])
    InsurancePolicyTerm.objects.create(
        policy_id=old["id"],
        sequence=2,
        policy_number="LEGACY-2",
        premium_amount=1,
        premium_frequency="ANNUAL",
        start_date=term.expiry_date + timedelta(days=1),
        expiry_date=term.expiry_date + timedelta(days=365),
        renewed_from=term,
        renewed_on=TODAY - timedelta(days=3),
        created_by=rm.user,
    )
    out = StringIO()
    call_command("backfill_renewal_cases", stdout=out)
    assert "Renewed terms without a case: 1" in out.getvalue() and "Dry run" in out.getvalue()
    assert RenewalCase.objects.count() == 1
    call_command("backfill_renewal_cases", "--apply", stdout=StringIO())
    call_command("backfill_renewal_cases", "--apply", stdout=StringIO())  # rerun: nothing new
    backfilled = RenewalCase.objects.get(term=term)
    assert backfilled.status == "RENEWED" and backfilled.renewed_on == TODAY - timedelta(days=3)
    assert backfilled.outcome_owner is None  # not recorded historically: never guessed
    assert RenewalCase.objects.count() == 2


# --- assigned-only scope: reassignment, task move, assignment side effects -------------------

UNASSIGNED = "/api/v1/insurance/unassigned-clients/"
CLIENTS_URL = "/api/v1/insurance/clients/"


@pytest.fixture
def second_manager(make_member):
    """Another Insurance Manager with no records of their own: a manager sees no more than the
    assigned-only scope, so this one reaches nothing of the acting manager's cases."""
    return make_member(
        "mgr.two@example.com",
        full_name="Second Manager",
        held=(roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER),
    )


def test_a_manager_cannot_reassign_a_case_outside_their_own_scope(
    policy_due, rm, other, second_manager, client_for
):
    policy = policy_due(20)
    run(TODAY)
    case = _case(policy)
    api = client_for(second_manager)
    assert api.get(f"{CASES}{case.pk}/").status_code == 404
    response = api.post(
        f"{CASES}{case.pk}/reassign/",
        {"version": case.version, "employee": other.pk, "reason": "Take over"},
        format="json",
    )
    assert response.status_code == 404  # identical to a missing case
    assert (
        api.post(
            f"{CASES}999999/reassign/",
            {"version": 1, "employee": other.pk, "reason": "x"},
            format="json",
        ).status_code
        == 404
    )
    case.refresh_from_db()
    assert case.assigned_to == rm
    assert Task.objects.get(pk=case.task_id).assigned_to == rm


def test_reassignment_inside_the_managers_scope_makes_the_case_visible_to_the_new_assignee(
    policy_due, rm, other, manager, as_user
):
    policy = policy_due(20)
    run(TODAY)
    case = _case(policy)
    assert as_user(other).get(f"{CASES}{case.pk}/").status_code == 404  # before
    response = as_user(manager).post(
        f"{CASES}{case.pk}/reassign/",
        {"version": case.version, "employee": other.pk, "reason": "Rita on leave"},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert as_user(other).get(f"{CASES}{case.pk}/").status_code == 200  # after
    assert as_user(other).get(CASES).json()["count"] == 1


def test_the_case_task_moves_only_when_it_is_the_cases_own_open_task_and_the_assignee_is_valid(
    policy_due, rm, other, manager, as_user, make_member, ops_department
):
    policy, second = policy_due(20), policy_due(21)
    run(TODAY)
    case, case_two = _case(policy), _case(second)
    outsider = Employee.objects.get(
        user=make_member("ops.only@example.com", held=(roles.EMPLOYEE,), department=ops_department)
    )
    # An employee without Insurance access / outside INS is refused and nothing moves.
    refused = as_user(manager).post(
        f"{CASES}{case.pk}/reassign/",
        {"version": case.version, "employee": outsider.pk, "reason": "Load"},
        format="json",
    )
    assert refused.status_code == 400
    assert Task.objects.get(pk=case.task_id).assigned_to == rm
    # Direct service check: an OPS employee never receives the task.
    rs._move_case_task(case, outsider, actor=manager.user)
    assert Task.objects.get(pk=case.task_id).assigned_to == rm
    # Only case.task moves: the sibling case's task stays with Rita.
    ok = as_user(manager).post(
        f"{CASES}{case.pk}/reassign/",
        {"version": case.version, "employee": other.pk, "reason": "Rita on leave"},
        format="json",
    )
    assert ok.status_code == 200, ok.content
    assert Task.objects.get(pk=case.task_id).assigned_to == other
    assert Task.objects.get(pk=case_two.task_id).assigned_to == rm
    assert Task.objects.count() == 2
    # A finished task is not moved: complete Rita's second task, then reassign its case.
    task = Task.objects.get(pk=case_two.task_id)
    task = task_services.start_task(actor=rm.user, task=task, version=task.version)
    task_services.complete_task(
        actor=rm.user, task=task, version=task.version, work_response="Done"
    )
    case_two.refresh_from_db()
    moved = as_user(manager).post(
        f"{CASES}{case_two.pk}/reassign/",
        {"version": case_two.version, "employee": other.pk, "reason": "Load"},
        format="json",
    )
    assert moved.status_code == 200, moved.content
    case_two.refresh_from_db()
    assert case_two.assigned_to == other  # the case moves ...
    done = Task.objects.get(pk=case_two.task_id)
    assert done.assigned_to == rm  # ... the closed task stays put


def _unowned_client_with_policy(make_client, make_policy):
    """A client and policy nobody owns (as after a CRM-created client): built by clearing the
    owner in the database, the way the verified-transaction hook leaves them."""
    from apps.insurance.models import InsuranceClient

    client = make_client(name="Unowned Client", mobile="9000011111")
    policy = make_policy(
        client,
        policy_number="UNOWNED-1",
        start_date=(TODAY + timedelta(days=20) - timedelta(days=364)).isoformat(),
        expiry_date=(TODAY + timedelta(days=20)).isoformat(),
    )
    InsurancePolicy.objects.filter(pk=policy["id"]).update(responsible_employee=None)
    InsuranceClient.objects.filter(pk=client["id"]).update(responsible_employee=None)
    return client, policy


def test_assigning_a_client_moves_its_policies_and_open_cases_with_task_and_audit(
    ins_client, make_client, make_policy, rm, frozen_today, as_user
):
    from apps.insurance.models import InsuranceClientEvent

    client, policy = _unowned_client_with_policy(make_client, make_policy)
    run(TODAY)
    case = _case(policy)
    assert case.assigned_to is None and case.task_id is None  # nobody owns it yet
    # Unowned: invisible to the former owner, listed in the manager queue only.
    assert ins_client.get(f"{CLIENTS_URL}{client['id']}/").status_code == 404
    assert [r["id"] for r in ins_client.get(UNASSIGNED).json()["results"]] == [client["id"]]
    assert as_user(rm).get(UNASSIGNED).status_code == 403
    assert (
        as_user(rm)
        .post(
            f"{CLIENTS_URL}{client['id']}/assign/",
            {"version": 1, "responsible_employee": rm.pk},
            format="json",
        )
        .status_code
        == 403
    )
    version = ins_client.get(UNASSIGNED).json()["results"][0]["version"]
    response = ins_client.post(
        f"{CLIENTS_URL}{client['id']}/assign/",
        {"version": version, "responsible_employee": rm.pk},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert response.json()["responsible_employee"]["id"] == rm.pk  # returned though out of scope
    # Side effects, one transaction: the client, its unowned policy and its open case follow.
    assert InsurancePolicy.objects.get(pk=policy["id"]).responsible_employee == rm
    case.refresh_from_db()
    assert case.assigned_to == rm and Task.objects.get(pk=case.task_id).assigned_to == rm
    assert _notes("INS_RENEWAL_CASE", rm.user).count() == 1
    assert (
        InsuranceClientEvent.objects.filter(client_id=client["id"], event_type="ASSIGNED").count()
        == 1
    )
    assert InsurancePolicyEvent.objects.filter(
        policy_id=policy["id"], event_type="UPDATED"
    ).exists()
    assert (
        AuditLog.objects.filter(entity_type="insurance_client", entity_id=str(client["id"])).count()
        >= 2
    )
    # Rita now sees the client; the manager no longer does; the queue is empty.
    assert as_user(rm).get(f"{CLIENTS_URL}{client['id']}/").status_code == 200
    assert ins_client.get(f"{CLIENTS_URL}{client['id']}/").status_code == 404
    assert ins_client.get(UNASSIGNED).json()["results"] == []


def test_assign_refuses_an_employee_who_cannot_work_insurance(
    ins_client, make_client, make_policy, make_member, ops_department, frozen_today
):
    client, _ = _unowned_client_with_policy(make_client, make_policy)
    version = ins_client.get(UNASSIGNED).json()["results"][0]["version"]
    ops = Employee.objects.get(
        user=make_member(
            "ops.assign@example.com", held=(roles.EMPLOYEE,), department=ops_department
        )
    )
    response = ins_client.post(
        f"{CLIENTS_URL}{client['id']}/assign/",
        {"version": version, "responsible_employee": ops.pk},
        format="json",
    )
    assert response.status_code == 400 and "responsible_employee" in response.json()["fields"]


def test_receipts_and_client_history_are_visible_only_to_the_responsible_employee(
    ins_client, plain_client, plain_user, make_client, make_policy, frozen_today
):
    client = make_client()
    make_policy(client, policy_number="VIS-1", responsible_employee=plain_user.employee.pk)
    # The policy holder can see the client itself ...
    assert plain_client.get(f"{CLIENTS_URL}{client['id']}/").status_code == 200
    # ... but receipts and history belong to the responsible employee only (empty list).
    for suffix in ("business-receipts/", "history/"):
        shown = plain_client.get(f"{CLIENTS_URL}{client['id']}/{suffix}")
        assert shown.status_code == 200 and shown.json() == [], suffix
    owner_history = ins_client.get(f"{CLIENTS_URL}{client['id']}/history/").json()
    assert [row["event_type"] for row in owner_history][:1] == ["CREATED"]
