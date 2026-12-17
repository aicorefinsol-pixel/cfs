"""Who may verify business transactions (N4, 27 Oct 2026).

P2 (27 Oct 2026): ONLY the persisted verification rules decide (apps/verification/rules.py,
inside each category's protected department). No role permission covers every bucket any more:
crm.verify_transaction is no longer granted to any role (accounts 0016) and, if granted by hand,
gives no verification power. The views use these to admit callers; the services re-check the
bucket of each transaction."""

from rest_framework.permissions import BasePermission

from apps.clients import confidentiality
from apps.org import department_access

from . import perms


def verify_buckets(user) -> frozenset[str]:
    if user is None or not getattr(user, "is_authenticated", False):
        return frozenset()
    return department_access.transaction_buckets(user)


def is_verifier(user) -> bool:
    return bool(verify_buckets(user))


def reviewer_buckets(user) -> frozenset[str]:
    """Buckets whose deferred-check intakes this user may review: exactly the existing
    verification rules, and never anyone with Digital Marketing access (role, group or direct
    grant). No other permission or role adds to this."""
    if confidentiality.is_restricted_viewer(user):
        return frozenset()
    return verify_buckets(user)


def eligible_reviewers(bucket: str) -> list:
    """The employees who could review an intake of this bucket right now."""
    from apps.verification import rules

    return [
        employee
        for employee in rules.current_verifiers(bucket)
        if not confidentiality.is_restricted_viewer(employee.user)
    ]


class IntakeReviewers(BasePermission):
    def has_permission(self, request, view):
        return bool(reviewer_buckets(request.user))


class TransactionVerifiers(BasePermission):
    """Role verifiers and department-wide verifiers (bucket checked in the service)."""

    def has_permission(self, request, view):
        return is_verifier(request.user)


class TransactionReaders(BasePermission):
    """Who may list transactions: the CRM readers, plus department-wide verifiers (their buckets
    only; see selectors.transactions)."""

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        return any(
            user.has_perm(p)
            for p in (
                perms.WORK_OWN_ACTIVITIES,
                perms.VIEW_ALL_ACTIVITIES,
                perms.VERIFY_TRANSACTION,
            )
        ) or is_verifier(user)
