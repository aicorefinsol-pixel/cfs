"""Which page an employee gets, and the overview's one line per employee."""

from datetime import date, datetime

from apps.accounts import roles
from apps.crm import perms as crm_perms
from apps.org.models import EmployeeDailyLogin

from .core import StaffActivity, active_employees, tasks_of
from .hr import HrActivity
from .insurance import InsuranceActivity
from .leads import LoanActivity
from .marketing import MarketingActivity
from .operations import OperationsActivity
from .rm import RmStaffActivity

BY_DEPARTMENT = {
    "HR": HrActivity,
    "LOAN": LoanActivity,
    "INS": InsuranceActivity,
    "DM": MarketingActivity,
    "OPS": OperationsActivity,
}
BY_ROLE = {
    roles.HR: HrActivity,
    roles.LOAN: LoanActivity,
    roles.INSURANCE: InsuranceActivity,
    roles.DIGITAL_MARKETING_EXECUTIVE: MarketingActivity,
    roles.OPERATIONS_MANAGER: OperationsActivity,
}
KINDS = (RmStaffActivity, *BY_DEPARTMENT.values(), StaffActivity)
ROLES = tuple(k.role for k in KINDS)


def _does_rm_work(user) -> bool:
    """The RM screen's own rule (crm.employee_activity.monitored_employees)."""
    return (
        user is not None
        and user.is_active
        and not user.is_superuser
        and user.has_perm(crm_perms.WORK_OWN_ACTIVITIES)
    )


def kind_of(employee) -> type[StaffActivity]:
    if _does_rm_work(employee.user):
        return RmStaffActivity
    if employee.department.code in BY_DEPARTMENT:
        return BY_DEPARTMENT[employee.department.code]
    held = {g.name for g in employee.user.groups.all()} if employee.user_id else set()
    return next((kind for role, kind in BY_ROLE.items() if role in held), StaffActivity)


def activity_of(employee, first: date, last: date, now: datetime) -> StaffActivity:
    return kind_of(employee)(employee, first, last, now)


def overview(
    first: date, last: date, now: datetime, *, department_id=None, employee_id=None
) -> list[dict]:
    """One line per active employee. Tasks and logins are read once for everybody."""
    employees = active_employees(department_id, employee_id)
    tasks: dict[int, list] = {e.pk: [] for e in employees}
    for task in tasks_of(employees, first, last):
        tasks[task.assigned_to_id].append(task)
    logins = dict(
        EmployeeDailyLogin.objects.filter(employee__in=employees, work_date=last).values_list(
            "employee_id", "first_login_at"
        )
    )
    out = []
    for employee in employees:
        activity = activity_of(employee, first, last, now)
        activity.give_tasks(tasks[employee.pk])
        out.append(
            {
                "employee": employee,
                "role": activity.role,
                "role_label": activity.role_label,
                "first_login_at": logins.get(employee.pk),
                "duties": activity.duties,
                "headline": activity.headline,
                "pending": activity.pending_counts,
            }
        )
    return out
