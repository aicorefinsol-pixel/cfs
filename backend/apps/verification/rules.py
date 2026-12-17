"""P2 (27 Oct 2026): the single authorization rule for business verification.

can_verify(user, category) is True only when ALL hold:
1. the login is active and linked to an ACTIVE employee record with a department;
2. the login is not excluded by separation of duties (business originators - the RM's own-work
   permissions - and KRA reviewers / Digital Marketing; apps/org/department_access.py);
3. the employee's PERSISTED department is the category's protected department (settings
   DEPARTMENT_TRANSACTION_VERIFIER_BUCKETS / DEPARTMENT_KYC_VERIFIERS - never editable on screen);
4. the category's rule is DEPARTMENT, or it is ASSIGNED and the employee holds an active
   assignment for it.
No role permission, job title or form value can widen this. Everything is read at request time,
so a saved change applies to the next request; completed verifications are never touched.
"""

from django.conf import settings

from apps.accounts import roles

from .models import RuleMode, VerificationCategory, VerificationRule, VerifierAssignment

KYC = VerificationCategory.KYC
REDEMPTION = VerificationCategory.REDEMPTION
PORTFOLIO = VerificationCategory.PORTFOLIO
# The roles that manage the PORTFOLIO rule and can therefore never verify it (a Boss also holds
# Admin; both are named so that neither depends on the other).
PORTFOLIO_NEVER_VERIFY = (roles.ADMIN, roles.BOSS)


def protected_departments(category: str) -> frozenset[str]:
    from apps.org.department_access import (
        DEFAULT_KYC_VERIFIERS,
        DEFAULT_PORTFOLIO_VERIFIERS,
        DEFAULT_REDEMPTION_VERIFIERS,
        DEFAULT_TRANSACTION_VERIFIER_BUCKETS,
    )

    if category == KYC:
        return frozenset(getattr(settings, "DEPARTMENT_KYC_VERIFIERS", DEFAULT_KYC_VERIFIERS))
    if category == REDEMPTION:
        return frozenset(
            getattr(settings, "DEPARTMENT_REDEMPTION_VERIFIERS", DEFAULT_REDEMPTION_VERIFIERS)
        )
    if category == PORTFOLIO:
        return frozenset(
            getattr(settings, "DEPARTMENT_PORTFOLIO_VERIFIERS", DEFAULT_PORTFOLIO_VERIFIERS)
        )
    mapping = getattr(
        settings, "DEPARTMENT_TRANSACTION_VERIFIER_BUCKETS", DEFAULT_TRANSACTION_VERIFIER_BUCKETS
    )
    return frozenset(code for code, buckets in mapping.items() if category in buckets)


def ineligibility(employee, category: str) -> str | None:
    """Why this employee cannot verify the category at all (None = eligible). Used for both the
    runtime check and the Admin screen."""
    from apps.org.department_access import ORIGINATOR_PERMISSIONS, SEPARATED_PERMISSIONS

    if employee is None:
        return "No employee record is linked to this login."
    if not employee.is_active:
        return "The employee record is inactive."
    user = employee.user
    if user is None:
        return "The employee record has no login."
    if not user.is_active:
        return "The login is deactivated."
    if category == PORTFOLIO and user.groups.filter(name__in=PORTFOLIO_NEVER_VERIFY).exists():
        # Explicit and PORTFOLIO-only: it holds whatever permissions the Admin and Boss roles
        # carry in the future (the separated permissions below are not relied on for this).
        return "Admin and Boss manage this rule but never verify it."
    if employee.department_id is None:
        return "The employee has no department."
    if employee.department.code not in protected_departments(category):
        return "The employee is not in the department that verifies this category."
    if any(user.has_perm(p) for p in ORIGINATOR_PERMISSIONS):
        return "Business originators (Relationship Managers) never verify business."
    if any(user.has_perm(p) for p in SEPARATED_PERMISSIONS):
        return "KRA reviewers and Digital Marketing never verify business (separation of duties)."
    return None


def rule_mode(category: str) -> str:
    rule = VerificationRule.objects.filter(category=category).only("mode").first()
    return rule.mode if rule is not None else RuleMode.DEPARTMENT  # seeded default


def _employee(user):
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return getattr(user, "employee", None)  # reverse one-to-one: None when not linked


def can_verify(user, category: str) -> bool:
    employee = _employee(user)
    if employee is None or employee.user_id != user.pk:
        return False
    if ineligibility(employee, category) is not None:
        return False
    if rule_mode(category) == RuleMode.DEPARTMENT:
        return True
    return VerifierAssignment.objects.filter(
        category=category, employee=employee, is_active=True
    ).exists()


def verifiable_categories(user) -> frozenset[str]:
    """Every category this login may verify right now (one query per category at most)."""
    return frozenset(c for c in VerificationCategory.values if can_verify(user, c))


def eligible_employees(category: str):
    """Active employees who could verify the category (before the ASSIGNED filter)."""
    from apps.org.models import Employee

    found = []
    for employee in (
        Employee.objects.filter(
            is_active=True, user__isnull=False, department__code__in=protected_departments(category)
        )
        .select_related("department", "user")
        .order_by("full_name", "id")
    ):
        if ineligibility(employee, category) is None:
            found.append(employee)
    return found


def current_verifiers(category: str):
    """The employees who can verify the category right now under its rule."""
    eligible = eligible_employees(category)
    if rule_mode(category) == RuleMode.DEPARTMENT:
        return eligible
    assigned = set(
        VerifierAssignment.objects.filter(category=category, is_active=True).values_list(
            "employee_id", flat=True
        )
    )
    return [e for e in eligible if e.pk in assigned]
