"""The working part of a sourced prospect: stage moves, call log, follow-ups, documents, RM
selection, Not Interested, reopen. Every change is transactional, versioned where it changes the
prospect, appended to the prospect's history and audited. The source employee never writes here:
that employee has read-only visibility."""

from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit.services import record
from apps.core.errors import FieldValidationError

from . import access, sla_services, stages
from .errors import (
    DuplicateSourcedProspect,
    SourcingConflict,
    SourcingDenied,
    SourcingVersionConflict,
)
from .models import (
    OPEN_STATUSES,
    AssignmentKind,
    ContactMode,
    ContactOutcome,
    CreditState,
    EventKind,
    FollowUpStatus,
    Product,
    SourcedProspect,
    SourcedProspectEvent,
    SourcingAssignment,
    SourcingContact,
    SourcingCredit,
    SourcingDocument,
    SourcingFollowUp,
    SourcingStatus,
)
from .services import ENTITY, get_visible

CLOSED_BY_USER = (SourcingStatus.FAILED, SourcingStatus.CANCELLED, SourcingStatus.NOT_INTERESTED)


def _event(p, kind, actor, *, old="", new="", note="", meta=None):
    SourcedProspectEvent.objects.create(
        prospect=p,
        kind=kind,
        old_status=old,
        new_status=new,
        note=(note or "")[:2000],
        actor=actor,
        meta=meta or {},
    )


def _audit(action, p, actor, old=None, new=None, extra=None):
    record(
        action=action,
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        old=old,
        new=new,
        extra=extra,
    )


def _check_version(p, version):
    if p.version != version:
        raise SourcingVersionConflict()


def _open(p):
    if p.status not in OPEN_STATUSES:
        raise SourcingConflict("This prospect is closed.")


def _working_access(actor, p):
    """Processing employee (the assignee) or Admin. The source employee is read-only."""
    if access.is_admin(actor) or access.is_processor(actor, p):
        return
    raise SourcingDenied()


def _managing_access(actor, p):
    if (
        access.is_admin(actor)
        or access.is_processor(actor, p)
        or access.can_assign(actor, p.product)
    ):
        return
    raise SourcingDenied()


def _need_assignee(p):
    if p.processing_employee_id is None:
        raise SourcingConflict("Assign a processing employee before working this prospect.")


def _bump(p, **fields):
    for k, v in fields.items():
        setattr(p, k, v)
    p.version += 1
    p.save()


# --- Insurance: keep the linked insurance.Prospect status in step (reuse of its state) --------

_INS_STAGE_STATUS = {
    "CONTACTED": "CONTACTED",
    "INTERESTED": "INTERESTED",
    "PROPOSAL_SUBMITTED": "QUOTED",
    stages.NOT_INTERESTED: "NOT_INTERESTED",
    "REOPEN": "NEW",
}


def _sync_insurance(actor, p, key):
    if not p.insurance_prospect_id or key not in _INS_STAGE_STATUS:
        return
    from apps.insurance import services as ins
    from apps.insurance.models import EventKind as InsEvent
    from apps.insurance.models import Prospect, ProspectConversion, ProspectEvent

    ip = Prospect.objects.select_for_update(of=("self",)).get(pk=p.insurance_prospect_id)
    new = _INS_STAGE_STATUS[key]
    if ip.status == new or ProspectConversion.objects.filter(prospect_id=ip.pk).exists():
        return
    old = ip.status
    ip.status, ip.version, ip.updated_by = new, ip.version + 1, actor
    ip.save()
    ProspectEvent.objects.create(
        prospect=ip,
        kind=InsEvent.STATUS_CHANGED,
        old_status=old,
        new_status=new,
        changes={"via": "company_sourcing"},
        actor=actor,
    )
    record(
        action=ins.AUDIT_STATUS_CHANGED,
        entity_type=ins.ENTITY,
        entity_id=ip.pk,
        actor=actor,
        old={"status": old},
        new={"status": new},
        extra={"via": "company_sourcing"},
    )


# --- stage ------------------------------------------------------------------------------------


