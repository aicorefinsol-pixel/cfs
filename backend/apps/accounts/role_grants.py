"""Maker-checker workflow for granting the Insurance Manager role (Nov 2026; accounts 0024).

The ONLY way to give a user the Insurance Manager role. A direct grant through create_user /
update_user (and so through the Users API) is refused (accounts.services); removing the role stays
a single-actor action.

    Step A  create_request   an authorised Admin (accounts.manage_users) asks for the role for ONE
                             eligible target user, with a business reason. Nothing is granted.
    Step B  approve / reject a DIFFERENT authorised Admin decides. The target never decides.
    Step C  execute          an authorised Admin other than the target executes the approved
                             request: the Insurance Manager group is added (and nothing else).

State machine: PENDING -> APPROVED | REJECTED ; APPROVED -> EXECUTED ; REJECTED and EXECUTED are
final. No expiry exists (no expiry policy has been approved).

Safety rules (each one re-checked at the moment it matters, inside the transaction):
- authority: an active login holding accounts.manage_users, re-read from the database at every
  step (so a role removed a second ago is not honoured). Boss gets nothing new: a Boss-only login
  has no accounts.manage_users and is refused like any other non-Admin.
- target eligibility (request, approval and execution): active login, linked ACTIVE employee,
  exact Insurance access (apps.insurance.access.check_access, the one rule for Insurance), not
  already a manager, never an Admin or Boss account, and the role group exists with its permission.
- requester != approver, nobody acts on their own grant (target), rejection needs a reason,
  decisions are final: services here, CHECK constraints in the database.
- the approval is bound to the target's state at approval time (roles, linked employee); a change
  since then makes it stale and execution is refused.
- locking: the request row is locked first (select_for_update), then the target login, then its
  employee, always in that order; two simultaneous decisions or executions produce one result.
- execution is idempotent: a second call returns the same EXECUTED request and writes nothing.

Refusals are audited and the audit row must survive: every operation runs its business
transaction inside ``transaction.atomic``; a refusal (RoleGrantError) rolls that block back and the
refusal row is written AFTER it, outside the rolled-back block (the pattern of
accounts.services._require_boss_authority and apps.insurance.approval). The guarantee holds when
the caller is not itself inside an outer atomic block (the HTTP layer runs with
ATOMIC_REQUESTS=False).

History is reconstructed from the request row (requested / decided / executed) plus the audit rows
with entity_type "role_grant_request"; no separate event table is kept (every event happens at
most once per request, and the row's CHECK constraints keep it consistent).
"""

import logging

from django.contrib.auth.models import Group
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit import actions
from apps.audit.services import record
from apps.core.errors import AppError

from . import roles as role_defs
from . import services as account_services
from .models import RoleGrantRequest, User

logger = logging.getLogger(__name__)

ENTITY = "role_grant_request"
ROLE = role_defs.INSURANCE_MANAGER
Status = RoleGrantRequest.Status


# --- errors ---------------------------------------------------------------------------------


class RoleGrantError(AppError):
    """A refusal that is audited (after the business transaction has rolled back)."""

    status_code = 400
    code = "role_grant_refused"
    message = "This role-grant request cannot be processed."


class RoleGrantPermissionDenied(RoleGrantError):
    status_code = 403
    code = "permission_denied"
    message = "You do not have permission to do this."


class SelfRequestRefused(RoleGrantError):
    status_code = 403
    code = "cannot_request_own_grant"
    message = "Nobody can request the Insurance Manager role for their own account."


class SelfDecisionRefused(RoleGrantError):
    status_code = 403
    code = "requester_cannot_decide"
    message = "The Admin who made the request cannot approve or reject it. Ask another Admin."


class HiddenFromTarget(RoleGrantError):
    """The target of a request neither sees nor acts on it; the answer is the same 404 as for an
    unknown id (the refusal is still audited)."""

    status_code = 404
    code = "not_found"
    message = "Not found."


