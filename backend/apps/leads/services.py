"""Write side. Every function: one transaction, the lead row locked, version checked, an event
and an audit row written in the same transaction. The original source is written once at creation
and never appears in events, audit values or errors (C-1, C-2)."""

import zlib
from datetime import timedelta

from django.db import connection, transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.core.masking import mask_email, mask_mobile
from apps.insurance.models import InsuranceOption, OptionKind
from apps.org.models import Employee

from . import actions, internal, perms
from .errors import (
    CallAlreadyVoided,
    CallMonthLocked,
    ClosureAlreadyPending,
    ClosureNotPending,
    DuplicatePhoneFound,
    FieldValidationError,
    LeadNotFound,
    LeadTerminal,
    NotAllowed,
    VersionConflict,
)
from .models import (
    PUBLIC_LEAD_SOURCES,
    TERMINAL_STAGES,
    CallOutcome,
    ClosureStatus,
    DenialEvidenceKind,
    Lead,
    LeadAssignment,
    LeadCall,
    LeadCallCorrection,
    LeadClosureRequest,
    LeadEvent,
    LeadOriginalSource,
    LeadSource,
    LeadStage,
)
from .phone import PhoneError, normalize_phone

EDITABLE = (
    "name",
    "organization_name",
    "phone",
    "email",
    "city",
    "product_interest",
    "insurance_type",
    "insurance_type_details",
    "marketing_remarks",
)
MIN_REASON = 5


def _reason(text, field="reason"):
    text = (text or "").strip()
    if len(text) < MIN_REASON:
        raise FieldValidationError(
            fields={field: [f"Give a reason of at least {MIN_REASON} characters."]}
        )
    return text