@transaction.atomic
def set_stage(
    *, actor, prospect_id: int, version: int, stage: str, note: str = ""
) -> SourcedProspect:
    """Move a prospect between the product's manual stages. VERIFIED / EVIDENCE_SUBMITTED /
    RM_ASSIGNED / NOT_INTERESTED are never accepted here."""
    p = get_visible(actor, prospect_id, lock=True)
    _check_version(p, version)
    _open(p)
    _working_access(actor, p)
    _need_assignee(p)
    if p.workflow != "STANDARD":
        raise FieldValidationError(
            fields={
                "stage": [
                    (
                        "This lead's stages are set by its own actions "
                        "(quotation, payment, proposal, request)."
                    )
                ]
            }
        )
    from . import loan_flow

    loan_flow.p6_gate(p, stage)
    ok, backward = stages.can_move(p.product, p.stage, stage)
    if not ok:
        raise FieldValidationError(
            fields={
                "stage": [
                    f"'{stages.label(p.product, stage)}' cannot be set by hand or from "
                    f"'{stages.label(p.product, p.stage)}'. "
                    "Verification and completion are automatic."
                ]
            }
        )
    note = (note or "").strip()
    if backward:
        if not access.is_admin(actor):
            raise SourcingDenied()
        if not note:
            raise FieldValidationError(
                fields={"note": ["Give the reason for moving a stage back."]}
            )
    old_stage, old_status = p.stage, p.status
    new_status = SourcingStatus.IN_PROGRESS if p.status == SourcingStatus.ASSIGNED else p.status
    _bump(p, stage=stage, status=new_status)
    _sync_insurance(actor, p, stage)
    _event(
        p,
        EventKind.STAGE,
        actor,
        old=old_stage,
        new=stage,
        note=note,
        meta={"product": p.product, "backward": backward, "status_before": old_status},
    )
    _audit(
        "sourcing.stage_changed",
        p,
        actor,
        old={"stage": old_stage},
        new={"stage": stage, "note": note},
    )
    return p


# --- calls ------------------------------------------------------------------------------------


@transaction.atomic
def log_contact(*, actor, prospect_id: int, data: dict) -> SourcingContact:
    p = get_visible(actor, prospect_id, lock=True)
    _open(p)
    _working_access(actor, p)
    _need_assignee(p)
    caller = access.employee_of(actor)
    if caller is None:
        raise SourcingDenied()
    when = data.get("contacted_at")
    if when is None:
        raise FieldValidationError(fields={"contacted_at": ["Enter the call date and time."]})
    if when > timezone.now() + timedelta(minutes=5):
        raise FieldValidationError(
            fields={"contacted_at": ["A call cannot be logged in the future."]}
        )
    mode = data.get("mode") or ContactMode.CALL
    if mode not in ContactMode.values:
        raise FieldValidationError(fields={"mode": ["Choose a valid mode."]})
    outcome = data.get("outcome")
    if outcome not in ContactOutcome.values:
        raise FieldValidationError(fields={"outcome": ["Choose the outcome of the call."]})
    notes = (data.get("notes") or "").strip()
    if not notes:
        raise FieldValidationError(fields={"notes": ["Write what was discussed."]})
    nxt = data.get("next_followup_at")
    if nxt is not None and nxt <= timezone.now():
        raise FieldValidationError(
            fields={"next_followup_at": ["The next follow-up must be in the future."]}
        )
    row = SourcingContact.objects.create(
        prospect=p,
        contacted_at=when,
        mode=mode,
        outcome=outcome,
        notes=notes[:2000],
        next_followup_at=nxt,
        caller=caller,
        logged_by=actor,
    )
    first = p.status == SourcingStatus.ASSIGNED
    if first:
        _bump(p, status=SourcingStatus.IN_PROGRESS)
    _event(
        p,
        EventKind.CONTACT,
        actor,
        note=notes,
        meta={
            "contact_id": row.pk,
            "mode": mode,
            "outcome": outcome,
            "next_followup_at": nxt.isoformat() if nxt else None,
            "caller_id": caller.pk,
        },
    )
    if nxt is not None:
        _add_followup(p, actor, nxt, f"After call: {outcome}")
    if p.workflow == "INS_V2":
        from . import insurance_flow

        insurance_flow.first_touch_done(p, actor, caller)
    elif p.workflow == "RM_FIRST":
        from . import rm_flow

        rm_flow.first_contact_done(p, actor, caller)
    _audit("sourcing.contact_logged", p, actor, new={"contact_id": row.pk, "outcome": outcome})
    return row


# --- follow-ups -------------------------------------------------------------------------------


