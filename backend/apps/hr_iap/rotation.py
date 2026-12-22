"""DME Lead Rotation: preview and commit of one-by-one round-robin assignment of a handed-over
event's qualified participants to selected active RMs.

- RMs come only from leads.selectors.assignable_rms (the authoritative active-RM service).
- The cursor (last RM that received a lead) is persisted across events and locked during commit,
  so the next rotation continues after it. Selected RMs are ordered by employee id.
- Preview and commit use the same mapping function; the commit refuses (409) when the state
  changed since the preview (token mismatch).
- Leads are created/assigned through the existing services; an existing lead (same phone) is
  linked and never overwritten, and is assigned only when it is still UNASSIGNED. No-consent and
  non-ICP participants are never created as leads or assigned."""

import hashlib

from django.db import transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.core.errors import FieldValidationError
from apps.leads import perms as lead_perms
from apps.leads import selectors as lead_selectors
from apps.leads import services as lead_services
from apps.leads.errors import DuplicatePhoneFound
from apps.leads.models import Lead, LeadSource, LeadStage

from . import access
from .errors import HrIapConflict, HrIapNotAllowed, HrIapNotFound
from .models import (
    EventStatus,
    EventTransition,
    HrIapEvent,
    RotationAssignment,
    RotationBatch,
    RotationCursor,
)

ROTATABLE = (EventStatus.HANDED_OVER, EventStatus.ROTATION_PENDING)


def _require_dm(actor):
    if not (
        access.is_dm(actor)
        and actor.has_perm(lead_perms.CREATE_LEAD)
        and actor.has_perm(lead_perms.ASSIGN_LEAD)
    ):
        raise HrIapNotAllowed()


def _event(event_id, lock=False):
    qs = HrIapEvent.objects.select_for_update() if lock else HrIapEvent.objects
    try:
        return qs.get(
            pk=event_id, status__in=[*ROTATABLE, EventStatus.ASSIGNED, EventStatus.COMPLETED]
        )
    except HrIapEvent.DoesNotExist:
        raise HrIapNotFound() from None


def classify(participant, existing_by_phone):
    """Why a participant is or is not rotated."""
    if participant.row_error:
        return "INVALID"
    if participant.consent is not True:
        return "NO_CONSENT"
    if participant.icp_fit is not True:
        return "NOT_ICP"
    lead = existing_by_phone.get(participant.phone_normalized)
    if lead is None:
        return "NEW_LEAD"
    return (
        "EXISTING_UNASSIGNED"
        if lead.stage == LeadStage.UNASSIGNED and lead.assigned_rm_id is None
        else "EXISTING_KEPT"
    )


def _existing(participants):
    phones = {p.phone_normalized for p in participants if p.phone_normalized}
    out = {}
    for lead in Lead.objects.filter(phone_normalized__in=phones).order_by("id"):
        out.setdefault(lead.phone_normalized, lead)
    return out


def _valid_rms(rm_ids):
    if not rm_ids or len(set(rm_ids)) != len(rm_ids):
        raise FieldValidationError(
            fields={"rm_ids": ["Select at least one Relationship Manager, each only once."]}
        )
    available = {e.pk: e for e in lead_selectors.assignable_rms()}
    bad = [i for i in rm_ids if i not in available]
    if bad:
        raise FieldValidationError(
            fields={"rm_ids": ["Only active Relationship Managers can receive leads."]}
        )
    return [available[i] for i in sorted(rm_ids)]


def build_mapping(participants, existing, rms, cursor_rm_id):
    """The one mapping function. Returns [{participant, rm, kind, sequence}] for participants that
    receive an RM (NEW_LEAD and EXISTING_UNASSIGNED), continuing after the cursor RM."""
    ids = [e.pk for e in rms]
    start = 0
    if cursor_rm_id is not None:
        later = [i for i, pk in enumerate(ids) if pk > cursor_rm_id]
        start = later[0] if later else 0
    out, seq = [], 0
    for p in participants:
        kind = classify(p, existing)
        if kind in ("NEW_LEAD", "EXISTING_UNASSIGNED"):
            rm = rms[(start + seq) % len(rms)]
            seq += 1
            out.append({"participant": p, "rm": rm, "kind": kind, "sequence": seq})
    return out


