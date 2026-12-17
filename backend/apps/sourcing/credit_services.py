"""Credit to the ORIGINAL source employee, only after a verified completion event:
policy issued (Insurance), loan disbursed, first SIP instalment cleared, lump sum credited
(the last three = a crm.BusinessTransaction VERIFIED by MIS / Ops). Idempotent, reversible,
correctable; every step is an event and an audit record."""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.core.errors import FieldValidationError

from . import quarters
from .errors import SourcingConflict, SourcingDenied
from .models import (
    CreditState,
    EventKind,
    Product,
    SourcedProspect,
    SourcedProspectEvent,
    SourcingCredit,
    SourcingStatus,
)

ENTITY = "sourcing_prospect"

_BUCKET_PRODUCT = {
    "SIP": Product.SIP,
    "LUMPSUM": Product.LUMPSUM,
    "LOAN": Product.LOAN,
}


def _event(prospect, kind, actor, *, old="", new="", note=""):
    SourcedProspectEvent.objects.create(
        prospect=prospect, kind=kind, old_status=old, new_status=new, note=note[:2000], actor=actor
    )


def _grant(
    prospect, *, amount, completion_ref, completed_on, evidence_ref, actor
) -> SourcingCredit | None:
    """Create (or reinstate) the single credit of this prospect. Idempotent.

    A lead an Admin without an employee record created (source_employee NULL, Dec 2026 Option A) is
    completed
    normally but earns NO credit: no SourcingCredit row, no CREDITED event. Returns None for it."""
    amount = Decimal(amount)
    if prospect.source_employee_id is None:
        return _complete_without_credit(
            prospect, amount=amount, completion_ref=completion_ref, actor=actor
        )
    qs = quarters.quarter_start(completed_on)
    credit = SourcingCredit.objects.select_for_update().filter(prospect=prospect).first()
    if credit is not None:
        if credit.state == CreditState.CREDITED:
            return credit  # already credited: a repeat call changes nothing
        credit.state, credit.reversed_at, credit.reversal_reason = CreditState.CREDITED, None, ""
        credit.amount, credit.quarter_start = amount, qs
        credit.completion_ref, credit.evidence_ref = completion_ref, evidence_ref
        credit.save()
    else:
        credit = SourcingCredit.objects.create(
            prospect=prospect,
            product=prospect.product,
            source_employee=prospect.source_employee,
            quarter_start=qs,
            amount=amount,
            completion_ref=completion_ref,
            evidence_ref=evidence_ref,
        )
    old = prospect.status
    prospect.status, prospect.closed_at, prospect.close_reason = (
        SourcingStatus.COMPLETED,
        timezone.now(),
        "",
    )
    prospect.version += 1
    prospect.save()
    _event(prospect, EventKind.COMPLETED, actor, old=old, new=prospect.status, note=completion_ref)
    _event(
        prospect,
        EventKind.CREDITED,
        actor,
        note=f"{amount} credited to the source employee for {quarters.label(qs)}",
    )
    record(
        action="sourcing.credit_given",
        entity_type=ENTITY,
        entity_id=prospect.pk,
        actor=actor,
        new={"credit_id": credit.pk, "amount": str(amount), "quarter": str(qs)},
        extra={"source_employee_id": prospect.source_employee_id, "completion_ref": completion_ref},
    )
    return credit


def _complete_without_credit(prospect, *, amount, completion_ref, actor) -> None:
    """Complete an Admin-created lead. Idempotent: a repeat call (a second verification, a retry)
        is a no-op, so
    it never adds a second COMPLETED event or audit record. The processing employee keeps their
    normal work
    credit through the SLA clocks; nobody receives sourcing credit."""
    if prospect.status == SourcingStatus.COMPLETED:
        return None
    old = prospect.status
    prospect.status, prospect.closed_at, prospect.close_reason = (
        SourcingStatus.COMPLETED,
        timezone.now(),
        "",
    )
    prospect.version += 1
    prospect.save()
    _event(prospect, EventKind.COMPLETED, actor, old=old, new=prospect.status, note=completion_ref)
    record(
        action="sourcing.completed_without_credit",
        entity_type=ENTITY,
        entity_id=prospect.pk,
        actor=actor,
        new={"amount": str(amount), "completion_ref": completion_ref},
        extra={
            "reason": (
                "created by an Admin without an employee record: no "
                "source employee, no sourcing credit"
            ),
            "processing_employee_id": prospect.processing_employee_id,
        },
    )
    return None


