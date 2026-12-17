"""CRM write services. Scope: an RM acts only on their OWN active clients / own records
(crm.work_own_activities + current assignment); MIS / Ops verify transactions
(crm.verify_transaction), never their own submission and never as the client's RM. Every write
is audited. Nothing here creates a Task, TaskSla or KRA row (isolation)."""

from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status as http

from apps.audit import services as audit
from apps.clients import confidentiality
from apps.clients.models import Client
from apps.core.errors import AppError, ConflictError, FieldValidationError
from apps.leads.models import Lead, LeadStage

from . import perms
from .models import (
    ANNUAL_MULTIPLIER,
    COUNTED_MEETING_MODES,
    ActivityKind,
    BusinessTransaction,
    IapDecision,
    IapEngagement,
    IapSession,
    IapSessionDecision,
    IapStep,
    IapStepChange,
    KpiBucket,
    MeetingMode,
    Opportunity,
    OpportunityStage,
    OpportunityStageChange,
    ProductCategory,
    RmActivity,
    TransactionFrequency,
    TransactionStatus,
)

MAX_ACTIVITY_BACKDATE = timedelta(days=7)
CLOCK_SKEW = timedelta(minutes=5)
MAX_AMOUNT = Decimal("9999999999999999.99")


class CrmNotFound(AppError):
    status_code = http.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


class CrmNotAllowed(AppError):
    status_code = http.HTTP_403_FORBIDDEN
    code = "permission_denied"
    message = "You do not have permission to do this."


class CrmStateError(ConflictError):
    code = "invalid_state"
    message = "This record cannot be changed in its current status."


def _employee(actor):
    employee = getattr(actor, "employee", None)
    if employee is None or not actor.has_perm(perms.WORK_OWN_ACTIVITIES):
        raise CrmNotAllowed()
    return employee


def own_client(actor, client_id, lock=False) -> Client:
    employee = _employee(actor)
    qs = Client.objects.select_for_update() if lock else Client.objects
    client = qs.filter(pk=client_id, assigned_rm=employee, is_active=True).first()
    if client is None or confidentiality.hidden_from(actor, client.pk):
        raise CrmNotFound()
    return client


def _own_lead(actor, lead_id) -> Lead:
    employee = _employee(actor)
    lead = Lead.objects.filter(pk=lead_id, assigned_rm=employee, stage=LeadStage.ASSIGNED).first()
    if lead is None:
        raise CrmNotFound()
    return lead


def _text(value, field, max_len, required=False, label="This field"):
    value = (value or "").strip()
    if required and not value:
        raise FieldValidationError(fields={field: [f"{label} is required."]})
    if len(value) > max_len:
        raise FieldValidationError(fields={field: [f"At most {max_len} characters."]})
    return value


def _amount(value, field="amount", positive=True):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise FieldValidationError(fields={field: ["Enter an amount in rupees."]}) from None
    if (
        (amount <= 0 if positive else amount < 0)
        or amount > MAX_AMOUNT
        or amount != amount.quantize(Decimal("0.01"))
    ):
        raise FieldValidationError(
            fields={
                field: [
                    "Enter a positive amount with at most 2 decimals."
                    if positive
                    else "Enter a non-negative amount with at most 2 decimals."
                ]
            }
        )
    return amount


def _occurred(value, field="occurred_at"):
    now = timezone.now()
    if value is None:
        return now
    if value.tzinfo is None:
        raise FieldValidationError(fields={field: ["Give a date and time with its time zone."]})
    if value > now + CLOCK_SKEW:
        raise FieldValidationError(fields={field: ["Cannot be in the future."]})
    if value < now - MAX_ACTIVITY_BACKDATE:
        raise FieldValidationError(
            fields={
                field: [
                    f"Activities older than {MAX_ACTIVITY_BACKDATE.days} days cannot be logged."
                ]
            }
        )
    return value


# --- activities ------------------------------------------------------------------------------