class RoleGrantNotFound(AppError):
    status_code = 404
    code = "not_found"
    message = "Not found."


class ReasonRequired(RoleGrantError):
    status_code = 400
    code = "reason_required"
    message = "A reason is required."


class TargetNotEligible(RoleGrantError):
    """At request time (400): the user cannot be given the role. ``code`` names the reason."""

    status_code = 400
    code = "target_not_eligible"
    message = "This user is not eligible for the Insurance Manager role."


class TargetNoLongerEligible(RoleGrantError):
    """At approval or execution time (409): the target changed since the request."""

    status_code = 409
    code = "target_no_longer_eligible"
    message = "This user is no longer eligible for the Insurance Manager role."


class DuplicateOpenRequest(RoleGrantError):
    status_code = 409
    code = "duplicate_open_request"
    message = "An open request for this user and role already exists."


class RequestNotPending(RoleGrantError):
    status_code = 409
    code = "request_not_pending"
    message = "This request has already been decided."


class RequestNotApproved(RoleGrantError):
    status_code = 409
    code = "request_not_approved"
    message = "Only an approved request can be executed."


class StaleApproval(RoleGrantError):
    status_code = 409
    code = "approval_stale"
    message = "The user changed after this request was approved. Reject it and make a new request."


# --- authority and eligibility --------------------------------------------------------------


def holds_authority(user) -> bool:
    """The viewer-side test (no database refresh): active login with accounts.manage_users."""
    return bool(
        user is not None
        and getattr(user, "is_authenticated", False)
        and user.is_active
        and user.has_perm(role_defs.PERM_MANAGE_USERS)
    )


def _authorized_actor(actor) -> User:
    """The actor re-read from the database: active and holding accounts.manage_users NOW."""
    if actor is None or not getattr(actor, "is_authenticated", False):
        raise RoleGrantPermissionDenied()
    fresh = User.objects.filter(pk=actor.pk).first()
    if fresh is None or not holds_authority(fresh):
        raise RoleGrantPermissionDenied()
    return fresh


def _holds(user: User, role: str) -> bool:
    return user.groups.filter(name=role).exists()


def _role_group_exists() -> bool:
    app_label, codename = role_defs.PERM_MANAGE_INSURANCE_RENEWALS.split(".")
    return Group.objects.filter(
        name=ROLE,
        permissions__content_type__app_label=app_label,
        permissions__codename=codename,
    ).exists()


def _eligibility_problem(user: User, employee) -> tuple[str, str] | None:
    """(code, message) for the first reason the user cannot be given the role, else None.
    Reuses the Insurance access rule (apps.insurance.access); there is no second permission
    system here."""
    from apps.insurance.access import check_access

    if not user.is_active:
        return "target_inactive", "The user's login is not active."
    if employee is None:
        return "target_has_no_employee", "The user is not linked to an employee record."
    if not employee.is_active:
        return "target_employee_inactive", "The user's employee record is not active."
    if _holds(user, role_defs.ADMIN) or _holds(user, role_defs.BOSS):
        return (
            "target_is_admin_or_boss",
            "The Insurance Manager role is never granted to an Admin or Boss account.",
        )
    if _holds(user, ROLE):
        return "target_already_manager", "The user already holds the Insurance Manager role."
    access = check_access(user)
    if not access.has_insurance_role:
        return (
            "target_lacks_insurance_role",
            "The user must already hold the Insurance role before becoming an Insurance Manager.",
        )
    if not access.granted:
        return "target_no_insurance_access", "The user does not have valid Insurance access."
    if not _role_group_exists():
        return (
            "role_mapping_missing",
            "The Insurance Manager role is not set up (group or permission missing).",
        )
    return None


def _lock_target(user_id):
    """The target login, then its employee, both row-locked (after the request row)."""
    from apps.org.models import Employee  # local import: org already depends on accounts

    user = User.objects.select_for_update().filter(pk=user_id).first()
    employee = (
        Employee.objects.select_for_update().filter(user_id=user_id).first() if user else None
    )
    return user, employee


