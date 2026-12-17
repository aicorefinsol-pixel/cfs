"""Deferred-check intake: how a user with Digital Marketing access submits business.

Why: answering a submission at once ("created" or "this reference is already recorded") would
tell such a user whether a reference belongs to some record, including one of an RM-internal
client they must not know about. So every submission of theirs, whatever its reference:

1. is checked only against their own client and the form itself (the same checks as an ordinary
   submission), and stored as a TransactionIntake. No transaction is read, created or reserved,
   and the answer is always the same.
2. is decided by an independent reviewer without Digital Marketing access, who may verify that
   product's business under the EXISTING verification rules (no new permission or role). The
   reviewer first checks the evidence and confirms the business is genuine.
3. only then, if accepted, becomes a real transaction, inserted under the unchanged database
   uniqueness rule and verified by the ordinary CRM verification, all in one database
   transaction. A reference already in use creates nothing and changes no other record.

The submitter is told only "Received for verification", "Accepted" or "Not accepted". Nothing
is ever approved automatically: with no eligible reviewer an intake simply stays pending.

Order matters: a refusal made for lack of evidence never looks at other transactions, so a
made-up submission is not answered differently when its reference happens to exist."""

import hashlib
import hmac
import json
import logging
import uuid
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.clients import confidentiality
from apps.clients.models import Client
from apps.core.errors import ConflictError, FieldValidationError

from . import services
from .models import (
    BusinessTransaction,
    IntakeRefusal,
    IntakeStatus,
    ProductCategory,
    TransactionIntake,
    TransactionStatus,
)
from .verifiers import eligible_reviewers, reviewer_buckets

logger = logging.getLogger(__name__)

ENTITY = "crm_transaction_intake"
RECEIVED_MESSAGE = "Received for verification"
ACCEPT, REFUSE = "ACCEPT", "REFUSE"
MAX_NOTE = 2000
_KEY_CONSTRAINT = "crm_intake_actor_key_uniq"
_REFERENCE_CONSTRAINT = "crm_txn_external_ref_unique"


class IntakeKeyReused(ConflictError):
    code = "idempotency_key_reused"
    message = "This form was already sent with different details. Reload and try again."


def _constraint(error) -> str:
    return getattr(getattr(error.__cause__, "diag", None), "constraint_name", None) or ""


def _request_key(value) -> uuid.UUID:
    try:
        return uuid.UUID(str(value or "").strip())
    except ValueError:
        raise FieldValidationError(
            fields={"idempotency_key": ["Reload the form and try again."]}
        ) from None


def _digest(data: dict) -> str:
    """A keyed fingerprint of what was asked, to tell a retry from a reused key."""
    opportunity, estimate = data["opportunity"], data["commission_estimate"]
    parts = [
        data["client"].pk,
        data["category"].code,
        data["transaction_date"].isoformat(),
        str(data["amount"].quantize(Decimal("0.01"))),
        data["frequency"],
        data["external_ref"],
        data["description"],
        opportunity.pk if opportunity else None,
        str(estimate.quantize(Decimal("0.01"))) if estimate is not None else None,
    ]
    return hmac.new(
        settings.SECRET_KEY.encode(), json.dumps(parts).encode(), hashlib.sha256
    ).hexdigest()


def _replay(actor, key, digest) -> TransactionIntake | None:
    existing = TransactionIntake.objects.filter(submitted_by=actor, idempotency_key=key).first()
    if existing is None:
        return None
    if not hmac.compare_digest(existing.request_digest, digest):
        raise IntakeKeyReused()
    return existing


# --- submission -------------------------------------------------------------------------------


