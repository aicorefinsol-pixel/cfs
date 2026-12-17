"""Round 3 (WS-B, tasks 0016): task history (assignments, comments, verifications) cannot be
changed or deleted by raw SQL; the two workflow updates and delete_task keep working."""

import pytest
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

pytestmark = pytest.mark.django_db


def _sql(statement, params=()):
    with connection.cursor() as cur:
        cur.execute(statement, params)
        return cur.rowcount


def _refused(statement, params, match):
    # P5 (27 Oct 2026): `match` is required - an empty pattern matches every message, so the
    # assertion proved only that SOME integrity error happened (pytest warns about it).
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        _sql(statement, params)


# --- tasks 0016 -----------------------------------------------------------------------------


@pytest.fixture
def task_with_history(ops, new_task):
    from apps.tasks.models import CommentKind, TaskComment, TaskVerification

    task = new_task(ops["manager"], ops["rahul_emp"])
    comment = TaskComment.objects.create(
        task=task, author=ops["manager"], body="Note", kind=CommentKind.COMMENT
    )
    now = timezone.now()
    verification = TaskVerification.objects.create(
        task=task,
        cycle_no=1,
        submitted_at=now,
        decision="REJECTED",
        rejection_reason="Redo",
        remarks="Check the ledger",
        decided_by=ops["manager"],
        decided_at=now,
    )
    return task, comment, verification


def test_task_history_rows_cannot_be_changed_or_deleted(task_with_history):
    task, comment, verification = task_with_history
    assignment = task.assignments.first()
    _refused(
        "UPDATE tasks_assignment SET note = 'x' WHERE id = %s", [assignment.pk], "cannot be changed"
    )
    _refused("DELETE FROM tasks_assignment WHERE id = %s", [assignment.pk], "cannot be deleted")
    _refused(
        "UPDATE tasks_comment SET body = 'rewritten' WHERE id = %s",
        [comment.pk],
        "tasks_comment rows are history and cannot be changed",
    )
    _refused(
        "DELETE FROM tasks_comment WHERE id = %s",
        [comment.pk],
        "tasks_comment rows are history and cannot be deleted",
    )
    _refused(
        "UPDATE tasks_verification SET remarks = 'x' WHERE id = %s",
        [verification.pk],
        "tasks_verification rows are history and cannot be changed",
    )
    _refused(
        "DELETE FROM tasks_verification WHERE id = %s",
        [verification.pk],
        "tasks_verification rows are history and cannot be deleted",
    )


def test_the_two_workflow_updates_stay_allowed(task_with_history, ops):
    from apps.tasks.models import CommentKind, TaskComment

    task, _comment, verification = task_with_history
    # rework time recorded once (tasks/services._close_open_rework) ...
    assert (
        _sql("UPDATE tasks_verification SET rework_seconds = 60 WHERE id = %s", [verification.pk])
        == 1
    )
    _refused(
        "UPDATE tasks_verification SET rework_seconds = 90 WHERE id = %s",
        [verification.pk],
        "tasks_verification rows are history and cannot be changed",
    )
    # ... and the completion-instant alignment of a work response
    response = TaskComment.objects.create(
        task=task, author=ops["rahul"], body="Done", kind=CommentKind.WORK_RESPONSE
    )
    assert _sql("UPDATE tasks_comment SET created_at = now() WHERE id = %s", [response.pk]) == 1
    _refused(
        "UPDATE tasks_comment SET body = 'x', created_at = now() WHERE id = %s",
        [response.pk],
        "tasks_comment rows are history and cannot be changed",
    )


def test_deletion_is_allowed_only_inside_delete_task(task_with_history, admin_user):
    from apps.tasks import services
    from apps.tasks.models import Task, TaskAssignment

    task, *_ = task_with_history
    task.refresh_from_db()
    # a rejected-verification task without a work response may be deleted (D-27 unchanged)
    services.delete_task(actor=admin_user, task=task, version=task.version)
    assert not Task.objects.filter(pk=task.pk).exists()
    assert not TaskAssignment.objects.filter(task_id=task.pk).exists()
    # the flag was switched off again afterwards
    assert _sql("SELECT 1") is not None
    with connection.cursor() as cur:
        cur.execute("SELECT current_setting('cfs.task_delete', true)")
        assert cur.fetchone()[0] == "off"
