"""Batch 1 (11 Oct 2026) regression tests, through the real API, services and generator.

1. No responsibility lifecycle step completes work: setup, owner assignment, (repeated) generation,
   transfer of open tasks, ending ownership, deactivation/reactivation and later scheduler runs
   leave every task open. Only the assignee's own completion (with its work response) completes a
   task, and verification still follows the task type.
3. A deleted task's occurrence is reported as task_deleted, never as generated; nothing is
   regenerated and the ledger row is not changed.
4. The NEW owner of a transferred task gets one TASK_REASSIGNED notice (linked to the task); the
   previous owner's notice is unchanged; retries write nothing new; work that is not transferred
   (completed, cancelled, or a newly generated task) gives the new owner no transfer notice.

Monday 5 Oct 2026; schedules run at 10:00 IST (Feed Upload: fixed time 10:00, 2 hours).
"""

from datetime import date, time

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.notifications import services as notification_services
from apps.notifications.models import Notification
from apps.recurring import generator
from apps.recurring.models import RecurringSchedule, ScheduleOccurrence
from apps.tasks import services as task_services
from apps.tasks.models import Task, TaskAssignment, TaskTemplate

from .scheduled_helpers import at, duty, only, run, task_of
from .test_owner_assignment_rules import RESP, SETUP, _assign, _setup_body

pytestmark = pytest.mark.django_db
WORK = "Uploaded the feed and checked the totals."


@pytest.fixture
def hr(make_user):
    return make_user(roles.HR)


def _feed_type():
    return TaskTemplate.objects.get(code="FEED_UPLOAD")


def assert_nothing_completed(step):
    """No task is COMPLETED, none has a completion time or completer, nothing is verified, and no
    completion was audited."""
    completed = Task.objects.filter(status="COMPLETED")
    stamped = Task.objects.exclude(completed_at=None) | Task.objects.exclude(completed_by=None)
    verified = Task.objects.filter(verification_status="VERIFIED")
    assert not completed.exists(), step
    assert not stamped.exists(), step
    assert not verified.exists(), step
    assert not AuditLog.objects.filter(action="task.completed").exists(), step


def _statuses(**filters):
    return sorted(Task.objects.filter(**filters).values_list("status", flat=True))


# --- 1. the lifecycle never completes work ------------------------------------------------------


def test_setup_assignment_generation_and_transfer_never_complete_a_task(
    hr, admin_user, client_for, ops
):
    schedule = only(duty(None, admin_user, template=_feed_type()))
    client = client_for(hr)
    with at(2026, 10, 5, 8, 0):  # setup with an owner, before the run time
        setup = client.post(
            SETUP,
            _setup_body({"employee": ops["rahul_emp"].pk, "effective_from": "2026-10-05"}),
            format="json",
        )
    assert setup.status_code == 201
    created = RecurringSchedule.objects.get(responsibility_id=setup.json()["id"])
    assert_nothing_completed("setup")

    run(2026, 10, 5, 10, 0)  # the scheduler generates the set-up responsibility's task
    run(2026, 10, 5, 10, 1)  # ... and a repeated run adds nothing
    assert _statuses(schedule=created) == ["PENDING"]
    assert_nothing_completed("scheduler runs")

    with at(2026, 10, 5, 11, 0):  # late assignment: today's task generated at once
        body = _assign(client, schedule, ops["rahul_emp"]).json()
        assert [g["result"] for g in body["today_generation"]] == ["recovered"]
        for _ in range(2):  # retried immediate generation is idempotent
            assert generator.generate_today(schedule.responsibility)[0]["result"] == "existing"
    task = task_of(schedule)
    assert (task.status, task.completed_at, task.completed_by) == ("PENDING", None, None)
    assert_nothing_completed("late assignment and repeated generation")

    with at(2026, 10, 5, 11, 5):
        task_services.start_task(actor=ops["rahul"], task=task, version=task.version)
    with at(2026, 10, 5, 11, 10):  # transfer an IN_PROGRESS task
        moved = _assign(client, schedule, ops["amit_emp"]).json()["transferred_tasks"]
    assert [t["id"] for t in moved] == [task.pk]
    task.refresh_from_db()
    assert (task.assigned_to, task.status, task.completed_at) == (
        ops["amit_emp"],
        "IN_PROGRESS",
        None,
    )
    assert_nothing_completed("transfer of an in-progress task")


