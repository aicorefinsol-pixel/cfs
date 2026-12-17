"""Batch 2 (12 Oct 2026), O-03: an employee who owns an active responsibility cannot be moved
to another department.

Rule B (an owner belongs to the responsibility's department) was enforced when the owner was
assigned, but an employee could later be moved away while keeping ownership, so scheduled tasks
of the old department were generated for someone outside it. Now the move is refused with 409
while the employee is the CURRENT or a PLANNED (future-dated) owner of an ACTIVE responsibility
(approved decision). Ownership is never ended or transferred automatically. Ended and superseded
ownership does not block; employees who own nothing are unaffected.

Security fix B-2 (18 Oct, round 2): ownership of a DEACTIVATED responsibility now blocks the move
too (it used to be allowed, which opened the deactivate -> move -> reactivate bypass). The two
later safety nets are tested here as well: reactivation is refused while the owner is outside
the department, and the generator never gives the task to an owner outside the department.
"""

from datetime import date

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.errors import ConflictError
from apps.org import services as org_services
from apps.org.models import Department
from apps.recurring.models import Responsibility, ResponsibilityOwner

from .scheduled_helpers import at, duty, ist

EMPLOYEES = "/api/v1/employees/"
pytestmark = pytest.mark.django_db


@pytest.fixture
def hr(make_user):
    return make_user(roles.HR)


def _move(client, employee, code="RM", **extra):
    employee.refresh_from_db()
    with at(2026, 10, 12, 11, 0):
        return client.patch(
            f"{EMPLOYEES}{employee.pk}/",
            {
                "version": employee.version,
                "department": Department.objects.get(code=code).pk,
                **extra,
            },
            format="json",
        )


def _owns(employee, admin_user, **owner):
    schedule = duty(employee, admin_user, owner_from=owner.pop("effective_from", date(2026, 1, 1)))
    if owner:
        ResponsibilityOwner.objects.filter(responsibility=schedule.responsibility).update(**owner)
    return schedule.responsibility


def _unchanged(employee, version, department_id):
    employee.refresh_from_db()
    assert (employee.version, employee.department_id) == (version, department_id)
    assert not AuditLog.objects.filter(
        action="employee.updated", entity_id=str(employee.pk)
    ).exists()


def test_the_current_owner_cannot_be_moved(client_for, hr, admin_user, ops):
    rahul = ops["rahul_emp"]
    responsibility = _owns(rahul, admin_user)
    version, department_id = rahul.version, rahul.department_id
    response = _move(client_for(hr), rahul, full_name="Rahul Renamed")
    assert response.status_code == 409  # before Batch 2: 200, ownership silently kept
    body = response.json()
    assert body["code"] == "employee_owns_responsibilities"
    assert responsibility.code in body["message"]
    assert body["fields"]["department"] == [body["message"]]
    _unchanged(rahul, version, department_id)
    rahul.refresh_from_db()
    assert rahul.full_name != "Rahul Renamed"  # nothing of the request was applied
    # Ownership itself is not touched.
    row = ResponsibilityOwner.objects.get(responsibility=responsibility)
    assert (row.employee_id, row.effective_to, row.superseded_at) == (rahul.pk, None, None)


def test_a_planned_owner_cannot_be_moved_either(client_for, hr, admin_user, ops):
    rahul = ops["rahul_emp"]
    _owns(rahul, admin_user, effective_from=date(2026, 11, 1))
    version, department_id = rahul.version, rahul.department_id
    response = _move(client_for(hr), rahul)
    assert response.status_code == 409
    assert response.json()["code"] == "employee_owns_responsibilities"
    _unchanged(rahul, version, department_id)


def test_an_ownership_ending_today_still_blocks(client_for, hr, admin_user, ops):
    rahul = ops["rahul_emp"]
    _owns(rahul, admin_user, effective_to=date(2026, 10, 12))
    assert _move(client_for(hr), rahul).status_code == 409


@pytest.mark.parametrize("case", ["ended", "superseded", "nothing"])
def test_employees_without_active_ownership_move_as_before(client_for, hr, admin_user, ops, case):
    rahul = ops["rahul_emp"]
    if case == "ended":
        _owns(rahul, admin_user, effective_to=date(2026, 10, 11))
    elif case == "superseded":
        _owns(
            rahul,
            admin_user,
            effective_from=date(2026, 11, 1),
            superseded_at=ist(2026, 10, 1, 9, 0),
        )
    response = _move(client_for(hr), rahul)
    assert response.status_code == 200, response.json()
    rahul.refresh_from_db()
    assert rahul.department.code == "RM"
    assert AuditLog.objects.filter(action="employee.updated", entity_id=str(rahul.pk)).exists()