def _snapshot(user: User, employee) -> dict:
    return {
        "target_user_id": user.pk,
        "employee_id": employee.pk if employee else None,
        "roles": user.role_names,
        "requested_role": ROLE,
    }


# --- the guarded runner (audited refusals that survive the rollback) -------------------------


def _audit_refusal(*, actor, attempted, entity_id, target_user_id, exc) -> None:
    record(
        action="role_grant_request.refused",
        entity_type=ENTITY,
        entity_id=entity_id if entity_id is not None else "new",
        actor=actor,
        new={
            "attempted": attempted,
            "refused": True,
            "code": exc.code,
            "target_user_id": target_user_id,
        },
    )


def _guarded(*, actor, attempted, entity_id, target_user_id, body):
    """Run ``body`` in one transaction. A RoleGrantError rolls it back and is audited AFTER the
    block, so the refusal row survives. Any other failure is audited the same way and re-raised."""
    try:
        with transaction.atomic():
            return body()
    except RoleGrantError as exc:
        refusal = exc
    except Exception:
        try:
            record(
                action=f"role_grant_request.{attempted}_failed",
                entity_type=ENTITY,
                entity_id=entity_id if entity_id is not None else "new",
                actor=actor,
                new={"attempted": attempted, "failed": True, "target_user_id": target_user_id},
            )
        except Exception:  # noqa: BLE001 - never hide the original failure
            logger.exception("could not audit a failed role-grant %s", attempted)
        raise
    try:
        _audit_refusal(
            actor=actor,
            attempted=attempted,
            entity_id=entity_id,
            target_user_id=target_user_id,
            exc=refusal,
        )
    except Exception:  # noqa: BLE001 - the refusal itself must still reach the caller
        logger.exception("could not audit a refused role-grant %s", attempted)
    raise refusal


def _locked_request(request_id) -> RoleGrantRequest:
    row = RoleGrantRequest.objects.select_for_update().filter(pk=request_id).first()
    if row is None:
        raise RoleGrantNotFound()
    return row


# --- Step A: request ------------------------------------------------------------------------


def create_request(*, actor, target_user_id, reason) -> RoleGrantRequest:
    """Submit a request. Grants nothing."""

    def body():
        me = _authorized_actor(actor)
        text = (reason or "").strip()
        if not text:
            raise ReasonRequired(
                "A business reason is required.", fields={"reason": ["This field is required."]}
            )
        if me.pk == target_user_id:
            raise SelfRequestRefused()
        target, employee = _lock_target(target_user_id)
        if target is None:
            raise TargetNotEligible(
                "No such user.", code="unknown_user", fields={"user": ["No such user."]}
            )
        problem = _eligibility_problem(target, employee)
        if problem is not None:
            raise TargetNotEligible(problem[1], code=problem[0], fields={"user": [problem[1]]})
        if RoleGrantRequest.objects.filter(
            target_user=target, requested_role=ROLE, status__in=RoleGrantRequest.OPEN_STATUSES
        ).exists():
            raise DuplicateOpenRequest()
        try:
            with transaction.atomic():  # a savepoint: the partial unique index is the last guard
                row = RoleGrantRequest.objects.create(
                    target_user=target,
                    target_employee=employee,
                    requested_role=ROLE,
                    reason=text,
                    requested_by=me,
                )
        except IntegrityError as exc:
            raise DuplicateOpenRequest() from exc
        record(
            action="role_grant_request.requested",
            entity_type=ENTITY,
            entity_id=row.pk,
            actor=me,
            new={
                "status": row.status,
                "role": ROLE,
                "target_user_id": target.pk,
                "target_employee_id": employee.pk,
                "reason": text,
            },
        )
        return row

    return _guarded(
        actor=actor,
        attempted="request",
        entity_id=None,
        target_user_id=target_user_id,
        body=body,
    )