def _future(value, field="due_at"):
    if value is None:
        raise FieldValidationError(fields={field: ["Enter the follow-up date and time."]})
    if value <= timezone.now():
        raise FieldValidationError(fields={field: ["The follow-up must be in the future."]})
    return value


def _add_followup(p, actor, due, note, *, rescheduled_from=None, reason=""):
    try:
        with transaction.atomic():
            fu = SourcingFollowUp.objects.create(
                prospect=p,
                due_at=due,
                note=(note or "")[:500],
                assigned_employee=p.processing_employee,
                created_by=actor,
                rescheduled_from=rescheduled_from,
                reschedule_reason=reason[:500],
            )
    except IntegrityError:
        raise SourcingConflict("A follow-up is already scheduled for exactly that time.") from None
    _event(
        p,
        EventKind.FOLLOWUP,
        actor,
        new="PENDING",
        note=note or "",
        meta={"followup_id": fu.pk, "due_at": due.isoformat(), "action": "scheduled"},
    )
    return fu


def _followup(actor, followup_id, *, lock=True):
    qs = SourcingFollowUp.objects.select_related("prospect")
    if lock:
        qs = qs.select_for_update(of=("self",))
    fu = qs.filter(pk=followup_id).first()
    if fu is None:
        from .errors import SourcingNotFound

        raise SourcingNotFound()
    p = get_visible(actor, fu.prospect_id, lock=True)  # 404 when the caller cannot see the prospect
    fu.prospect = p
    return fu, p


@transaction.atomic
def add_followup(*, actor, prospect_id: int, due_at, note: str = "") -> SourcingFollowUp:
    p = get_visible(actor, prospect_id, lock=True)
    _open(p)
    _managing_access(actor, p)
    _need_assignee(p)
    fu = _add_followup(p, actor, _future(due_at), (note or "").strip())
    _audit(
        "sourcing.followup_added",
        p,
        actor,
        new={"followup_id": fu.pk, "due_at": due_at.isoformat()},
    )
    return fu


def _pending(fu):
    if fu.status != FollowUpStatus.PENDING:
        raise SourcingConflict("This follow-up is already closed.")


@transaction.atomic
def edit_followup(*, actor, followup_id: int, due_at=None, note=None) -> SourcingFollowUp:
    """Edit a FUTURE pending follow-up (time and / or note). A follow-up that has already fallen
    due is rescheduled with a reason instead, so the history keeps the miss."""
    fu, p = _followup(actor, followup_id)
    _open(p)
    _managing_access(actor, p)
    _pending(fu)
    if fu.due_at <= timezone.now():
        raise SourcingConflict("This follow-up is already due. Reschedule it with a reason.")
    before = {"due_at": fu.due_at.isoformat(), "note": fu.note}
    if due_at is not None:
        fu.due_at = _future(due_at)
    if note is not None:
        fu.note = note.strip()[:500]
    try:
        with transaction.atomic():
            fu.save()
    except IntegrityError:
        raise SourcingConflict("A follow-up is already scheduled for exactly that time.") from None
    _event(
        p,
        EventKind.FOLLOWUP,
        actor,
        note=fu.note,
        meta={
            "followup_id": fu.pk,
            "action": "edited",
            "before": before,
            "due_at": fu.due_at.isoformat(),
        },
    )
    _audit(
        "sourcing.followup_edited",
        p,
        actor,
        old=before,
        new={"due_at": fu.due_at.isoformat(), "note": fu.note},
    )
    return fu


def _close(fu, actor, status, outcome=""):
    fu.status, fu.closed_at, fu.closed_by, fu.outcome = status, timezone.now(), actor, outcome[:500]
    fu.save()


@transaction.atomic
def complete_followup(*, actor, followup_id: int, outcome: str = "") -> SourcingFollowUp:
    fu, p = _followup(actor, followup_id)
    _managing_access(actor, p)
    _pending(fu)
    _close(fu, actor, FollowUpStatus.COMPLETED, (outcome or "").strip())
    _event(
        p,
        EventKind.FOLLOWUP,
        actor,
        new="COMPLETED",
        note=fu.outcome,
        meta={"followup_id": fu.pk, "action": "completed"},
    )
    _audit("sourcing.followup_completed", p, actor, new={"followup_id": fu.pk})
    return fu