def _token(event, rm_ids, cursor_rm_id, mapping):
    raw = f"{event.pk}|{sorted(rm_ids)}|{cursor_rm_id}|" + ",".join(
        f"{m['participant'].pk}:{m['rm'].pk}" for m in mapping
    )
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def accept_handover(*, actor, event_id):
    """DM confirms the register was received and validated: 'leads imported - rotation pending'."""
    _require_dm(actor)
    with transaction.atomic():
        event = _event(event_id, lock=True)
        if event.status == EventStatus.HANDED_OVER:
            event.status = EventStatus.ROTATION_PENDING
            event.version += 1
            event.save(update_fields=["status", "version", "updated_at"])
            EventTransition.objects.create(
                event=event,
                action="rotation_pending",
                from_status=EventStatus.HANDED_OVER,
                to_status=EventStatus.ROTATION_PENDING,
                actor=actor,
            )
    return event


def preview(*, actor, event_id, rm_ids):
    _require_dm(actor)
    event = _event(event_id)
    rms = _valid_rms(rm_ids)
    participants = list(event.participants.order_by("row_no"))
    existing = _existing(participants)
    cursor = RotationCursor.objects.filter(pk=1).first()
    cursor_rm_id = cursor.last_rm_id if cursor else None
    mapping = (
        build_mapping(participants, existing, rms, cursor_rm_id)
        if event.status in ROTATABLE
        else []
    )
    per_rm = {e.pk: 0 for e in rms}
    for m in mapping:
        per_rm[m["rm"].pk] += 1
    counts = {}
    for p in participants:
        k = classify(p, existing)
        counts[k] = counts.get(k, 0) + 1
    return {
        "event_id": event.pk,
        "status": event.status,
        "token": _token(event, rm_ids, cursor_rm_id, mapping),
        "counts": counts,
        "per_rm": [{"rm_id": e.pk, "rm_name": e.full_name, "count": per_rm[e.pk]} for e in rms],
        "sequence": [
            {
                "sequence": m["sequence"],
                "row_no": m["participant"].row_no,
                "name": m["participant"].name,
                "kind": m["kind"],
                "rm_id": m["rm"].pk,
                "rm_name": m["rm"].full_name,
            }
            for m in mapping
        ],
        "rows": [
            {
                "row_no": p.row_no,
                "name": p.name,
                "phone": p.phone_raw,
                "class": classify(p, existing),
                "error": p.row_error,
                "attended": p.attended,
                "icp_fit": p.icp_fit,
                "consent": p.consent,
            }
            for p in participants
        ],
    }