@transaction.atomic
def log_activity(
    *,
    actor,
    client_id: int,
    kind: str,
    occurred_at=None,
    mode: str = "",
    purpose: str = "",
    outcome: str = "",
    people_met: str = "",
    location: str = "",
    notes: str = "",
    next_followup_at=None,
    opportunity_id=None,
    duration_seconds=None,
    corrects_id=None,
) -> RmActivity:
    client = own_client(actor, client_id, lock=True)
    kind_obj = ActivityKind.objects.filter(code=kind, is_active=True).first()
    if kind_obj is None:
        raise FieldValidationError(fields={"kind": ["Choose a valid activity type."]})
    occurred_at = _occurred(occurred_at)
    purpose = _text(purpose, "purpose", 300, required=kind_obj.is_meeting, label="Purpose")
    outcome = _text(outcome, "outcome", 300, required=kind_obj.is_meeting, label="Outcome")
    if kind_obj.is_meeting:
        if mode not in MeetingMode.values:
            raise FieldValidationError(fields={"mode": ["Choose the meeting mode."]})
    else:
        mode = ""
    if next_followup_at is not None and next_followup_at <= timezone.now():
        raise FieldValidationError(fields={"next_followup_at": ["Must be in the future."]})
    opportunity = None
    if opportunity_id is not None:
        opportunity = (
            Opportunity.objects.select_for_update()
            .filter(pk=opportunity_id, client=client, rm=client.assigned_rm)
            .first()
        )
        if opportunity is None:
            raise FieldValidationError(
                fields={"opportunity": ["Choose one of this client's opportunities."]}
            )
    corrects = None
    if corrects_id is not None:
        corrects = RmActivity.objects.filter(
            pk=corrects_id, client=client, rm=client.assigned_rm
        ).first()
        if corrects is None or hasattr(corrects, "corrected_by"):
            raise FieldValidationError(
                fields={"corrects": ["Choose an uncorrected activity of this client."]}
            )
    activity = RmActivity.objects.create(
        rm=client.assigned_rm,
        client=client,
        kind=kind_obj,
        mode=mode,
        occurred_at=occurred_at,
        logged_by=actor,
        duration_seconds=duration_seconds,
        purpose=purpose,
        outcome=outcome,
        people_met=_text(people_met, "people_met", 300),
        location=_text(location, "location", 200),
        notes=(notes or "").strip()[:4000],
        next_followup_at=next_followup_at,
        opportunity=opportunity,
        corrects=corrects,
    )
    if opportunity is not None and opportunity.stage == OpportunityStage.OPEN:
        Opportunity.objects.filter(pk=opportunity.pk).update(last_activity_at=activity.logged_at)
    audit.record(
        action="crm.activity_logged",
        entity_type="crm_activity",
        entity_id=activity.pk,
        actor=actor,
        new={
            "client": client.client_code,
            "kind": kind_obj.code,
            "mode": mode,
            "occurred_at": occurred_at.isoformat(),
            "corrects": corrects.pk if corrects else None,
        },
    )
    return activity


def is_counted_meeting(activity) -> bool:
    return activity.kind.is_meeting and activity.mode in COUNTED_MEETING_MODES


# --- opportunities ---------------------------------------------------------------------------


@transaction.atomic
def create_opportunity(
    *,
    actor,
    product_category: str,
    client_id=None,
    lead_id=None,
    potential_value=None,
    expected_close=None,
    notes="",
) -> Opportunity:
    if (client_id is None) == (lead_id is None):
        raise FieldValidationError(fields={"client": ["Give a client or a lead (exactly one)."]})
    category = ProductCategory.objects.filter(code=product_category, is_active=True).first()
    if category is None:
        raise FieldValidationError(
            fields={"product_category": ["Choose a valid product category."]}
        )
    client = own_client(actor, client_id) if client_id is not None else None
    lead = _own_lead(actor, lead_id) if lead_id is not None else None
    value = (
        _amount(potential_value, "potential_value", positive=False)
        if potential_value not in (None, "")
        else None
    )
    opp = Opportunity.objects.create(
        rm=actor.employee,
        client=client,
        lead=lead,
        product_category=category,
        potential_value=value,
        expected_close=expected_close,
        notes=(notes or "").strip()[:4000],
        created_by=actor,
    )
    OpportunityStageChange.objects.create(
        opportunity=opp, new_stage=OpportunityStage.OPEN, actor=actor
    )
    audit.record(
        action="crm.opportunity_created",
        entity_type="crm_opportunity",
        entity_id=opp.pk,
        actor=actor,
        new={
            "client": client.client_code if client else None,
            "lead": lead.pk if lead else None,
            "category": category.code,
            "potential_value": str(value) if value is not None else None,
        },
    )
    return opp


