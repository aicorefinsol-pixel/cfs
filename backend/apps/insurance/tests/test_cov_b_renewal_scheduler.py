# ruff: noqa: F811  (pytest fixtures are imported from cov_b_support and then requested by name)
"""Renewal scheduler and follow-up rules: how the due date is worded, who is told, what is
skipped when the owner can no longer take the work, recovery windows, and the follow-up
completion / cancellation guards."""

from datetime import timedelta

import pytest
import time_machine

from apps.core.errors import FieldValidationError
from apps.insurance import renewal_services as rs
from apps.insurance.errors import (
    InsuranceAccessDenied,
    InsuranceStateConflict,
    RenewalFollowUpNotFound,
)
from apps.insurance.models import (
    InsurancePolicy,
    RenewalCase,
    RenewalCaseEvent,
    RenewalFollowUp,
    RenewalReminder,
)
from apps.org.models import Employee

from .cov_b_support import (  # noqa: F401  (fixtures + helpers)
    CASES,
    FOLLOW_UPS,
    TODAY,
    as_user,
    at,
    case_of,
    company,
    converted_prospect,
    frozen_today,
    ins_user,
    make_client,
    make_policy,
    manager,
    notes,
    other,
    plain_client,
    plain_user,
    policy_due,
    rm,
    run,
    share_via_policy,
)

pytestmark = pytest.mark.django_db


def _body_for(policy, user):
    number = case_of(policy).term.policy_number
    [note] = [n for n in notes("INS_RENEWAL_CASE", user) if f"policy {number}" in n.body]
    return note.body


# --- wording and recovery windows --------------------------------------------------------------


def test_the_case_notice_words_the_due_date_by_how_far_away_it_is(policy_due, rm):
    tomorrow, today, yesterday, earlier = (
        policy_due(1),
        policy_due(0),
        policy_due(-1),
        policy_due(-3),
    )
    result = run(TODAY)
    assert result["cases_created"] == 4 and result["assignees_notified"] == 4
    assert "expires tomorrow (11 Nov 2026)" in _body_for(tomorrow, rm.user)
    assert "expires today (10 Nov 2026)" in _body_for(today, rm.user)
    assert "expired 1 day ago (09 Nov 2026)" in _body_for(yesterday, rm.user)
    assert "expired 3 days ago (07 Nov 2026)" in _body_for(earlier, rm.user)


def test_a_term_that_expired_beyond_the_catch_up_window_gets_no_case(policy_due):
    inside = policy_due(-(rs.CASE_CATCH_UP_DAYS - 1), name="Inside Ishaan")
    outside = policy_due(-(rs.CASE_CATCH_UP_DAYS + 5), name="Outside Omkar")
    result = run(TODAY)
    assert result["cases_created"] == 1
    assert RenewalCase.objects.get().policy_id == inside["id"]
    assert not RenewalCase.objects.filter(policy_id=outside["id"]).exists()
    assert not RenewalReminder.objects.filter(term__policy_id=outside["id"]).exists()


def test_a_lapsed_policy_still_gets_its_case_and_a_cancelled_one_does_not(policy_due, rm):
    lapsed = policy_due(10, name="Lapsed Leela")
    cancelled = policy_due(11, name="Cancelled Chitra")
    InsurancePolicy.objects.filter(pk=lapsed["id"]).update(status="LAPSED")
    InsurancePolicy.objects.filter(pk=cancelled["id"]).update(status="CANCELLED")
    result = run(TODAY)
    assert result["cases_created"] == 1
    assert case_of(lapsed).assigned_to == rm
    assert not RenewalCase.objects.filter(policy_id=cancelled["id"]).exists()


# --- who is told, and what is skipped ----------------------------------------------------------


def test_the_advance_notice_is_skipped_when_the_responsible_employee_is_inactive(policy_due, rm):
    policy = policy_due(60)
    Employee.objects.filter(pk=rm.pk).update(is_active=False)
    result = run(TODAY)
    assert result["reminders_sent"] == 0 and result["reminders_skipped"] == 1
    term_id = InsurancePolicy.objects.get(pk=policy["id"]).current_term_id
    row = RenewalReminder.objects.get(term_id=term_id, milestone=60)
    assert row.outcome == "SKIPPED" and "inactive" in row.detail and row.recipient is None
    assert not notes("INS_RENEWAL_DUE").exists()
    run(TODAY)  # a rerun does not record or send anything again
    assert RenewalReminder.objects.filter(term_id=term_id).count() == 1


def test_a_reminder_is_skipped_when_the_assignee_lost_their_access_after_assignment(policy_due, rm):
    policy = policy_due(20)
    run(TODAY)
    case = case_of(policy)
    assert case.assigned_to == rm
    rm.user.is_active = False
    rm.user.save(update_fields=["is_active"])
    run(TODAY + timedelta(days=5))  # 15 days left: the 15-day milestone
    row = RenewalReminder.objects.get(term=case.term, milestone=15)
    assert row.outcome == "SKIPPED" and "no Insurance access" in row.detail
    assert not notes("INS_RENEWAL_DUE").exists()