def _lock_phone(key: str):
    """Serialise create/edit for the same phone number so two concurrent creates cannot both pass
    the duplicate check. Transaction-scoped advisory lock."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT pg_advisory_xact_lock(%s, %s)", [7101, zlib.crc32(key.encode()) - 2**31]
        )


def duplicates_of(phone_normalized: str, exclude_id=None):
    # RM Add Client: Marketing duplicate checks (create, edit, import) never see internal-entry
    # leads. The intake service checks ALL leads itself.
    qs = Lead.objects.filter(phone_normalized=phone_normalized).exclude(internal.internal_q())
    if exclude_id:
        qs = qs.exclude(pk=exclude_id)
    return list(qs.select_related("assigned_rm").order_by("id")[:10])


def duplicate_payload(leads):
    # Deliberately no source, no remarks.
    return [
        {
            "id": lead.pk,
            "ref": lead.ref,
            "name": lead.name,
            "stage": lead.stage,
            "assigned_rm": lead.assigned_rm.full_name if lead.assigned_rm_id else None,
        }
        for lead in leads
    ]


def _event(lead, action, actor, reason="", changes=None):
    return LeadEvent.objects.create(
        lead=lead, action=action, actor=actor, reason=reason, changes=changes or {}
    )


def _clean_text(data, key, max_len, required=False):
    val = (data.get(key) or "").strip()
    if required and not val:
        raise FieldValidationError(fields={key: ["This field is required."]})
    if len(val) > max_len:
        raise FieldValidationError(fields={key: [f"At most {max_len} characters."]})
    return val


def _raw_snapshot(lead):
    return {
        "name": lead.name,
        "phone": lead.phone_raw,
        "email": lead.email,
        "city": lead.city,
        "product_interest": lead.product_interest,
        "insurance_type": lead.insurance_type_id,
        "insurance_type_details": lead.insurance_type_details,
        "marketing_remarks": lead.marketing_remarks,
        "stage": lead.stage,
        "assigned_rm": lead.assigned_rm_id,
    }


# Audit / event copies never carry the full phone or email (security fix A-3); the lead record
# itself keeps the full values. Keys change name so a masked value is never mistaken for one.
_MASKED = {"phone": ("phone_masked", mask_mobile), "email": ("email_masked", mask_email)}


def _masked(key, value):
    name, mask = _MASKED.get(key, (key, None))
    return name, (mask(value) if mask else value)


def _snapshot(lead):
    return dict(_masked(k, v) for k, v in _raw_snapshot(lead).items())


def _insurance_type_fields(type_id, details="", *, allow_inactive_id=None):
    """Validate an optional lead insurance type against the managed Insurance options."""
    details = (details or "").strip()
    if type_id in (None, ""):
        if details:
            raise FieldValidationError(
                fields={
                    "insurance_type_details": [
                        "Choose an insurance type before entering custom details."
                    ]
                }
            )
        return None, ""
    try:
        option_id = int(type_id)
    except (TypeError, ValueError):
        raise FieldValidationError(
            fields={"insurance_type": ["Choose a valid insurance type."]}
        ) from None
    option = InsuranceOption.objects.filter(
        pk=option_id, kind=OptionKind.INSURANCE_TYPE
    ).first()
    if option is None or (not option.is_active and option.pk != allow_inactive_id):
        raise FieldValidationError(fields={"insurance_type": ["Choose an active insurance type."]})
    if len(details) > 200:
        raise FieldValidationError(
            fields={"insurance_type_details": ["At most 200 characters."]}
        )
    if option.requires_details and not details:
        raise FieldValidationError(
            fields={"insurance_type_details": ["Enter the custom insurance type."]}
        )
    return option.pk, details if option.requires_details else ""


def _check_email(val):
    if val and ("@" not in val or " " in val):
        raise FieldValidationError(fields={"email": ["Enter a valid email address."]})


def _norm(raw):
    try:
        return normalize_phone(raw)
    except PhoneError as exc:
        raise FieldValidationError(fields={"phone": [str(exc)]}) from None


@transaction.atomic
def create_lead(*, actor, data: dict, override_reason: str | None = None) -> Lead:
    if not actor.has_perm(perms.CREATE_LEAD):
        raise NotAllowed()
    name = _clean_text(data, "name", 150, required=True)
    phone_raw = _clean_text(data, "phone", 32, required=True)
    email = _clean_text(data, "email", 254)
    _check_email(email)
    city = _clean_text(data, "city", 100)
    # Dec 2026: Organization Name is mandatory for EVERY new lead, whichever route creates it
    # (API, CSV import, HR IAP rotation, any internal caller). Historical leads are never touched.
    organization = _clean_text(data, "organization_name", 150, required=True)
    product = _clean_text(data, "product_interest", 100)
    insurance_type_id, insurance_type_details = _insurance_type_fields(
        data.get("insurance_type"), data.get("insurance_type_details", "")
    )
    remarks = (data.get("marketing_remarks") or "").strip()
    source = data.get("source")
    if source not in [s.value for s in PUBLIC_LEAD_SOURCES]:  # never the internal-entry value
        raise FieldValidationError(fields={"source": ["Choose a valid source."]})
    source_detail = _clean_text(data, "source_detail", 200)
    campaign = _clean_text(data, "campaign", 120)
    received_at = _aware(data.get("received_at"), "received_at")
    if received_at is not None and received_at > timezone.now() + CALL_CLOCK_SKEW:
        raise FieldValidationError(fields={"received_at": ["Cannot be in the future."]})
    key = _norm(phone_raw)

    _lock_phone(key)
    dups = duplicates_of(key)
    override = None
    if dups:
        if not (override_reason or "").strip():
            raise DuplicatePhoneFound(fields={"duplicates": duplicate_payload(dups)})
        if not actor.has_perm(perms.OVERRIDE_DUPLICATE):
            raise NotAllowed()
        override = _reason(override_reason, "override_reason")

    lead = _record_lead(
        actor=actor,
        fields={
            "name": name,
            "phone_raw": phone_raw,
            "phone_normalized": key,
            "email": email,
            "city": city,
            "organization_name": organization,
            "product_interest": product,
            "insurance_type_id": insurance_type_id,
            "insurance_type_details": insurance_type_details,
            "marketing_remarks": remarks,
            "received_at": received_at,
        },
        source_code=source,
        source_detail=source_detail,
        campaign=campaign,
    )
    if override:
        _event(
            lead,
            actions.EV_DUPLICATE_OVERRIDE,
            actor,
            reason=override,
            changes={"matching_leads": [d.ref for d in dups]},
        )
    _audit_created(actor, lead, duplicate_override=bool(override))
    return lead


def _record_lead(
    *, actor, fields: dict, source_code: str, source_detail: str = "", campaign: str = ""
) -> Lead:
    """The write half of a creation: lead, write-once original source and the created event.
    It checks NOTHING - the caller authorises, validates and does the duplicate checks, inside
    its own transaction (create_lead; the RM Add Client intake)."""
    lead = Lead.objects.create(created_by=actor, **fields)
    LeadOriginalSource.objects.create(
        lead=lead, source_code=source_code, source_detail=source_detail, campaign=campaign
    )
    _event(lead, actions.EV_CREATED, actor, changes=_snapshot(lead))
    return lead


def _audit_created(actor, lead, *, duplicate_override: bool):
    audit.record(
        action=actions.AUDIT_LEAD_CREATED,
        entity_type="lead",
        entity_id=lead.pk,
        new=_snapshot(lead),
        actor=actor,
        extra={"duplicate_override": duplicate_override},
    )


def _locked(lead_id):
    try:
        return Lead.objects.select_for_update().get(pk=lead_id)
    except Lead.DoesNotExist:
        raise LeadNotFound() from None


def _marketing_locked(actor, lead_id):
    """_locked for Marketing / Admin writes: an internal-entry lead the actor may not see is
    answered exactly like a missing one, BEFORE any stage or version check."""
    lead = _locked(lead_id)
    if internal.hidden_from(actor, lead.pk):
        raise LeadNotFound()
    return lead


def _guard(lead, version):
    if lead.stage in TERMINAL_STAGES:
        raise LeadTerminal()
    if version != lead.version:
        raise VersionConflict()


@transaction.atomic
def update_lead_details(
    *,
    actor,
    lead_id: int,
    data: dict,
    version: int,
    reason: str,
    override_reason: str | None = None,
) -> Lead:
    if not actor.has_perm(perms.EDIT_LEAD_DETAILS):
        raise NotAllowed()
    if any(k in data for k in ("source", "source_detail", "original_source")):
        raise FieldValidationError(fields={"source": ["The original source cannot be edited."]})
    unknown = [k for k in data if k not in EDITABLE]
    if unknown:
        raise FieldValidationError(fields={k: ["This field cannot be edited."] for k in unknown})
    reason = _reason(reason)
    lead = _marketing_locked(actor, lead_id)
    _guard(lead, version)

    old = _raw_snapshot(lead)
    old_org = lead.organization_name
    if "name" in data:
        lead.name = _clean_text(data, "name", 150, required=True)
    if "organization_name" in data:
        lead.organization_name = _clean_text(data, "organization_name", 150, required=True)
    if "email" in data:
        lead.email = _clean_text(data, "email", 254)
        _check_email(lead.email)
    if "city" in data:
        lead.city = _clean_text(data, "city", 100)
    if "product_interest" in data:
        lead.product_interest = _clean_text(data, "product_interest", 100)
    if "insurance_type" in data or "insurance_type_details" in data:
        raw_type = data.get("insurance_type", lead.insurance_type_id)
        type_changed = "insurance_type" in data and raw_type != lead.insurance_type_id
        raw_details = data.get(
            "insurance_type_details",
            "" if type_changed or raw_type is None else lead.insurance_type_details,
        )
        type_id, details = _insurance_type_fields(
            raw_type, raw_details, allow_inactive_id=lead.insurance_type_id
        )
        lead.insurance_type_id = type_id
        lead.insurance_type_details = details
    if "marketing_remarks" in data:
        lead.marketing_remarks = (data.get("marketing_remarks") or "").strip()
    override = None
    if "phone" in data:
        raw = _clean_text(data, "phone", 32, required=True)
        key = _norm(raw)
        if key != lead.phone_normalized:
            _lock_phone(key)
            dups = duplicates_of(key, exclude_id=lead.pk)
            if dups:
                if not (override_reason or "").strip():
                    raise DuplicatePhoneFound(fields={"duplicates": duplicate_payload(dups)})
                if not actor.has_perm(perms.OVERRIDE_DUPLICATE):
                    raise NotAllowed()
                override = (_reason(override_reason, "override_reason"), dups)
        lead.phone_raw, lead.phone_normalized = raw, key

    new = _raw_snapshot(lead)
    changed = {
        _masked(k, None)[0]: {"old": _masked(k, old[k])[1], "new": _masked(k, new[k])[1]}
        for k in new
        if old[k] != new[k]
    }
    if old_org != lead.organization_name:
        changed["organization_name"] = {"old": old_org, "new": lead.organization_name}
    if not changed:
        raise FieldValidationError(fields={"non_field_errors": ["Nothing was changed."]})
    lead.version += 1
    lead.save()
    _event(lead, actions.EV_DETAILS_EDITED, actor, reason=reason, changes=changed)
    if override:
        _event(
            lead,
            actions.EV_DUPLICATE_OVERRIDE,
            actor,
            reason=override[0],
            changes={"matching_leads": [d.ref for d in override[1]]},
        )
    audit.record(
        action=actions.AUDIT_LEAD_UPDATED,
        entity_type="lead",
        entity_id=lead.pk,
        old={k: v["old"] for k, v in changed.items()},
        new={k: v["new"] for k, v in changed.items()},
        actor=actor,
        extra={"reason": reason},
    )
    return lead


@transaction.atomic
def assign_lead(*, actor, lead_id: int, rm_id: int, version: int, reason: str = "") -> Lead:
    if not actor.has_perm(perms.ASSIGN_LEAD):
        raise NotAllowed()
    lead = _marketing_locked(actor, lead_id)
    _guard(lead, version)
    try:
        rm = Employee.objects.select_related("user").get(pk=rm_id)
    except Employee.DoesNotExist:
        raise FieldValidationError(fields={"rm": ["Choose a Relationship Manager."]}) from None
    if not (
        rm.is_active and rm.user_id and rm.user.is_active and rm.user.has_perm(perms.WORK_OWN_LEADS)
    ):
        raise FieldValidationError(fields={"rm": ["This person cannot be assigned leads."]})
    reassigning = lead.assigned_rm_id is not None
    if reassigning:
        if lead.assigned_rm_id == rm.pk:
            raise FieldValidationError(
                fields={"rm": ["The lead is already assigned to this person."]}
            )
        reason = _reason(reason)
    _record_assignment(actor=actor, lead=lead, rm=rm, reason=reason, reassigning=reassigning)
    return lead


def _record_assignment(*, actor, lead, rm, reason: str, reassigning: bool) -> LeadAssignment:
    """The write half of an assignment: history row, lead row, event and audit. It checks NO
    permission or eligibility - the caller does (assign_lead; the RM Add Client intake, for the
    acting RM only), inside its own transaction and with the lead row locked or just created."""
    previous = lead.assigned_rm_id
    now = timezone.now()
    LeadAssignment.objects.filter(lead=lead, ended_at__isnull=True).update(ended_at=now)
    assignment = LeadAssignment.objects.create(
        lead=lead, rm=rm, assigned_by=actor, reason=reason or ""
    )
    lead.assigned_rm, lead.assigned_at, lead.stage = rm, now, LeadStage.ASSIGNED
    lead.version += 1
    lead.save()
    action = actions.EV_REASSIGNED if reassigning else actions.EV_ASSIGNED
    _event(
        lead,
        action,
        actor,
        reason=reason or "",
        changes={"assigned_rm": {"old": previous, "new": rm.pk}},
    )
    audit.record(
        action=actions.AUDIT_LEAD_REASSIGNED if reassigning else actions.AUDIT_LEAD_ASSIGNED,
        entity_type="lead",
        entity_id=lead.pk,
        old={"assigned_rm": previous},
        new={"assigned_rm": rm.pk},
        actor=actor,
        extra={"reason": reason or ""},
    )
    return assignment


def record_internal_entry(
    *, actor, rm, name: str, phone_raw: str, phone_key: str, email: str, city: str
):
    """RM Add Client ONLY (apps.clients.intake): create the internal-entry lead and assign it to
    the acting RM, with the normal events, history and audit. Not reachable through any Lead
    API. The caller has authorised the actor, validated the values, run its own duplicate checks
    under the phone lock, and holds one transaction in which it also converts the lead; the
    database (clients 0009) refuses the commit otherwise. Returns (lead, assignment)."""
    lead = _record_lead(
        actor=actor,
        fields={
            "name": name,
            "phone_raw": phone_raw,
            "phone_normalized": phone_key,
            "email": email,
            "city": city,
        },
        source_code=LeadSource.RM_INTERNAL_ENTRY,
    )
    _audit_created(actor, lead, duplicate_override=False)
    assignment = _record_assignment(actor=actor, lead=lead, rm=rm, reason="", reassigning=False)
    return lead, assignment


def _require_current_rm(actor, lead):
    """The caller must be the active employee this lead is assigned to right now."""
    employee = getattr(actor, "employee", None)
    if employee is None or not employee.is_active:
        raise NotAllowed()
    if lead.assigned_rm_id != employee.pk:
        # Never reveal another RM's lead. Someone who handled it before and lost it in the
        # meantime (a reassignment racing this request) gets a 409; anyone else gets the 404.
        if LeadAssignment.objects.filter(lead=lead, rm=employee).exists():
            raise VersionConflict()
        raise LeadNotFound()


MAX_CALL_NOTES = 2000
CALL_CLOCK_SKEW = timedelta(minutes=2)  # tolerance for a slightly fast client clock
MAX_FOLLOWUP_AHEAD = timedelta(days=366)


def _aware(value, field):
    if value is not None and (value.tzinfo is None or value.utcoffset() is None):
        raise FieldValidationError(fields={field: ["Give a date and time with its time zone."]})
    return value


@transaction.atomic
def log_call(
    *, actor, lead_id: int, outcome: str, notes: str = "", called_at=None, next_followup_at=None
) -> LeadCall:
    """The RM currently handling the lead records a call (S4). Append-only; the actor and the
    logging time are taken from the server, never from the request. Does not change the lead
    row or its version, and creates no task, SLA or KRA row."""
    if not actor.has_perm(perms.WORK_OWN_LEADS):
        raise NotAllowed()
    if outcome not in CallOutcome.values:
        raise FieldValidationError(fields={"outcome": ["Choose a valid call outcome."]})
    notes = (notes or "").strip()
    if len(notes) > MAX_CALL_NOTES:
        raise FieldValidationError(fields={"notes": [f"At most {MAX_CALL_NOTES} characters."]})
    called_at = _aware(called_at, "called_at")
    next_followup_at = _aware(next_followup_at, "next_followup_at")

    lead = _locked(lead_id)  # row lock: serialises with assign / reassign
    _require_current_rm(actor, lead)
    if lead.stage in TERMINAL_STAGES:
        raise LeadTerminal()
    if lead.stage != LeadStage.ASSIGNED:  # pragma: no cover - guarded by the check constraint
        raise LeadNotFound()

    now = timezone.now()
    called_at = called_at or now
    if called_at > now + CALL_CLOCK_SKEW:
        raise FieldValidationError(fields={"called_at": ["The call time cannot be in the future."]})
    if called_at < lead.created_at:
        raise FieldValidationError(
            fields={"called_at": ["The call time cannot be before the lead was created."]}
        )
    assignment_start = (
        LeadAssignment.objects.filter(lead=lead, ended_at__isnull=True)
        .values_list("assigned_at", flat=True)
        .first()
    )
    if assignment_start is not None and called_at < assignment_start:
        # Security fix L-4: a call is never dated before the current assignment (KPI timing uses
        # the server's logged_at in any case).
        raise FieldValidationError(
            fields={"called_at": ["The call time cannot be before the lead was assigned to you."]}
        )
    if called_at < now - MAX_CALL_BACKDATE:
        raise FieldValidationError(
            fields={
                "called_at": [
                    f"A call can be logged at most {MAX_CALL_BACKDATE.days * 24} hours after it "
                    "happened."
                ]
            }
        )
    if next_followup_at is not None:
        if next_followup_at <= now:
            raise FieldValidationError(
                fields={"next_followup_at": ["The next follow-up must be in the future."]}
            )
        if next_followup_at > now + MAX_FOLLOWUP_AHEAD:
            raise FieldValidationError(
                fields={"next_followup_at": ["The next follow-up is too far ahead."]}
            )
    assignment = LeadAssignment.objects.get(lead=lead, ended_at__isnull=True)
    call = LeadCall.objects.create(
        lead=lead,
        assignment=assignment,
        logged_by=actor,
        called_at=called_at,
        outcome=outcome,
        notes=notes,
        next_followup_at=next_followup_at,
    )
    audit.record(
        action=actions.AUDIT_LEAD_CALL_LOGGED,
        entity_type="lead",
        entity_id=lead.pk,
        new={
            "call": call.pk,
            "outcome": outcome,
            "next_followup_at": next_followup_at.isoformat() if next_followup_at else None,
        },
        actor=actor,
    )
    return call


MIN_VOID_REASON = 10
MAX_VOID_REASON = 1000


def _kra_month_locked(employee, when) -> bool:
    """True when the employee's KRA month containing `when` (IST) is under review or finalized."""
    from apps.core.timeutils import to_ist
    from apps.performance.models import MonthlyPerformance, PerformanceStatus

    day = to_ist(when).date()
    return MonthlyPerformance.objects.filter(
        employee=employee,
        year=day.year,
        month=day.month,
        status__in=(PerformanceStatus.UNDER_REVIEW, PerformanceStatus.FINALIZED),
    ).exists()


