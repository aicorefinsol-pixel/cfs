"""Insurance lead workflow (workflow INS_V2), every step system-written and clock-backed:

  First Touch (2h) -> Prepare Quotation (4h, versioned) -> client decision
     accept          -> Share Payment Link (2h) -> Payment Confirmation (24h) -> PAID
     not satisfied   -> a revised quotation: a NEW 4h cycle, the old version is kept
     decline         -> Not Interested, with the reason
  PAID -> the existing policy conversion (convert_prospect + ProspectConversion + its guards)
          -> verified evidence -> the source employee is credited once.

There is no payment gateway: PAID is only ever set by an employee who records the payment
reference. Elapsed time never marks a payment paid, failed or expired. Payment confirmed and
policy issued stay two separate facts: conversion needs both."""

from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.core.errors import FieldValidationError

from . import access, sla_services
from .errors import SourcingConflict, SourcingDenied, SourcingVersionConflict
from .lead_common import event, work_credit
from .models import (
    EventKind,
    InsuranceQuotation,
    LeadPayment,
    PaymentEvent,
    PaymentStatus,
    QuoteDecision,
    SlaStage,
    SourcedProspect,
    WorkRole,
)
from .services import ENTITY, get_visible

INS_V2 = "INS_V2"


def _lead(actor, pk, version=None) -> SourcedProspect:
    p = get_visible(actor, pk, lock=True)
    if p.workflow != INS_V2:
        raise SourcingConflict("This is not an Insurance lead on the quotation workflow.")
    if version is not None and p.version != version:
        raise SourcingVersionConflict()
    return p


def _processor(actor, p):
    """The Insurance employee holding the lead (or Admin). The source and the RM are read-only."""
    if access.is_admin(actor) or access.is_processor(actor, p):
        return access.employee_of(actor) or p.processing_employee
    raise SourcingDenied()


def _open(p):
    from .models import OPEN_STATUSES

    if p.status not in OPEN_STATUSES:
        raise SourcingConflict("This lead is closed.")
    if p.processing_employee_id is None:
        raise SourcingConflict("Assign an Insurance employee before working this lead.")


def _bump(p, **f):
    for k, v in f.items():
        setattr(p, k, v)
    p.version += 1
    p.save()


def _stage(p, actor, new, note=""):
    old = p.stage
    if old != new:
        from .workflow_services import _sync_insurance

        _bump(p, stage=new)
        _sync_insurance(actor, p, new)
        event(p, EventKind.STAGE, actor, old=old, new=new, note=note, meta={"system": True})


def begin(p, actor) -> None:
    """A new Insurance lead: the First Touch clock runs from the moment it entered the queue."""
    sla_services.start(p, SlaStage.INS_FIRST_TOUCH, None, actor=actor)


def first_touch_done(p, actor, emp) -> None:
    """Called by log_contact: the first logged contact completes First Touch, opens Quotation."""
    row = sla_services.complete(p, SlaStage.INS_FIRST_TOUCH, emp, actor=actor)
    if row is not None:
        work_credit(p, emp, WorkRole.INSURANCE, "FIRST_TOUCH", sla=row)
        sla_services.start(p, SlaStage.INS_QUOTATION, emp, actor=actor)
        if p.stage in ("ASSIGNED", "SUBMITTED"):
            _stage(p, actor, "CONTACTED")


def _money(raw) -> Decimal:
    try:
        v = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        raise FieldValidationError(fields={"premium": ["Enter the quoted premium."]}) from None
    if v <= 0:
        raise FieldValidationError(fields={"premium": ["The premium must be greater than zero."]})
    return v


