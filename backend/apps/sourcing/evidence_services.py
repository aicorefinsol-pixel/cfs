"""Completion evidence -> AUTOMATIC verification (no human verifier, no pending-verification state).

When the assigned processing employee submits evidence, ONE database transaction:

  1. validates the product-specific fields, the proof reference, the optional CRM transaction and
     duplicates (any failure raises a specific field error and the whole transaction rolls back:
     nothing is stored, no client is created, no credit is given),
  2. stores the accepted evidence, creates or links the department's client,
  3. credits the SOURCE employee (idempotent) and marks the prospect VERIFIED + COMPLETED,
  4. writes the automatic-verification event and the audit record.

A retry of the same evidence for an already completed prospect returns the original result and
changes nothing. Admin reversal / correction is in `reverse_completion`.
"""

import re
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.errors import FieldValidationError

from . import access, client_services, credit_services
from .errors import SourcingConflict, SourcingDenied
from .models import (
    CreditState,
    EventKind,
    Product,
    SourcedProspect,
    SourcingCredit,
    SourcingEvidence,
    SourcingStatus,
)
from .services import get_visible
from .workflow_services import _audit, _bump, _event

REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._/\-:]{2,119}$")

# product -> (event date label, amount label, extra required field label or None)
_LABELS = {
    Product.INSURANCE: "policy issue date",
    Product.LOAN: "disbursement date",
    Product.SIP: "first-instalment-cleared date",
    Product.LUMPSUM: "credit date",
}


def _money(raw, field, label) -> Decimal:
    if raw in (None, ""):
        raise FieldValidationError(fields={field: [f"Enter the {label}."]})
    try:
        value = Decimal(str(raw))
    except InvalidOperation:
        raise FieldValidationError(fields={field: ["Enter a number."]}) from None
    if value <= 0:
        raise FieldValidationError(fields={field: [f"The {label} must be above zero."]})
    if value >= Decimal("1e16"):
        raise FieldValidationError(fields={field: ["That amount is too large."]})
    return value.quantize(Decimal("0.01"))


def _date(raw, p, label):
    from datetime import date

    if not isinstance(raw, date):
        raise FieldValidationError(fields={"event_date": [f"Enter the {label}."]})
    if raw > timezone.localdate():
        raise FieldValidationError(fields={"event_date": [f"The {label} cannot be in the future."]})
    if raw < timezone.localtime(p.created_at).date():
        raise FieldValidationError(
            fields={"event_date": [f"The {label} is before this prospect was submitted."]}
        )
    return raw


def _text(data, key, label, *, required=True, limit=300) -> str:
    value = (data.get(key) or "").strip()
    if required and not value:
        raise FieldValidationError(fields={key: [f"Enter the {label}."]})
    return value[:limit]


def _reference(data, label) -> str:
    ref = _text(data, "reference", label, limit=120)
    if not REF_RE.match(ref):
        raise FieldValidationError(
            fields={
                "reference": [
                    f"The {label} must be 3-120 characters: letters, digits, space . _ / - :"
                ]
            }
        )
    return ref


def validate_non_insurance(p: SourcedProspect, data: dict) -> dict:
    """Product-specific field rules for Loan / SIP / Lumpsum. Returns the normalised evidence."""
    product = Product(p.product)
    errors = {}
    if product == Product.LOAN:
        ref = _reference(data, "loan / disbursement reference number")
        amount = _money(data.get("amount"), "amount", "disbursed amount")
        instalment = None
        category = _text(data, "category", "loan product / type", limit=120)
    elif product == Product.SIP:
        ref = _reference(data, "SIP folio / transaction reference")
        instalment = _money(
            data.get("instalment_amount"), "instalment_amount", "monthly instalment"
        )
        amount = instalment
        category = _text(data, "category", "scheme / fund house", required=False, limit=120)
    else:
        ref = _reference(data, "transaction / reference number")
        amount = _money(data.get("amount"), "amount", "amount credited")
        instalment = None
        category = _text(data, "category", "fund house / PMS / AIF category", limit=120)
    when = _date(data.get("event_date"), p, _LABELS[product])
    proof = _text(data, "proof_ref", "supporting proof reference (file name, link or note)")
    if errors:  # pragma: no cover - kept for symmetry; each helper raises on its own
        raise FieldValidationError(fields=errors)
    return {
        "reference": ref,
        "event_date": when,
        "amount": amount,
        "instalment_amount": instalment,
        "category": category,
        "proof_ref": proof,
        "details": {"folio_no": _text(data, "folio_no", "folio", required=False, limit=60)}
        if product == Product.SIP
        else {},
    }