# --- Insurance: policy issued -----------------------------------------------------------------


def _insurance_sourced(prospect_ins, actor) -> SourcedProspect | None:
    """The sourcing row of an insurance prospect. A prospect created directly in Insurance gets
    its row now, so every credit follows one path (source = the prospect's source employee)."""
    from apps.org.models import Department

    sp = SourcedProspect.objects.select_for_update().filter(insurance_prospect=prospect_ins).first()
    if sp is not None:
        return sp
    if prospect_ins.source_employee_id is None:
        return None  # legacy prospect with no provable source: nobody is credited
    dept = Department.objects.get(code="INS")
    from .services import name_key

    return SourcedProspect.objects.create(
        product=Product.INSURANCE,
        name=prospect_ins.name,
        name_key=name_key(prospect_ins.name) + f"#ins{prospect_ins.pk}",
        mobile=f"ins-{prospect_ins.pk}",
        estimated_value=prospect_ins.estimated_premium,
        source_employee_id=prospect_ins.source_employee_id,
        processing_department=dept,
        processing_employee=prospect_ins.responsible_employee,
        status=SourcingStatus.IN_PROGRESS,
        insurance_prospect=prospect_ins,
        created_by=actor,
    )


@transaction.atomic
def credit_insurance_issued(*, conversion, actor) -> SourcingCredit | None:
    """I15: the policy is issued (ProspectConversion exists) -> credit the source employee."""
    sp = _insurance_sourced(conversion.prospect, actor)
    if sp is None:
        record(
            action="sourcing.credit_skipped_no_source",
            entity_type="insurance_prospect",
            entity_id=conversion.prospect_id,
            actor=actor,
            extra={"reason": "the prospect has no source employee"},
        )
        return None
    return _grant(
        sp,
        amount=conversion.first_year_premium,
        completion_ref=f"policy:{conversion.term.policy_number}",
        completed_on=conversion.policy_issued_on,
        evidence_ref=conversion.evidence_ref,
        actor=actor,
    )


# --- Loan / SIP / Lumpsum: verified transaction -----------------------------------------------


@transaction.atomic
def on_transaction_verified(*, txn, actor) -> SourcingCredit | None:
    """Called by crm.decide_transaction in the SAME database transaction. A no-op for any
    transaction that is not linked to a sourced prospect."""
    sp = SourcedProspect.objects.select_for_update().filter(transaction=txn).first()
    if sp is None or sp.product not in _BUCKET_PRODUCT.values():
        return None
    return _grant(
        sp,
        amount=txn.amount,
        completion_ref=f"txn:{txn.pk}",
        completed_on=txn.transaction_date,
        evidence_ref=txn.evidence_ref,
        actor=actor,
    )


@transaction.atomic
def on_transaction_reversed(*, txn, actor, reason: str) -> None:
    sp = SourcedProspect.objects.select_for_update().filter(transaction=txn).first()
    if sp is None:
        return
    credit = SourcingCredit.objects.select_for_update().filter(prospect=sp).first()
    if credit is None and sp.source_employee_id is None and sp.status == SourcingStatus.COMPLETED:
        _reopen_without_credit(sp, actor=actor, reason=reason or "Transaction reversed")
        return
    if credit is None or credit.state == CreditState.REVERSED:
        return
    reverse_credit(credit=credit, actor=actor, reason=reason or "Transaction reversed")