@transaction.atomic
def prepare_quotation(
    *, actor, prospect_id: int, version: int, data: dict, upload=None
) -> InsuranceQuotation:
    """Prepare a quotation version. A quotation FILE is mandatory (checked before anything is
    written)."""
    p = _lead(actor, prospect_id, version)
    emp = _processor(actor, p)
    _open(p)
    if sla_services.open_clock(p, SlaStage.INS_QUOTATION) is None:
        if InsuranceQuotation.objects.filter(prospect=p, decision=QuoteDecision.PENDING).exists():
            raise SourcingConflict("The latest quotation is waiting for the client's decision.")
        raise SourcingConflict(
            "Log the first contact with the client before preparing a quotation."
        )
    insurer = (data.get("insurer") or "").strip()
    if not insurer:
        raise FieldValidationError(fields={"insurer": ["Enter the insurer."]})
    premium = _money(data.get("premium"))
    if upload is None:
        raise FieldValidationError(
            fields={
                "file": ["Attach the quotation file (PDF, PNG, JPG, XLSX or EML, up to 10 MB)."]
            }
        )
    from apps.tasks.attachments import inspect_upload

    checked = inspect_upload(upload)  # type, size and content are verified from the bytes
    last = p.quotations.order_by("-version_no").first()
    n = (last.version_no if last else 0) + 1
    if last is not None and not (data.get("revision_reason") or "").strip():
        raise FieldValidationError(
            fields={"revision_reason": ["Say what changed in this revised quotation."]}
        )
    now = timezone.now()
    q = InsuranceQuotation.objects.create(
        prospect=p,
        version_no=n,
        insurer=insurer[:150],
        insurance_type=(data.get("insurance_type") or "")[:100],
        premium=premium,
        details=(data.get("details") or "")[:3000],
        evidence_ref=(data.get("evidence_ref") or "")[:300],
        revision_reason=(data.get("revision_reason") or "")[:500],
        prepared_at=now,
        prepared_by=emp,
        shared_at=now,
        shared_by=emp,
    )
    from .models import QuotationAttachment

    att = QuotationAttachment.objects.create(
        quotation=q,
        file=upload,
        original_filename=checked.original_filename,
        size_bytes=checked.size_bytes,
        sha256=checked.sha256,
        uploaded_by=actor,
    )
    row = sla_services.complete(p, SlaStage.INS_QUOTATION, emp, at=now, actor=actor)
    work_credit(p, emp, WorkRole.INSURANCE, f"QUOTATION_V{n}", sla=row)
    _stage(p, actor, "PROPOSAL_SUBMITTED", f"Quotation v{n} shared with the client")
    event(
        p,
        EventKind.QUOTATION,
        actor,
        new=f"v{n}",
        note=f"{insurer} / {premium}",
        meta={"quotation": q.pk, "version_no": n, "premium": str(premium), "insurer": insurer},
    )
    record(
        action="sourcing.quotation_prepared",
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        new={
            "version_no": n,
            "premium": str(premium),
            "insurer": insurer,
            "attachment_id": att.pk,
            "file": att.original_filename,
            "sha256": att.sha256,
        },
    )
    _bump(p)
    return q


@transaction.atomic
def decide_quotation(
    *, actor, prospect_id: int, version: int, quotation_id: int, decision: str, note: str = ""
) -> InsuranceQuotation:
    p = _lead(actor, prospect_id, version)
    emp = _processor(actor, p)
    _open(p)
    q = InsuranceQuotation.objects.select_for_update().filter(pk=quotation_id, prospect=p).first()
    if q is None:
        raise SourcingConflict("Quotation not found on this lead.")
    if q.decision != QuoteDecision.PENDING:
        raise SourcingConflict("The client's decision on this quotation is already recorded.")
    if decision not in (QuoteDecision.ACCEPTED, QuoteDecision.REVISE, QuoteDecision.DECLINED):
        raise FieldValidationError(
            fields={"decision": ["Choose accepted, not satisfied or declined."]}
        )
    note = (note or "").strip()
    if decision in (QuoteDecision.REVISE, QuoteDecision.DECLINED) and not note:
        raise FieldValidationError(fields={"note": ["Record the client's reason."]})
    now = timezone.now()
    q.decision, q.decided_at, q.decided_by, q.decision_note = decision, now, emp, note[:500]
    q.save(update_fields=["decision", "decided_at", "decided_by", "decision_note"])
    event(
        p,
        EventKind.QUOTE_DECISION,
        actor,
        new=decision,
        note=note,
        meta={"quotation": q.pk, "version_no": q.version_no},
    )
    if decision == QuoteDecision.ACCEPTED:
        pay = LeadPayment.objects.create(prospect=p, quotation=q, status=PaymentStatus.LINK_PENDING)
        PaymentEvent.objects.create(
            payment=pay,
            new_status=PaymentStatus.LINK_PENDING,
            actor=actor,
            note=f"Quotation v{q.version_no} accepted",
        )
        sla_services.start(p, SlaStage.INS_PAYMENT_LINK, emp, actor=actor)
        _stage(p, actor, "INTERESTED", f"Quotation v{q.version_no} accepted")
    elif decision == QuoteDecision.REVISE:
        sla_services.start(p, SlaStage.INS_QUOTATION, emp, actor=actor)  # fresh 4h, old cycle kept
    else:
        from .workflow_services import mark_not_interested

        _bump(p)
        mark_not_interested(actor=actor, prospect_id=p.pk, version=p.version, reason=note)
    record(
        action="sourcing.quotation_decision",
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        new={"quotation": q.pk, "decision": decision},
    )
    if decision != QuoteDecision.DECLINED:
        _bump(p)
    return q


