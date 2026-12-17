"""Backend tests for RM/DME own-task access (approved A-1 requirements, 17 Oct 2026).

RM and DME users WITHOUT the Employee role see the tasks they created (Sent) and the tasks
assigned to them (Received), open those tasks, answer their own overdue cases and complete their
tasks through the existing workflow. They never see other users', team or other departments'
tasks: those answer 404, as for every other caller outside the task's scope.
"""

from datetime import datetime

import pytest
import time_machine

from apps.accounts import roles
from apps.core.timeutils import IST
from apps.overdue.models import OverdueCase
from apps.sla import services as sla_services
from apps.tasks.selectors import visible_tasks

pytestmark = pytest.mark.django_db

TASKS = "/api/v1/tasks/"
CASES = "/api/v1/overdue-cases/"
LEAD_ROLES = [roles.RELATIONSHIP_MANAGER, roles.DIGITAL_MARKETING_EXECUTIVE]
LEAD_DEPARTMENT = {roles.RELATIONSHIP_MANAGER: "RM", roles.DIGITAL_MARKETING_EXECUTIVE: "DM"}


def ist(*parts):
    return datetime(*parts, tzinfo=IST)


def _ids(response):
    assert response.status_code == 200, response.json()
    return {task["id"] for task in response.json()["results"]}


@pytest.mark.parametrize(
    "role",
    [
        roles.RELATIONSHIP_MANAGER,
        roles.DIGITAL_MARKETING_EXECUTIVE,
    ],
)
def test_lead_roles_can_view_own_tasks_with_approved_permission(role, staff, new_task):
    user, employee = staff(role)
    task = new_task(user, employee)

    assert visible_tasks(user).filter(pk=task.pk).exists()


@pytest.fixture
def one_hour_sla(admin_user):
    """Manual HIGH tasks get a 60-minute resolution SLA: a task raised at 10:00 is overdue at
    11:00 (same mechanism as apps/overdue/tests/conftest.py)."""
    sla_services.create_rule(
        actor=admin_user, code="A1_OWN_TASKS_60M", name="One hour", duration_minutes=60
    )
    sla_services.set_priority_rule(actor=admin_user, priority="HIGH", rule_code="A1_OWN_TASKS_60M")


@pytest.fixture
def lead_board(ops, staff, new_task, one_hour_sla):
    """Per role: a lead-only user (no Employee role), a task assigned to them (Received), a task
    they created for someone else (Sent) and three tasks outside their scope."""

    def _board(role):
        lead, lead_emp = staff(role, department=LEAD_DEPARTMENT[role])
        _, colleague_emp = staff(roles.EMPLOYEE, department=LEAD_DEPARTMENT[role])
        with time_machine.travel(ist(2026, 10, 5, 10, 0), tick=False):
            received = new_task(ops["manager"], lead_emp, title="Received by lead", priority="HIGH")
            sent = new_task(lead, ops["amit_emp"], title="Sent by lead")
            others = [
                new_task(
                    ops["manager"], ops["rahul_emp"], title="OPS colleague task", priority="HIGH"
                ),
                new_task(
                    ops["manager"],
                    colleague_emp,
                    title="Same-department colleague task",
                    priority="HIGH",
                ),
                new_task(ops["manager"], ops["amit_emp"], title="Other department task"),
            ]
        return lead, received, sent, others

    return _board


@pytest.mark.parametrize("role", LEAD_ROLES)
def test_lead_roles_see_only_their_sent_and_received_tasks_without_the_employee_role(
    role, lead_board, client_for
):
    lead, received, sent, others = lead_board(role)
    assert set(lead.groups.values_list("name", flat=True)) == {role}  # no Employee role
    client = client_for(lead)

    assert _ids(client.get(TASKS, {"view": "received"})) == {received.pk}
    assert _ids(client.get(TASKS, {"view": "sent"})) == {sent.pk}
    assert _ids(client.get(TASKS)) == {received.pk, sent.pk}  # never team or all tasks
    assert client.get(f"{TASKS}{received.pk}/").status_code == 200
    assert client.get(f"{TASKS}{sent.pk}/").status_code == 200
    for task in others:
        assert client.get(f"{TASKS}{task.pk}/").status_code == 404
        assert client.get(f"{TASKS}{task.pk}/comments/").status_code == 404
        assert client.post(f"{TASKS}{task.pk}/start/", {"version": task.version}).status_code == 404


@pytest.mark.parametrize("role", LEAD_ROLES)
def test_lead_roles_answer_only_their_own_overdue_cases(role, lead_board, client_for):
    lead, received, _, _ = lead_board(role)
    with time_machine.travel(ist(2026, 10, 5, 11, 0), tick=False):
        sla_services.evaluate_clocks()
    own_case = OverdueCase.objects.get(task=received)
    assert OverdueCase.objects.exclude(pk=own_case.pk).exists()  # colleagues' cases exist
    client = client_for(lead)

    listed = {case["id"] for case in client.get(CASES).json()["results"]}
    assert listed == {own_case.pk}
    for case in OverdueCase.objects.exclude(pk=own_case.pk):
        assert client.get(f"{CASES}{case.pk}/").status_code == 404
    response = client.post(
        f"{CASES}{own_case.pk}/submit/",
        {
            "version": own_case.version,
            "reason_category": "DEPENDENCY",
            "explanation": "Waiting for the client's KYC documents",
        },
        format="json",
    )
    assert response.status_code == 200, response.json()
    assert response.json()["status"] == "REASON_SUBMITTED"


@pytest.mark.parametrize("role", LEAD_ROLES)
def test_lead_roles_complete_their_tasks_through_the_existing_workflow(
    role, lead_board, client_for
):
    lead, received, _, _ = lead_board(role)
    client = client_for(lead)
    assert "start" in client.get(f"{TASKS}{received.pk}/").json()["allowed_actions"]

    started = client.post(f"{TASKS}{received.pk}/start/", {"version": received.version})
    assert started.status_code == 200, started.json()
    version = started.json()["version"]
    blank = client.post(
        f"{TASKS}{received.pk}/complete/",
        {"version": version, "work_completed": "   ", "outcome": "x", "remarks": "x"},
    )
    assert blank.status_code == 400  # the work response stays required
    done = client.post(
        f"{TASKS}{received.pk}/complete/",
        {
            "version": version,
            "work_completed": "KYC documents collected.",
            "outcome": "Done.",
            "remarks": "None.",
        },
    )
    assert done.status_code == 200, done.json()
    assert done.json()["status"] == "COMPLETED"  # no manager approval needed to complete


def test_employee_keeps_existing_own_task_access(staff, new_task):
    user, employee = staff(roles.EMPLOYEE)
    task = new_task(user, employee)

    assert visible_tasks(user).filter(pk=task.pk).exists()