@transaction.atomic
def submit_intake(*, actor, client_id: int, idempotency_key=None, **proposal) -> TransactionIntake:
    """Store a restricted user's proposed transaction. NEVER reads BusinessTransaction: nothing
    here may depend on whether the reference exists. A retry with the same key and the same
    values returns the same intake."""
    # Takes the client's row lock, so concurrent retries for one client are serialized.
    data = services.validate_submission(actor=actor, client_id=client_id, **proposal)
    key = _request_key(idempotency_key)
    digest = _digest(data)
    existing = _replay(actor, key, digest)
    if existing is not None:
        return existing
    # Lock the product row (after the client's, always in this order) so its KPI bucket cannot
    # change between this validation and the stored intake (crm.options.save_category locks the
    # same row and refuses a bucket change while an intake is pending). If it changed since the
    # first validation, validate again against the current row.
    category = data["category"]
    current = ProductCategory.objects.select_for_update(no_key=True).get(pk=category.pk)
    if (current.kpi_bucket, current.is_active) != (category.kpi_bucket, category.is_active):
        data = services.validate_submission(actor=actor, client_id=client_id, **proposal)
    client, category = data["client"], data["category"]
    try:
        with transaction.atomic():
            intake = TransactionIntake.objects.create(
                client=client,
                rm=client.assigned_rm,
                product_category=category,
                opportunity=data["opportunity"],
                transaction_date=data["transaction_date"],
                amount=data["amount"],
                frequency=data["frequency"],
                external_ref=data["external_ref"],
                description=data["description"],
                commission_estimate=data["commission_estimate"],
                submitted_by=actor,
                idempotency_key=key,
                request_digest=digest,
            )
    except IntegrityError as error:
        if _constraint(error) != _KEY_CONSTRAINT:
            raise
        winner = _replay(actor, key, digest)
        if winner is None:
            raise
        return winner
    staffed = bool(eligible_reviewers(category.kpi_bucket))
    if not staffed:
        logger.warning(
            "No eligible unrestricted reviewer for transaction intake %s (bucket %s).",
            intake.pk,
            category.kpi_bucket,
        )
    audit.record(
        action="crm.intake_submitted",
        entity_type=ENTITY,
        entity_id=intake.pk,
        actor=actor,
        new={
            "client": client.client_code,
            "category": category.code,
            "amount": str(intake.amount),
            "frequency": intake.frequency,
            "external_ref": intake.external_ref,
            "transaction_date": intake.transaction_date.isoformat(),
        },
        extra={"eligible_reviewer_available": staffed},
    )
    return intake


def my_intakes(user):
    """The signed-in user's own submissions. The API shows only their own entries and the
    generic state."""
    qs = TransactionIntake.objects.filter(submitted_by=user).select_related(
        "client", "product_category"
    )
    return confidentiality.hide(qs, user).order_by("-submitted_at", "-id")


# --- review -----------------------------------------------------------------------------------


def review_queue(user, status: str = IntakeStatus.PENDING):
    """The intakes this reviewer may decide or may look back at: their own product buckets,
    never their own submission or business credited to them. Empty for anyone else."""
    buckets = reviewer_buckets(user)
    qs = TransactionIntake.objects.filter(product_category__kpi_bucket__in=buckets).exclude(
        submitted_by=user
    )
    employee = getattr(user, "employee", None)
    if employee is not None:
        qs = qs.exclude(rm=employee)
    if status:
        qs = qs.filter(status=status)
    return qs.select_related(
        "client",
        "rm",
        "product_category",
        "submitted_by__employee",
        "decided_by__employee",
    ).order_by("submitted_at", "id")


def _locked_for_review(actor, intake_id) -> TransactionIntake:
    buckets = reviewer_buckets(actor)  # existing verification rules, never a restricted user
    if not buckets:
        raise services.CrmNotAllowed()
    intake = (
        TransactionIntake.objects.select_for_update(of=("self",))
        .select_related("product_category", "rm")
        .filter(pk=intake_id)
        .first()
    )
    if intake is None:
        raise services.CrmNotFound()
    if intake.product_category.kpi_bucket not in buckets:
        raise services.CrmNotAllowed(
            "This transaction's product category is verified by another department."
        )
    employee = getattr(actor, "employee", None)
    if (
        intake.submitted_by_id == actor.pk
        or intake.rm.user_id == actor.pk
        or (employee is not None and intake.rm_id == employee.pk)
    ):
        raise services.CrmNotAllowed(
            "You cannot review a submission you made or that is credited to you."
        )
    return intake


def _active_with_reference(intake):
    """The transactions the unique rule counts for this product and reference. Only ever read
    while a reviewer decides, never while a submission is made."""
    return BusinessTransaction.objects.filter(
        product_category_id=intake.product_category_id,
        external_ref=intake.external_ref,
        status__in=[TransactionStatus.SUBMITTED, TransactionStatus.VERIFIED],
    )


def _create_and_verify(actor, intake, evidence_ref) -> BusinessTransaction | None:
    """Create the real transaction and verify it through the ordinary CRM verification. Returns
    None when the reference is already in use. The unchanged database rule has the last word,
    atomically, so concurrent submissions and reviewers cannot both succeed. Any other failure
    raises and rolls the whole decision back."""
    from apps.clients import kyc_gate

    locked_client = Client.objects.select_for_update().get(pk=intake.client_id)
    kyc_gate.require_kyc(locked_client, kyc_gate.TRANSACTION_VERIFY)
    # Looked up first so that a known duplicate attempts no insert (which would use up a
    # transaction number and leave a visible gap). The insert below still catches a race.
    if _active_with_reference(intake).exists():
        return None
    try:
        with transaction.atomic():
            txn = services.insert_transaction(
                client=locked_client,
                rm=intake.rm,
                product_category=intake.product_category,
                opportunity_id=intake.opportunity_id,
                transaction_date=intake.transaction_date,
                amount=intake.amount,
                frequency=intake.frequency,
                external_ref=intake.external_ref,
                description=intake.description,
                submitted_by_id=intake.submitted_by_id,
                commission_estimate=intake.commission_estimate,
            )
    except IntegrityError as error:
        if _constraint(error) != _REFERENCE_CONSTRAINT:
            raise
        return None
    audit.record(
        action="crm.transaction_created_from_intake",
        entity_type="crm_transaction",
        entity_id=txn.pk,
        actor=actor,
        new={
            "client": locked_client.client_code,
            "category": intake.product_category.code,
            "amount": str(txn.amount),
            "frequency": txn.frequency,
            "external_ref": txn.external_ref,
            "transaction_date": txn.transaction_date.isoformat(),
        },
        extra={"intake": str(intake.pk), "submitted_by_user_id": intake.submitted_by_id},
    )
    return services.decide_transaction(
        actor=actor,
        txn_id=txn.pk,
        version=txn.version,
        decision=TransactionStatus.VERIFIED,
        evidence_ref=evidence_ref,
        note="",  # reviewer notes stay on the intake
    )