def _payment(p) -> LeadPayment:
    pay = LeadPayment.objects.select_for_update().filter(prospect=p).first()
    if pay is None:
        raise SourcingConflict("The client has not accepted a quotation yet.")
    return pay


@transaction.atomic
def share_payment_link(*, actor, prospect_id: int, version: int, data: dict) -> LeadPayment:
    p = _lead(actor, prospect_id, version)
    emp = _processor(actor, p)
    _open(p)
    pay = _payment(p)
    if pay.status not in (PaymentStatus.LINK_PENDING, PaymentStatus.FAILED, PaymentStatus.EXPIRED):
        raise SourcingConflict(
            "A payment link is already out, or the payment is already confirmed."
        )
    ref = (data.get("link_ref") or "").strip()
    channel = (data.get("channel") or "").strip()
    if not ref:
        raise FieldValidationError(
            fields={"link_ref": ["Enter the payment link or reference you shared."]}
        )
    now = timezone.now()
    old = pay.status
    pay.status, pay.link_ref, pay.channel = PaymentStatus.AWAITING, ref[:300], channel[:40]
    pay.link_created_at = pay.link_created_at or now
    pay.link_sent_at, pay.link_sent_by = now, emp
    pay.version += 1
    pay.save()
    PaymentEvent.objects.create(
        payment=pay,
        old_status=old,
        new_status=pay.status,
        actor=actor,
        note=f"Link shared via {channel or 'n/a'}",
    )
    row = sla_services.complete(
        p, SlaStage.INS_PAYMENT_LINK, emp, at=now, actor=actor, required=True
    )
    work_credit(p, emp, WorkRole.INSURANCE, "PAYMENT_LINK", sla=row)
    sla_services.start(p, SlaStage.INS_PAYMENT_CONFIRM, emp, at=now, actor=actor)
    event(
        p,
        EventKind.PAYMENT,
        actor,
        old=old,
        new=pay.status,
        note="Payment link shared",
        meta={"payment": pay.pk},
    )
    record(
        action="sourcing.payment_link_shared",
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        new={"channel": channel},
    )
    _bump(p)
    return pay


