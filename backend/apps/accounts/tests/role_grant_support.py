"""Shared helpers of the test_role_grants_*.py modules (not a test module itself)."""

from django.contrib.auth.models import Group, Permission

from apps.accounts import roles
from apps.accounts.tests.factories import UserFactory
from apps.audit.models import AuditLog
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

ENTITY = "role_grant_request"
MANAGER = roles.INSURANCE_MANAGER

ALL_ROLES = (
    roles.EMPLOYEE,
    roles.ADMIN,
    roles.BOSS,
    roles.HR,
    roles.INSURANCE,
    roles.INSURANCE_MANAGER,
    roles.LOAN,
)


def ensure_groups():
    """The role groups with their grants. A no-op on a migrated database; transaction=True tests
    flush the migration-seeded groups first, so they call this to recreate what they use."""
    for name in ALL_ROLES:
        group, _ = Group.objects.get_or_create(name=name)
        for code in roles.ROLE_PERMISSIONS.get(name, ()):
            app_label, codename = code.split(".")
            permission = Permission.objects.filter(
                content_type__app_label=app_label, codename=codename
            ).first()
            if permission is not None:
                group.permissions.add(permission)


def department(code="INS"):
    obj, _ = Department.objects.get_or_create(code=code, defaults={"name": f"{code} Department"})
    return obj


def make_person(email, *role_names, active=True, employee="INS", employee_active=True):
    """A login with the given roles and (unless employee=None) a linked employee record."""
    user = UserFactory(email=email, is_active=active)
    user.groups.set(Group.objects.filter(name__in=role_names))
    if employee is not None:
        EmployeeFactory(
            user=user,
            email=email,
            full_name=f"Emp {email.split('@')[0]}",
            department=department(employee),
            is_active=employee_active,
        )
    return user


def make_admin(email):
    return make_person(email, roles.EMPLOYEE, roles.ADMIN, employee="OPS")


def make_candidate(email="candidate@example.com", **kwargs):
    """An eligible target: Employee + Insurance roles, active INS employee."""
    return make_person(email, roles.EMPLOYEE, roles.INSURANCE, **kwargs)


def group_snapshot():
    return {
        group.name: sorted(
            f"{p.content_type.app_label}.{p.codename}" for p in group.permissions.all()
        )
        for group in Group.objects.prefetch_related("permissions__content_type")
    }


def audit(action, entity_type=ENTITY):
    return AuditLog.objects.filter(action=action, entity_type=entity_type)
