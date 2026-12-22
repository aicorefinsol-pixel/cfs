"""Dec 2026: the Overdue Review Queue gives an authorised reviewer three decisions on a
submitted reason: Accept, Reject and Clarification required, with the reviewer, decision, time and
remark recorded, the clarification round trip, and the append-only history. The legacy `review`
endpoint keeps working."""

import pytest
from django.utils import timezone

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.notifications.models import Notification
from apps.overdue.models import (
    OverdueCase,
    OverdueReviewEvent,
    OverdueStatus,
    ReviewEventImmutable,
)

pytestmark = pytest.mark.django_db
URL = "/api/v1/overdue-cases/"


@pytest.fixture
def submitted(ops, work, client_for):
    work.raise_task(ops["rahul_emp"], 2026, 10, 5, 10, 0)
    work.tick(2026, 10, 5, 11, 0)
    case = OverdueCase.objects.get()
    response = client_for(ops["rahul"]).post(
        f"{URL}{case.pk}/submit/",
        {"version": case.version, "reason_category": "DEPENDENCY", "explanation": "RTA file late"},
        format="json",
    )
    assert response.status_code == 200, response.content
    case.refresh_from_db()
    return case


@pytest.fixture
def hr(staff):
    return staff(roles.HR, department="HR")[0]


def _decide(client, case, decision, **body):
    case.refresh_from_db()
    return client.post(
        f"{URL}{case.pk}/decide/",
        {"version": case.version, "decision": decision, **body},
        format="json",
    )


# --- Accept ----------------------------------------------------------------------------------


def test_accept_is_final_and_records_reviewer_time_and_the_employees_reason(
    client_for, hr, submitted
):
    response = _decide(client_for(hr), submitted, "ACCEPTED")
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "REVIEWED" and body["review_decision"] == "ACCEPTED"
    assert body["cause"] == "DEPENDENCY" and body["review_remark"] == "Accepted."
    assert body["reviewed_by"]["id"] == hr.pk and body["reviewed_at"]
    assert [e["kind"] for e in body["history"]] == ["REASON_SUBMITTED", "ACCEPTED"]
    # final: nothing can change it any more
    again = _decide(client_for(hr), submitted, "REJECTED", remark="Changed my mind", cause="OTHER")
    assert again.status_code == 409


def test_accept_with_a_remark_and_a_different_cause(client_for, hr, submitted):
    body = _decide(
        client_for(hr), submitted, "ACCEPTED", remark="Verified with the RTA team", cause="CLIENT"
    ).json()
    assert body["cause"] == "CLIENT" and body["review_remark"] == "Verified with the RTA team"


# --- Reject ----------------------------------------------------------------------------------


def test_reject_needs_a_remark_and_a_cause_then_is_final(client_for, hr, submitted):
    client = client_for(hr)
    missing_remark = _decide(client, submitted, "REJECTED", cause="EMPLOYEE")
    assert missing_remark.status_code == 400 and "remark" in missing_remark.json()["fields"]
    missing_cause = _decide(client, submitted, "REJECTED", remark="The file was on time")
    assert missing_cause.status_code == 400 and "cause" in missing_cause.json()["fields"]
    blank = _decide(client, submitted, "REJECTED", remark="   ", cause="EMPLOYEE")
    assert blank.status_code == 400
    submitted.refresh_from_db()
    assert submitted.status == OverdueStatus.REASON_SUBMITTED  # nothing was recorded
    ok = _decide(client, submitted, "REJECTED", remark="The file was on time", cause="EMPLOYEE")
    assert ok.status_code == 200
    body = ok.json()
    assert body["status"] == "REVIEWED" and body["review_decision"] == "REJECTED"
    assert body["cause"] == "EMPLOYEE" and body["reason_category"] == "DEPENDENCY"  # both are kept


# --- Clarification ---------------------------------------------------------------------------


def test_clarification_needs_a_remark_notifies_the_employee_and_round_trips(
    client_for, ops, hr, submitted
):
    reviewer = client_for(hr)
    refused = _decide(reviewer, submitted, "CLARIFICATION_REQUIRED")
    assert refused.status_code == 400 and "remark" in refused.json()["fields"]
    asked = _decide(
        reviewer, submitted, "CLARIFICATION_REQUIRED", remark="Which RTA file, and who was told?"
    )
    assert asked.status_code == 200, asked.content
    body = asked.json()
    assert body["status"] == "CLARIFICATION_REQUIRED" and body["reviewed_at"] is None
    assert body["can_review"] is False  # it waits for the employee
    note = Notification.objects.get(recipient=ops["rahul"], title__startswith="Clarification")
    assert "Which RTA file" in note.body
    # it left the review queue while waiting for the employee
    queue = reviewer.get(URL, {"reviewable": "true"}).json()["results"]
    assert submitted.pk not in [row["id"] for row in queue]
    # only the employee may answer, and only now
    case = OverdueCase.objects.get(pk=submitted.pk)
    stranger = client_for(ops["amit"]).post(
        f"{URL}{case.pk}/submit/",
        {"version": case.version, "reason_category": "OTHER", "explanation": "x"},
        format="json",
    )
    assert stranger.status_code in (403, 404)
    answer = client_for(ops["rahul"]).post(
        f"{URL}{case.pk}/submit/",
        {
            "version": case.version,
            "reason_category": "CLIENT",
            "explanation": "RTA file 12, I told the client on the call",
        },
        format="json",
    )
    assert answer.status_code == 200, answer.content
    assert answer.json()["status"] == "REASON_SUBMITTED"
    back = reviewer.get(URL, {"reviewable": "true"}).json()["results"]
    assert submitted.pk in [row["id"] for row in back]
    done = _decide(reviewer, submitted, "ACCEPTED", remark="Clear now")
    assert done.status_code == 200
    kinds = [e["kind"] for e in done.json()["history"]]
    assert kinds == [
        "REASON_SUBMITTED",
        "CLARIFICATION_REQUESTED",
        "REASON_RESUBMITTED",
        "ACCEPTED",
    ]
    history = done.json()["history"]
    assert history[0]["text"] == "RTA file late" and history[2]["category"] == "CLIENT"
    assert {e["actor"]["email"] for e in history} == {hr.email, ops["rahul"].email}