@transaction.atomic
def confirm_payment(*, actor, prospect_id: int, version: int, data: dict) -> LeadPayment:
    """The employee records what actually happened. Paid needs the payment reference and amount;
    failed / not received are recorded, never inferred. A failed or expired payment goes back to
    link sharing with a new 2h clock; the old stages and their lateness stay on record."""
    p = _lead(actor, prospect_id, version)
    emp = _processor(actor, p)
    _open(p)
    pay = _payment(p)
    if pay.status != PaymentStatus.AWAITING:
        raise SourcingConflict("There is no payment waiting for confirmation.")
    status = data.get("status")
    if status not in (PaymentStatus.PAID, PaymentStatus.FAILED, PaymentStatus.EXPIRED):
        raise FieldValidationError(fields={"status": ["Choose paid, failed or not received."]})
    note = (data.get("note") or "").strip()
    now = timezone.now()
    if status == PaymentStatus.PAID:
        ref = (data.get("payment_ref") or "").strip()
        if not ref:
            raise FieldValidationError(
                fields={"payment_ref": ["Enter the payment reference / transaction id."]}
            )
        amount = _money(data.get("amount"))
        quoted = pay.quotation.premium if pay.quotation_id else None
        if quoted is not None and amount != quoted and not note:
            raise FieldValidationError(
                fields={
                    "note": [
                        f"The amount differs from the accepted quotation ({quoted}). "
                        "Explain the difference."
                    ]
                }
            )
        from django.db import IntegrityError

        try:
            with transaction.atomic():
                pay.payment_ref, pay.amount = ref[:200], amount
                pay.confirmed_at, pay.confirmed_by = now, emp
                pay.status = PaymentStatus.PAID
                pay.version += 1
                pay.save()
        except IntegrityError:
            raise FieldValidationError(
                fields={
                    "payment_ref": ["This payment reference is already confirmed on another lead."]
                }
            ) from None
    else:
        if not note:
            raise FieldValidationError(fields={"note": ["Record what happened."]})
        pay.status = status
        pay.version += 1
        pay.save()
    PaymentEvent.objects.create(
        payment=pay,
        old_status=PaymentStatus.AWAITING,
        new_status=status,
        actor=actor,
        note=note[:500],
    )
    row = sla_services.complete(
        p, SlaStage.INS_PAYMENT_CONFIRM, emp, at=now, actor=actor, required=True
    )
    work_credit(
        p,
        emp,
        WorkRole.INSURANCE,
        "PAYMENT_CONFIRMED" if status == PaymentStatus.PAID else "PAYMENT_CHECKED",
        sla=row,
    )
    if status != PaymentStatus.PAID:
        sla_services.start(p, SlaStage.INS_PAYMENT_LINK, emp, at=now, actor=actor)
    else:
        _stage(p, actor, "INSURER_PROCESSING", "Payment confirmed; policy issuance pending")
    event(
        p,
        EventKind.PAYMENT,
        actor,
        old=PaymentStatus.AWAITING,
        new=status,
        note=note or pay.payment_ref,
        meta={"payment": pay.pk, "amount": str(pay.amount) if pay.amount else None},
    )
    record(
        action="sourcing.payment_recorded",
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        new={"status": status, "payment_ref": pay.payment_ref},
    )
    _bump(p)
    return pay


def require_paid(p) -> None:
    """Conversion guard (called by evidence_services before the policy conversion)."""
    if p.workflow != INS_V2:
        return
    pay = LeadPayment.objects.filter(prospect=p).first()
    if pay is None or pay.status != PaymentStatus.PAID:
        raise FieldValidationError(
            fields={
                "payment": [
                    "Confirm the payment first. A policy is only issued after a recorded payment."
                ]
            }
        )


def _attachment_ref(q) -> dict | None:
    """Metadata of the quotation file (None for quotations made before the file became
    mandatory)."""
    a = next(iter(q.attachments.all()), None)
    if a is None:
        return None
    return {
        "id": a.pk,
        "filename": a.original_filename,
        "size_bytes": a.size_bytes,
        "sha256": a.sha256,
        "uploaded_at": a.created_at,
    }


def snapshot(p) -> dict:
    qs = [
        {
            "id": q.pk,
            "version_no": q.version_no,
            "insurer": q.insurer,
            "insurance_type": q.insurance_type,
            "premium": str(q.premium),
            "details": q.details,
            "evidence_ref": q.evidence_ref,
            "revision_reason": q.revision_reason,
            "prepared_at": q.prepared_at,
            "prepared_by": q.prepared_by.full_name,
            "decision": q.decision,
            "decided_at": q.decided_at,
            "decision_note": q.decision_note,
            "attachment": _attachment_ref(q),
        }
        for q in p.quotations.select_related("prepared_by")
        .prefetch_related("attachments")
        .order_by("version_no")
    ]
    pay = LeadPayment.objects.filter(prospect=p).select_related("quotation").first()
    return {
        "quotations": qs,
        "payment": None
        if pay is None
        else {
            "status": pay.status,
            "channel": pay.channel,
            "link_ref": pay.link_ref,
            "link_sent_at": pay.link_sent_at,
            "payment_ref": pay.payment_ref,
            "amount": str(pay.amount) if pay.amount is not None else None,
            "confirmed_at": pay.confirmed_at,
            "quotation_id": pay.quotation_id,
            "events": [
                {"old": e.old_status, "new": e.new_status, "note": e.note, "at": e.created_at}
                for e in pay.events.all()
            ],
        },
    }