@transaction.atomic
def void_duplicate_call(
    *, actor, lead_id: int, call_id: int, duplicate_of_id: int, reason: str
) -> LeadCallCorrection:
    """Item I (approved 23 Oct): the RM who logged a call marks it as a duplicate of an earlier
    call of the same lead that they also logged. Nothing is deleted or changed: an append-only
    correction row records the original call, the duplicate, the actor, the time and the reason.
    Only the logger may void their own call (no one may void another employee's call), only while
    the lead is assigned to them, and never in a KRA month under review or finalized."""
    if not actor.has_perm(perms.WORK_OWN_LEADS):
        raise NotAllowed()
    reason = (reason or "").strip()
    if len(reason) < MIN_VOID_REASON:
        raise FieldValidationError(
            fields={"reason": [f"Explain the correction (at least {MIN_VOID_REASON} characters)."]}
        )
    if len(reason) > MAX_VOID_REASON:
        raise FieldValidationError(fields={"reason": [f"At most {MAX_VOID_REASON} characters."]})
    lead = _locked(lead_id)  # row lock: serialises with logging and reassignment
    _require_current_rm(actor, lead)
    call = LeadCall.objects.filter(pk=call_id, lead=lead).select_related("assignment").first()
    if call is None:
        raise LeadNotFound()
    if call.logged_by_id != actor.pk:
        raise NotAllowed("You can only correct calls you logged yourself.")
    if LeadCallCorrection.objects.filter(call=call).exists():
        raise CallAlreadyVoided()
    original = LeadCall.objects.filter(pk=duplicate_of_id, lead=lead).first()
    if (
        original is None
        or original.pk == call.pk
        or original.logged_by_id != actor.pk
        or original.logged_at > call.logged_at
        or LeadCallCorrection.objects.filter(call=original).exists()
    ):
        raise FieldValidationError(
            fields={
                "duplicate_of": ["Choose an earlier, not voided call of this lead that you logged."]
            }
        )
    employee = actor.employee
    if _kra_month_locked(employee, call.logged_at):
        raise CallMonthLocked()
    correction = LeadCallCorrection.objects.create(
        call=call, duplicate_of=original, reason=reason, corrected_by=actor
    )
    _event(
        lead,
        actions.EV_CALL_VOIDED,
        actor,
        reason=reason,
        changes={"call": call.pk, "duplicate_of": original.pk},
    )
    audit.record(
        action=actions.AUDIT_LEAD_CALL_VOIDED,
        entity_type="lead",
        entity_id=lead.pk,
        new={"call": call.pk, "duplicate_of": original.pk, "reason": reason},
        actor=actor,
    )
    return correction