@transaction.atomic
def close_opportunity(
    *, actor, opportunity_id: int, version: int, stage: str, reason: str = ""
) -> Opportunity:
    employee = _employee(actor)
    opp = Opportunity.objects.select_for_update().filter(pk=opportunity_id, rm=employee).first()
    if opp is None or confidentiality.hidden_from(actor, opp.client_id):
        raise CrmNotFound()
    if opp.version != version:
        raise ConflictError(
            "This opportunity changed since you opened it. Reload and try again.",
            code="version_conflict",
        )
    if opp.stage != OpportunityStage.OPEN:
        raise CrmStateError()
    if opp.pipeline_origin == "DM_LEAD":
        raise CrmStateError(
            "A lead pipeline item ends only by Convert to Client or Not Interested."
        )
    if stage not in (OpportunityStage.WON, OpportunityStage.LOST):
        raise FieldValidationError(fields={"stage": ["Choose WON or LOST."]})
    reason = (reason or "").strip()
    if stage == OpportunityStage.LOST and not reason:
        raise FieldValidationError(fields={"reason": ["Give the reason it was lost."]})
    old = opp.stage
    opp.stage, opp.closed_at, opp.close_reason = stage, timezone.now(), reason[:2000]
    opp.version += 1
    opp.save(update_fields=["stage", "closed_at", "close_reason", "version"])
    OpportunityStageChange.objects.create(
        opportunity=opp, old_stage=old, new_stage=stage, reason=reason, actor=actor
    )
    audit.record(
        action="crm.opportunity_closed",
        entity_type="crm_opportunity",
        entity_id=opp.pk,
        actor=actor,
        old={"stage": old},
        new={"stage": stage, "reason": reason},
    )
    return opp


# --- IAP register ----------------------------------------------------------------------------


def iap_min_attendees() -> int:
    return int(getattr(settings, "IAP_MIN_ATTENDEES", 5))  # D-11 (owner, 18 Oct): 5


def iap_filing_hours() -> int:
    return int(getattr(settings, "IAP_FILING_HOURS", 48))


# N5 (27 Oct 2026): how HR's decisions affect R12 (decision register N5-1; owner's choice).
#   FILED            - every filed session counts, as before (the default: no change);
#   EXCLUDE_REJECTED - a session HR rejected does not count;
#   VERIFIED_ONLY    - only sessions HR verified count.
# In every mode a session that was replaced by a correction never counts (no double count).
IAP_R12_MODES = ("FILED", "EXCLUDE_REJECTED", "VERIFIED_ONLY")
IAP_REJECT_REASON_MIN = 5


def _evidence_key(ref) -> str:
    """An evidence reference compared the way a person reads it: case and spacing ignored."""
    return " ".join(str(ref or "").split()).casefold()


def live_iap_sessions_on(iap_id: int, held_on, *, exclude=None):
    """P6 (owner decision, 27 Oct 2026): the sessions of one IAP held on one day that still
    stand - a session replaced by its correction is no longer one of them. One IAP may hold
    several genuine sessions (batches) on the same day."""
    qs = IapSession.objects.filter(engagement_id=iap_id, held_on=held_on, correction__isnull=True)
    if exclude is not None:
        qs = qs.exclude(pk=exclude)
    return list(qs.order_by("id"))


def duplicate_iap_session(iap_id: int, held_on, attendance_evidence_ref, *, exclude=None):
    """P6 (owner decision, 27 Oct 2026): the SAME actual session = same IAP, same day and the
    same signed attendance sheet. Each batch has its own sheet, so a second batch that day is
    a different session; filing one sheet twice is a duplicate. None when there is none."""
    key = _evidence_key(attendance_evidence_ref)
    if not key:
        return None
    return next(
        (
            s
            for s in live_iap_sessions_on(iap_id, held_on, exclude=exclude)
            if _evidence_key(s.attendance_evidence_ref) == key
        ),
        None,
    )


