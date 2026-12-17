"""Department assignment from User Management (27 Oct 2026, with N4).

A login's department is its linked EMPLOYEE record's department (apps/org): department-wide
access (apps/org/department_access.py) always reads that persisted value - never a value sent by
the screen, a role or a job title. User Management can now:
- create a user together with its employee record in a chosen department (one explicit Admin
  action; existing users are never assigned automatically), and
- change the department of a user whose login is linked to an employee record.
Both reuse the org services (validation, responsibility-ownership checks, version, audit).
Guards: the caller needs org.manage_employees (and org.link_employee_login to create the link);
nobody changes their OWN department (it would change their own verification powers).
"""

from rest_framework import status

from apps.core.errors import AppError, FieldValidationError

MANAGE_EMPLOYEES = "org.manage_employees"
LINK_EMPLOYEE_LOGIN = "org.link_employee_login"


class DepartmentChangeNotAllowed(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "department_change_not_allowed"
    message = "You may not change this user's department."


def _department(department_id):
    from apps.org.models import Department

    department = Department.objects.filter(pk=department_id).first()
    if department is None:
        raise FieldValidationError(fields={"department": ["Choose a valid department."]})
    return department


def create_linked_employee(*, actor, user, department_id) -> None:
    """Inside the user-creation transaction: a new employee record (name and email from the
    login) in the chosen department, linked to the new login."""
    from apps.org import services as org_services

    if not (actor.has_perm(MANAGE_EMPLOYEES) and actor.has_perm(LINK_EMPLOYEE_LOGIN)):
        raise DepartmentChangeNotAllowed()
    department = _department(department_id)
    full_name = f"{user.first_name} {user.last_name}".strip()
    if not full_name:
        raise FieldValidationError(
            fields={"first_name": ["Give the person's name to create their employee record."]}
        )
    employee = org_services.create_employee(
        actor=actor, full_name=full_name, email=user.email, department=department
    )
    org_services.link_login(actor=actor, employee=employee, user=user, version=employee.version)


def change_department(*, actor, user, department_id) -> None:
    from apps.org import services as org_services
    from apps.org.models import Employee

    if not actor.has_perm(MANAGE_EMPLOYEES):
        raise DepartmentChangeNotAllowed()
    if actor.pk == user.pk:
        raise DepartmentChangeNotAllowed("You cannot change your own department.")
    department = _department(department_id)
    employee = Employee.objects.filter(user=user).first()
    if employee is None:
        raise FieldValidationError(
            code="no_employee_record",
            fields={
                "department": [
                    "This login has no employee record. Link one on the Employees page first."
                ]
            },
        )
    if employee.department_id != department.pk:
        org_services.update_employee(
            actor=actor, employee=employee, version=employee.version, department=department
        )