MAX_CLOSURE_TEXT = 1000
MAX_CALL_BACKDATE = timedelta(hours=24)  # L-4: how late a call may be logged


def _closure_text(value, field):
    text = _reason(value, field)
    if len(text) > MAX_CLOSURE_TEXT:
        raise FieldValidationError(fields={field: [f"At most {MAX_CLOSURE_TEXT} characters."]})
    return text


@transaction.atomic
def request_closure(
    *,
    actor,
    lead_id: int,
    reason: str,
    evidence_kind: str = "",
    evidence_ref: str = "",
    denied_at=None,
) -> LeadClosureRequest:
    """The RM currently handling the lead asks Marketing to close it as Not Interested (S6).
    The lead stays ASSIGNED; nothing is closed here. One pending request per lead."""
    if not actor.has_perm(perms.WORK_OWN_LEADS):
        raise NotAllowed()
    reason = _closure_text(reason, "reason")
    # RM policy v3 s11: a lead may be closed as denied only on a recorded denial - the date,
    # the reason and the call recording or message.
    if evidence_kind not in DenialEvidenceKind.values:
        raise FieldValidationError(
            fields={
                "evidence_kind": [
                    "Choose how the client's denial is recorded (call recording, message or other)."
                ]
            }
        )
    evidence_ref = (evidence_ref or "").strip()
    if not evidence_ref:
        raise FieldValidationError(
            fields={"evidence_ref": ["Give the recording or message reference of the denial."]}
        )
    if len(evidence_ref) > 300:
        raise FieldValidationError(fields={"evidence_ref": ["At most 300 characters."]})
    denied_at = _aware(denied_at, "denied_at") or timezone.now()
    if denied_at > timezone.now() + CALL_CLOCK_SKEW:
        raise FieldValidationError(fields={"denied_at": ["Cannot be in the future."]})
    lead = _locked(lead_id)
    _require_current_rm(actor, lead)
    if lead.stage in TERMINAL_STAGES:
        raise LeadTerminal()
    if lead.stage != LeadStage.ASSIGNED:  # pragma: no cover - guarded by the check constraint
        raise LeadNotFound()
    if LeadClosureRequest.objects.filter(lead=lead, status=ClosureStatus.PENDING).exists():
        raise ClosureAlreadyPending()
    req = LeadClosureRequest.objects.create(
        lead=lead,
        reason=reason,
        requested_by=actor,
        denied_at=denied_at,
        evidence_kind=evidence_kind,
        evidence_ref=evidence_ref,
    )
    from apps.crm import pipeline as _pipeline

    _pipeline.on_closure_requested(lead, actor)
    _event(
        lead,
        actions.EV_CLOSURE_REQUESTED,
        actor,
        reason=reason,
        changes={"request": req.pk, "status": {"old": None, "new": ClosureStatus.PENDING}},
    )
    audit.record(
        action=actions.AUDIT_LEAD_CLOSURE_REQUESTED,
        entity_type="lead",
        entity_id=lead.pk,
        new={"request": req.pk, "status": ClosureStatus.PENDING},
        actor=actor,
    )
    return req


