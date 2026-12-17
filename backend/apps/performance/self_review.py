"""No self-review and no self-assignment (approved 16 Oct 2026).

An HR (or Admin) user may not calculate, review, adjust, deduct, decide, mark N/A, record leave
or task exceptions for, submit, return, finalize or reopen THEIR OWN KRA month, and may not
assign a KRA plan to themselves (HR override, or a department + role default that would apply to
them). Another authorised reviewer does it. System runs (scheduler, management command: actor
None) are not affected.

Checked in the services, so every API route and any other caller is covered. The API views also
check FIRST, before validating the request body, so a self-attempt with malformed input is
refused and audited too (never answered with a validation error). A refusal is
audited in its own write (requests are not atomic: DATABASES ATOMIC_REQUESTS = False) and then
raised as HTTP 403; nothing else is written.
"""

from rest_framework import status

from apps.audit.services import record
from apps.core.errors import AppError

AUDIT_ACTION = "performance.self_review_refused"


class HrMonthBossOnly(AppError):
    """Approved D-03: an HR employee's KRA month is reviewed and finalized by a holder of
    review_hr_performance (HR)."""

    status_code = status.HTTP_403_FORBIDDEN
    code = "hr_month_boss_only"
    message = (
        "Only HR (performance.review_hr_performance) can review, adjust or finalize an HR "
        "employee's KRA month."
    )


HR_AUDIT_ACTION = "performance.hr_month_refused"


def is_hr_employee(employee) -> bool:
    from .perms import HR_DEPARTMENT_CODE

    department = getattr(employee, "department", None)
    return department is not None and department.code == HR_DEPARTMENT_CODE


def check_hr(actor, employee, action: str, *, entity_type: str, entity_id) -> None:
    """D-03: refuse (audited, 403) a review action on an HR employee's month by anyone without
    Boss authority. System runs (actor None) are not affected."""
    from .perms import REVIEW_HR_PERFORMANCE

    if actor is None or employee is None or not is_hr_employee(employee):
        return
    if actor.has_perm(REVIEW_HR_PERFORMANCE):
        return
    record(
        action=HR_AUDIT_ACTION,
        entity_type=entity_type,
        entity_id=entity_id,
        actor=actor,
        new={"attempted": action, "refused": True},
        extra={"employee_id": employee.pk},
    )
    raise HrMonthBossOnly()


class SelfReviewForbidden(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "self_review_forbidden"
    message = (
        "You cannot do this on your own KRA month or plan. Another authorised reviewer must do it."
    )


def is_self(actor, employee) -> bool:
    """True when the acting user is the employee's own login."""
    return bool(
        actor is not None
        and employee is not None
        and getattr(employee, "user_id", None) is not None
        and employee.user_id == getattr(actor, "pk", None)
    )


def refuse(actor, employee, action: str, *, entity_type: str, entity_id) -> None:
    """Audit the refused attempt, then raise. Call BEFORE the action's own transaction."""
    record(
        action=AUDIT_ACTION,
        entity_type=entity_type,
        entity_id=entity_id,
        actor=actor,
        new={"attempted": action, "refused": True},
        extra={"employee_id": employee.pk},
    )
    raise SelfReviewForbidden()


def check(actor, employee, action: str, *, entity_type: str, entity_id) -> None:
    if is_self(actor, employee):
        refuse(actor, employee, action, entity_type=entity_type, entity_id=entity_id)
    check_hr(actor, employee, action, entity_type=entity_type, entity_id=entity_id)


def check_own(actor, employee, action: str, *, entity_type: str, entity_id) -> None:
    """For an independent approval decision on a proposal HR prepared (target overrides): only
    the own-record rule. It neither requires nor gives authority over HR employees' months."""
    if is_self(actor, employee):
        refuse(actor, employee, action, entity_type=entity_type, entity_id=entity_id)


def check_month(actor, performance, action: str) -> None:
    """For actions on a monthly record (the employee is the record's employee)."""
    if actor is not None and is_self(actor, performance.employee):
        refuse(
            actor,
            performance.employee,
            action,
            entity_type="monthly_performance",
            entity_id=performance.pk,
        )
    check_hr(
        actor,
        performance.employee,
        action,
        entity_type="monthly_performance",
        entity_id=performance.pk,
    )


def own_employee(actor):
    from apps.org.models import Employee

    if actor is None or getattr(actor, "pk", None) is None:
        return None
    return Employee.objects.filter(user_id=actor.pk).first()


def _as_int(raw):
    try:
        return int(str(raw))
    except (TypeError, ValueError):
        return None


def check_employee_id(actor, raw_employee_id, action: str) -> None:
    """API pre-check on a raw request value: refuse when it is the actor's own employee id."""
    from apps.org.models import Employee

    employee_id = _as_int(raw_employee_id)
    own = own_employee(actor) if employee_id is not None else None
    if own is not None and own.pk == employee_id:
        refuse(actor, own, action, entity_type="employee", entity_id=own.pk)
    if employee_id is not None:
        target = Employee.objects.select_related("department").filter(pk=employee_id).first()
        if target is not None:
            check_hr(actor, target, action, entity_type="employee", entity_id=target.pk)


def check_task_id(actor, raw_task_id, action: str) -> None:
    """API pre-check: refuse when the raw task id is a task assigned to the actor."""
    from apps.tasks.models import Task

    task_id = _as_int(raw_task_id)
    task = (
        Task.objects.select_related("assigned_to").filter(pk=task_id).first()
        if task_id is not None
        else None
    )
    if task is not None:
        check(actor, task.assigned_to, action, entity_type="task", entity_id=task.pk)


def check_default_raw(actor, raw_department_id, raw_role, action: str) -> None:
    """API pre-check for a new plan default from raw request values."""
    department_id = _as_int(raw_department_id)
    if department_id is not None and isinstance(raw_role, str) and raw_role:
        check_default(
            actor, department_id, raw_role, action, entity_id=f"{department_id}:{raw_role}"
        )


def check_default(actor, department, role_name: str, action: str, *, entity_id) -> None:
    """A department + system role plan default that would apply to the acting user."""
    employee = own_employee(actor)
    if (
        employee is not None
        and employee.department_id == getattr(department, "pk", department)
        and actor.groups.filter(name=role_name).exists()
    ):
        refuse(actor, employee, action, entity_type="kpi_plan_default", entity_id=entity_id)