def test_a_second_clarification_notifies_again(client_for, ops, hr, submitted):
    reviewer, employee = client_for(hr), client_for(ops["rahul"])
    for round_number in (1, 2):
        assert (
            _decide(reviewer, submitted, "CLARIFICATION_REQUIRED", remark=f"Round {round_number}")
        ).status_code == 200
        submitted.refresh_from_db()
        assert (
            employee.post(
                f"{URL}{submitted.pk}/submit/",
                {"version": submitted.version, "reason_category": "OTHER", "explanation": "More"},
                format="json",
            ).status_code
            == 200
        )
        submitted.refresh_from_db()
    assert (
        Notification.objects.filter(recipient=ops["rahul"], title__startswith="Clarif").count() == 2
    )
    assert OverdueReviewEvent.objects.filter(case=submitted).count() == 5


# --- permissions and state ---------------------------------------------------------------------


def test_the_employee_cannot_decide_their_own_case_and_other_staff_cannot_decide(
    client_for, ops, submitted, staff
):
    assert _decide(client_for(ops["rahul"]), submitted, "ACCEPTED").status_code == 403
    peer = client_for(ops["amit"])  # another employee: the case is outside their scope
    assert _decide(peer, submitted, "ACCEPTED").status_code in (403, 404)
    other_manager, _ = staff(roles.OPERATIONS_MANAGER, department="RM")
    assert _decide(client_for(other_manager), submitted, "ACCEPTED").status_code in (403, 404)
    submitted.refresh_from_db()
    assert submitted.status == OverdueStatus.REASON_SUBMITTED


def test_admin_and_the_departments_manager_may_decide(client_for, ops, admin_client, submitted):
    assert _decide(client_for(ops["manager"]), submitted, "ACCEPTED").status_code == 200
    assert (
        not AuditLog.objects.filter(action="overdue_case.reviewed")
        .exclude(actor_user=ops["manager"])
        .exists()
    )


def test_admin_may_decide(admin_client, submitted):
    assert (
        _decide(admin_client, submitted, "REJECTED", remark="No", cause="OTHER").status_code == 200
    )


def test_a_case_without_a_submitted_reason_cannot_be_decided(client_for, ops, hr, work):
    work.raise_task(ops["rahul_emp"], 2026, 10, 5, 10, 0)
    work.tick(2026, 10, 5, 11, 0)
    case = OverdueCase.objects.get()
    assert _decide(client_for(hr), case, "ACCEPTED").status_code == 409


def test_a_stale_version_is_refused_and_an_unknown_decision_is_a_validation_error(
    client_for, hr, submitted
):
    stale = client_for(hr).post(
        f"{URL}{submitted.pk}/decide/",
        {"version": submitted.version + 5, "decision": "ACCEPTED"},
        format="json",
    )
    assert stale.status_code == 409
    assert _decide(client_for(hr), submitted, "MAYBE").status_code == 400


def test_decisions_are_audited_with_the_remark(client_for, hr, submitted):
    _decide(client_for(hr), submitted, "CLARIFICATION_REQUIRED", remark="Need the file name")
    entry = AuditLog.objects.get(action="overdue_case.clarification_requested")
    assert entry.actor_user_id == hr.pk and entry.new_value["remark"] == "Need the file name"
    _ = OverdueCase.objects.get(pk=submitted.pk)


# --- legacy endpoint and history ---------------------------------------------------------------


def test_the_legacy_review_endpoint_still_works_and_is_recorded_as_accepted(
    client_for, hr, submitted
):
    response = client_for(hr).post(
        f"{URL}{submitted.pk}/review/",
        {"version": submitted.version, "cause": "SYSTEM", "remark": "Portal down"},
        format="json",
    )
    assert response.status_code == 200
    body = response.json()
    assert body["review_decision"] == "ACCEPTED" and body["cause"] == "SYSTEM"
    assert [e["kind"] for e in body["history"]] == ["REASON_SUBMITTED", "ACCEPTED"]


def test_history_rows_cannot_be_changed_or_deleted(submitted):
    event = OverdueReviewEvent.objects.filter(case=submitted).first()
    event.text = "edited"
    with pytest.raises(ReviewEventImmutable):
        event.save()
    with pytest.raises(ReviewEventImmutable):
        event.delete()


def test_a_case_reviewed_before_decisions_existed_still_reads_cleanly(client_for, hr, submitted):
    # an old REVIEWED case has no decision and no history rows
    OverdueCase.objects.filter(pk=submitted.pk).update(
        status="REVIEWED",
        cause="SYSTEM",
        review_remark="Old remark",
        reviewed_by=hr,
        reviewed_at=timezone.now(),
    )
    body = client_for(hr).get(f"{URL}{submitted.pk}/").json()
    assert body["review_decision"] == "" and body["status"] == "REVIEWED"