def commit(*, actor, event_id, rm_ids, token):
    _require_dm(actor)
    with transaction.atomic():
        event = _event(event_id, lock=True)
        batch = RotationBatch.objects.filter(event=event).first()
        if batch is not None:
            return result(event)  # idempotent retry: nothing is created or assigned twice
        if event.status not in ROTATABLE:
            raise HrIapConflict("This event is not ready for rotation.", code="bad_status")
        rms = _valid_rms(rm_ids)
        cursor = RotationCursor.objects.select_for_update().get_or_create(pk=1)[0]
        cursor = RotationCursor.objects.select_for_update().get(pk=1)
        participants = list(event.participants.select_for_update().order_by("row_no"))
        existing = _existing(participants)
        mapping = build_mapping(participants, existing, rms, cursor.last_rm_id)
        if token != _token(event, rm_ids, cursor.last_rm_id, mapping):
            raise HrIapConflict(
                "The rotation changed since the preview. Preview it again.", code="stale_preview"
            )
        batch = RotationBatch.objects.create(
            event=event,
            actor=actor,
            rm_ids=sorted(rm_ids),
            mapping=[
                {
                    "participant_id": m["participant"].pk,
                    "rm_id": m["rm"].pk,
                    "sequence": m["sequence"],
                }
                for m in mapping
            ],
        )
        now = timezone.now()
        # Link every qualified participant to a lead (create or link), assign the unassigned ones.
        by_pk = {m["participant"].pk: m for m in mapping}
        for p in participants:
            kind = classify(p, existing)
            if kind not in ("NEW_LEAD", "EXISTING_UNASSIGNED", "EXISTING_KEPT"):
                continue
            created = False
            lead = existing.get(p.phone_normalized)
            if lead is None:
                lead, created = _create_lead(actor, event, p)
                existing[p.phone_normalized] = lead
            p.lead, p.lead_was_created, p.linked_at = lead, created, now
            p.save(update_fields=["lead", "lead_was_created", "linked_at"])
            m = by_pk.get(p.pk)
            if m is not None:
                lead.refresh_from_db()
                if lead.stage == LeadStage.UNASSIGNED:
                    lead_services.assign_lead(
                        actor=actor,
                        lead_id=lead.pk,
                        rm_id=m["rm"].pk,
                        version=lead.version,
                        reason=f"HR IAP rotation: {event.org_name}",
                    )
                    RotationAssignment.objects.create(
                        batch=batch,
                        participant=p,
                        rm=m["rm"],
                        lead=lead,
                        sequence=m["sequence"],
                        created_new_lead=created,
                    )
        if mapping:
            cursor.last_rm_id = mapping[-1]["rm"].pk
            cursor.updated_at = now
            cursor.save(update_fields=["last_rm", "updated_at"])
        old = event.status
        event.status = EventStatus.ASSIGNED
        event.version += 1
        event.save(update_fields=["status", "version", "updated_at"])
        EventTransition.objects.create(
            event=event,
            action="rotation_committed",
            from_status=old,
            to_status=event.status,
            actor=actor,
            detail={"assigned": len(mapping), "rms": sorted(rm_ids)},
        )
        audit.record(
            action="hr_iap.rotation_committed",
            entity_type="hr_iap_event",
            entity_id=event.pk,
            actor=actor,
            new={"assigned": len(mapping), "rms": sorted(rm_ids)},
        )
    return result(event)


def _create_lead(actor, event, p):
    data = {
        "name": p.name,
        "phone": p.phone_raw,
        "email": p.email,
        "city": "",
        "organization_name": (event.org_name or "")[:150],
        "product_interest": "",
        "source": LeadSource.IAP,
        "source_detail": f"HR IAP: {event.org_name} ({event.actual_date:%d %b %Y})"[:200],
        "marketing_remarks": f"Attendee of HR IAP at {event.org_name}"
        + (f", {p.designation}" if p.designation else ""),
    }
    try:
        return lead_services.create_lead(actor=actor, data=data), True
    except DuplicatePhoneFound:  # created by someone else a moment ago: link, never overwrite
        return Lead.objects.filter(phone_normalized=p.phone_normalized).order_by(
            "id"
        ).first(), False


def complete(*, actor, event_id):
    if not (access.is_dm(actor) or access.is_hr(actor)):
        raise HrIapNotAllowed()
    with transaction.atomic():
        event = HrIapEvent.objects.select_for_update().filter(pk=event_id).first()
        if event is None or (access.is_hr(actor) and event.hr_owner.user_id != actor.pk):
            raise HrIapNotFound()
        if event.status == EventStatus.COMPLETED:
            return event
        if event.status != EventStatus.ASSIGNED:
            raise HrIapConflict("Complete the rotation first.", code="bad_status")
        event.status = EventStatus.COMPLETED
        event.version += 1
        event.save(update_fields=["status", "version", "updated_at"])
        EventTransition.objects.create(
            event=event,
            action="completed",
            from_status=EventStatus.ASSIGNED,
            to_status=EventStatus.COMPLETED,
            actor=actor,
        )
    return event


def result(event):
    batch = RotationBatch.objects.filter(event=event).first()
    rows = []
    if batch:
        for a in batch.assignments.select_related("rm", "participant", "lead"):
            rows.append(
                {
                    "sequence": a.sequence,
                    "participant": a.participant.name,
                    "rm_id": a.rm_id,
                    "rm_name": a.rm.full_name,
                    "lead_id": a.lead_id,
                    "created_new_lead": a.created_new_lead,
                }
            )
    per_rm = {}
    for r in rows:
        per_rm[r["rm_name"]] = per_rm.get(r["rm_name"], 0) + 1
    return {
        "event_id": event.pk,
        "status": event.status,
        "committed": batch is not None,
        "assigned": len(rows),
        "per_rm": per_rm,
        "rows": rows,
    }
