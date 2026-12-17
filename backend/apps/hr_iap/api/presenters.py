from django.utils import timezone

from .. import access, kra, services
from ..models import EventStatus


def _iso(v):
    return v.isoformat() if v is not None else None


def prospect_dict(x, detail=False):
    out = {
        "id": x.pk,
        "org_name": x.org_name,
        "org_type": x.org_type,
        "address": x.address,
        "location": x.location,
        "city": x.city,
        "contact_person": x.contact_person,
        "designation": x.designation,
        "mobile": x.mobile,
        "email": x.email,
        "staff_strength": x.staff_strength,
        "initial_remarks": x.initial_remarks,
        "status": x.status,
        "not_interested_reason": x.not_interested_reason,
        "next_followup_at": _iso(x.next_followup_at),
        "created_at": _iso(x.created_at),
        "version": x.version,
        "event_id": getattr(getattr(x, "event", None), "pk", None) if hasattr(x, "event") else None,
    }
    if detail:
        out["calls"] = [
            {
                "id": c.pk,
                "called_at": _iso(c.called_at),
                "outcome": c.outcome,
                "notes": c.notes,
                "next_followup_at": _iso(c.next_followup_at),
                "created_at": _iso(c.created_at),
            }
            for c in x.calls.all()
        ]
        out["followup_changes"] = [
            {
                "old_at": _iso(c.old_at),
                "new_at": _iso(c.new_at),
                "reason": c.reason,
                "changed_at": _iso(c.changed_at),
            }
            for c in x.followup_changes.all()
        ]
    return out


def schedule_dict(entry):
    e = entry.event
    return {
        "event_id": e.pk,
        "org_name": e.org_name,
        "title": e.title,
        "event_date": str(entry.event_date),
        "start_time": str(entry.start_time) if entry.start_time else None,
        "end_time": str(entry.end_time) if entry.end_time else None,
        "venue": e.venue,
        "hr_owner": e.hr_owner.full_name,
        "task_id": entry.task_id,
        "task_reference": entry.task.reference if entry.task_id else None,
        "changes": [
            {
                "old_date": str(c.old_date) if c.old_date else None,
                "new_date": str(c.new_date) if c.new_date else None,
                "reason": c.reason,
                "at": _iso(c.at),
            }
            for c in entry.changes.all()
        ],
    }


def event_dict(e, user, brief=False):
    eligible, credit, deadline = services.h05_facts(e)
    out = {
        "id": e.pk,
        "prospect_id": e.prospect_id,
        "org_name": e.org_name,
        "org_details": e.org_details,
        "contact_person": e.contact_person,
        "contact_mobile": e.contact_mobile,
        "contact_email": e.contact_email,
        "title": e.title,
        "expected_attendees": e.expected_attendees,
        "event_date": str(e.event_date) if e.event_date else None,
        "start_time": str(e.start_time) if e.start_time else None,
        "end_time": str(e.end_time) if e.end_time else None,
        "venue": e.venue,
        "mode": e.mode,
        "hr_owner": e.hr_owner.full_name,
        "status": e.status,
        "status_label": e.get_status_display(),
        "version": e.version,
        "min_attendees_applied": e.min_attendees_snapshot,
        "min_attendees_source": e.min_attendees_source,
        "min_attendees_plan_version_id": e.min_attendees_plan_version_id,
        "actual_date": str(e.actual_date) if e.actual_date else None,
        "actual_attendees": e.actual_attendees,
        "handed_over_at": _iso(e.handed_over_at),
        "h05_eligible": eligible if e.actual_date else None,
        "h05_credit": str(credit) if e.actual_date else None,
        "h05_deadline_at": _iso(deadline),
        "month_order": e.month_order,
        "revenue_share_reference": e.revenue_share_reference,
        "evidence_missing": (
            []
            if e.status not in (EventStatus.HELD, EventStatus.DATE_CONFIRMED)
            else [
                k
                for k in ("ATTENDANCE_SHEET", "LEAD_LIST")
                if not e.evidence.filter(kind=k).exists()
            ]
        )
        if e.status == EventStatus.HELD
        else [],
        "evidence_overdue": bool(
            e.status == EventStatus.HELD
            and e.actual_date
            and deadline
            and timezone.now() > deadline
        ),
    }
    if brief:
        return out
    if e.status == EventStatus.DATE_PENDING:
        # What the minimum would be if the date were confirmed today (informational only).
        pending = kra.effective_h05(timezone.now().date())
        out["min_attendees_preview"] = pending.min_attendees
    out["cancel_reason"] = e.cancel_reason
    out["session_notes"] = e.session_notes
    out["notes"] = e.notes
    out["transitions"] = [
        {
            "action": t.action,
            "from": t.from_status,
            "to": t.to_status,
            "reason": t.reason,
            "detail": t.detail,
            "at": _iso(t.at),
            "actor_id": t.actor_id,
        }
        for t in e.transitions.all()
    ]
    out["evidence"] = [
        {
            "id": r.pk,
            "kind": r.kind,
            "original_filename": r.original_filename,
            "size_bytes": r.size_bytes,
            "sha256": r.sha256,
            "uploaded_at": _iso(r.uploaded_at),
        }
        for r in e.evidence.all()
    ]
    entry = getattr(e, "schedule_entry", None) if hasattr(e, "schedule_entry") else None
    out["schedule"] = schedule_dict(entry) if entry is not None else None
    if e.handed_over_at is not None and (
        access.is_dm(user) or access.can_read_all(user) or access.is_hr(user)
    ):
        rows = list(e.participants.all())
        out["participants_summary"] = {
            "total": len(rows),
            "invalid": sum(1 for r in rows if r.row_error),
            "qualified": sum(1 for r in rows if r.qualified),
            "no_consent": sum(1 for r in rows if not r.row_error and r.consent is False),
        }
    return out
