"""The single access rule for Insurance. Every Insurance endpoint, service and selector uses it; the
menu flag on /auth/me/ uses it too, so the screen and the API always agree.

Access is granted only when ALL of these are true:
1. the user is authenticated;
2. the login (accounts.User) is active;
3. a linked employee record (org.Employee) exists and is active;
4. the user explicitly holds the "Insurance" role (a Django group that carries
   insurance.access_prospects). The employee department is not a restriction.

No other role bypasses this: Admin, HR, Boss and superusers without all of the above are refused,
and a permission granted directly to a user (outside the role) does not count.

Access is the ENTRANCE only. Which records a user may see is decided in apps.insurance.scope
(assigned records only).
"""

from dataclasses import asdict, dataclass

from apps.accounts import roles

INSURANCE_DEPARTMENT_CODE = "INS"
_APP_LABEL, _CODENAME = roles.PERM_ACCESS_INSURANCE_PROSPECTS.split(".")


@dataclass(frozen=True)
class AccessCheck:
    authenticated: bool = False
    user_active: bool = False
    employee_active: bool = False
    has_insurance_role: bool = False
    in_insurance_department: bool = False

    @property
    def granted(self) -> bool:
        return (
            self.authenticated
            and self.user_active
            and self.employee_active
            and self.has_insurance_role
        )

    def as_dict(self) -> dict:
        return {**asdict(self), "granted": self.granted}


def check_access(user) -> AccessCheck:
    """Evaluate every condition (no short cut), so the reason for a refusal can be shown."""
    from apps.org.models import Employee  # local import: org services import this module

    if user is None or not getattr(user, "is_authenticated", False):
        return AccessCheck()
    employee = Employee.objects.select_related("department").filter(user_id=user.pk).first()
    has_role = user.groups.filter(
        name=roles.INSURANCE,
        permissions__content_type__app_label=_APP_LABEL,
        permissions__codename=_CODENAME,
    ).exists()
    return AccessCheck(
        authenticated=True,
        user_active=bool(user.is_active),
        employee_active=employee is not None and employee.is_active,
        has_insurance_role=has_role,
        in_insurance_department=(
            employee is not None and employee.department.code == INSURANCE_DEPARTMENT_CODE
        ),
    )


def has_insurance_access(user) -> bool:
    return check_access(user).granted


def is_insurance_manager(user) -> bool:
    """Exact Insurance access AND the Insurance Manager role carrying manage_renewals. A directly
    granted permission does not count (same rule as Insurance access). The manager role never
    widens what a user may SEE beyond the assigned scope plus the unassigned-client queue."""
    if not has_insurance_access(user):
        return False
    app_label, codename = roles.PERM_MANAGE_INSURANCE_RENEWALS.split(".")
    return user.groups.filter(
        name=roles.INSURANCE_MANAGER,
        permissions__content_type__app_label=app_label,
        permissions__codename=codename,
    ).exists()