@transaction.atomic
def decide_closure(*, actor, lead_id: int, decision: str, version: int, note: str = "") -> Lead:
    """Marketing (leads.decide_closure) approves or rejects the pending request (S6).
    APPROVE -> lead CLOSED (terminal, never reopened). REJECT -> mandatory note, lead stays
    ASSIGNED. Locks the lead, checks its version and that the request is still pending."""
    if not actor.has_perm(perms.DECIDE_CLOSURE):
        raise NotAllowed()
    if decision not in ("APPROVE", "REJECT"):
        raise FieldValidationError(fields={"decision": ["Choose APPROVE or REJECT."]})
    note = _closure_text(note, "note") if decision == "REJECT" else (note or "").strip()
    if len(note) > MAX_CLOSURE_TEXT:
        raise FieldValidationError(fields={"note": [f"At most {MAX_CLOSURE_TEXT} characters."]})
    lead = _marketing_locked(actor, lead_id)
    _guard(lead, version)
    req = (
        LeadClosureRequest.objects.select_for_update()
        .filter(lead=lead, status=ClosureStatus.PENDING)
        .first()
    )
    if req is None:
        raise ClosureNotPending()
    now = timezone.now()
    approve = decision == "APPROVE"
    req.status = ClosureStatus.APPROVED if approve else ClosureStatus.REJECTED
    req.decided_by, req.decided_at, req.decision_note = actor, now, note
    req.save(update_fields=["status", "decided_by", "decided_at", "decision_note"])
    if approve:
        old_stage = lead.stage
        lead.stage = LeadStage.CLOSED
        lead.do_not_contact = True  # the client's recorded denial (policy s11)
        lead.version += 1
        lead.save()
        from apps.crm import pipeline as _pipeline

        _pipeline.on_lead_closed(lead, actor)
        _event(
            lead,
            actions.EV_CLOSURE_APPROVED,
            actor,
            reason=note,
            changes={"request": req.pk, "stage": {"old": old_stage, "new": LeadStage.CLOSED}},
        )
        audit.record(
            action=actions.AUDIT_LEAD_CLOSURE_APPROVED,
            entity_type="lead",
            entity_id=lead.pk,
            old={"stage": old_stage},
            new={"stage": LeadStage.CLOSED, "request": req.pk},
            actor=actor,
        )
    else:
        from apps.crm import pipeline as _pipeline

        _pipeline.on_closure_rejected(lead, actor, note)
        _event(
            lead,
            actions.EV_CLOSURE_REJECTED,
            actor,
            reason=note,
            changes={
                "request": req.pk,
                "status": {"old": ClosureStatus.PENDING, "new": ClosureStatus.REJECTED},
            },
        )
        audit.record(
            action=actions.AUDIT_LEAD_CLOSURE_REJECTED,
            entity_type="lead",
            entity_id=lead.pk,
            new={"request": req.pk, "status": ClosureStatus.REJECTED},
            actor=actor,
        )
    return lead


