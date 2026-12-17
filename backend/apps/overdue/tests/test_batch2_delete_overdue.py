"""Batch 2 (12 Oct 2026), A-04: a task that has an overdue case cannot be deleted.

Before: HR / Admin deleting such a task got HTTP 500 (the overdue case PROTECTs the task and its
SLA clock). Now: 409 with a clear message, and nothing at all changes - the task, the overdue
case, the SLA clocks, the work response and other comments, verifications, assignments,
notifications and the audit history stay exactly as they were. No cascade delete.
A task WITHOUT an overdue case is still deleted as before.
"""

import pytest
from django.forms.models import model_to_dict

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.errors import ConflictError
from apps.notifications.models import Notification
from apps.overdue.models import OverdueCase
from apps.sla.models import TaskSla
from apps.tasks import services as task_services
from apps.tasks.models import (
    CommentKind,
    Task,
    TaskAssignment,
    TaskComment,
    TaskVerification,
)

pytestmark = pytest.mark.django_db


def _rows(model, **where):
    return sorted(
        (model_to_dict(row) for row in model.objects.filter(**where)), key=lambda row: row["id"]
    )


def _state(task_pk):
    return {
        "task": _rows(Task, pk=task_pk),
        "cases": _rows(OverdueCase, task_id=task_pk),
        "clocks": _rows(TaskSla, task_id=task_pk),
        "comments": _rows(TaskComment, task_id=task_pk),
        "verifications": _rows(TaskVerification, task_id=task_pk),
        "assignments": _rows(TaskAssignment, task_id=task_pk),
        "notifications": _rows(Notification, task_id=task_pk),
        # The first request of the day of a user with an employee record logs a daily login
        # (existing attendance rule, unrelated to deleting); every other audit row is compared.
        "audit": list(
            AuditLog.objects.exclude(action="employee.daily_login_recorded")
            .order_by("id")
            .values_list("id", "action")
        ),
    }


def _delete(client, task):
    task.refresh_from_db()
    return client.delete(f"/api/v1/tasks/{task.pk}/?version={task.version}")


@pytest.fixture
def late_task(work, ops):
    """Raised 10:00 with a one-hour SLA, overdue at 11:00 (case opened by the checker), then
    completed late with a work response and commented on."""
    task = work.raise_task(ops["rahul_emp"], 2026, 10, 5, 10, 0)
    work.tick(2026, 10, 5, 11, 1)
    assert OverdueCase.objects.filter(task=task).count() == 1
    work.complete(task, ops["rahul"], 2026, 10, 5, 11, 30)
    task_services.add_comment(actor=ops["manager"], task=task, body="Late; reason requested.")
    task.refresh_from_db()
    assert task.comments.filter(kind=CommentKind.WORK_RESPONSE).count() == 1
    return task


@pytest.mark.parametrize("actor", ["hr", "admin"])
def test_deleting_a_task_with_an_overdue_case_is_a_409_and_changes_nothing(
    client_for, make_user, admin_user, late_task, actor
):
    user = admin_user if actor == "admin" else make_user(roles.HR)
    before = _state(late_task.pk)
    response = _delete(client_for(user), late_task)
    assert response.status_code == 409  # before Batch 2: HTTP 500 (ProtectedError)
    body = response.json()
    assert body["code"] == "task_has_overdue_case"
    assert body["message"] == (
        "This task has an overdue case, which is kept as a permanent "
        "record, so the task cannot be deleted. Nothing was changed."
    )
    assert _state(late_task.pk) == before
    assert not AuditLog.objects.filter(action="task.deleted").exists()


def test_the_service_refuses_before_touching_anything(admin_user, late_task):
    before = _state(late_task.pk)
    late_task.refresh_from_db()
    with pytest.raises(ConflictError) as refused:
        task_services.delete_task(actor=admin_user, task=late_task, version=late_task.version)
    assert refused.value.code == "task_has_overdue_case"
    assert _state(late_task.pk) == before


def test_permission_and_version_rules_are_unchanged(client_for, make_user, ops, late_task):
    """Who may delete is checked as before (403 for others); the overdue rule comes after."""
    hr = make_user(roles.HR)
    before = _state(late_task.pk)
    assert _delete(client_for(ops["manager"]), late_task).status_code == 403
    stale = client_for(hr).delete(f"/api/v1/tasks/{late_task.pk}/?version=1")
    assert stale.status_code == 409 and stale.json()["code"] != "task_has_overdue_case"
    assert _state(late_task.pk) == before


def test_a_completed_task_without_an_overdue_case_is_kept(client_for, make_user, work, ops):
    """D-27 (approved 18 Oct): completed work is a permanent record and is never deleted, with
    or without an overdue case (previously this test deleted it)."""
    task = work.raise_task(ops["rahul_emp"], 2026, 10, 5, 10, 0)
    work.complete(task, ops["rahul"], 2026, 10, 5, 10, 30)  # on time: no case
    work.tick(2026, 10, 5, 11, 1)
    assert not OverdueCase.objects.filter(task=task).exists()
    pk = task.pk
    response = _delete(client_for(make_user(roles.HR)), task)
    assert response.status_code == 409 and response.json()["code"] == "task_has_work_evidence"
    assert Task.objects.filter(pk=pk).exists()
    assert not AuditLog.objects.filter(action="task.deleted", entity_id=str(pk)).exists()


def test_an_open_task_still_running_late_without_a_case_yet_is_still_deleted(
    client_for, make_user, work, ops
):
    task = work.raise_task(ops["rahul_emp"], 2026, 10, 5, 10, 0)
    work.tick(2026, 10, 5, 10, 31)  # warning only
    assert _delete(client_for(make_user(roles.HR)), task).status_code == 204