def _check_transaction(p: SourcedProspect, ev: dict, txn_id):
    """Optional link to the authoritative CRM business transaction. It must be the same business:
    VERIFIED in the CRM, same product bucket, same amount, date and reference, belong to the same
    person, and not already be the evidence of another prospect."""
    if txn_id in (None, ""):
        return None
    from apps.crm.models import BusinessTransaction, TransactionStatus

    txn = (
        BusinessTransaction.objects.select_for_update(of=("self",))
        .select_related("product_category", "client")
        .filter(pk=txn_id)
        .first()
    )
    field = "crm_transaction"
    if txn is None:
        raise FieldValidationError(fields={field: ["That CRM transaction does not exist."]})
    if txn.product_category.kpi_bucket != p.product:
        raise FieldValidationError(
            fields={field: [f"That transaction is not a {p.product} transaction."]}
        )
    if txn.status != TransactionStatus.VERIFIED:
        raise FieldValidationError(
            fields={field: ["Only a transaction already VERIFIED in the CRM can be linked."]}
        )
    if txn.amount != ev["amount"]:
        raise FieldValidationError(
            fields={
                field: [
                    f"The transaction amount ({txn.amount}) does not match "
                    f"the evidence amount ({ev['amount']})."
                ]
            }
        )
    if txn.transaction_date != ev["event_date"]:
        raise FieldValidationError(
            fields={field: ["The transaction date does not match the evidence date."]}
        )
    if (txn.external_ref or "").strip().upper() != ev["reference"].strip().upper():
        raise FieldValidationError(
            fields={field: ["The transaction reference does not match the evidence reference."]}
        )
    from apps.clients.conversion import normalize_mobile

    if txn.client.mobile_normalized != normalize_mobile(p.mobile):
        raise FieldValidationError(
            fields={field: ["That transaction belongs to a different person."]}
        )
    if (
        SourcedProspect.objects.filter(transaction=txn).exclude(pk=p.pk).exists()
        or SourcingEvidence.objects.filter(transaction=txn, voided_at__isnull=True)
        .exclude(prospect=p)
        .exists()
    ):
        raise SourcingConflict("That transaction is already the evidence of another prospect.")
    return txn


def _duplicate_checks(p, product, reference):
    if (
        SourcingEvidence.objects.filter(
            product=product, reference__iexact=reference, voided_at__isnull=True
        )
        .exclude(prospect=p)
        .exists()
        or SourcingCredit.objects.filter(
            product=product, completion_ref__iexact=_completion_ref(reference)
        )
        .exclude(prospect=p)
        .exists()
    ):
        raise FieldValidationError(
            fields={
                "reference": [
                    "This reference is already the evidence of another completed prospect."
                ]
            }
        )


def _completion_ref(reference: str) -> str:
    return f"ev:{reference.strip().upper()}"


def _result(p, *, already, client=None):
    p.refresh_from_db()
    credit = SourcingCredit.objects.filter(prospect=p).first()
    return {
        "prospect_id": p.pk,
        "status": p.status,
        "stage": p.stage,
        "already_completed": already,
        "client": client or client_services.client_of(p),
        "credit": None
        if credit is None
        else {
            "state": credit.state,
            "amount": str(credit.amount),
            "quarter_start": credit.quarter_start,
        },
    }


