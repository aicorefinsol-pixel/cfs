"""Two-person approval for Insurance access grants and password resets.

Transaction and audit rules (fix of 18 Nov 2026):
- A REFUSAL audit row must survive the refusal. A row written inside ``transaction.atomic`` is
  rolled back when the same block then raises, so every refusal is recorded OUTSIDE the atomic
  block, after the failed business transaction has rolled back (the pattern accounts.services
  uses). The guarantee holds when the caller is not itself inside an outer atomic block; the
  HTTP layer runs with ATOMIC_REQUESTS=False.
- Only the state changes (create / decide / consume) run inside ``transaction.atomic``, so a
  failed attempt leaves no partial business change.
- Boss accounts: the authoritative policy is accounts.services._require_boss_authority: only a
  holder of the Boss-management permission may manage a Boss account. An approval whose target
  is a Boss is therefore requested, decided and consumed only by such a holder; an Admin is
  refused (audited as ``user.boss_authority_refused``), exactly as for a direct Boss change.
"""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.managers import normalize_email
from apps.accounts.services import _require_boss_authority, is_boss
from apps.audit.services import record

from .models import InsuranceSecurityApproval


class _NoMatchingApproval(Exception):
    """Raised inside the atomic block of consume_approval; turned into the audited refusal after
    the block has rolled back."""


def _guard_boss_target(actor, target, attempted):
    """Refuse (403, audited) unless the actor holds Boss authority when the target is a Boss."""
    if target is not None and is_boss(target):
        _require_boss_authority(actor, target=target, attempted=attempted)


def require_manage_users(actor):
    if actor is None or not actor.is_authenticated or not actor.has_perm("accounts.manage_users"):
        raise PermissionDenied("User-management permission is required.")


def request_approval(*, actor, action, target, reason, target_email=""):
    """Create a request. A different authorised Admin must decide it."""
    require_manage_users(actor)

    if action not in InsuranceSecurityApproval.Action.values:
        raise ValidationError({"action": "Unsupported approval action."})

    reason = (reason or "").strip()
    if len(reason) < 8:
        raise ValidationError({"reason": "Provide a reason of at least 8 characters."})

    email = normalize_email(target_email or getattr(target, "email", ""))

    if target is None and action != InsuranceSecurityApproval.Action.GRANT_ROLE:
        raise ValidationError({"target_user_id": "A target user is required."})

    if action == InsuranceSecurityApproval.Action.GRANT_ROLE and not email:
        raise ValidationError({"target_email": "Target email is required for a new-user grant."})

    if target is not None and email != normalize_email(target.email):
        raise ValidationError({"target_email": "Target email must match the selected user."})

    _guard_boss_target(actor, target, "insurance_approval_request")

    with transaction.atomic():
        row = InsuranceSecurityApproval.objects.create(
            action=action,
            target_user=target,
            target_email=email,
            requester=actor,
            reason=reason,
        )
        record(
            action="insurance.security_approval_requested",
            entity_type="insurance_security_approval",
            entity_id=row.pk,
            actor=actor,
            new={
                "action": action,
                "target_user_id": getattr(target, "pk", None),
                "target_email": email,
                "reason": reason,
            },
        )
    return row


def decide_approval(*, actor, approval_id, approve, reason=""):
    """Approve/reject a request; self-approval is forbidden; a Boss-target request is decided
    only by a holder of Boss authority."""
    require_manage_users(actor)

    if not isinstance(approve, bool):
        raise ValidationError({"approve": "A boolean value is required."})

    # Boss-target authority is checked BEFORE the atomic block so its refusal audit row persists.
    peek = (
        InsuranceSecurityApproval.objects.select_related("target_user")
        .filter(pk=approval_id)
        .first()
    )
    if peek is not None:
        _guard_boss_target(actor, peek.target_user, "insurance_approval_decide")

    with transaction.atomic():
        row = InsuranceSecurityApproval.objects.select_for_update().filter(pk=approval_id).first()
        if row is None:
            raise ValidationError({"approval_id": "Approval request not found."})

        if row.requester_id == actor.pk:
            raise PermissionDenied("A requester cannot approve or reject their own request.")

        if row.status != InsuranceSecurityApproval.Status.PENDING:
            raise ValidationError({"status": "This request has already been decided."})

        row.status = (
            InsuranceSecurityApproval.Status.APPROVED
            if approve
            else InsuranceSecurityApproval.Status.REJECTED
        )
        row.approver = actor
        row.decision_reason = (reason or "").strip()
        row.decided_at = timezone.now()
        row.save(update_fields=["status", "approver", "decision_reason", "decided_at"])

        record(
            action="insurance.security_approval_decided",
            entity_type="insurance_security_approval",
            entity_id=row.pk,
            actor=actor,
            new={
                "status": row.status,
                "decision_reason": row.decision_reason,
            },
        )
    return row


def consume_approval(*, actor, target, action, target_email=""):
    """Consume a recent approval once, by the approving Admin who executes it.

    The refusal audit row is written after the atomic block has rolled back, so it persists."""
    require_manage_users(actor)

    if action not in InsuranceSecurityApproval.Action.values:
        raise ValidationError({"action": "Unsupported approval action."})

    email = normalize_email(target_email or getattr(target, "email", ""))
    cutoff = timezone.now() - timedelta(minutes=30)

    _guard_boss_target(actor, target, "insurance_approval_consume")

    try:
        with transaction.atomic():
            qs = (
                InsuranceSecurityApproval.objects.select_for_update()
                .filter(
                    approver=actor,
                    action=action,
                    status=InsuranceSecurityApproval.Status.APPROVED,
                    consumed_at__isnull=True,
                    decided_at__gte=cutoff,
                    target_email=email,
                )
                .exclude(requester=actor)
            )
            if target is None:
                qs = qs.filter(target_user__isnull=True)
            else:
                qs = qs.filter(target_user=target)

            row = qs.order_by("decided_at", "id").first()
            if row is None:
                raise _NoMatchingApproval()

            row.consumed_at = timezone.now()
            row.save(update_fields=["consumed_at"])
            record(
                action="insurance.security_approval_consumed",
                entity_type="insurance_security_approval",
                entity_id=row.pk,
                actor=actor,
                new={
                    "action": action,
                    "target_user_id": getattr(target, "pk", None),
                    "target_email": email,
                },
            )
    except _NoMatchingApproval:
        record(
            action="insurance.security_approval_required",
            entity_type="user",
            entity_id=getattr(target, "pk", "new"),
            actor=actor,
            new={"attempted": action, "target_email": email, "refused": True},
        )
        from .errors import InsuranceGrantAuthorityRequired

        raise InsuranceGrantAuthorityRequired() from None
    return row
