"""P2 (27 Oct 2026): changing the verification rules. Admin only (verification.manage_verification
_rules), always with a reason, always audited (old -> new), serialised on the category's rule
row, and never allowed to leave a category with nobody able to verify it (lockout guard)."""

from django.db import transaction
from django.utils import timezone
from rest_framework import status

from apps.audit.services import record
from apps.core.errors import AppError, ConflictError, FieldValidationError

from . import rules
from .models import RuleMode, VerificationCategory, VerificationRule, VerifierAssignment

MANAGE = "verification.manage_verification_rules"
REASON_MIN = 5


class NotAllowed(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "not_allowed"
    message = "You may not change the verification rules."


class WouldLeaveNoVerifier(ConflictError):
    code = "would_leave_no_verifier"
    message = "This change would leave nobody able to verify this category."


def _reason(reason) -> str:
    reason = (reason or "").strip()
    if len(reason) < REASON_MIN:
        raise FieldValidationError(
            fields={
                "reason": [f"Give the reason for the change (at least {REASON_MIN} characters)."]
            }
        )
    return reason[:1000]


def _locked_rule(category: str) -> VerificationRule:
    if category not in VerificationCategory.values:
        raise FieldValidationError(fields={"category": ["Unknown verification category."]})
    VerificationRule.objects.get_or_create(category=category)
    lock_rules()  # the same lock as person changes (review H2)
    return VerificationRule.objects.select_for_update().get(category=category)


def _assigned_verifiers(category: str, excluding=None) -> list:
    eligible = {e.pk for e in rules.eligible_employees(category)}
    qs = VerifierAssignment.objects.filter(
        category=category, is_active=True, employee_id__in=eligible
    )
    if excluding is not None:
        qs = qs.exclude(pk=excluding)
    return list(qs)


def _touch(rule, actor, reason) -> None:
    rule.version += 1
    rule.updated_by = actor
    rule.updated_at = timezone.now()
    rule.last_reason = reason
    rule.save(update_fields=["mode", "version", "updated_by", "updated_at", "last_reason"])


@transaction.atomic
def set_mode(*, actor, category: str, mode: str, version: int, reason: str) -> VerificationRule:
    if not actor.has_perm(MANAGE):
        raise NotAllowed()
    reason = _reason(reason)
    if mode not in RuleMode.values:
        raise FieldValidationError(fields={"mode": ["Choose DEPARTMENT or ASSIGNED."]})
    rule = _locked_rule(category)
    if rule.version != version:
        raise ConflictError(
            "The rule changed since you opened it. Reload and try again.", code="version_conflict"
        )
    if rule.mode == mode:
        raise FieldValidationError(fields={"mode": ["The rule already uses this mode."]})
    if mode == RuleMode.ASSIGNED and not _assigned_verifiers(category):
        raise WouldLeaveNoVerifier(
            "Assign at least one eligible verifier before limiting this category to assigned "
            "members."
        )
    old = rule.mode
    rule.mode = mode
    _touch(rule, actor, reason)
    record(
        action="verification.rule_mode_changed",
        entity_type="verification_rule",
        entity_id=category,
        actor=actor,
        old={"mode": old},
        new={"mode": mode},
        extra={"reason": reason},
    )
    return rule


@transaction.atomic
def add_assignment(*, actor, category: str, employee_id: int, reason: str) -> VerifierAssignment:
    from apps.org.models import Employee

    if not actor.has_perm(MANAGE):
        raise NotAllowed()
    reason = _reason(reason)
    rule = _locked_rule(category)
    employee = Employee.objects.select_related("department", "user").filter(pk=employee_id).first()
    if employee is None:
        raise FieldValidationError(fields={"employee": ["Choose an employee."]})
    if employee.user_id == actor.pk:
        raise FieldValidationError(
            fields={
                "employee": [
                    "You cannot make yourself a verifier; another administrator must do it."
                ]
            }
        )
    why = rules.ineligibility(employee, category)
    if why is not None:
        raise FieldValidationError(fields={"employee": [why]})
    if VerifierAssignment.objects.filter(
        category=category, employee=employee, is_active=True
    ).exists():
        raise ConflictError(
            "This employee is already assigned to this category.", code="already_assigned"
        )
    assignment = VerifierAssignment.objects.create(
        category=category, employee=employee, added_by=actor, added_reason=reason
    )
    _touch(rule, actor, reason)
    record(
        action="verification.assignment_added",
        entity_type="verification_rule",
        entity_id=category,
        actor=actor,
        new={"assignment": assignment.pk, "employee": employee.pk},
        extra={"reason": reason},
    )
    return assignment


@transaction.atomic
def remove_assignment(*, actor, assignment_id: int, reason: str) -> VerifierAssignment:
    if not actor.has_perm(MANAGE):
        raise NotAllowed()
    reason = _reason(reason)
    assignment = VerifierAssignment.objects.filter(pk=assignment_id).first()
    if assignment is None:
        raise FieldValidationError(fields={"assignment": ["Unknown assignment."]})
    rule = _locked_rule(assignment.category)
    assignment = VerifierAssignment.objects.select_for_update().get(pk=assignment_id)
    if not assignment.is_active:
        raise ConflictError("This assignment has already been removed.", code="already_removed")
    if rule.mode == RuleMode.ASSIGNED and not _assigned_verifiers(
        assignment.category, excluding=assignment.pk
    ):
        raise WouldLeaveNoVerifier(
            "This is the last eligible verifier of a category limited to assigned members. "
            "Assign someone else first, or switch the category to the whole department."
        )
    assignment.is_active = False
    assignment.removed_by = actor
    assignment.removed_at = timezone.now()
    assignment.removed_reason = reason
    assignment.save(update_fields=["is_active", "removed_by", "removed_at", "removed_reason"])
    _touch(rule, actor, reason)
    record(
        action="verification.assignment_removed",
        entity_type="verification_rule",
        entity_id=assignment.category,
        actor=actor,
        old={"assignment": assignment.pk, "employee": assignment.employee_id},
        extra={"reason": reason},
    )
    return assignment


def lock_rules() -> list:
    """Lock every verification rule row (always in id order). Every change to the rules AND
    every change to a person that can affect who verifies (department, status, roles, login
    link) takes this lock first, so two such changes never interleave (review H2)."""
    return list(VerificationRule.objects.select_for_update().order_by("id"))


def unstaffed_categories() -> frozenset[str]:
    """Categories limited to assigned members (ASSIGNED) in which nobody can verify right now."""
    return frozenset(
        rule.category
        for rule in VerificationRule.objects.filter(mode=RuleMode.ASSIGNED)
        if not _assigned_verifiers(rule.category)
    )


def end_ineligible_assignments(actor) -> None:
    """An assignment whose employee is no longer eligible (moved department, deactivated,
    unlinked, given a separated role) is ended - recorded and audited - so it never comes back
    to life silently if the person returns (review L2)."""
    for assignment in VerifierAssignment.objects.filter(is_active=True).select_related(
        "employee__department", "employee__user"
    ):
        why = rules.ineligibility(assignment.employee, assignment.category)
        if why is None:
            continue
        reason = f"Ended automatically: {why}"
        assignment.is_active = False
        assignment.removed_by = actor
        assignment.removed_at = timezone.now()
        assignment.removed_reason = reason
        assignment.save(update_fields=["is_active", "removed_by", "removed_at", "removed_reason"])
        record(
            action="verification.assignment_removed",
            entity_type="verification_rule",
            entity_id=assignment.category,
            actor=actor,
            old={"assignment": assignment.pk, "employee": assignment.employee_id},
            extra={"reason": reason},
        )


class PersonChange:
    """Wrap any change to a person that can affect verification, INSIDE its transaction:

        with transaction.atomic():
            guard = PersonChange()          # locks the rules, notes what was unstaffed
            ... change the user / employee ...
            guard.finish(actor)             # ends invalid assignments, refuses a lockout

    A change that would leave a category limited to assigned members with nobody able to
    verify it is refused (the transaction rolls back). Categories already empty before are not
    blamed on this change."""

    def __init__(self):
        lock_rules()
        self.before = unstaffed_categories()

    def finish(self, actor) -> None:
        newly = unstaffed_categories() - self.before
        if newly:
            labels = ", ".join(VerificationCategory(c).label for c in sorted(newly))
            raise WouldLeaveNoVerifier(
                f"This change would leave nobody able to verify: {labels}. Change the "
                "verification rule first (Admin, Verification rules)."
            )
        end_ineligible_assignments(actor)