# --- Step B: decision -----------------------------------------------------------------------


def _decision_preconditions(me: User, row: RoleGrantRequest) -> None:
    if row.target_user_id == me.pk:
        raise HiddenFromTarget()
    if row.requested_by_id == me.pk:
        raise SelfDecisionRefused()
    if row.status != Status.PENDING:
        raise RequestNotPending(
            f"This request is {row.status.lower()}; a decision is final and cannot be changed."
        )


def approve(*, actor, request_id, note="") -> RoleGrantRequest:
    def body():
        me = _authorized_actor(actor)
        row = _locked_request(request_id)
        _decision_preconditions(me, row)
        target, employee = _lock_target(row.target_user_id)
        problem = _eligibility_problem(target, employee) if target else ("unknown_user", "")
        if problem is not None or employee.pk != row.target_employee_id:
            raise TargetNoLongerEligible(
                problem[1] if problem else "The user's employee record changed.",
                code=problem[0] if problem else "target_employee_changed",
            )
        row.status = Status.APPROVED
        row.decided_by = me
        row.decided_at = timezone.now()
        row.decision_note = (note or "").strip()
        row.approved_snapshot = _snapshot(target, employee)
        row.version += 1
        row.save()
        record(
            action="role_grant_request.approved",
            entity_type=ENTITY,
            entity_id=row.pk,
            actor=me,
            old={"status": Status.PENDING},
            new={
                "status": row.status,
                "note": row.decision_note,
                "target_user_id": row.target_user_id,
                "snapshot": row.approved_snapshot,
            },
        )
        return row

    return _guarded(
        actor=actor,
        attempted="approve",
        entity_id=request_id,
        target_user_id=_target_of(request_id),
        body=body,
    )


def reject(*, actor, request_id, reason) -> RoleGrantRequest:
    def body():
        me = _authorized_actor(actor)
        row = _locked_request(request_id)
        _decision_preconditions(me, row)
        text = (reason or "").strip()
        if not text:
            raise ReasonRequired(
                "A reason is required to reject a request.",
                fields={"reason": ["This field is required."]},
            )
        row.status = Status.REJECTED
        row.decided_by = me
        row.decided_at = timezone.now()
        row.decision_note = text
        row.version += 1
        row.save()
        record(
            action="role_grant_request.rejected",
            entity_type=ENTITY,
            entity_id=row.pk,
            actor=me,
            old={"status": Status.PENDING},
            new={
                "status": row.status,
                "reason": text,
                "target_user_id": row.target_user_id,
            },
        )
        return row

    return _guarded(
        actor=actor,
        attempted="reject",
        entity_id=request_id,
        target_user_id=_target_of(request_id),
        body=body,
    )


# --- Step C: execution ----------------------------------------------------------------------


