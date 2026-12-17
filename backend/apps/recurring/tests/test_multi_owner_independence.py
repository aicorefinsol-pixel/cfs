"""Dec 2026 audit: two owners of one responsibility in the same department each get an
independent task instance; one owner's completion never completes (or credits) the other's."""

import pytest

from apps.tasks.models import Task, TaskTemplate

from .scheduled_helpers import at, duty, only, run

pytestmark = pytest.mark.django_db
WORK = "Uploaded the feed and checked the totals."


def _two_owner_duty(ops, admin_user):
    """One responsibility has exactly ONE open owner (database constraint
    `recurring_one_open_owner`),
    so the same duty held by two employees of one department is two responsibilities of the same
    task type, one per owner. Each therefore has its own schedule, task and verification."""
    template = TaskTemplate.objects.get(code="FEED_UPLOAD")
    first = only(duty(ops["rahul_emp"], admin_user, template=template))
    second = duty(ops["amit_emp"], admin_user, template=template)
    return first, second


def test_each_owner_gets_their_own_task_and_only_the_owners_completion_counts(
    ops, admin_user, client_for
):
    first, second = _two_owner_duty(ops, admin_user)
    run(2026, 10, 5, 10, 0)
    run(2026, 10, 5, 10, 1)  # a second run creates nothing new (no duplicate task per owner)
    tasks = list(Task.objects.filter(schedule__in=[first, second]))
    assert len(tasks) == 2, "one independent task instance per owner"
    by_owner = {t.assigned_to_id: t for t in tasks}
    assert set(by_owner) == {ops["rahul_emp"].pk, ops["amit_emp"].pk}
    task, other = by_owner[ops["rahul_emp"].pk], by_owner[ops["amit_emp"].pk]
    assert task.schedule_id == first.pk and other.schedule_id == second.pk  # separate instances
    body = {"work_completed": WORK, "outcome": "Done.", "remarks": "None."}
    rahul = client_for(ops["rahul"])
    with at(2026, 10, 5, 10, 30):
        rahul.post(f"/api/v1/tasks/{task.pk}/start/", {"version": task.version})
        task.refresh_from_db()
        denied = rahul.post(
            f"/api/v1/tasks/{other.pk}/complete/", {"version": other.version, **body}
        )
        assert denied.status_code in (403, 404)  # Rahul cannot complete Amit's task
        done = rahul.post(f"/api/v1/tasks/{task.pk}/complete/", {"version": task.version, **body})
        assert done.status_code == 200, done.content
    task.refresh_from_db()
    other.refresh_from_db()
    assert task.status == "COMPLETED" and task.completed_by_id is not None
    assert (
        other.status != "COMPLETED" and other.completed_at is None and other.completed_by_id is None
    )