def cancel_pending_closure(*, actor, lead, note: str):
    """Stage C: the lead is being converted to a client in the caller's transaction (the lead
    row is already locked). A PENDING closure request becomes CANCELLED - never REJECTED - with
    the decision fields set; history stays. Returns the request, or None."""
    req = (
        LeadClosureRequest.objects.select_for_update()
        .filter(lead=lead, status=ClosureStatus.PENDING)
        .first()
    )
    if req is None:
        return None
    req.status = ClosureStatus.CANCELLED
    req.decided_by, req.decided_at, req.decision_note = actor, timezone.now(), note[:1000]
    req.save(update_fields=["status", "decided_by", "decided_at", "decision_note"])
    _event(
        lead,
        actions.EV_CLOSURE_CANCELLED,
        actor,
        reason=note,
        changes={
            "request": req.pk,
            "status": {"old": ClosureStatus.PENDING, "new": ClosureStatus.CANCELLED},
        },
    )
    audit.record(
        action=actions.AUDIT_LEAD_CLOSURE_CANCELLED,
        entity_type="lead",
        entity_id=lead.pk,
        new={"request": req.pk, "status": ClosureStatus.CANCELLED},
        actor=actor,
    )
    return req


def mark_converted(*, actor, lead, client_code: str):
    """Stage C: the caller (apps.clients.conversion) holds the lead row lock and has checked the
    assignment and version. The lead becomes CONVERTED (terminal; the existing trigger forbids
    leaving it). The client details are NOT copied into lead history (masking, C-1)."""
    old_stage = lead.stage
    lead.stage = LeadStage.CONVERTED
    lead.version += 1
    lead.save(update_fields=["stage", "version", "updated_at"])
    _event(
        lead,
        actions.EV_CONVERTED,
        actor,
        changes={"stage": {"old": old_stage, "new": LeadStage.CONVERTED}, "client": client_code},
    )
    audit.record(
        action=actions.AUDIT_LEAD_CONVERTED,
        entity_type="lead",
        entity_id=lead.pk,
        old={"stage": old_stage},
        new={"stage": LeadStage.CONVERTED, "client": client_code},
        actor=actor,
    )
    return lead