@transaction.atomic
def reschedule_followup(*, actor, followup_id: int, due_at, reason: str) -> SourcingFollowUp:
    fu, p = _followup(actor, followup_id)
    _open(p)
    _managing_access(actor, p)
    _pending(fu)
    reason = (reason or "").strip()
    if not reason:
        raise FieldValidationError(fields={"reason": ["Give the reason for rescheduling."]})
    due = _future(due_at)
    old_due = fu.due_at
    _close(fu, actor, FollowUpStatus.RESCHEDULED, reason)
    new = _add_followup(p, actor, due, fu.note, rescheduled_from=fu, reason=reason)
    _event(
        p,
        EventKind.FOLLOWUP,
        actor,
        new="RESCHEDULED",
        note=reason,
        meta={
            "followup_id": fu.pk,
            "action": "rescheduled",
            "from": old_due.isoformat(),
            "to": due.isoformat(),
            "new_followup_id": new.pk,
        },
    )
    _audit(
        "sourcing.followup_rescheduled",
        p,
        actor,
        old={"due_at": old_due.isoformat()},
        new={"due_at": due.isoformat(), "reason": reason},
    )
    return new


@transaction.atomic
def cancel_followup(*, actor, followup_id: int, reason: str) -> SourcingFollowUp:
    fu, p = _followup(actor, followup_id)
    _managing_access(actor, p)
    _pending(fu)
    reason = (reason or "").strip()
    if not reason:
        raise FieldValidationError(fields={"reason": ["Give the reason."]})
    _close(fu, actor, FollowUpStatus.CANCELLED, reason)
    _event(
        p,
        EventKind.FOLLOWUP,
        actor,
        new="CANCELLED",
        note=reason,
        meta={"followup_id": fu.pk, "action": "cancelled"},
    )
    _audit("sourcing.followup_cancelled", p, actor, new={"followup_id": fu.pk, "reason": reason})
    return fu


def cancel_pending_followups(p, actor, reason) -> int:
    n = 0
    for fu in p.followups.select_for_update().filter(status=FollowUpStatus.PENDING):
        _close(fu, actor, FollowUpStatus.CANCELLED, reason)
        n += 1
    return n


# --- documents --------------------------------------------------------------------------------


@transaction.atomic
def add_document(*, actor, prospect_id: int, title: str, reference: str) -> SourcingDocument:
    p = get_visible(actor, prospect_id, lock=True)
    _open(p)
    _working_access(actor, p)
    _need_assignee(p)
    title, reference = (title or "").strip(), (reference or "").strip()
    errors = {}
    if not title:
        errors["title"] = ["Name the document."]
    if not reference:
        errors["reference"] = ["Give the file name, link or reference where it is kept."]
    if errors:
        raise FieldValidationError(fields=errors)
    doc = SourcingDocument.objects.create(
        prospect=p, title=title[:150], reference=reference[:300], uploaded_by=actor
    )
    _event(
        p,
        EventKind.DOCUMENT,
        actor,
        note=title,
        meta={"document_id": doc.pk, "reference": reference[:300]},
    )
    _audit("sourcing.document_added", p, actor, new={"document_id": doc.pk, "title": title[:150]})
    return doc


# --- SIP / Lumpsum: the Relationship Manager who will own the client --------------------------


def active_rms():
    from apps.leads.selectors import assignable_rms

    return assignable_rms()


