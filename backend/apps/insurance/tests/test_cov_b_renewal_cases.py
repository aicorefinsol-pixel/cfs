# ruff: noqa: F811  (pytest fixtures are imported from cov_b_support and then requested by name)
"""Renewal case actions through the public API: input validation, closed-case refusals,
status rules, reopen / reassign edge cases and who may work an unassigned case."""

from datetime import timedelta
from io import StringIO

import pytest
import time_machine
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.accounts import roles
from apps.core.errors import FieldValidationError
from apps.insurance import renewal_services as rs
from apps.insurance.errors import (
    InsuranceAccessDenied,
    InsuranceRecordVersionConflict,
    RenewalCaseNotFound,
)
from apps.insurance.models import (
    InsurancePolicy,
    InsurancePolicyEvent,
    RenewalCase,
    RenewalCaseEvent,
)
from apps.org.models import Employee
from apps.tasks.models import Task

from .client_policy.support import client_reached
from .cov_b_support import (  # noqa: F401  (fixtures + helpers)
    CASES,
    POLICIES,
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
    other,
    plain_client,
    plain_user,
    policy_due,
    rm,
    run,
    share_via_policy,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def open_case(policy_due):
    """An open (PENDING) case of Rita's policy, 20 days from expiry."""
    policy = policy_due(20)
    run(TODAY)
    return case_of(policy)


def _post(client, case, action, body, version=None):
    body = {"version": version or case.version, **body}
    return client.post(f"{CASES}{case.pk}/{action}/", body, format="json")


# --- contact ----------------------------------------------------------------------------------


def test_contact_rejects_a_future_time_a_bad_response_and_an_unknown_status(open_case, rm, as_user):
    client = as_user(rm)
    future = (timezone.now() + timedelta(days=2)).isoformat()
    refused = _post(
        client,
        open_case,
        "contact",
        {"client_response": "INTERESTED", "contacted_at": future},
    )
    assert refused.status_code == 400
    assert refused.json()["fields"]["contacted_at"] == ["Cannot be in the future."]
    bad_response = _post(client, open_case, "contact", {"client_response": "MAYBE"})
    assert bad_response.status_code == 400 and "client_response" in bad_response.json()["fields"]
    unknown_status = _post(
        client, open_case, "contact", {"client_response": "INTERESTED", "status": "FROZEN"}
    )
    assert unknown_status.status_code == 400
    open_case.refresh_from_db()
    assert open_case.status == "PENDING" and open_case.last_contact_at is None


def test_contact_may_choose_a_valid_status_but_not_an_outcome_or_a_way_back(open_case, rm, as_user):
    client = as_user(rm)
    closed_status = _post(
        client, open_case, "contact", {"client_response": "INTERESTED", "status": "LOST"}
    )
    assert closed_status.status_code == 400
    assert "outcome action" in closed_status.json()["fields"]["status"][0]
    moved = _post(
        client,
        open_case,
        "contact",
        {"client_response": "NO_RESPONSE", "status": "AWAITING_CLIENT"},
    )
    assert moved.status_code == 200, moved.content
    assert moved.json()["status"] == "AWAITING_CLIENT"
    # The same status again is a plain contact note; a way back to Pending is refused.
    same = _post(
        client,
        open_case,
        "contact",
        {"client_response": "NO_RESPONSE", "status": "AWAITING_CLIENT"},
        version=moved.json()["version"],
    )
    assert same.status_code == 200, same.content
    back = _post(
        client,
        open_case,
        "contact",
        {"client_response": "NO_RESPONSE", "status": "PENDING"},
        version=same.json()["version"],
    )
    assert back.status_code == 409
    quote_without_amount = _post(
        client,
        open_case,
        "contact",
        {"client_response": "INTERESTED", "status": "QUOTATION_SENT"},
        version=same.json()["version"],
    )
    assert quote_without_amount.status_code == 400
    assert "quotation_amount" in quote_without_amount.json()["fields"]


def test_an_earlier_contact_time_never_moves_the_last_contact_back(open_case, rm, as_user):
    client = as_user(rm)
    recent = (timezone.now() - timedelta(hours=1)).isoformat()
    older = (timezone.now() - timedelta(days=3)).isoformat()
    first = _post(
        client, open_case, "contact", {"client_response": "INTERESTED", "contacted_at": recent}
    )
    assert first.status_code == 200, first.content
    second = _post(
        client,
        open_case,
        "contact",
        {"client_response": "INTERESTED", "contacted_at": older},
        version=first.json()["version"],
    )
    assert second.status_code == 200
    assert second.json()["last_contact_at"] == first.json()["last_contact_at"]


@pytest.mark.parametrize("raw", ["not-a-time", "2026-13-45T10:00"])
def test_contact_time_must_be_a_valid_datetime(open_case, rm, raw):
    # Reaches the service directly: the serializer would already turn this away over HTTP.
    with pytest.raises(FieldValidationError) as caught:
        rs.record_contact(
            actor=rm.user,
            case_id=open_case.pk,
            version=open_case.version,
            data={"client_response": "INTERESTED", "contacted_at": raw},
        )
    assert caught.value.fields == {"contacted_at": ["Enter a valid date and time."]}


def test_a_naive_contact_time_is_read_as_ist_and_a_z_suffix_as_utc(open_case, rm):
    with time_machine.travel(at(TODAY, 12), tick=False):
        case = rs.record_contact(
            actor=rm.user,
            case_id=open_case.pk,
            version=open_case.version,
            data={"client_response": "INTERESTED", "contacted_at": "2026-11-10T09:30:00"},
        )
        naive_read_as_ist = case.last_contact_at
        later = rs.record_contact(
            actor=rm.user,
            case_id=open_case.pk,
            version=case.version,
            data={"client_response": "INTERESTED", "contacted_at": "2026-11-10T05:00:00Z"},
        )
    assert naive_read_as_ist.utcoffset() == timedelta(hours=5, minutes=30)
    assert (naive_read_as_ist.hour, naive_read_as_ist.minute) == (9, 30)
    # 05:00 UTC (10:30 IST) is later than 09:30 IST, so it becomes the last contact.
    assert later.last_contact_at.utcoffset() == timedelta(0)
    assert later.last_contact_at.hour == 5


# --- case edits -------------------------------------------------------------------------------


def test_edit_refuses_unknown_fields_empty_edits_and_bad_amounts(open_case, rm, as_user):
    client = as_user(rm)
    unchanged = client.patch(
        f"{CASES}{open_case.pk}/",
        {"version": open_case.version, "remarks": ""},
        format="json",
    )
    assert unchanged.status_code == 400
    assert unchanged.json()["fields"]["non_field_errors"] == ["Nothing was changed."]
    unknown = client.patch(
        f"{CASES}{open_case.pk}/",
        {"version": open_case.version, "assigned_to": rm.pk},
        format="json",
    )
    assert unknown.status_code == 400
    with pytest.raises(FieldValidationError) as caught:  # the service refuses it as well
        rs.update_case(
            actor=rm.user,
            case_id=open_case.pk,
            version=open_case.version,
            data={"assigned_to": rm.pk, "due_date": "2027-01-01"},
        )
    assert sorted(caught.value.fields) == ["assigned_to", "due_date"]
    bad_amount = client.patch(
        f"{CASES}{open_case.pk}/",
        {"version": open_case.version, "quotation_amount": "twenty"},
        format="json",
    )
    assert bad_amount.status_code == 400 and "quotation_amount" in bad_amount.json()["fields"]


def test_a_sent_quotation_cannot_lose_its_amount_and_a_response_can_be_cleared(
    open_case, rm, as_user
):
    client = as_user(rm)
    sent = client.patch(
        f"{CASES}{open_case.pk}/",
        {
            "version": open_case.version,
            "status": "QUOTATION_SENT",
            "quotation_amount": "30,000",
            "client_response": "INTERESTED",
        },
        format="json",
    )
    assert sent.status_code == 200, sent.content
    assert sent.json()["client_response"] == "INTERESTED"
    wiped = client.patch(
        f"{CASES}{open_case.pk}/",
        {"version": sent.json()["version"], "quotation_amount": None},
        format="json",
    )
    assert wiped.status_code == 400
    assert "needs the quotation amount" in wiped.json()["fields"]["quotation_amount"][0]
    cleared = client.patch(
        f"{CASES}{open_case.pk}/",
        {"version": sent.json()["version"], "client_response": ""},
        format="json",
    )
    assert cleared.status_code == 200 and cleared.json()["client_response"] == ""
    open_case.refresh_from_db()
    assert str(open_case.quotation_amount) == "30000.00"


def test_the_service_checks_the_response_and_the_version_type(open_case, rm):
    with pytest.raises(FieldValidationError) as caught:
        rs.update_case(
            actor=rm.user,
            case_id=open_case.pk,
            version=open_case.version,
            data={"client_response": "SOMETIMES"},
        )
    assert caught.value.fields == {"client_response": ["Unknown response."]}
    with pytest.raises(FieldValidationError) as caught:
        rs.update_case(actor=rm.user, case_id=open_case.pk, version="abc", data={"remarks": "x"})
    assert caught.value.fields == {"version": ["Send the record version."]}
    with pytest.raises(InsuranceRecordVersionConflict):
        rs.update_case(
            actor=rm.user,
            case_id=open_case.pk,
            version=open_case.version + 5,
            data={"remarks": "x"},
        )
    with pytest.raises(RenewalCaseNotFound):
        rs.update_case(actor=rm.user, case_id=987654, version=1, data={"remarks": "x"})


def test_remarks_longer_than_the_limit_are_refused_by_the_service(open_case, rm):
    with pytest.raises(FieldValidationError) as caught:
        rs.update_case(
            actor=rm.user,
            case_id=open_case.pk,
            version=open_case.version,
            data={"remarks": "x" * (rs.MAX_TEXT + 1)},
        )
    assert caught.value.fields == {"remarks": [f"At most {rs.MAX_TEXT} characters."]}


def test_the_service_refuses_a_user_without_insurance_access(open_case, make_member):
    outsider = make_member("nobody@example.com", held=(roles.EMPLOYEE,))
    for call in (
        lambda: rs.update_case(actor=outsider, case_id=open_case.pk, version=1, data={}),
        lambda: rs.record_contact(actor=outsider, case_id=open_case.pk, version=1, data={}),
        lambda: rs.reopen_case(actor=outsider, case_id=open_case.pk, version=1, reason="x"),
        lambda: rs.close_case(
            actor=outsider, case_id=open_case.pk, version=1, outcome="LOST", reason="x"
        ),
    ):
        with pytest.raises(InsuranceAccessDenied):
            call()


# --- closed cases -----------------------------------------------------------------------------


def test_a_closed_case_refuses_every_working_action(open_case, rm, manager, as_user):
    client = as_user(rm)
    closed = _post(client, open_case, "close", {"outcome": "LOST", "reason": "Went elsewhere"})
    assert closed.status_code == 200, closed.content
    version = closed.json()["version"]
    attempts = [
        ("patch", "", {"remarks": "late note"}),
        ("post", "contact/", {"client_response": "INTERESTED"}),
        ("post", "follow-ups/", {"scheduled_on": TODAY.isoformat()}),
        ("post", "close/", {"outcome": "DECLINED", "reason": "again"}),
    ]
    for verb, suffix, body in attempts:
        response = getattr(client, verb)(
            f"{CASES}{open_case.pk}/{suffix}", {"version": version, **body}, format="json"
        )
        assert response.status_code == 409, (suffix, response.content)
        assert "closed" in response.json()["message"].lower()
    reassign = _post(
        as_user(manager),
        open_case,
        "reassign",
        {"employee": manager.pk, "reason": "take over"},
        version=version,
    )
    assert reassign.status_code == 409


def test_only_a_manual_outcome_can_be_reopened_and_an_open_case_is_refused(open_case, rm, as_user):
    client = as_user(rm)
    refused = _post(client, open_case, "reopen", {"reason": "not closed"})
    assert refused.status_code == 409
    assert "declined, lost or not-applicable" in refused.json()["message"]
    blank = _post(client, open_case, "reopen", {"reason": "  "})
    assert blank.status_code == 400
    bad_outcome = _post(client, open_case, "close", {"outcome": "RENEWED", "reason": "x"})
    assert bad_outcome.status_code == 400
    assert "Renewed is recorded on the policy" in bad_outcome.json()["fields"]["outcome"][0]


def test_reopening_a_case_closed_before_it_had_a_task_creates_the_task(policy_due, rm, as_user):
    policy = policy_due(50)  # no case yet: declining on the policy page opens and closes one
    client_reached(policy["id"])
    declined = as_user(rm).post(
        f"{POLICIES}{policy['id']}/decline-renewal/",
        {"version": policy["version"], "reason": "Moving abroad"},
        format="json",
    )
    assert declined.status_code == 200, declined.content
    case = case_of(policy)
    assert case.status == "DECLINED" and case.task_id is None
    reopened = _post(as_user(rm), case, "reopen", {"reason": "Client changed mind"})
    assert reopened.status_code == 200, reopened.content
    case.refresh_from_db()
    assert case.status == "PENDING" and case.task_id is not None
    assert Task.objects.get(pk=case.task_id).assigned_to == rm
    assert case.events.filter(event_type="TASK_CREATED").count() == 1
    reopened_events = InsurancePolicyEvent.objects.filter(
        policy_id=policy["id"], event_type="RENEWAL_REOPENED"
    )
    assert reopened_events.count() == 1


def test_a_case_of_a_cancelled_policy_cannot_be_reopened(policy_due, rm, as_user):
    policy = policy_due(20)
    run(TODAY)
    case = case_of(policy)
    lost = _post(as_user(rm), case, "close", {"outcome": "LOST", "reason": "Went elsewhere"})
    assert lost.status_code == 200
    InsurancePolicy.objects.filter(pk=policy["id"]).update(status="CANCELLED")
    refused = _post(as_user(rm), case, "reopen", {"reason": "try"}, version=lost.json()["version"])
    assert refused.status_code == 409
    assert refused.json()["message"] == "This renewal can no longer be reopened."
    case.refresh_from_db()
    assert case.status == "LOST"


def test_renewing_a_policy_whose_case_is_closed_is_refused_until_it_is_reopened(
    ins_client, policy_due, rm, as_user
):
    policy = policy_due(20)
    run(TODAY)
    case = case_of(policy)
    closed = _post(as_user(rm), case, "close", {"outcome": "LOST", "reason": "x"})
    assert closed.status_code == 200
    renew = {
        "version": policy["version"],
        "premium_amount": "25,000",
        "premium_frequency": "ANNUAL",
        "start_date": (TODAY + timedelta(days=21)).isoformat(),
        "expiry_date": (TODAY + timedelta(days=385)).isoformat(),
    }
    refused = ins_client.post(f"{POLICIES}{policy['id']}/renew/", renew, format="json")
    assert refused.status_code == 409
    assert "Reopen it" in refused.json()["message"]
    assert not RenewalCase.objects.filter(status="RENEWED").exists()


# --- reassignment -----------------------------------------------------------------------------


def test_reassignment_accepts_only_an_active_insurance_employee(
    open_case, manager, rm, other, make_member, ops_department, as_user
):
    client = as_user(manager)
    missing = _post(client, open_case, "reassign", {"employee": 987654, "reason": "x"})
    assert missing.status_code == 400
    assert missing.json()["fields"]["employee"] == ["Choose an employee."]
    ops = Employee.objects.get(
        user=make_member("ops.person@example.com", department=ops_department)
    )
    wrong_department = _post(client, open_case, "reassign", {"employee": ops.pk, "reason": "x"})
    assert wrong_department.status_code == 400
    Employee.objects.filter(pk=other.pk).update(is_active=False)
    inactive = _post(client, open_case, "reassign", {"employee": other.pk, "reason": "x"})
    assert inactive.status_code == 400
    already = _post(client, open_case, "reassign", {"employee": rm.pk, "reason": "same person"})
    assert already.status_code == 400
    assert already.json()["fields"]["employee"] == ["The case is already assigned to them."]
    no_reason = _post(client, open_case, "reassign", {"employee": manager.pk, "reason": " "})
    assert no_reason.status_code == 400
    open_case.refresh_from_db()
    assert open_case.assigned_to == rm and open_case.version == 1
    assert not RenewalCaseEvent.objects.filter(case=open_case, event_type="REASSIGNED").exists()


def test_reassignment_and_the_assignee_list_are_manager_only(open_case, rm, other, as_user):
    refused = _post(as_user(rm), open_case, "reassign", {"employee": other.pk, "reason": "x"})
    assert refused.status_code == 403
    assert as_user(rm).get("/api/v1/insurance/renewals/assignees/").status_code == 403
    open_case.refresh_from_db()
    assert open_case.assigned_to == rm


def test_a_hand_over_notifies_the_new_assignee_and_moves_the_open_task(
    open_case, manager, rm, as_user
):
    task_id = open_case.task_id
    moved = _post(
        as_user(manager), open_case, "reassign", {"employee": manager.pk, "reason": "I will do it"}
    )
    assert moved.status_code == 200, moved.content
    assert moved.json()["assigned_to"]["id"] == manager.pk
    assert Task.objects.get(pk=task_id).assigned_to == manager
    assert manager.user.notifications.filter(kind="INS_RENEWAL_CASE").count() == 1


# --- an unassigned case: who may work it -------------------------------------------------------


@pytest.fixture
def unowned_case(plain_client, options, frozen_today):
    """A case nobody is assigned to: the policy has no responsible employee, the client belongs
    to the plain Insurance user (who therefore sees it)."""
    client = plain_client.post(
        "/api/v1/insurance/clients/", {"name": "Nirmala Rao", "mobile": "9811100011"}, format="json"
    ).json()
    insurer = plain_client.post(
        "/api/v1/insurance/companies/", {"name": "Care Health"}, format="json"
    ).json()
    expiry = TODAY + timedelta(days=20)
    created = plain_client.post(
        POLICIES,
        {
            "client": client["id"],
            "company": insurer["id"],
            "insurance_type": options["health"].pk,
            "policy_number": "UNOWNED/1",
            "premium_amount": "12,000",
            "premium_frequency": "ANNUAL",
            # Dec 2026: a new recurring policy needs its contractual date
            "renewal_date": expiry.isoformat(),
            "start_date": (expiry - timedelta(days=364)).isoformat(),
            "expiry_date": expiry.isoformat(),
        },
        format="json",
    )
    assert created.status_code == 201, created.content
    InsurancePolicy.objects.filter(pk=created.json()["id"]).update(responsible_employee=None)
    run(TODAY)
    case = case_of(created.json())
    assert case.assigned_to is None
    return case


def test_the_owner_of_an_unassigned_case_may_work_it_but_another_user_cannot_see_it(
    unowned_case, plain_client, ins_client_two
):
    assert ins_client_two.get(f"{CASES}{unowned_case.pk}/").status_code == 404
    contacted = _post(plain_client, unowned_case, "contact", {"client_response": "INTERESTED"})
    assert contacted.status_code == 200, contacted.content
    assert contacted.json()["can_update"] is True
    assert contacted.json()["assigned_to"] is None
    stranger = _post(
        ins_client_two,
        unowned_case,
        "contact",
        {"client_response": "INTERESTED"},
        version=contacted.json()["version"],
    )
    assert stranger.status_code == 404


def test_the_owner_of_an_unassigned_case_cannot_reassign_it(unowned_case, plain_client, plain_user):
    refused = _post(
        plain_client,
        unowned_case,
        "reassign",
        {"employee": plain_user.employee.pk, "reason": "me"},
    )
    assert refused.status_code == 403
    unowned_case.refresh_from_db()
    assert unowned_case.assigned_to is None


def test_a_colleague_who_sees_a_case_assigned_to_someone_else_cannot_change_it(
    open_case, rm, plain_user, plain_client
):
    """Visible through the policy, yet assigned to another employee: a colleague who is neither
    the assignee nor a manager is refused (403)."""
    InsurancePolicy.objects.filter(pk=open_case.policy_id).update(
        responsible_employee=plain_user.employee
    )
    seen = plain_client.get(f"{CASES}{open_case.pk}/")
    assert seen.status_code == 200 and seen.json()["can_update"] is False
    refused = _post(plain_client, open_case, "contact", {"client_response": "INTERESTED"})
    assert refused.status_code == 403
    closing = _post(plain_client, open_case, "close", {"outcome": "LOST", "reason": "x"})
    assert closing.status_code == 403
    open_case.refresh_from_db()
    assert open_case.status == "PENDING" and open_case.assigned_to == rm


# --- backfill command -------------------------------------------------------------------------


def test_backfill_rejects_a_malformed_open_from_date():
    with pytest.raises(CommandError, match="YYYY-MM-DD"):
        call_command("backfill_renewal_cases", "--open-from", "01/10/2026", stdout=StringIO())


def test_backfill_opens_cases_for_terms_long_past_the_scheduler_window(policy_due, rm):
    old = policy_due(-150, name="Arun Mehta")  # expired 150 days ago, beyond the 90-day catch-up
    recent = policy_due(-30, name="Zoya Khan")  # inside the catch-up window: the scheduler's job
    out = StringIO()
    call_command("backfill_renewal_cases", "--open-from", "2026-01-01", stdout=out)
    assert "Current terms to open (--open-from): 1" in out.getvalue()
    assert "Dry run" in out.getvalue() and not RenewalCase.objects.exists()
    applied = StringIO()
    call_command("backfill_renewal_cases", "--open-from", "2026-01-01", "--apply", stdout=applied)
    assert "opened 1 case(s)" in applied.getvalue()
    case = case_of(old)
    assert case.status == "PENDING" and case.assigned_to == rm
    assert case.task_id is None  # backfilled cases get no task and no notification
    assert not RenewalCase.objects.filter(policy_id=recent["id"]).exists()
    again = StringIO()
    call_command("backfill_renewal_cases", "--open-from", "2026-01-01", "--apply", stdout=again)
    assert "opened 0 case(s)" in again.getvalue()
    assert RenewalCase.objects.count() == 1


def test_the_service_refuses_an_unknown_client_response_on_a_contact(open_case, rm):
    with pytest.raises(FieldValidationError) as caught:
        rs.record_contact(
            actor=rm.user,
            case_id=open_case.pk,
            version=open_case.version,
            data={"client_response": "MAYBE_LATER"},
        )
    assert caught.value.fields == {"client_response": ["Choose the client's response."]}
    open_case.refresh_from_db()
    assert open_case.status == "PENDING" and open_case.version == 1


def test_a_lost_case_is_reopened_by_its_assignee_without_touching_the_policy_history(
    open_case, rm, as_user
):
    client = as_user(rm)
    lost = _post(client, open_case, "close", {"outcome": "LOST", "reason": "Went elsewhere"})
    assert lost.status_code == 200, lost.content
    reopened = _post(
        client, open_case, "reopen", {"reason": "Back in touch"}, version=lost.json()["version"]
    )
    assert reopened.status_code == 200, reopened.content
    body = reopened.json()
    assert body["status"] == "PENDING" and body["close_reason"] == ""
    assert body["closed_at"] is None and body["outcome_owner"] is None
    event = RenewalCaseEvent.objects.filter(case=open_case, event_type="REOPENED").get()
    assert (
        event.changes["previous_outcome"] == "LOST" and event.changes["reason"] == "Back in touch"
    )
    # Only a decline is mirrored on the policy; a lost case writes nothing there.
    assert not InsurancePolicyEvent.objects.filter(
        policy_id=open_case.policy_id, event_type__in=("RENEWAL_DECLINED", "RENEWAL_REOPENED")
    ).exists()


def test_the_owner_of_an_unassigned_case_can_decline_it_on_the_policy_page(
    unowned_case, plain_client
):
    policy_id = unowned_case.policy_id
    client_reached(policy_id)
    version = plain_client.get(f"{POLICIES}{policy_id}/").json()["version"]
    declined = plain_client.post(
        f"{POLICIES}{policy_id}/decline-renewal/",
        {"version": version, "reason": "Client moved to another insurer"},
        format="json",
    )
    assert declined.status_code == 200, declined.content
    unowned_case.refresh_from_db()
    assert unowned_case.status == "DECLINED"
    assert unowned_case.close_reason == "Client moved to another insurer"
    assert unowned_case.closed_by is not None


def test_the_owner_of_an_unassigned_case_can_renew_the_policy(unowned_case, plain_client):
    policy_id = unowned_case.policy_id
    version = plain_client.get(f"{POLICIES}{policy_id}/").json()["version"]
    renewed = plain_client.post(
        f"{POLICIES}{policy_id}/renew/",
        {
            "version": version,
            "premium_amount": "13,000",
            "premium_frequency": "ANNUAL",
            "start_date": (TODAY + timedelta(days=21)).isoformat(),
            "expiry_date": (TODAY + timedelta(days=385)).isoformat(),
        },
        format="json",
    )
    assert renewed.status_code == 200, renewed.content
    unowned_case.refresh_from_db()
    assert unowned_case.status == "RENEWED" and unowned_case.renewal_term is not None
    assert unowned_case.renewed_on == TODAY