def _void_evidence_and_note_client(sp, actor, reason) -> None:
    """A reversal voids the live evidence (the row stays, so history is intact and the employee can
    submit corrected evidence) and records it on the client. A client is never deleted."""
    from .models import LoanClientEvent, LoanClientStatus, SourcingEvidence

    SourcingEvidence.objects.filter(prospect=sp, voided_at__isnull=True).update(
        voided_at=timezone.now(), void_reason=reason[:500]
    )
    if sp.loan_client_id:
        lc = sp.loan_client
        LoanClientEvent.objects.create(
            client=lc,
            action="credit_reversed",
            actor=actor,
            note=reason[:500],
            changes={"prospect_id": sp.pk},
        )
        others = (
            SourcedProspect.objects.filter(loan_client=lc, status=SourcingStatus.COMPLETED)
            .exclude(pk=sp.pk)
            .exists()
        )
        if not others and lc.status == LoanClientStatus.ACTIVE:
            lc.status, lc.version = LoanClientStatus.INACTIVE, lc.version + 1
            lc.save()
            LoanClientEvent.objects.create(
                client=lc,
                action="status_changed",
                actor=actor,
                note="Set inactive: the only verified loan was reversed",
                changes={"from": "ACTIVE", "to": "INACTIVE"},
            )
    if sp.crm_client_id:
        from apps.clients.models import ClientEvent

        ClientEvent.objects.create(
            client=sp.crm_client,
            action="client.business_reversed",
            actor=actor,
            reason=reason[:500],
            changes={"prospect_id": sp.pk, "product": sp.product},
        )


def _reopen(sp, *, actor, reason: str) -> None:
    """Re-open a completed lead after a reversal (shared by credited and credit-less leads)."""
    old = sp.status
    sp.status, sp.closed_at = SourcingStatus.IN_PROGRESS, None
    if sp.stage == "VERIFIED":  # reopen at the last business stage so corrected evidence can follow
        from . import stages

        sp.stage = stages.final_business_stage(sp.product)
    sp.version += 1
    sp.save()
    _event(sp, EventKind.REVERSED, actor, old=old, new=sp.status, note=reason)
    _void_evidence_and_note_client(sp, actor, reason)


def reverse_credit(*, credit: SourcingCredit, actor, reason: str) -> None:
    credit.state, credit.reversed_at, credit.reversal_reason = (
        CreditState.REVERSED,
        timezone.now(),
        reason[:500],
    )
    credit.save()
    sp = credit.prospect
    _reopen(sp, actor=actor, reason=reason)
    record(
        action="sourcing.credit_reversed",
        entity_type=ENTITY,
        entity_id=sp.pk,
        actor=actor,
        old={"state": CreditState.CREDITED},
        new={"state": CreditState.REVERSED, "reason": reason},
    )


def _reopen_without_credit(sp, *, actor, reason: str) -> None:
    """A verified transaction of an Admin-created lead was reversed: the lead reopens like any
        other, and the
    audit says plainly that there was no credit to reverse."""
    _reopen(sp, actor=actor, reason=reason)
    record(
        action="sourcing.completion_reversed_no_credit",
        entity_type=ENTITY,
        entity_id=sp.pk,
        actor=actor,
        new={"reason": reason},
        extra={"reason_no_credit": "created by an Admin without an employee record"},
    )


@transaction.atomic
def correct_credit(*, actor, credit_id: int, amount, reason: str) -> SourcingCredit:
    """Admin-only correction of a credited amount (a wrong premium, say). History is kept."""
    from .access import is_admin

    if not is_admin(actor):
        raise SourcingDenied()
    reason = (reason or "").strip()
    if not reason:
        raise FieldValidationError(fields={"reason": ["Give the reason for the correction."]})
    try:
        new_amount = Decimal(str(amount))
    except Exception:
        raise FieldValidationError(fields={"amount": ["Enter a valid amount."]}) from None
    if new_amount <= 0:
        raise FieldValidationError(fields={"amount": ["The amount must be above zero."]})
    credit = SourcingCredit.objects.select_for_update().filter(pk=credit_id).first()
    if credit is None:
        raise SourcingConflict("Credit not found.")
    if credit.state != CreditState.CREDITED:
        raise SourcingConflict("Only a credited amount can be corrected.")
    old = credit.amount
    credit.amount = new_amount
    credit.save()
    _event(credit.prospect, EventKind.CORRECTED, actor, note=f"{old} -> {new_amount}: {reason}")
    record(
        action="sourcing.credit_corrected",
        entity_type=ENTITY,
        entity_id=credit.prospect_id,
        actor=actor,
        old={"amount": str(old)},
        new={"amount": str(new_amount), "reason": reason},
    )
    return credit
