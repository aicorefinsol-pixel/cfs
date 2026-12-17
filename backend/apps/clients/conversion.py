"""Lead -> client conversion (Stage B 1.1/1.2, D-18, D-19).

One atomic transaction. Lock order (deadlock-safe, matches update_lead_details):
lead row -> advisory locks on the mobile and PAN keys (sorted) -> Client ID counter row.
Any failure rolls back everything, including the counter, so no Client ID is lost or reused.
"""

import hashlib
import hmac
import re
import zlib

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.core.errors import FieldValidationError
from apps.core.masking import mask_email, mask_mobile, mask_pan
from apps.leads import internal as lead_internal
from apps.leads import perms as lead_perms
from apps.leads import services as lead_services
from apps.leads.models import Lead, LeadStage
from apps.leads.phone import PhoneError, normalize_phone

from . import confidentiality, field_history, perms
from .errors import (
    ClientNotAllowed,
    ClientNotFound,
    DuplicateClientMobile,
    DuplicateClientPan,
    LeadChanged,
)
from .models import (
    ChoiceKind,
    Client,
    ClientAssignment,
    ClientChoice,
    ClientConversion,
    ClientEvent,
    ClientIdCounter,
    MobileDuplicateOverride,
)

LOCK_NAMESPACE = 7102  # leads use 7101
PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
OVERRIDE_REASON_MIN = 5


def normalize_pan(raw) -> str | None:
    pan = re.sub(r"\s+", "", raw or "").upper()
    if not pan:
        return None
    if not PAN_RE.match(pan):
        raise FieldValidationError(
            fields={"pan": ["Enter a valid PAN (5 letters, 4 digits, 1 letter, e.g. ABCDE1234F)."]}
        )
    return pan


def normalize_mobile(raw, field="mobile") -> str:
    try:
        return normalize_phone(raw)
    except PhoneError as exc:
        raise FieldValidationError(fields={field: [str(exc)]}) from None


def mobile_fingerprint(key: str) -> str:
    return hmac.new(
        settings.SECRET_KEY.encode(), f"client-mobile:{key}".encode(), hashlib.sha256
    ).hexdigest()


def _lock(keys):
    with connection.cursor() as cur:
        for key in sorted(set(keys)):
            cur.execute(
                "SELECT pg_advisory_xact_lock(%s, %s)",
                [LOCK_NAMESPACE, zlib.crc32(key.encode()) - 2**31],
            )


def _text(data, key, max_len, required=False, label=None):
    val = (data.get(key) or "").strip()
    if required and not val:
        raise FieldValidationError(fields={key: [f"{label or 'This field'} is required."]})
    if len(val) > max_len:
        raise FieldValidationError(fields={key: [f"At most {max_len} characters."]})
    return val


def _email(value):
    if value:
        from django.core.exceptions import ValidationError
        from django.core.validators import validate_email

        try:
            validate_email(value)
        except ValidationError:
            raise FieldValidationError(fields={"email": ["Enter a valid email address."]}) from None
    return value


def choice(kind, code, field):
    if not code:
        return None
    item = ClientChoice.objects.filter(kind=kind, code=code, is_active=True).first()
    if item is None:
        raise FieldValidationError(fields={field: ["Choose a valid option."]})
    return item


def _own_assigned_lead(actor, lead_id, lock=False):
    employee = getattr(actor, "employee", None)
    if employee is None or not actor.has_perm(lead_perms.WORK_OWN_LEADS):
        raise ClientNotAllowed()
    qs = Lead.objects.select_for_update() if lock else Lead.objects
    lead = qs.filter(pk=lead_id, assigned_rm=employee, stage=LeadStage.ASSIGNED).first()
    if lead is None:
        raise ClientNotFound()  # identical for missing, not-yours, converted and closed
    return lead, employee


def prefill(*, actor, lead_id) -> dict:
    lead, _ = _own_assigned_lead(actor, lead_id)
    return {
        "lead": lead.pk,
        "lead_ref": lead.ref,
        "version": lead.version,
        "name": lead.name,
        "mobile": lead.phone_raw,
        "email": lead.email,
        "city": lead.city,
    }


def _next_client_code() -> str:
    counter = ClientIdCounter.objects.select_for_update().filter(pk=1).first()
    if counter is None:
        counter = ClientIdCounter.objects.create(pk=1, last_number=0)
        counter = ClientIdCounter.objects.select_for_update().get(pk=1)
    counter.last_number += 1
    counter.save(update_fields=["last_number"])
    return f"CFS-{counter.last_number:05d}"


def _usable_override(lead, key):
    return (
        MobileDuplicateOverride.objects.select_for_update()
        .filter(lead=lead, mobile_fingerprint=mobile_fingerprint(key), consumed_at__isnull=True)
        .order_by("id")
        .first()
    )