@transaction.atomic
def submit_evidence(*, actor, prospect_id: int, data: dict) -> dict:
    p = get_visible(actor, prospect_id, lock=True)
    if not access.is_processor(actor, p):
        raise SourcingDenied()
    product = Product(p.product)

    if p.workflow == "RM_FIRST":
        raise SourcingConflict(
            "Evidence belongs to the Operations request of each product, not to the RM lead."
        )
    live = SourcingEvidence.objects.filter(prospect=p, voided_at__isnull=True).first()
    if p.status == SourcingStatus.COMPLETED:
        submitted = _submitted_reference(product, data)
        if (
            live is not None
            and submitted
            and live.reference.strip().upper() == submitted.strip().upper()
        ):
            return _result(p, already=True)  # idempotent retry: same evidence, nothing changes
        raise SourcingConflict("This prospect is already verified and completed.")
    if p.status not in (SourcingStatus.ASSIGNED, SourcingStatus.IN_PROGRESS):
        raise SourcingConflict("Evidence can be submitted only for an open, assigned prospect.")
    if product in (Product.SIP, Product.LUMPSUM) and p.client_owner_id is None:
        raise FieldValidationError(
            fields={
                "client_owner": ["Select the Relationship Manager before completing this prospect."]
            }
        )

    if product == Product.INSURANCE:
        from . import insurance_flow

        insurance_flow.require_paid(p)
        return _complete_insurance(actor, p, data)

    if p.workflow == "OPS_REQUEST":
        from . import ops_flow

        ops_flow.before_evidence(p)  # the purchase link must have been shared (clock running)
    ev = validate_non_insurance(p, data)
    _duplicate_checks(p, product, ev["reference"])
    txn = _check_transaction(p, ev, data.get("crm_transaction"))
    now = timezone.now()
    try:
        with transaction.atomic():
            row = SourcingEvidence.objects.create(
                prospect=p,
                product=product,
                reference=ev["reference"],
                event_date=ev["event_date"],
                amount=ev["amount"],
                instalment_amount=ev["instalment_amount"],
                category=ev["category"],
                details=ev["details"],
                proof_ref=ev["proof_ref"],
                transaction=txn,
                submitted_by=actor,
                auto_verified_at=now,
            )
    except IntegrityError:
        raise FieldValidationError(
            fields={
                "reference": [
                    "This reference is already the evidence of another completed prospect."
                ]
            }
        ) from None
    _stage_event(p, actor, "EVIDENCE_SUBMITTED")
    _event(
        p,
        EventKind.EVIDENCE,
        actor,
        note=f"{ev['reference']} / {ev['amount']}",
        meta={
            "evidence_id": row.pk,
            "reference": ev["reference"],
            "amount": str(ev["amount"]),
            "event_date": ev["event_date"].isoformat(),
            "proof_ref": ev["proof_ref"],
        },
    )
    client = client_services.create_or_link_client(actor, p, row, txn)
    if txn is not None:
        p.transaction = txn
    result = _finish(
        actor,
        p,
        row,
        client,
        completion_ref=f"txn:{txn.pk}" if txn else _completion_ref(row.reference),
    )
    if p.workflow == "OPS_REQUEST":
        from . import ops_flow

        ops_flow.after_success(actor, p)
    return result


def _submitted_reference(product, data):
    if product == Product.INSURANCE:
        return ((data.get("policy") or {}).get("policy_number") or "").strip()
    return (data.get("reference") or "").strip()


def _stage_event(p, actor, stage):
    old = p.stage
    _bump(p, stage=stage)
    _event(p, EventKind.STAGE, actor, old=old, new=stage, meta={"system": True})


def _finish(actor, p, row, client, *, completion_ref):
    """Credit the source employee and close the prospect as VERIFIED + COMPLETED."""
    credit_services._grant(
        p,
        amount=row.amount,
        completion_ref=completion_ref,
        completed_on=row.event_date,
        evidence_ref=row.proof_ref,
        actor=actor,
    )
    _verified(actor, p, row, client)
    return _result(p, already=False, client=client)


def _verified(actor, p, row, client):
    old = p.stage
    _bump(p, stage="VERIFIED")
    _event(p, EventKind.STAGE, actor, old=old, new="VERIFIED", meta={"system": True})
    _event(
        p,
        EventKind.AUTO_VERIFIED,
        actor,
        note="Evidence validated by the system; no manual verification step.",
        meta={
            "evidence_id": row.pk,
            "reference": row.reference,
            "client": client,
            "rules": "product-specific evidence rules",
        },
    )
    _audit(
        "sourcing.auto_verified",
        p,
        actor,
        new={
            "evidence_id": row.pk,
            "reference": row.reference,
            "amount": str(row.amount),
            "client": client,
        },
        extra={
            "source_employee_id": p.source_employee_id,
            "processing_employee_id": p.processing_employee_id,
        },
    )


# --- Insurance: reuse the existing conversion + policy issuance services ----------------------


