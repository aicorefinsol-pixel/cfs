"""Who may act on redemptions (decided at request time, never cached).

- Operations handler: an eligible member of the REDEMPTION verification category (active login,
  active employee in the protected department, not an originator, not a separated role, and the
  Admin's DEPARTMENT / ASSIGNED rule). Handlers initiate on behalf of clients, approve, return,
  reject, close, record and verify executions.
- Relationship manager: holds crm.work_own_activities with an active employee record and acts only
  on their own clients; RMs are originators and can never be handlers.
"""

from apps.crm import perms as crm_perms
from apps.verification import rules
from apps.verification.models import VerificationCategory

CATEGORY = VerificationCategory.REDEMPTION.value


def employee_of(user):
    return getattr(user, "employee", None) if user is not None else None


def is_handler(user) -> bool:
    return rules.can_verify(user, CATEGORY)


def is_rm(user) -> bool:
    employee = employee_of(user)
    return bool(
        employee is not None
        and employee.is_active
        and user.is_active
        and user.has_perm(crm_perms.WORK_OWN_ACTIVITIES)
    )


def is_responsible_rm(user, obligation) -> bool:
    """The CURRENT responsible RM of a portfolio update obligation (the only person who may mark
    it unable to assess): an active employee with an active login."""
    employee = employee_of(user)
    return bool(
        user is not None
        and user.is_active
        and employee is not None
        and employee.is_active
        and employee.pk == obligation.responsible_rm_id
    )


def can_initiate(user) -> bool:
    return is_handler(user) or is_rm(user)


def handlers():
    """The employees who can act as handlers right now."""
    return rules.current_verifiers(CATEGORY)
