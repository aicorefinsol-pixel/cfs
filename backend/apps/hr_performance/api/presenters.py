"""Turn model rows into the plain dicts the serializers describe."""

from .. import access, services
from ..models import RevisionState


def _name(user) -> str:
    if user is None:
        return ""
    return user.get_full_name() or user.get_username()


def entry_dict(e):
    return {
        "id": e.pk,
        "held_on": e.held_on,
        "title": e.title,
        "attendees": e.attendees,
        "qualified_leads": e.qualified_leads,
        "appointments": e.appointments,
        "notes": e.notes,
        "removed": e.removed,
    }


def evidence_dict(ev):
    return {
        "id": ev.pk,
        "entry_id": ev.entry_id,
        "kind": ev.kind,
        "original_filename": ev.original_filename,
        "size_bytes": ev.size_bytes,
        "sha256": ev.sha256,
        "uploaded_by": _name(ev.uploaded_by),
        "uploaded_at": ev.uploaded_at,
        "removed": ev.removed,
    }


def revision_dict(revision, user):
    month = revision.month
    baseline = services.baseline_for(month.employee_id, month.year, month.month)
    reader_all = access.can_read_all(user)
    entries = list(revision.entries.order_by("held_on", "pk"))
    evidence = list(revision.evidence.select_related("uploaded_by").order_by("pk"))
    if not reader_all:
        evidence = [e for e in evidence if not e.removed]
    own = access.can_submit(user)
    decided_by_other = access.can_verify(user) and not (
        revision.created_by_id == user.pk
        or revision.submitted_by_id == user.pk
        or month.employee.user_id == user.pk
    )
    return {
        "id": revision.pk,
        "employee_id": month.employee_id,
        "employee_name": month.employee.full_name,
        "year": month.year,
        "month": month.month,
        "revision_no": revision.revision_no,
        "state": revision.state,
        "version": revision.version,
        "corrects_id": revision.corrects_id,
        "notes": revision.notes,
        "created_at": revision.created_at,
        "submitted_at": revision.submitted_at,
        "submitted_by": _name(revision.submitted_by),
        "is_baseline": revision.state == RevisionState.APPROVED,
        "baseline_revision_id": baseline.pk if baseline else None,
        "totals": services.totals(revision),
        "baseline_totals": services.totals(baseline) if baseline else None,
        "can_edit": own and revision.state == RevisionState.DRAFT,
        "can_decide": decided_by_other and revision.state == RevisionState.SUBMITTED,
        "entries": [entry_dict(e) for e in entries],
        "evidence": [evidence_dict(e) for e in evidence],
        "events": [
            {"id": e.pk, "kind": e.kind, "actor": _name(e.actor), "reason": e.reason, "at": e.at}
            for e in services.history(revision)
        ],
        "revisions": [
            {
                "id": r.pk,
                "revision_no": r.revision_no,
                "state": r.state,
                "submitted_at": r.submitted_at,
            }
            for r in services.month_history(revision)
        ],
    }