def duplicate_session_error(session, *, extra: str = "", fields=None) -> ConflictError:
    return ConflictError(
        f"This attendance sheet is already filed for this IAP on {session.held_on.isoformat()} "
        f"(session {session.pk}). The same session cannot be filed twice; a different batch "
        f"needs its own attendance sheet reference. If HR rejected that session, file a "
        f"correction of it instead.{extra}",
        code="iap_session_duplicate",
        fields={"existing_session": [str(session.pk)], **(fields or {})},
    )


def iap_r12_mode() -> str:
    mode = getattr(settings, "IAP_R12_COUNTING", "FILED")
    if mode not in IAP_R12_MODES:
        raise ImproperlyConfigured(f"IAP_R12_COUNTING must be one of {IAP_R12_MODES}.")
    return mode


@transaction.atomic
def create_iap(*, actor, company: str, iap_type: str = "OTHER", **fields) -> IapEngagement:
    employee = _employee(actor)
    company = _text(company, "company", 200, required=True, label="Company")
    allowed = {
        "address",
        "staff_strength",
        "contact_name",
        "contact_designation",
        "contact_mobile",
        "contact_email",
        "first_contacted_on",
        "next_followup_at",
    }
    data = {k: v for k, v in fields.items() if k in allowed and v not in (None, "")}
    iap = IapEngagement.objects.create(
        rm=employee, company=company, iap_type=iap_type, created_by=actor, **data
    )
    IapStepChange.objects.create(engagement=iap, new_step=iap.current_step, actor=actor)
    audit.record(
        action="crm.iap_created",
        entity_type="crm_iap",
        entity_id=iap.pk,
        actor=actor,
        new={"company": company, "type": iap_type},
    )
    return iap


def _own_iap(actor, iap_id, lock=True) -> IapEngagement:
    employee = _employee(actor)
    qs = IapEngagement.objects.select_for_update() if lock else IapEngagement.objects
    iap = qs.filter(pk=iap_id, rm=employee).first()
    if iap is None:
        raise CrmNotFound()
    return iap


@transaction.atomic
def advance_iap(*, actor, iap_id: int, version: int, step: str, note: str = "") -> IapEngagement:
    iap = _own_iap(actor, iap_id)
    if iap.version != version:
        raise ConflictError(
            "This IAP changed since you opened it. Reload and try again.", code="version_conflict"
        )
    if step not in IapStep.values or step == iap.current_step:
        raise FieldValidationError(fields={"step": ["Choose a different valid step."]})
    if iap.current_step == IapStep.DROPPED:
        raise CrmStateError("A dropped IAP cannot move on; create a new one.")
    old = iap.current_step
    iap.current_step = step
    iap.version += 1
    iap.save(update_fields=["current_step", "version"])
    IapStepChange.objects.create(
        engagement=iap, old_step=old, new_step=step, note=(note or "").strip()[:2000], actor=actor
    )
    audit.record(
        action="crm.iap_step_changed",
        entity_type="crm_iap",
        entity_id=iap.pk,
        actor=actor,
        old={"step": old},
        new={"step": step},
    )
    return iap