def test_an_owner_can_still_be_edited_when_the_department_stays(client_for, hr, admin_user, ops):
    """The edit form always sends the department: an unchanged department is never refused."""
    rahul = ops["rahul_emp"]
    _owns(rahul, admin_user)
    response = _move(
        client_for(hr), rahul, code=rahul.department.code, designation="Senior Associate"
    )
    assert response.status_code == 200, response.json()
    rahul.refresh_from_db()
    assert rahul.designation == "Senior Associate"


def test_ownership_in_the_target_department_does_not_block(client_for, hr, admin_user, ops):
    """Legacy data: Rahul (OPS) owns a responsibility of RM. Moving him TO RM brings him in line
    with rule B, so it is allowed."""
    rahul = ops["rahul_emp"]
    Responsibility.objects.filter(pk=_owns(rahul, admin_user).pk).update(
        department=Department.objects.get(code="RM")
    )
    assert _move(client_for(hr), rahul, code="RM").status_code == 200


def test_another_employee_of_the_department_is_unaffected(client_for, hr, admin_user, ops):
    _owns(ops["rahul_emp"], admin_user)
    assert _move(client_for(hr), ops["amit_emp"]).status_code == 200


def test_the_service_refuses_too(hr, admin_user, ops):
    rahul = ops["rahul_emp"]
    _owns(rahul, admin_user)
    rahul.refresh_from_db()
    with at(2026, 10, 12, 11, 0), pytest.raises(ConflictError) as refused:
        org_services.update_employee(
            actor=hr,
            employee=rahul,
            version=rahul.version,
            department=Department.objects.get(code="RM"),
        )
    assert refused.value.code == "employee_owns_responsibilities"


# --- B-2 (18 Oct, round 2) ------------------------------------------------------------------


def test_the_owner_of_an_inactive_responsibility_cannot_be_moved(client_for, hr, admin_user, ops):
    """Was allowed before round 2 (the deactivate -> move -> reactivate bypass)."""
    rahul = ops["rahul_emp"]
    responsibility = _owns(rahul, admin_user)
    Responsibility.objects.filter(pk=responsibility.pk).update(is_active=False)
    version, department_id = rahul.version, rahul.department_id
    response = _move(client_for(hr), rahul)
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "employee_owns_responsibilities"
    assert f"{responsibility.code} (inactive)" in body["message"]
    _unchanged(rahul, version, department_id)


def _owner_outside_the_department(admin_user, ops):
    """Legacy / directly-edited data: the owner already sits in another department (the move
    itself is now refused, so the mismatch is written straight to the database)."""
    from apps.org.models import Employee

    rahul = ops["rahul_emp"]
    schedule = duty(rahul, admin_user)
    Employee.objects.filter(pk=rahul.pk).update(department=Department.objects.get(code="RM"))
    return rahul, schedule


def test_reactivation_is_refused_while_the_owner_is_outside_the_department(hr, admin_user, ops):
    from apps.core.errors import FieldValidationError
    from apps.recurring import services as recurring_services

    rahul, schedule = _owner_outside_the_department(admin_user, ops)
    responsibility = schedule.responsibility
    Responsibility.objects.filter(pk=responsibility.pk).update(is_active=False)
    responsibility.refresh_from_db()
    with at(2026, 10, 12, 11, 0), pytest.raises(FieldValidationError) as refused:
        recurring_services.update_responsibility(
            actor=hr, responsibility=responsibility, version=responsibility.version, is_active=True
        )
    assert "another department" in str(refused.value.fields["is_active"])
    responsibility.refresh_from_db()
    assert responsibility.is_active is False  # nothing was reactivated


def test_the_generator_never_gives_the_task_to_an_owner_outside_the_department(admin_user, ops):
    from apps.recurring.models import OccurrenceStatus, ScheduleOccurrence
    from apps.tasks.models import Task

    from .scheduled_helpers import only, run

    rahul, schedule = _owner_outside_the_department(admin_user, ops)
    only(schedule)
    run(2026, 10, 12, 10, 5)  # Monday, after the 10:00 run time
    row = ScheduleOccurrence.objects.get(schedule=schedule, occurrence_date=date(2026, 10, 12))
    assert row.status == OccurrenceStatus.SKIPPED
    assert "is not in the responsibility's department" in row.detail
    assert not Task.objects.filter(schedule=schedule).exists()
