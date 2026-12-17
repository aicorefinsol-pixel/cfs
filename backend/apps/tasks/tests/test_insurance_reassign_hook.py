"""The `_reassign_task_record` extraction (Insurance renewal workflow, Nov 2026).

`reassign_task` must behave exactly as before (permission, assignment and state checks first, then
the shared record writer), and the permission-free writer must not be reachable through the tasks
API: only the Insurance renewal workflow calls it, after its own manager and scope checks."""

import re
from pathlib import Path

import pytest
from django.contrib.auth.models import Group

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.tasks import services
from apps.tasks.errors import TaskPermissionDenied
from apps.tasks.models import TaskAssignment, TaskCategory

TASKS = "/api/v1/tasks/"
APPS = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.django_db


def _post_reassign(api, task, employee, note=""):
    task.refresh_from_db()
    return api.post(
        f"{TASKS}{task.pk}/reassign/",
        {"version": task.version, "assigned_to": employee.pk, "note": note},
    )


def test_the_record_writer_is_called_only_by_reassign_task_and_the_insurance_workflow():
    callers = sorted(
        path.relative_to(APPS).as_posix()
        for path in APPS.rglob("*.py")
        if "tests" not in path.parts
        and "migrations" not in path.parts
        and "_reassign_task_record" in path.read_text(encoding="utf-8-sig")
    )
    assert callers == ["insurance/renewal_services.py", "tasks/services.py"]


def test_no_tasks_api_module_exposes_the_permission_free_writer():
    for path in (APPS / "tasks" / "api").glob("*.py"):
        assert "_reassign_task_record" not in path.read_text(encoding="utf-8-sig"), path.name


def test_reassign_task_still_checks_permissions_before_writing(ops, new_task):
    task = new_task(ops["manager"], ops["rahul_emp"])
    before = TaskAssignment.objects.filter(task=task).count()
    with pytest.raises(TaskPermissionDenied):
        services.reassign_task(
            actor=ops["amit"], task=task, version=task.version, assigned_to=ops["amit_emp"]
        )
    task.refresh_from_db()
    assert task.assigned_to_id == ops["rahul_emp"].pk
    assert TaskAssignment.objects.filter(task=task).count() == before
    assert not AuditLog.objects.filter(action="task.reassigned").exists()


def test_the_normal_reassignment_path_is_unchanged(client_for, ops, new_task):
    task = new_task(ops["manager"], ops["rahul_emp"], acknowledgment_required=True)
    task.refresh_from_db()
    client_for(ops["rahul"]).post(f"{TASKS}{task.pk}/acknowledge/", {"version": task.version})
    response = _post_reassign(
        client_for(ops["manager"]), task, ops["amit_emp"], note="Rahul on leave"
    )
    assert response.status_code == 200, response.content
    task.refresh_from_db()
    assert task.assigned_to_id == ops["amit_emp"].pk
    assert task.assigned_by_id == ops["manager"].pk and task.acknowledged_at is None
    history = list(
        TaskAssignment.objects.filter(task=task)
        .order_by("id")
        .values_list("from_employee_id", "to_employee_id", "assigned_by_id", "note")
    )
    assert history[-1] == (
        ops["rahul_emp"].pk,
        ops["amit_emp"].pk,
        ops["manager"].pk,
        "Rahul on leave",
    )
    row = AuditLog.objects.get(action="task.reassigned")
    assert row.new_value["assigned_to_id"] == ops["amit_emp"].pk
    assert row.context["note"] == "Rahul on leave"


def test_reassign_task_still_refuses_closed_tasks_the_same_person_and_assign_rights(
    client_for, ops, new_task
):
    manager = client_for(ops["manager"])
    task = new_task(ops["manager"], ops["rahul_emp"])
    same = _post_reassign(manager, task, ops["rahul_emp"])
    assert same.status_code == 400 and "assigned_to" in same.json()["fields"]
    task.refresh_from_db()
    manager.post(f"{TASKS}{task.pk}/cancel/", {"version": task.version, "reason": "Duplicate"})
    closed = _post_reassign(manager, task, ops["amit_emp"])
    assert closed.status_code == 409


def test_the_insurance_bypass_is_not_reachable_through_the_tasks_api(
    client_for, ops, staff, new_task
):
    """An Insurance Manager holds no tasks permission that lets them move someone else's task:
    the renewal task of another user cannot be reassigned through /tasks/{id}/reassign/."""
    owner_user, owner_emp = staff(roles.INSURANCE, department="INS")
    manager_user, manager_emp = staff(roles.INSURANCE, department="INS")
    manager_user.groups.add(Group.objects.get(name=roles.INSURANCE_MANAGER))
    _, third_emp = staff(roles.INSURANCE, department="INS")
    renewal = TaskCategory.objects.get(code="INSURANCE_RENEWAL")
    task = new_task(ops["manager"], owner_emp, category=renewal, department=owner_emp.department)
    for who in (manager_user, owner_user):
        response = _post_reassign(client_for(who), task, third_emp)
        assert response.status_code in (403, 404), (who.email, response.content)
    task.refresh_from_db()
    assert task.assigned_to_id == owner_emp.pk
    assert not AuditLog.objects.filter(action="task.reassigned").exists()
    with pytest.raises(TaskPermissionDenied):
        services.reassign_task(
            actor=manager_user, task=task, version=task.version, assigned_to=third_emp
        )
    assert re.search(
        r"def reassign_task\(\*, actor, task: Task, version: int, assigned_to",
        (APPS / "tasks" / "services.py").read_text(encoding="utf-8"),
    )