@transaction.atomic
def record_iap_session(
    *,
    actor,
    iap_id: int,
    held_on,
    attendee_count: int,
    attendance_evidence_ref: str,
    lead_list_evidence_ref: str,
    notes: str = "",
    corrects: int | None = None,
) -> IapSession:
    iap = _own_iap(actor, iap_id)
    corrected = None
    if corrects is not None:  # N5: a correction of a session HR rejected (once)
        # Lock the corrected session alone (a FOR UPDATE cannot cover the outer-joined decision).
        corrected = (
            IapSession.objects.select_for_update().filter(pk=corrects, engagement=iap).first()
        )
        if corrected is None:
            raise FieldValidationError(fields={"corrects": ["Choose a session of this IAP."]})
        decision = IapSessionDecision.objects.filter(session=corrected).first()
        if decision is None or decision.decision != IapDecision.REJECTED:
            raise FieldValidationError(
                fields={"corrects": ["Only a session HR rejected can be corrected."]}
            )
        if IapSession.objects.filter(corrects=corrected).exists():
            raise ConflictError(
                "This session has already been corrected.", code="iap_already_corrected"
            )
        # Independent review (27 Oct 2026): one correction per ORIGINAL session, for the SAME
        # session day. A correction of a correction would re-use the first filing time forever,
        # and a new date could count the session in another month (double count) or revive a
        # session that was filed late.
        if corrected.corrects_id is not None:
            raise FieldValidationError(
                fields={
                    "corrects": [
                        "A correction cannot itself be corrected; "
                        "it was the one correction allowed."
                    ]
                }
            )
        if held_on != corrected.held_on:
            raise FieldValidationError(
                fields={
                    "held_on": ["A correction keeps the session date of the session it corrects."]
                }
            )
    if held_on > timezone.localdate():
        raise FieldValidationError(fields={"held_on": ["Cannot be in the future."]})
    if attendee_count is None or attendee_count < 0:
        raise FieldValidationError(fields={"attendee_count": ["Enter the number of attendees."]})
    # P6 (owner decision, 27 Oct 2026): distinct sessions on one day are allowed; the same
    # session (same attendance sheet) is never filed twice. The IAP row is locked above, so two
    # simultaneous filings of one sheet cannot both pass. A correction replaces its original.
    duplicate = duplicate_iap_session(
        iap.pk, held_on, attendance_evidence_ref, exclude=corrected.pk if corrected else None
    )
    if duplicate is not None:
        raise duplicate_session_error(duplicate)
    session = IapSession.objects.create(
        engagement=iap,
        held_on=held_on,
        attendee_count=attendee_count,
        attendance_evidence_ref=_text(
            attendance_evidence_ref,
            "attendance_evidence_ref",
            300,
            required=True,
            label="The signed attendance sheet reference",
        ),
        lead_list_evidence_ref=_text(
            lead_list_evidence_ref,
            "lead_list_evidence_ref",
            300,
            required=True,
            label="The lead list reference",
        ),
        notes=(notes or "").strip()[:4000],
        filed_by=actor,
        corrects=corrected,
    )
    audit.record(
        action="crm.iap_session_recorded",
        entity_type="crm_iap",
        entity_id=iap.pk,
        actor=actor,
        new={
            "session": session.pk,
            "held_on": held_on.isoformat(),
            "attendees": attendee_count,
            "corrects": corrected.pk if corrected else None,
        },
    )
    return session


@transaction.atomic
def decide_iap_session(*, actor, session_id: int, decision: str, reason: str = "") -> IapSession:
    """N5 (27 Oct 2026): HR verifies or rejects one session's evidence, once. Never one's own
    session, never on one's own IAP. A rejection needs a reason; the RM may then file a
    correction. Whether a decision changes R12 is the IAP_R12_COUNTING setting."""
    if not actor.has_perm(perms.VERIFY_IAP_SESSION):
        raise CrmNotAllowed()
    session = (
        IapSession.objects.select_for_update(of=("self",))
        .select_related("engagement__rm")
        .filter(pk=session_id)
        .first()
    )
    if session is None:
        raise CrmNotFound()
    employee = getattr(actor, "employee", None)
    if session.filed_by_id == actor.pk or (
        employee is not None and session.engagement.rm_id == employee.pk
    ):
        raise CrmNotAllowed("You cannot decide your own IAP session.")
    if decision not in IapDecision.values:
        raise FieldValidationError(fields={"decision": ["Choose VERIFIED or REJECTED."]})
    reason = (reason or "").strip()
    if decision == IapDecision.REJECTED and len(reason) < IAP_REJECT_REASON_MIN:
        raise FieldValidationError(
            fields={
                "reason": [
                    f"Give the reason for rejecting (at least {IAP_REJECT_REASON_MIN} characters)."
                ]
            }
        )
    try:
        with transaction.atomic():
            IapSessionDecision.objects.create(
                session=session, decision=decision, reason=reason[:2000], decided_by=actor
            )
    except IntegrityError:
        raise ConflictError(
            "This session has already been decided.", code="iap_already_decided"
        ) from None
    audit.record(
        action=f"crm.iap_session_{decision.lower()}",
        entity_type="crm_iap",
        entity_id=session.engagement_id,
        actor=actor,
        new={"session": session.pk, "decision": decision, "reason": reason},
    )
    return IapSession.objects.select_related("decision").get(pk=session.pk)