def test_ending_ownership_deactivation_reactivation_and_later_runs_never_complete(
    hr, admin_user, client_for, ops
):
    schedule = only(duty(ops["rahul_emp"], admin_user, template=_feed_type()))
    run(2026, 10, 5, 10, 0)
    task = task_of(schedule)
    responsibility = schedule.responsibility
    with at(2026, 10, 5, 11, 0):
        ended = client_for(hr).post(
            f"{RESP}{responsibility.pk}/end-ownership/", {"last_day": "2026-10-05"}
        )
        assert ended.status_code == 200, ended.json()
        responsibility.refresh_from_db()
        off = client_for(admin_user).patch(
            f"{RESP}{responsibility.pk}/",
            {"version": responsibility.version, "is_active": False},
            format="json",
        )
        assert off.status_code == 200
        responsibility.refresh_from_db()
        on = client_for(admin_user).patch(
            f"{RESP}{responsibility.pk}/",
            {"version": responsibility.version, "is_active": True},
            format="json",
        )
        assert on.status_code == 200
    for day in (6, 7, 8):  # later runs: nobody owns it any more (skipped, never completed)
        run(2026, 10, day, 10, 0)
    task.refresh_from_db()
    assert (task.status, task.completed_at) == ("PENDING", None)
    assert Task.objects.filter(schedule=schedule).count() == 1
    assert set(
        ScheduleOccurrence.objects.filter(
            schedule=schedule, occurrence_date__gt=date(2026, 10, 5)
        ).values_list("status", flat=True)
    ) == {"SKIPPED"}
    assert_nothing_completed("end ownership, deactivate/reactivate, later runs")


def test_only_the_assignees_completion_completes_and_verification_still_applies(
    hr, admin_user, client_for, ops
):
    checked = TaskTemplate.objects.create(
        code="FEED_UPLOAD_CHECKED",
        name="Feed upload (verified)",
        department=_feed_type().department,
        resolution_rule_code="FEED_UPLOAD_2H",
        trigger="FIXED_TIME",
        fixed_time=time(10, 0),
        verification_required=True,
    )
    plain = only(duty(ops["rahul_emp"], admin_user, template=_feed_type()))
    verified = duty(ops["rahul_emp"], admin_user, template=checked)
    run(2026, 10, 5, 10, 0)
    assert_nothing_completed("generation")
    rahul, manager = client_for(ops["rahul"]), client_for(ops["manager"])
    for schedule in (plain, verified):
        task = task_of(schedule)
        with at(2026, 10, 5, 10, 30):
            rahul.post(f"/api/v1/tasks/{task.pk}/start/", {"version": task.version})
            task.refresh_from_db()
            # Not the assignee: refused, nothing completed.
            report = {
                "version": task.version,
                "work_completed": WORK,
                "outcome": "Done.",
                "remarks": "None.",
            }
            assert manager.post(f"/api/v1/tasks/{task.pk}/complete/", report).status_code == 403
            done = rahul.post(f"/api/v1/tasks/{task.pk}/complete/", report)
        assert done.status_code == 200 and done.json()["status"] == "COMPLETED"
        assert done.json()["completed_by"]["id"] == ops["rahul"].pk
    plain_task, checked_task = task_of(plain), task_of(verified)
    assert plain_task.verification_status == "NOT_REQUIRED"
    assert checked_task.verification_status == "PENDING"  # waits for the manager, as before
    with at(2026, 10, 5, 11, 0):
        decision = manager.post(
            f"/api/v1/tasks/{checked_task.pk}/verify/", {"version": checked_task.version}
        )
    assert decision.status_code == 200 and decision.json()["verification_status"] == "VERIFIED"
    assert AuditLog.objects.filter(action="task.completed").count() == 2


# --- 3. a deleted task is reported as deleted, never as generated ------------------------------


def test_a_deleted_task_is_reported_as_deleted_and_not_regenerated(hr, admin_user, client_for, ops):
    schedule = only(duty(ops["rahul_emp"], admin_user, template=_feed_type()))
    run(2026, 10, 5, 10, 0)
    task = task_of(schedule)
    with at(2026, 10, 5, 10, 20):
        deleted = client_for(hr).delete(f"/api/v1/tasks/{task.pk}/?version={task.version}")
    assert deleted.status_code == 204
    row = ScheduleOccurrence.objects.get(schedule=schedule)
    ledger_before = (row.pk, row.status, row.task_id, row.detail)
    assert ledger_before[1:3] == ("GENERATED", None)

    with at(2026, 10, 5, 10, 30):
        response = _assign(client_for(hr), schedule, ops["amit_emp"])
    assert response.status_code == 201
    body = response.json()
    assert body["transferred_tasks"] == []
    assert [(g["result"], g["detail"]) for g in body["today_generation"]] == [
        ("task_deleted", generator.TASK_DELETED_DETAIL)
    ]
    with at(2026, 10, 5, 10, 31):
        assert generator.generate_today(schedule.responsibility)[0]["result"] == "task_deleted"
    run(2026, 10, 5, 10, 32)
    assert not Task.objects.filter(schedule=schedule).exists()  # never regenerated
    row.refresh_from_db()
    assert (row.pk, row.status, row.task_id, row.detail) == ledger_before  # history unchanged