@transaction.atomic
def select_client_owner(*, actor, prospect_id: int, version: int, rm_id: int, reason: str = ""):
    """Drag-and-drop / keyboard / touch all land here. The Operations processing employee, the
    Operations manager and Admin may choose or change the RM while the prospect is open. The RM
    becomes the client owner after completion; the RM is never credited."""
    p = get_visible(actor, prospect_id, lock=True)
    _check_version(p, version)
    _open(p)
    if p.product not in (Product.SIP, Product.LUMPSUM):
        raise SourcingConflict(
            "Only SIP and Lumpsum prospects are given to a Relationship Manager."
        )
    _managing_access(actor, p)
    _need_assignee(p)
    rm = next((e for e in active_rms() if e.pk == rm_id), None)
    if rm is None:
        raise FieldValidationError(fields={"rm": ["Choose an active Relationship Manager."]})
    previous = p.client_owner
    if previous is not None and previous.pk == rm.pk:
        raise FieldValidationError(
            fields={"rm": ["This Relationship Manager is already selected."]}
        )
    old_stage = p.stage
    new_stage = p.stage
    if p.workflow == "STANDARD" and stages.index(p.product, p.stage) < stages.index(
        p.product, "RM_ASSIGNED"
    ):
        new_stage = "RM_ASSIGNED"
    _bump(p, client_owner=rm, stage=new_stage)
    SourcingAssignment.objects.create(
        prospect=p,
        kind=AssignmentKind.CLIENT_OWNER,
        employee=rm,
        previous_employee=previous,
        assigned_by=actor,
        reason=(reason or "")[:500],
    )
    note = f"{previous.full_name if previous else 'none'} -> {rm.full_name}"
    _event(
        p,
        EventKind.OWNER,
        actor,
        old=old_stage,
        new=new_stage,
        note=note,
        meta={"rm_id": rm.pk, "previous_rm_id": previous.pk if previous else None},
    )
    _audit(
        "sourcing.client_owner_selected",
        p,
        actor,
        old={"rm_id": previous.pk if previous else None},
        new={"rm_id": rm.pk, "reason": reason},
    )
    return p


# --- Not Interested / failed / reopen ---------------------------------------------------------


@transaction.atomic
def mark_not_interested(*, actor, prospect_id: int, version: int, reason: str) -> SourcedProspect:
    """Closes the prospect: no conversion, no credit, no KPI. All history stays."""
    p = get_visible(actor, prospect_id, lock=True)
    _check_version(p, version)
    _open(p)
    _working_access(actor, p)
    _need_assignee(p)
    reason = (reason or "").strip()
    if not reason:
        raise FieldValidationError(
            fields={"reason": ["Record why the prospect is not interested."]}
        )
    if SourcingCredit.objects.filter(prospect=p, state=CreditState.CREDITED).exists():
        raise SourcingConflict("A credited prospect cannot be closed.")
    old_status, old_stage = p.status, p.stage
    _bump(
        p,
        status=SourcingStatus.NOT_INTERESTED,
        stage=stages.NOT_INTERESTED,
        closed_at=timezone.now(),
        close_reason=reason[:500],
    )
    cancelled = cancel_pending_followups(p, actor, "Prospect not interested")
    stopped = sla_services.stop_open_clocks(
        p, actor, reason
    )  # no SLA keeps running on a closed lead
    _sync_insurance(actor, p, stages.NOT_INTERESTED)
    _event(
        p,
        EventKind.NOT_INTERESTED,
        actor,
        old=old_status,
        new=p.status,
        note=reason,
        meta={"stage_before": old_stage, "followups_cancelled": cancelled, "sla_stopped": stopped},
    )
    _audit(
        "sourcing.prospect_not_interested",
        p,
        actor,
        old={"status": old_status},
        new={"status": p.status, "reason": reason},
    )
    if p.workflow == "OPS_REQUEST" and p.parent_id:
        from . import rm_flow

        rm_flow.resolve(p.parent, actor)
    return p


@transaction.atomic
def reopen(*, actor, prospect_id: int, version: int, reason: str) -> SourcedProspect:
    """Reopen the SAME prospect (never a duplicate row). Admin or the manager who may assign."""
    p = get_visible(actor, prospect_id, lock=True)
    _check_version(p, version)
    if p.status not in CLOSED_BY_USER:
        raise SourcingConflict(
            "Only a Not Interested, Failed or Cancelled prospect can be reopened."
        )
    if not access.can_assign(actor, p.product):
        raise SourcingDenied()
    reason = (reason or "").strip()
    if not reason:
        raise FieldValidationError(fields={"reason": ["Give the reason for reopening."]})
    old_status = p.status
    new_status = SourcingStatus.ASSIGNED if p.processing_employee_id else SourcingStatus.SUBMITTED
    new_stage = "ASSIGNED" if p.processing_employee_id else "SUBMITTED"
    try:
        with transaction.atomic():
            _bump(p, status=new_status, stage=new_stage, closed_at=None, close_reason="")
    except IntegrityError:
        raise DuplicateSourcedProspect() from None
    _sync_insurance(actor, p, "REOPEN")
    _event(p, EventKind.REOPENED, actor, old=old_status, new=new_status, note=reason)
    _audit(
        "sourcing.prospect_reopened",
        p,
        actor,
        old={"status": old_status},
        new={"status": new_status, "reason": reason},
    )
    return p