def test_reminders_after_a_hand_over_go_to_the_new_assignee(policy_due, rm, manager, as_user):
    policy = policy_due(20)
    run(TODAY)
    case = case_of(policy)
    moved = as_user(manager).post(
        f"{CASES}{case.pk}/reassign/",
        {"version": case.version, "employee": manager.pk, "reason": "Rita is on leave"},
        format="json",
    )
    assert moved.status_code == 200, moved.content
    run(TODAY + timedelta(days=5))
    reminder = RenewalReminder.objects.get(term=case.term, milestone=15)
    assert reminder.outcome == "SENT" and reminder.recipient == manager.user
    assert notes("INS_RENEWAL_DUE", manager.user).count() == 1
    assert not notes("INS_RENEWAL_DUE", rm.user).exists()


def test_an_unassigned_case_is_flagged_to_the_managers_and_its_reminders_say_so(
    policy_due, manager
):
    policy = policy_due(20, responsible=None)
    run(TODAY)
    case = case_of(policy)
    assert case.assigned_to is None
    run(TODAY + timedelta(days=5))
    row = RenewalReminder.objects.get(term=case.term, milestone=15)
    assert row.outcome == "SKIPPED" and row.detail == "Case not assigned."
    assert notes("INS_RENEWAL_FLAG", manager.user).count() == 1


def test_a_closed_case_stops_all_further_reminders_and_is_never_flagged_overdue(
    policy_due, rm, as_user
):
    policy = policy_due(5)
    run(TODAY)
    case = case_of(policy)
    closed = as_user(rm).post(
        f"{CASES}{case.pk}/close/",
        {"version": case.version, "outcome": "LOST", "reason": "Went elsewhere"},
        format="json",
    )
    assert closed.status_code == 200, closed.content
    before = notes("INS_RENEWAL_DUE").count()
    result = run(TODAY + timedelta(days=9))  # four days after expiry
    assert result["reminders_sent"] == 0 and result["overdue_flagged"] == 0
    assert notes("INS_RENEWAL_DUE").count() == before
    case.refresh_from_db()
    assert case.overdue_at is None and case.status == "LOST"
    assert not RenewalCaseEvent.objects.filter(case=case, event_type="OVERDUE_FLAGGED").exists()


def test_each_scheduler_run_reports_what_it_did_and_a_second_run_does_nothing(policy_due):
    policy_due(25)
    policy_due(26, responsible=None, name="Nobody Nita")
    first = run(TODAY)
    assert first["as_of"] == TODAY.isoformat()
    assert first["cases_created"] == 2 and first["cases_unassigned"] == 1
    assert first["assignees_notified"] == 1
    second = run(TODAY)
    assert second["cases_created"] == 0 and second["reminders_sent"] == 0
    assert second["overdue_flagged"] == 0


def test_the_scheduler_task_returns_the_run_summary(policy_due):
    from apps.insurance.tasks import run_renewal_schedule_task

    policy_due(25)
    with time_machine.travel(at(TODAY), tick=False):
        summary = run_renewal_schedule_task()
    assert summary["cases_created"] == 1 and summary["as_of"] == TODAY.isoformat()
    assert RenewalCase.objects.count() == 1


# --- follow-up guards ---------------------------------------------------------------------------


@pytest.fixture
def follow_up(policy_due, rm, as_user):
    policy = policy_due(20)
    run(TODAY)
    case = case_of(policy)
    response = as_user(rm).post(
        f"{CASES}{case.pk}/follow-ups/",
        {"version": case.version, "scheduled_on": TODAY.isoformat(), "notes": "Call back"},
        format="json",
    )
    assert response.status_code == 201, response.content
    return RenewalFollowUp.objects.get(case=case)


def test_a_follow_up_cannot_be_completed_in_the_future_or_twice(follow_up, rm, as_user):
    client = as_user(rm)
    url = f"{FOLLOW_UPS}{follow_up.pk}/complete/"
    future = client.post(
        url,
        {"completed_on": (TODAY + timedelta(days=3)).isoformat(), "outcome": "Done"},
        format="json",
    )
    assert future.status_code == 400
    assert future.json()["fields"]["completed_on"] == ["Cannot be in the future."]
    no_outcome = client.post(url, {"outcome": " "}, format="json")
    assert no_outcome.status_code == 400 and "outcome" in no_outcome.json()["fields"]
    follow_up.refresh_from_db()
    assert follow_up.status == "SCHEDULED"
    with time_machine.travel(at(TODAY), tick=False):
        done = client.post(url, {"outcome": "Spoke to client"}, format="json")
        assert done.status_code == 200, done.content
        again = client.post(url, {"outcome": "Spoke again"}, format="json")
    assert again.status_code == 409
    assert again.json()["message"] == "This follow-up is not open."
    follow_up.refresh_from_db()
    assert follow_up.status == "COMPLETED" and follow_up.outcome == "Spoke to client"
    assert follow_up.completed_on == TODAY