def iap_original_filed_at(session):
    """N5: a correction keeps the filing time of the session it corrects (the chain's first
    filing), so correcting evidence later does not by itself miss the filing window."""
    first = session
    seen = set()
    while first.corrects_id is not None and first.pk not in seen:
        seen.add(first.pk)
        first = first.corrects
    return first.filed_at


def iap_session_counts(session, cutoff=None, mode=None) -> bool:
    """R12: held, at least the minimum attendees, attendance + lead list filed within the
    filing window after the END of the session day (IST).
    N5 (27 Oct 2026): a session replaced by a correction never counts (its correction counts in
    its place, with the original filing time); HR's decision applies per IAP_R12_COUNTING.
    With a `cutoff` (the KRA month's measuring moment) only corrections filed by then replace
    a session, as every RM metric is measured as of its cutoff (Batch 1); HR's decision counts
    whenever it was made (like R13 approvals: verification lag never counts against the RM)."""
    from datetime import datetime, time

    from apps.core.timeutils import IST

    replaced = IapSession.objects.filter(corrects_id=session.pk)
    if cutoff is not None:
        replaced = replaced.filter(filed_at__lte=cutoff)
    if replaced.exists():
        return False
    if mode is None:
        mode = iap_r12_mode()
    elif mode not in IAP_R12_MODES:
        raise ImproperlyConfigured(f"Unknown IAP R12 counting mode {mode!r}.")
    if mode != "FILED":
        decision = IapSessionDecision.objects.filter(session_id=session.pk).first()
        if mode == "EXCLUDE_REJECTED" and decision and decision.decision == IapDecision.REJECTED:
            return False
        if mode == "VERIFIED_ONLY" and not (decision and decision.decision == IapDecision.VERIFIED):
            return False
    day_end = datetime.combine(session.held_on, time(23, 59, 59), tzinfo=IST)
    return session.attendee_count >= iap_min_attendees() and iap_original_filed_at(
        session
    ) <= day_end + timedelta(hours=iap_filing_hours())


# --- business transactions -------------------------------------------------------------------


def annualized(amount: Decimal, frequency: str) -> Decimal:
    return (amount * ANNUAL_MULTIPLIER[frequency]).quantize(Decimal("0.01"))


def validate_submission(
    *,
    actor,
    client_id: int,
    product_category: str,
    transaction_date,
    amount,
    external_ref: str,
    frequency: str = "ONE_TIME",
    description: str = "",
    opportunity_id=None,
    commission_estimate=None,
) -> dict:
    """Every check a submission needs that depends only on the submitter's own client and the
    form: shared by the ordinary submission and the deferred-check intake. Call it inside a
    transaction (it locks the client). It must NEVER read other transactions."""
    client = own_client(actor, client_id, lock=True)
    from apps.clients import kyc_gate

    kyc_gate.require_kyc(client, kyc_gate.TRANSACTION_SUBMIT)  # N5: off unless configured
    category = ProductCategory.objects.filter(code=product_category, is_active=True).first()
    if category is None:
        raise FieldValidationError(
            fields={"product_category": ["Choose a valid product category."]}
        )
    if transaction_date is None or transaction_date > timezone.localdate():
        raise FieldValidationError(
            fields={"transaction_date": ["Give a date that is not in the future."]}
        )
    value = _amount(amount)
    if frequency not in TransactionFrequency.values:
        raise FieldValidationError(fields={"frequency": ["Choose a valid frequency."]})
    if category.kpi_bucket == KpiBucket.INSURANCE and frequency == TransactionFrequency.ONE_TIME:
        frequency = TransactionFrequency.ANNUAL  # a single premium is an annual premium
    if category.kpi_bucket == KpiBucket.SIP and frequency != TransactionFrequency.MONTHLY:
        raise FieldValidationError(
            fields={"frequency": ["A SIP is recorded as its MONTHLY instalment (R01)."]}
        )
    ref = _text(
        external_ref,
        "external_ref",
        80,
        required=True,
        label="The folio / policy / loan account reference",
    )
    opportunity = None
    if opportunity_id is not None:
        opportunity = Opportunity.objects.filter(pk=opportunity_id, client=client).first()
        if opportunity is None:
            raise FieldValidationError(
                fields={"opportunity": ["Choose one of this client's opportunities."]}
            )
    estimate = (
        _amount(commission_estimate, "commission_estimate", positive=False)
        if commission_estimate not in (None, "")
        else None
    )
    return {
        "client": client,
        "category": category,
        "transaction_date": transaction_date,
        "amount": value,
        "frequency": frequency,
        "external_ref": ref,
        "opportunity": opportunity,
        "commission_estimate": estimate,
        "description": _text(description, "description", 300),
    }