@transaction.atomic
def decide_intake(
    *,
    actor,
    intake_id,
    version: int,
    decision: str,
    evidence_checked: bool = False,
    evidence_ref: str = "",
    note: str = "",
) -> TransactionIntake:
    intake = _locked_for_review(actor, intake_id)
    if intake.version != version:
        raise ConflictError(
            "This submission changed since you opened it. Reload and try again.",
            code="version_conflict",
        )
    if intake.status != IntakeStatus.PENDING:
        raise services.CrmStateError()
    note = (note or "").strip()[:MAX_NOTE]
    evidence_ref = (evidence_ref or "").strip()
    if len(evidence_ref) > 300:
        raise FieldValidationError(fields={"evidence_ref": ["At most 300 characters."]})
    conflicting_id = None
    if decision == REFUSE:
        if not note:
            raise FieldValidationError(fields={"note": ["Give the reason for refusing."]})
        intake.status = IntakeStatus.NOT_ACCEPTED
        intake.refusal_code = IntakeRefusal.REVIEWER_REFUSED
    elif decision == ACCEPT:
        # Both are required BEFORE anything is compared with other transactions.
        if evidence_checked is not True:
            raise FieldValidationError(
                fields={
                    "evidence_checked": [
                        "Confirm that you checked the evidence and the business is genuine."
                    ]
                }
            )
        if not evidence_ref:
            raise FieldValidationError(
                fields={"evidence_ref": ["The transaction-log evidence reference is required."]}
            )
        txn = _create_and_verify(actor, intake, evidence_ref)
        if txn is None:
            intake.status = IntakeStatus.NOT_ACCEPTED
            intake.refusal_code = IntakeRefusal.DUPLICATE_REFERENCE
            conflicting_id = _active_with_reference(intake).values_list("pk", flat=True).first()
        else:
            intake.status = IntakeStatus.ACCEPTED
            intake.business_transaction = txn
    else:
        raise FieldValidationError(fields={"decision": ["Choose ACCEPT or REFUSE."]})
    intake.evidence_ref, intake.reviewer_note = evidence_ref, note
    intake.decided_by, intake.decided_at = actor, timezone.now()
    intake.version += 1
    intake.save()
    accepted = intake.status == IntakeStatus.ACCEPTED
    outcome = {
        "status": intake.status,
        "refusal_code": intake.refusal_code,
        "evidence_ref": evidence_ref,
        "note": note,
        "transaction_id": intake.business_transaction_id,
    }
    if conflicting_id is not None:
        outcome["conflicting_transaction_id"] = conflicting_id
    # Restricted users see no intake audit row at all (confidentiality.audit_q).
    audit.record(
        action="crm.intake_accepted" if accepted else "crm.intake_not_accepted",
        entity_type=ENTITY,
        entity_id=intake.pk,
        actor=actor,
        old={"status": IntakeStatus.PENDING},
        new=outcome,
        extra={"evidence_checked": decision == ACCEPT},
    )
    return intake


# --- staffing ---------------------------------------------------------------------------------


def staffing() -> list[dict]:
    """Per product bucket: how many unrestricted people can review now, and how many intakes
    wait. Counts only; for those who manage the verification rules."""
    from apps.verification.models import TRANSACTION_CATEGORIES, VerificationCategory

    labels = dict(VerificationCategory.choices)
    rows = []
    for bucket in TRANSACTION_CATEGORIES:
        rows.append(
            {
                "category": bucket,
                "label": labels.get(bucket, bucket),
                "eligible_reviewers": len(eligible_reviewers(bucket)),
                "pending": TransactionIntake.objects.filter(
                    status=IntakeStatus.PENDING, product_category__kpi_bucket=bucket
                ).count(),
            }
        )
    return rows
