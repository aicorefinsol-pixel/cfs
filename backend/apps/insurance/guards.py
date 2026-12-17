"""Guards for Insurance access: role, INS department, and login link.

1. Self-change protection: nobody may give themselves, or remove from themselves,
   the Insurance role, move their own employee record into/out of INS, or link
   their own login to an INS employee.
2. Grant authority: creating a user with the Insurance role, granting that role
   later, or resetting an Insurance user's password requires user-management
   permission (accounts.manage_users).

Removing the Insurance role is not restricted by grant authority because reducing
access is not an escalation.

WIRED IN CURRENT CFS: only check_role_change, from accounts.services.update_user (own-role
refusal). Main already refuses a user changing their OWN department, activation or login link
(org.services._refuse_own_record), and the Users endpoints already require accounts.manage_users,
so check_employee_change, check_login_link, check_new_user_roles and check_password_reset are not
called by org / accounts (kept for their tests and as a documented contract).
"""

from .access import INSURANCE_DEPARTMENT_CODE
from .errors import InsuranceGrantAuthorityRequired, SelfInsuranceChangeRefused

REFUSED_ACTION = "insurance.self_access_change_refused"
AUTHORITY_REFUSED_ACTION = "insurance.grant_authority_refused"


def refuse(*, actor, entity_type: str, entity_id, attempted: str) -> None:
    """Raise a self-access refusal carrying details for the service to audit."""
    error = SelfInsuranceChangeRefused()
    error.audit_details = {
        "action": REFUSED_ACTION,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "actor": actor,
        "new": {
            "attempted": attempted,
            "refused": True,
        },
    }
    raise error


def _has_grant_authority(actor) -> bool:
    from apps.accounts import roles

    return (
        actor is not None
        and getattr(actor, "is_authenticated", False)
        and actor.has_perm(roles.PERM_MANAGE_USERS)
    )


def _require_grant_authority(*, actor, target_id, attempted: str) -> None:
    """Require user-management authority and carry refusal audit details."""
    if _has_grant_authority(actor):
        return

    error = InsuranceGrantAuthorityRequired()
    error.audit_details = {
        "action": AUTHORITY_REFUSED_ACTION,
        "entity_type": "user",
        "entity_id": target_id if target_id is not None else "new",
        "actor": actor,
        "new": {
            "attempted": attempted,
            "refused": True,
        },
    }
    raise error


def holds_insurance_role(user) -> bool:
    from apps.accounts import roles

    return user is not None and user.groups.filter(name=roles.INSURANCE).exists()


def check_new_user_roles(*, actor, new_roles, email=None) -> None:
    """Require user-management permission when creating an Insurance user."""
    from apps.accounts import roles

    if roles.INSURANCE in set(new_roles or ()):
        _require_grant_authority(
            actor=actor,
            target_id=None,
            attempted="create_insurance_user",
        )


def check_password_reset(*, actor, user) -> None:
    """Require user-management permission to reset an Insurance user's password."""
    if holds_insurance_role(user):
        _require_grant_authority(
            actor=actor,
            target_id=user.pk,
            attempted="reset_insurance_user_password",
        )


def _is_self(actor, user_id) -> bool:
    return (
        actor is not None
        and user_id is not None
        and getattr(actor, "is_authenticated", False)
        and actor.pk == user_id
    )


def check_role_change(*, actor, user, new_roles) -> None:
    """Prevent self role changes; require permission to grant Insurance to others."""
    from apps.accounts import roles

    if new_roles is None:
        return

    # 3 Nov 2026: nobody grants or removes the Insurance Manager role on their own account.
    has_manager = user.groups.filter(name=roles.INSURANCE_MANAGER).exists()
    if (roles.INSURANCE_MANAGER in set(new_roles)) != has_manager and _is_self(actor, user.pk):
        refuse(
            actor=actor,
            entity_type="user",
            entity_id=user.pk,
            attempted="own_insurance_manager_role",
        )

    has_now = holds_insurance_role(user)
    wants = roles.INSURANCE in set(new_roles)

    if wants == has_now:
        return

    if _is_self(actor, user.pk):
        refuse(
            actor=actor,
            entity_type="user",
            entity_id=user.pk,
            attempted="own_insurance_role",
        )

    if wants:
        _require_grant_authority(
            actor=actor,
            target_id=user.pk,
            attempted="grant_insurance_role",
        )


def check_employee_change(*, actor, employee, changes: dict) -> None:
    """Prevent self-service changes that grant access through an INS employee record."""
    from apps.org.models import Employee

    if not _is_self(actor, employee.user_id):
        return

    current = Employee.objects.select_related("department").get(pk=employee.pk)
    in_ins = current.department.code == INSURANCE_DEPARTMENT_CODE
    target = changes.get("department")

    if target is not None and target.pk != current.department_id:
        if in_ins or target.code == INSURANCE_DEPARTMENT_CODE:
            refuse(
                actor=actor,
                entity_type="employee",
                entity_id=employee.pk,
                attempted="own_department_insurance",
            )

    if changes.get("is_active") is True and not current.is_active and in_ins:
        refuse(
            actor=actor,
            entity_type="employee",
            entity_id=employee.pk,
            attempted="own_reactivation_insurance",
        )


def check_login_link(*, actor, employee, user) -> None:
    """Prevent a user linking their own login to an INS employee."""
    from apps.org.models import Employee

    if not _is_self(actor, user.pk):
        return

    code = (
        Employee.objects.filter(pk=employee.pk).values_list("department__code", flat=True).first()
    )

    if code == INSURANCE_DEPARTMENT_CODE:
        refuse(
            actor=actor,
            entity_type="employee",
            entity_id=employee.pk,
            attempted="own_login_link_insurance",
        )