def test_an_existing_task_is_still_reported_as_existing(hr, admin_user, client_for, ops):
    schedule = only(duty(ops["rahul_emp"], admin_user, template=_feed_type()))
    run(2026, 10, 5, 10, 0)
    with at(2026, 10, 5, 10, 30):
        body = _assign(client_for(hr), schedule, ops["amit_emp"]).json()
    assert [g["result"] for g in body["today_generation"]] == ["existing"]


# --- 4. the new owner is told about a transferred task -----------------------------------------


def _notices(user):
    return Notification.objects.filter(kind="TASK_REASSIGNED", recipient=user)


def test_the_new_owner_gets_one_linked_notice_per_transferred_task(hr, admin_user, client_for, ops):
    schedule = only(duty(ops["rahul_emp"], admin_user, template=_feed_type()))
    run(2026, 10, 5, 10, 0)
    task = task_of(schedule)
    with at(2026, 10, 5, 10, 30):
        _assign(client_for(hr), schedule, ops["amit_emp"])
    received = _notices(ops["amit"]).get()
    assert received.task_id == task.pk
    assert task.reference in received.title and "assigned to you" in received.title
    assert ops["rahul_emp"].full_name in received.body
    assert received.email_status == "NOT_REQUIRED"
    previous = _notices(ops["rahul"]).get()
    assert previous.task_id is None  # unchanged rule for the previous owner

    # A retry of the same notice (same assignment) writes nothing new.
    assignment = TaskAssignment.objects.filter(task=task).order_by("-id").first()
    task.refresh_from_db()
    notification_services.notify_task_received(task, ops["rahul_emp"], ops["amit_emp"], assignment)
    notification_services.notify_task_transferred(
        task, ops["rahul_emp"], ops["amit_emp"], assignment
    )
    assert _notices(ops["amit"]).count() == 1 and _notices(ops["rahul"]).count() == 1
    # A repeated owner change to the same person is refused and adds no notice either.
    with at(2026, 10, 5, 10, 35):
        again = _assign(client_for(hr), schedule, ops["amit_emp"])
    assert (again.status_code, again.json()["code"]) == (409, "already_owner")
    assert Notification.objects.filter(kind="TASK_REASSIGNED").count() == 2


def test_no_transfer_notice_for_work_that_does_not_move(hr, admin_user, client_for, ops):
    done = only(duty(ops["rahul_emp"], admin_user, template=_feed_type()))
    cancelled = duty(ops["rahul_emp"], admin_user, template=_feed_type())
    responsibility = done.responsibility
    RecurringSchedule.objects.filter(pk=cancelled.pk).update(
        responsibility=responsibility, is_active=True
    )
    run(2026, 10, 5, 10, 0)
    finished, dropped = task_of(done), task_of(cancelled)
    with at(2026, 10, 5, 10, 10):
        task_services.start_task(actor=ops["rahul"], task=finished, version=finished.version)
        finished.refresh_from_db()
        task_services.complete_task(
            actor=ops["rahul"], task=finished, version=finished.version, work_response=WORK
        )
        task_services.cancel_task(
            actor=ops["manager"], task=dropped, version=dropped.version, reason="Not needed today"
        )
    with at(2026, 10, 5, 10, 30):
        body = _assign(client_for(hr), done, ops["amit_emp"]).json()
    assert body["transferred_tasks"] == []
    assert not Notification.objects.filter(kind="TASK_REASSIGNED").exists()
    finished.refresh_from_db()
    dropped.refresh_from_db()
    assert (finished.assigned_to, finished.status) == (ops["rahul_emp"], "COMPLETED")
    assert (dropped.assigned_to, dropped.status) == (ops["rahul_emp"], "CANCELLED")


def test_a_newly_generated_task_gets_no_transfer_notice(hr, admin_user, client_for, ops):
    """Out of Batch 1 scope (needs a new notification kind): a task generated for the new owner
    is not a transfer, so no TASK_REASSIGNED notice is sent for it."""
    schedule = only(duty(None, admin_user, template=_feed_type()))
    with at(2026, 10, 5, 11, 0):
        body = _assign(client_for(hr), schedule, ops["rahul_emp"]).json()
    assert [g["result"] for g in body["today_generation"]] == ["generated"]
    assert task_of(schedule).assigned_to == ops["rahul_emp"]
    assert not Notification.objects.filter(kind="TASK_REASSIGNED").exists()


def test_a_new_owner_without_a_login_gets_no_notice(hr, admin_user, client_for, ops):
    schedule = only(duty(ops["rahul_emp"], admin_user, template=_feed_type()))
    run(2026, 10, 5, 10, 0)
    type(ops["amit_emp"]).objects.filter(pk=ops["amit_emp"].pk).update(user=None)
    with at(2026, 10, 5, 10, 30):
        body = _assign(client_for(hr), schedule, ops["amit_emp"]).json()
    assert len(body["transferred_tasks"]) == 1
    assert [n.recipient for n in Notification.objects.filter(kind="TASK_REASSIGNED")] == [
        ops["rahul"]
    ]