def convert(*, actor, lead_id: int, version: int, data: dict) -> Client:
    # Conversion always checks the mobile (and PAN) against every client: a Digital Marketing
    # holder is refused first, whatever the lead or the values.
    confidentiality.require_unrestricted(actor)
    with transaction.atomic():
        lead, employee = _own_assigned_lead(actor, lead_id, lock=True)
        if lead.version != version:
            raise LeadChanged()
        name = _text(data, "name", 150, required=True, label="Client name")
        mobile_raw = _text(data, "mobile", 32, required=True, label="Mobile")
        submitted_key = normalize_mobile(mobile_raw)
        email = _email(_text(data, "email", 254))
        city = _text(data, "city", 100)
        pan = normalize_pan(data.get("pan"))
        client_type = choice(ChoiceKind.CLIENT_TYPE, data.get("client_type"), "client_type")
        potential = choice(ChoiceKind.POTENTIAL, data.get("potential"), "potential")
        remark = (data.get("remark") or "").strip()[:2000]

        saved_key = lead.phone_normalized  # read AFTER the lead lock (D-19)
        keys = {submitted_key, saved_key}
        _lock([f"m:{k}" for k in keys] + ([f"p:{pan}"] if pan else []))

        if pan and Client.objects.filter(pan=pan).exists():
            raise DuplicateClientPan()  # never overridable
        overrides = []
        for key in sorted(keys):
            if Client.objects.filter(mobile_normalized=key).exists():
                ov = _usable_override(lead, key)
                if ov is None:
                    raise DuplicateClientMobile()
                overrides.append((key, ov))

        now = timezone.now()
        code = _next_client_code()
        client = Client.objects.create(
            client_code=code,
            name=name,
            mobile_raw=mobile_raw,
            mobile_normalized=submitted_key,
            mobile_override=any(k == submitted_key for k, _ in overrides),
            email=email,
            pan=pan,
            city=city,
            client_type=client_type,
            potential=potential,
            source_lead=lead,
            assigned_rm=employee,
            onboarded_at=now,
            created_by=actor,
        )
        ClientAssignment.objects.create(
            client=client, rm=employee, assigned_by=actor, reason="Converted from lead"
        )
        field_history.record_initial(client, actor=actor)  # R16: presence only, same transaction
        for _, ov in overrides:
            MobileDuplicateOverride.objects.filter(pk=ov.pk).update(consumed_at=now)
        cancelled = lead_services.cancel_pending_closure(
            actor=actor, lead=lead, note=f"Cancelled: lead converted to client {code}"
        )
        lead_services.mark_converted(actor=actor, lead=lead, client_code=code)
        masked = {
            "name": name,
            "mobile": mask_mobile(submitted_key),
            "email": mask_email(email),
            "pan": mask_pan(pan),
            "city": city,
            "client_type": client_type.code if client_type else None,
            "potential": potential.code if potential else None,
        }
        primary = next((ov for k, ov in overrides if k == submitted_key), None) or (
            overrides[0][1] if overrides else None
        )
        ClientConversion.objects.create(
            lead=lead,
            client=client,
            converted_by=actor,
            assigned_rm_at_conversion=employee,
            converted_at=now,
            submitted_details=masked,
            remark=remark,
            override=primary,
            cancelled_closure_request=cancelled,
        )
        from apps.crm import pipeline as _pipeline

        _pipeline.link_converted_lead(lead, client, actor)
        ClientEvent.objects.create(
            client=client,
            action="client.converted",
            actor=actor,
            reason=remark,
            changes={**masked, "lead": lead.ref, "mobile_override": bool(overrides)},
        )
        audit.record(
            action="client.converted",
            entity_type="client",
            entity_id=client.pk,
            actor=actor,
            new={
                **masked,
                "client": code,
                "lead": lead.pk,
                "override_ids": [ov.pk for _, ov in overrides],
                "cancelled_closure_request": cancelled.pk if cancelled else None,
            },
        )
    return client


def approve_mobile_override(*, actor, lead_id: int, mobile: str, reason: str):
    """Admin: single-use approval for this lead and this exact number (D-18). Only meaningful
    when the number already belongs to a client; never for PAN, never for a duplicate LEAD."""
    if not actor.has_perm(perms.OVERRIDE_DUPLICATE_MOBILE):
        raise ClientNotAllowed()
    confidentiality.require_unrestricted(actor)  # it asks whether a client holds the number
    reason = (reason or "").strip()
    if len(reason) < OVERRIDE_REASON_MIN:
        raise FieldValidationError(
            fields={"reason": [f"Give a reason of at least {OVERRIDE_REASON_MIN} characters."]}
        )
    key = normalize_mobile(mobile)
    with transaction.atomic():
        lead = Lead.objects.select_for_update().filter(pk=lead_id).first()
        if lead is None or lead_internal.hidden_from(actor, lead.pk):
            raise ClientNotFound()
        if lead.stage != LeadStage.ASSIGNED:
            raise FieldValidationError(fields={"lead": ["Only an assigned lead can be converted."]})
        if not Client.objects.filter(mobile_normalized=key).exists():
            raise FieldValidationError(
                fields={"mobile": ["No client has this number; no override is needed."]}
            )
        ov = MobileDuplicateOverride.objects.create(
            lead=lead,
            mobile_fingerprint=mobile_fingerprint(key),
            masked_mobile=mask_mobile(key),
            reason=reason,
            approved_by=actor,
        )
        audit.record(
            action="client.mobile_override_approved",
            entity_type="lead",
            entity_id=lead.pk,
            actor=actor,
            new={"override": ov.pk, "mobile": ov.masked_mobile, "reason": reason},
        )
    return ov
