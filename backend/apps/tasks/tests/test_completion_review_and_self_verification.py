"""D-32 Request Completion Review and D-28 no self-verification (approved 18 Oct)."""

from datetime import timedelta

import pytest
import time_machine
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.accounts import roles
from apps.tasks.models import CompletionReviewRequest, TaskStatus, TaskWorkReport

pytestmark = pytest.mark.django_db
TASKS = "/api/v1/tasks/"
REVIEWS = "/api/v1/completion-reviews/"
REPORT = {"work_completed": "Uploaded the mandate", "outcome": "Accepted by RTA", "remarks": "None"}


def _act(client, task, name, **body):
    task.refresh_from_db()
    return client.post(
        f"{TASKS}{task.pk}/{name}/", {"version": task.version, **body}, format="json"
    )


def test_assignee_requests_review_and_manager_approves_at_claimed_time(client_for, ops, new_task):
    start = timezone.now() - timedelta(hours=2)
    with time_machine.travel(start, tick=False):
        task = new_task(ops["manager"], ops["rahul_emp"])
    claimed = start + timedelta(minutes=40)
    early = _act(
        client_for(ops["rahul"]),
        task,
        "completion-review",
        claimed_completed_at=(start - timedelta(minutes=1)).isoformat(),
        reason="x",
        **REPORT,
    )
    assert early.status_code == 400  # never before the task existed
    r = _act(
        client_for(ops["rahul"]),
        task,
        "completion-review",
        claimed_completed_at=claimed.isoformat(),
        reason="Forgot to press Complete",
        **REPORT,
    )
    assert r.status_code == 201, r.content
    # The response is the task detail, which lists its completion reviews.
    (pending,) = [c for c in r.json()["completion_reviews"] if c["status"] == "PENDING"]
    review_id = pending["id"]
    again = _act(
        client_for(ops["rahul"]),
        task,
        "completion-review",
        claimed_completed_at=claimed.isoformat(),
        reason="x",
        **REPORT,
    )
    assert again.status_code == 409
    queue = client_for(ops["manager"]).get(REVIEWS).json()
    assert review_id in [q["id"] for q in queue]
    assert client_for(ops["rahul"]).get(REVIEWS).json() == []  # never their own
    assert client_for(ops["amit"]).post(
        f"{REVIEWS}{review_id}/decide/", {"decision": "APPROVED"}, format="json"
    ).status_code in (403, 404)
    ok = client_for(ops["manager"]).post(
        f"{REVIEWS}{review_id}/decide/",
        {"decision": "APPROVED", "note": "Seen the RTA mail"},
        format="json",
    )
    assert ok.status_code == 200, ok.content
    task.refresh_from_db()
    assert task.status == TaskStatus.COMPLETED and task.completion_source == "COMPLETION_REVIEW"
    assert abs((task.completed_at - claimed).total_seconds()) < 1
    assert TaskWorkReport.objects.get(task=task).outcome == "Accepted by RTA"
    review = CompletionReviewRequest.objects.get(pk=review_id)
    with pytest.raises(DatabaseError), transaction.atomic():
        CompletionReviewRequest.objects.filter(pk=review.pk).update(decision_note="changed")


def test_review_validation(client_for, ops, new_task):
    task = new_task(ops["manager"], ops["rahul_emp"])
    future = (timezone.now() + timedelta(hours=1)).isoformat()
    r = _act(
        client_for(ops["rahul"]),
        task,
        "completion-review",
        claimed_completed_at=future,
        reason="x",
        **REPORT,
    )
    assert r.status_code == 400 and "claimed_completed_at" in r.json()["fields"]
    r = _act(
        client_for(ops["rahul"]),
        task,
        "completion-review",
        claimed_completed_at=timezone.now().isoformat(),
        reason="x",
        work_completed="",
        outcome="o",
        remarks="r",
    )
    assert r.status_code == 400 and "work_completed" in r.json()["fields"]
    assert _act(
        client_for(ops["amit"]),
        task,
        "completion-review",
        claimed_completed_at=timezone.now().isoformat(),
        reason="x",
        **REPORT,
    ).status_code in (403, 404)


def _review(client_for, ops, new_task):
    start = timezone.now() - timedelta(hours=1)
    with time_machine.travel(start, tick=False):
        task = new_task(ops["manager"], ops["rahul_emp"])
    r = _act(
        client_for(ops["rahul"]),
        task,
        "completion-review",
        claimed_completed_at=(start + timedelta(minutes=10)).isoformat(),
        reason="Done offline",
        **REPORT,
    )
    assert r.status_code == 201, r.content
    return task, r.json()["completion_reviews"][0]["id"]


def test_rejection_needs_a_note_and_leaves_the_task_open(client_for, ops, new_task):
    task, review_id = _review(client_for, ops, new_task)
    manager = client_for(ops["manager"])
    assert (
        manager.post(
            f"{REVIEWS}{review_id}/decide/", {"decision": "REJECTED"}, format="json"
        ).status_code
        == 400
    )
    assert (
        manager.post(
            f"{REVIEWS}{review_id}/decide/",
            {"decision": "REJECTED", "note": "No evidence"},
            format="json",
        ).status_code
        == 200
    )
    task.refresh_from_db()
    assert task.status == TaskStatus.PENDING


def test_hr_decides_only_when_the_department_has_no_operations_manager(
    client_for, staff, new_task, ops
):
    hr, _ = staff(roles.HR)
    task, review_id = _review(client_for, ops, new_task)
    refused = client_for(hr).post(
        f"{REVIEWS}{review_id}/decide/", {"decision": "APPROVED"}, format="json"
    )
    assert refused.status_code == 403  # OPS has an active Operations Manager
    ops["manager"].is_active = False
    ops["manager"].save(update_fields=["is_active"])
    allowed = client_for(hr).post(
        f"{REVIEWS}{review_id}/decide/", {"decision": "APPROVED"}, format="json"
    )
    assert allowed.status_code == 200, allowed.content


def test_a_manager_never_verifies_their_own_work(client_for, ops, new_task):
    """D-28: a manager assigned their own verification-required task cannot verify it."""
    task = new_task(ops["manager"], ops["manager_emp"], verification_required=True)
    manager = client_for(ops["manager"])
    _act(manager, task, "start")
    assert _act(manager, task, "complete", **REPORT).status_code == 200
    detail = manager.get(f"{TASKS}{task.pk}/").json()
    assert "verify" not in detail["allowed_actions"]
    refused = _act(manager, task, "verify")
    assert refused.status_code == 403
    task.refresh_from_db()
    assert task.verification_status == "PENDING"