def execute(*, actor, request_id) -> RoleGrantRequest:
    """Grant exactly the Insurance Manager role for an APPROVED request. Atomic and idempotent:
    a second call returns the same EXECUTED request and writes nothing."""

    def body():
        me = _authorized_actor(actor)
        row = _locked_request(request_id)
        if row.target_user_id == me.pk:
            raise HiddenFromTarget()
        if row.status == Status.EXECUTED:
            return row  # idempotent: no second grant, no second audit row
        if row.status != Status.APPROVED:
            raise RequestNotApproved(
                f"This request is {row.status.lower()}; only an approved request can be executed."
            )
        from apps.verification.services import PersonChange  # a role change (as update_user)

        guard = PersonChange()
        target, employee = _lock_target(row.target_user_id)
        problem = _eligibility_problem(target, employee) if target else ("unknown_user", "")
        if problem is not None:
            raise TargetNoLongerEligible(problem[1], code=problem[0])
        snap = row.approved_snapshot or {}
        if (
            row.requested_role != ROLE
            or snap.get("requested_role") != ROLE
            or snap.get("target_user_id") != row.target_user_id
            or snap.get("employee_id") != employee.pk
            or employee.pk != row.target_employee_id
            or snap.get("roles") != target.role_names
        ):
            raise StaleApproval()
        old_roles = target.role_names
        new_roles = account_services._validate_roles(
            sorted({*old_roles, ROLE}), current=old_roles
        )  # the exclusive-pair rule and the other role invariants still apply
        account_services._set_roles(target, new_roles)
        guard.finish(me)
        row.status = Status.EXECUTED
        row.executed_by = me
        row.executed_at = timezone.now()
        row.version += 1
        row.save()
        record(
            action=actions.USER_ROLE_CHANGED,
            entity_type="user",
            entity_id=target.pk,
            actor=me,
            old={"roles": old_roles},
            new={"roles": new_roles},
            extra={"source": ENTITY, "request_id": row.pk},
        )
        record(
            action="role_grant_request.executed",
            entity_type=ENTITY,
            entity_id=row.pk,
            actor=me,
            old={"status": Status.APPROVED},
            new={
                "status": row.status,
                "role": ROLE,
                "target_user_id": target.pk,
                "roles_before": old_roles,
                "roles_after": new_roles,
            },
        )
        return row

    return _guarded(
        actor=actor,
        attempted="execute",
        entity_id=request_id,
        target_user_id=_target_of(request_id),
        body=body,
    )


def _target_of(request_id):
    return (
        RoleGrantRequest.objects.filter(pk=request_id)
        .values_list("target_user_id", flat=True)
        .first()
    )


# --- reading --------------------------------------------------------------------------------


def _visible(me: User):
    """Every request except those about the viewer (the target does not see their own)."""
    return RoleGrantRequest.objects.select_related(
        "target_user", "target_employee__department", "requested_by", "decided_by", "executed_by"
    ).exclude(target_user=me)


def list_requests(*, actor, status=None):
    if not holds_authority(actor):
        raise RoleGrantPermissionDenied()
    qs = _visible(actor)
    if status:
        if status not in Status.values:
            raise RoleGrantError(
                "Unknown status.",
                code="validation_error",
                fields={"status": [f"Use one of: {', '.join(Status.values)}."]},
            )
        qs = qs.filter(status=status)
    return qs.order_by("-created_at", "-id")


def get_request(*, actor, request_id) -> RoleGrantRequest:
    if not holds_authority(actor):
        raise RoleGrantPermissionDenied()
    row = _visible(actor).filter(pk=request_id).first()
    if row is None:
        raise RoleGrantNotFound()
    return row


def get_for_action(*, actor, request_id) -> RoleGrantRequest:
    """The row an action endpoint answers with after the service call (same visibility rule)."""
    return get_request(actor=actor, request_id=request_id)


def history(row: RoleGrantRequest) -> list[dict]:
    """The events of one request in order, reconstructed from the row."""
    events = [
        {"event": "REQUESTED", "actor": row.requested_by, "at": row.created_at, "note": row.reason}
    ]
    if row.decided_by_id is not None:
        events.append(
            {
                "event": "REJECTED" if row.status == Status.REJECTED else "APPROVED",
                "actor": row.decided_by,
                "at": row.decided_at,
                "note": row.decision_note,
            }
        )
    if row.executed_by_id is not None:
        events.append(
            {"event": "EXECUTED", "actor": row.executed_by, "at": row.executed_at, "note": ""}
        )
    return events


def capabilities(row: RoleGrantRequest, viewer) -> dict:
    """What the viewer may do next (for the screen only; every service re-checks)."""
    base = holds_authority(viewer) and row.target_user_id != viewer.pk
    decide = base and row.status == Status.PENDING and row.requested_by_id != viewer.pk
    return {
        "can_approve": bool(decide),
        "can_reject": bool(decide),
        "can_execute": bool(base and row.status == Status.APPROVED),
    }