def _complete_insurance(actor, p, data):
    from apps.insurance import client_policy_services as cps
    from apps.insurance import conversion_services as cs
    from apps.insurance.models import Prospect, ProspectConversion

    ip = Prospect.objects.select_for_update(of=("self",)).get(pk=p.insurance_prospect_id)
    conversion = (
        ProspectConversion.objects.select_related("term", "policy", "client", "policy__company")
        .filter(prospect_id=ip.pk)
        .first()
    )
    if conversion is None:
        policy = dict(data.get("policy") or {})
        client = dict(data.get("client") or {})
        if not (policy.get("evidence_ref") or "").strip():
            raise FieldValidationError(
                fields={"policy.evidence_ref": ["Add the policy copy / evidence reference."]}
            )
        number_display, _ = cps.normalize_policy_number(policy.get("policy_number"))
        _duplicate_checks(p, Product.INSURANCE, number_display)
        client.setdefault("mobile", p.mobile)
        if not client.get("name"):
            client["name"] = p.name
        conversion = cs.convert_prospect(
            actor=actor,
            prospect_id=ip.pk,
            version=ip.version,
            data={
                "confirm_policy_issued": bool(data.get("confirm_policy_issued")),
                "client": client,
                "policy": policy,
            },
        )
        p.refresh_from_db()  # the conversion hook already credited and completed the prospect
    proof = (conversion.evidence_ref or "").strip()
    if not proof:
        raise FieldValidationError(
            fields={"policy.evidence_ref": ["Add the policy copy / evidence reference."]}
        )
    credit_services.credit_insurance_issued(conversion=conversion, actor=actor)  # idempotent
    p.refresh_from_db()
    reference = conversion.term.policy_number
    _duplicate_checks(p, Product.INSURANCE, reference)
    now = timezone.now()
    try:
        with transaction.atomic():
            row = SourcingEvidence.objects.create(
                prospect=p,
                product=Product.INSURANCE,
                reference=reference,
                event_date=conversion.policy_issued_on,
                amount=conversion.first_year_premium,
                category=conversion.policy.company.name,
                proof_ref=proof,
                details={
                    "policy_id": conversion.policy_id,
                    "term_id": conversion.term_id,
                    "insurance_client_id": conversion.client_id,
                },
                submitted_by=actor,
                auto_verified_at=now,
            )
    except IntegrityError:
        raise FieldValidationError(
            fields={
                "policy.policy_number": ["This policy is already the evidence of another prospect."]
            }
        ) from None
    _stage_event(p, actor, "EVIDENCE_SUBMITTED")
    _event(
        p,
        EventKind.EVIDENCE,
        actor,
        note=f"{reference} / {row.amount}",
        meta={
            "evidence_id": row.pk,
            "reference": reference,
            "amount": str(row.amount),
            "event_date": row.event_date.isoformat(),
            "proof_ref": proof,
        },
    )
    client = client_services.insurance_client_ref(conversion)
    _event(
        p,
        EventKind.CLIENT,
        actor,
        note=f"Insurance client {client['name']} created / linked",
        meta=client,
    )
    _audit("sourcing.client_linked", p, actor, new=client)
    _verified(actor, p, row, client)
    return _result(p, already=False, client=client)


# --- Admin: reverse an automatic completion ---------------------------------------------------


@transaction.atomic
def reverse_completion(*, actor, prospect_id: int, reason: str) -> dict:
    """Admin-only. Reverses the source employee's credit, voids the live evidence and reopens the
    prospect at its last business stage so corrected evidence can be submitted. The client created
    for the business is kept (a real client record is never deleted); its history notes the
    reversal. Nothing is erased: the original events, evidence and credit rows stay."""
    if not access.is_admin(actor):
        raise SourcingDenied()
    reason = (reason or "").strip()
    if not reason:
        raise FieldValidationError(fields={"reason": ["Give the reason for the reversal."]})
    p = get_visible(actor, prospect_id, lock=True)
    credit = SourcingCredit.objects.select_for_update().filter(prospect=p).first()
    if credit is None or credit.state != CreditState.CREDITED:
        raise SourcingConflict("There is no credited completion to reverse.")
    credit_services.reverse_credit(credit=credit, actor=actor, reason=reason)
    p.refresh_from_db()
    return _result(p, already=False)