def insert_transaction(*, amount, frequency, **values) -> BusinessTransaction:
    """The one place a business transaction row is created. The database's unique rule on
    product category + reference (crm_txn_external_ref_unique) applies to every caller."""
    return BusinessTransaction.objects.create(
        amount=amount,
        frequency=frequency,
        annualized_amount=annualized(amount, frequency),
        **values,
    )


@transaction.atomic
def submit_transaction(*, actor, client_id: int, **proposal) -> BusinessTransaction:
    # A Digital Marketing holder never gets an immediate answer about a reference: their
    # submissions go through apps.crm.transaction_intake. Refused here before any lookup.
    confidentiality.require_unrestricted(actor)
    data = validate_submission(actor=actor, client_id=client_id, **proposal)
    client, category, ref = data["client"], data["category"], data["external_ref"]
    value, frequency = data["amount"], data["frequency"]
    transaction_date = data["transaction_date"]
    try:
        with transaction.atomic():
            txn = insert_transaction(
                client=client,
                rm=client.assigned_rm,
                product_category=category,
                opportunity=data["opportunity"],
                transaction_date=transaction_date,
                amount=value,
                frequency=frequency,
                external_ref=ref,
                description=data["description"],
                submitted_by=actor,
                commission_estimate=data["commission_estimate"],
            )
    except IntegrityError:
        raise ConflictError(
            "A transaction with this reference is already recorded for this product.",
            code="duplicate_transaction",
        ) from None
    audit.record(
        action="crm.transaction_submitted",
        entity_type="crm_transaction",
        entity_id=txn.pk,
        actor=actor,
        new={
            "client": client.client_code,
            "category": category.code,
            "amount": str(value),
            "frequency": frequency,
            "external_ref": ref,
            "transaction_date": transaction_date.isoformat(),
        },
    )
    return txn


def _verifier_txn(actor, txn_id) -> BusinessTransaction:
    from .verifiers import verify_buckets

    buckets = verify_buckets(actor)  # P2: the persisted verification rules (department scope)
    if not buckets:
        raise CrmNotAllowed()
    txn = (
        BusinessTransaction.objects.select_for_update(of=("self",))
        .select_related("product_category")
        .filter(pk=txn_id)
        .first()
    )
    if txn is None or confidentiality.hidden_from(actor, txn.client_id):
        raise CrmNotFound()
    if txn.product_category.kpi_bucket not in buckets:
        raise CrmNotAllowed(
            "This transaction's product category is verified by another department."
        )
    employee = getattr(actor, "employee", None)
    if txn.submitted_by_id == actor.pk or (employee is not None and txn.rm_id == employee.pk):
        raise CrmNotAllowed(
            "You cannot verify a transaction you submitted or that is credited to you."
        )
    return txn