def test_a_follow_up_can_be_completed_with_an_earlier_day_but_not_cancelled_afterwards(
    follow_up, rm, as_user
):
    client = as_user(rm)
    with time_machine.travel(at(TODAY), tick=False):
        done = client.post(
            f"{FOLLOW_UPS}{follow_up.pk}/complete/",
            {"completed_on": (TODAY - timedelta(days=1)).isoformat(), "outcome": "Phoned"},
            format="json",
        )
        assert done.status_code == 200, done.content
        cancel = client.post(
            f"{FOLLOW_UPS}{follow_up.pk}/cancel/", {"reason": "too late"}, format="json"
        )
    assert cancel.status_code == 409
    follow_up.refresh_from_db()
    assert follow_up.completed_on == TODAY - timedelta(days=1) and follow_up.status == "COMPLETED"


def test_cancelling_needs_a_reason_and_only_works_on_a_scheduled_follow_up(follow_up, rm, as_user):
    client = as_user(rm)
    url = f"{FOLLOW_UPS}{follow_up.pk}/cancel/"
    assert client.post(url, {"reason": "  "}, format="json").status_code == 400
    cancelled = client.post(url, {"reason": "Client travelling"}, format="json")
    assert cancelled.status_code == 200, cancelled.content
    again = client.post(url, {"reason": "again"}, format="json")
    assert again.status_code == 409
    follow_up.refresh_from_db()
    assert follow_up.status == "CANCELLED" and follow_up.outcome == "Client travelling"


def test_follow_ups_of_other_peoples_cases_answer_404_for_strangers_and_403_for_colleagues(
    follow_up, other, plain_user, plain_client, as_user
):
    stranger = as_user(other)
    for action, body in (("complete", {"outcome": "x"}), ("cancel", {"reason": "x"})):
        url = f"{FOLLOW_UPS}{follow_up.pk}/{action}/"
        missing = stranger.post(f"{FOLLOW_UPS}999999/{action}/", body, format="json")
        denied = stranger.post(url, body, format="json")
        assert denied.status_code == missing.status_code == 404
        assert denied.json() == missing.json()
    # A colleague who can see the case through the policy but is not its assignee is refused.
    InsurancePolicy.objects.filter(pk=follow_up.case.policy_id).update(
        responsible_employee=plain_user.employee
    )
    refused = plain_client.post(
        f"{FOLLOW_UPS}{follow_up.pk}/complete/", {"outcome": "x"}, format="json"
    )
    assert refused.status_code == 403
    follow_up.refresh_from_db()
    assert follow_up.status == "SCHEDULED"


def test_the_follow_up_services_validate_dates_and_access(follow_up, rm, make_member):
    case = follow_up.case
    with pytest.raises(FieldValidationError) as caught:
        rs.schedule_follow_up(actor=rm.user, case_id=case.pk, version=case.version, data={})
    assert caught.value.fields == {"scheduled_on": ["This field is required."]}
    with pytest.raises(FieldValidationError) as caught:
        rs.schedule_follow_up(
            actor=rm.user,
            case_id=case.pk,
            version=case.version,
            data={"scheduled_on": "next week"},
        )
    assert caught.value.fields == {"scheduled_on": ["Use the format YYYY-MM-DD."]}
    with time_machine.travel(at(TODAY), tick=False):
        with pytest.raises(FieldValidationError) as caught:
            rs.complete_follow_up(
                actor=rm.user,
                follow_up_id=follow_up.pk,
                data={"completed_on": "yesterday", "outcome": "x"},
            )
        assert caught.value.fields == {"completed_on": ["Use the format YYYY-MM-DD."]}
        done = rs.complete_follow_up(
            actor=rm.user,
            follow_up_id=follow_up.pk,
            data={"completed_on": TODAY, "outcome": "Typed date works"},
        )
    assert done.completed_on == TODAY
    with pytest.raises(InsuranceStateConflict):
        rs.cancel_follow_up(actor=rm.user, follow_up_id=follow_up.pk, reason="late")
    with pytest.raises(RenewalFollowUpNotFound):
        rs.cancel_follow_up(actor=rm.user, follow_up_id=987654, reason="x")
    from apps.accounts import roles

    outsider = make_member("nobody2@example.com", held=(roles.EMPLOYEE,))
    with pytest.raises(InsuranceAccessDenied):
        rs.complete_follow_up(actor=outsider, follow_up_id=follow_up.pk, data={})
    with pytest.raises(InsuranceAccessDenied):
        rs.cancel_follow_up(actor=outsider, follow_up_id=follow_up.pk, reason="x")