@transaction.atomic
def decide_transaction(
    *, actor, txn_id: int, version: int, decision: str, evidence_ref: str = "", note: str = ""
) -> BusinessTransaction:
    txn = _verifier_txn(actor, txn_id)
    if txn.version != version:
        raise ConflictError(
            "This transaction changed since you opened it. Reload and try again.",
            code="version_conflict",
        )
    if txn.status != TransactionStatus.SUBMITTED:
        raise CrmStateError()
    note = (note or "").strip()
    if decision == TransactionStatus.VERIFIED:
        from apps.clients import kyc_gate

        # P1: the gate reads the client's KYC under its row lock, so a concurrent KYC change
        # cannot slip between the check and the verification (review L4).
        locked_client = Client.objects.select_for_update().get(pk=txn.client_id)
        kyc_gate.require_kyc(locked_client, kyc_gate.TRANSACTION_VERIFY)
        evidence_ref = _text(
            evidence_ref,
            "evidence_ref",
            300,
            required=True,
            label="The transaction-log evidence reference",
        )
    elif decision == TransactionStatus.REJECTED:
        if not note:
            raise FieldValidationError(fields={"note": ["Give the reason for rejecting."]})
    else:
        raise FieldValidationError(fields={"decision": ["Choose VERIFIED or REJECTED."]})
    txn.status, txn.verified_by, txn.verified_at = decision, actor, timezone.now()
    txn.evidence_ref, txn.decision_note = evidence_ref, note[:2000]
    txn.version += 1
    txn.save()
    audit.record(
        action=f"crm.transaction_{decision.lower()}",
        entity_type="crm_transaction",
        entity_id=txn.pk,
        actor=actor,
        old={"status": TransactionStatus.SUBMITTED},
        new={"status": decision, "evidence_ref": evidence_ref, "note": note},
    )
    if decision == TransactionStatus.VERIFIED:
        # Verification links NO Insurance record. The system stores one Insurance work item and
        # assigns an independent reviewer (apps.insurance.work); neither step can stop this
        # verification. A no-op for every other product bucket.
        from apps.insurance.work import on_transaction_verified

        on_transaction_verified(txn)
        # Common business sourcing: a verified Loan / SIP / Lumpsum transaction linked to a
        # sourced prospect credits the ORIGINAL source employee (idempotent, same transaction).
        from apps.sourcing.credit_services import on_transaction_verified as credit_source_verified

        credit_source_verified(txn=txn, actor=actor)
    return txn


@transaction.atomic
def reverse_transaction(*, actor, txn_id: int, version: int, reason: str) -> BusinessTransaction:
    txn = _verifier_txn(actor, txn_id)
    if txn.version != version:
        raise ConflictError(
            "This transaction changed since you opened it. Reload and try again.",
            code="version_conflict",
        )
    if txn.status != TransactionStatus.VERIFIED:
        raise CrmStateError("Only a verified transaction can be reversed.")
    reason = (reason or "").strip()
    if not reason:
        raise FieldValidationError(fields={"reason": ["Give the reason for the reversal."]})
    txn.status, txn.reversed_by, txn.reversed_at = TransactionStatus.REVERSED, actor, timezone.now()
    txn.reversal_reason = reason[:2000]
    txn.version += 1
    txn.save()
    audit.record(
        action="crm.transaction_reversed",
        entity_type="crm_transaction",
        entity_id=txn.pk,
        actor=actor,
        old={"status": TransactionStatus.VERIFIED},
        new={"status": TransactionStatus.REVERSED, "reason": reason},
    )
    from apps.insurance.work import on_transaction_reversed

    on_transaction_reversed(txn)
    from apps.sourcing.credit_services import on_transaction_reversed as credit_source_reversed

    credit_source_reversed(txn=txn, actor=actor, reason=reason)
    return txn


@transaction.atomic
def record_commission(*, actor, txn_id: int, version: int, credited) -> BusinessTransaction:
    """Ops / MIS record the NET commission actually credited (never an estimate)."""
    txn = _verifier_txn(actor, txn_id)
    if txn.version != version:
        raise ConflictError(
            "This transaction changed since you opened it. Reload and try again.",
            code="version_conflict",
        )
    if txn.status != TransactionStatus.VERIFIED:
        raise CrmStateError("Commission is recorded only on a verified transaction.")
    value = _amount(credited, "credited", positive=False)
    old = txn.commission_credited
    txn.commission_credited, txn.commission_recorded_by = value, actor
    txn.commission_recorded_at = timezone.now()
    txn.version += 1
    txn.save()
    audit.record(
        action="crm.commission_recorded",
        entity_type="crm_transaction",
        entity_id=txn.pk,
        actor=actor,
        old={"commission_credited": str(old) if old is not None else None},
        new={"commission_credited": str(value)},
    )
    return txn
