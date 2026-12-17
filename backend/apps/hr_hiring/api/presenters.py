from .. import access, services
from ..models import STAGE_ORDER, Stage


def _emp(e):
    return None if e is None else {"id": e.pk, "name": e.full_name, "department": e.department.name}


def matrix_dict(m):
    return {
        "id": m.pk,
        "version": m.version,
        "jd_weight": str(m.jd_weight),
        "interview_weight": str(m.interview_weight),
        "close_weight": str(m.close_weight),
        "total": str(m.total),
        "effective_from": str(m.effective_from),
        "note": m.note,
        "created_at": m.created_at,
        "created_by": m.created_by.get_username() if m.created_by_id else None,
    }


def requirement_dict(req, user, *, detail=False):
    done = services.stages_done(req)
    nxt = services.next_stage(req)
    closed = sum(c.count for c in req.closures.all())
    d = {
        "id": req.pk,
        "ref": req.ref,
        "title": req.title,
        "department": {"id": req.department_id, "name": req.department.name},
        "vacancies": req.vacancies,
        "positions_closed": closed,
        "hr_owner": _emp(req.hr_owner),
        "status": req.status,
        "initiated_at": req.initiated_at,
        "initiated_by": req.initiated_by.get_username(),
        "matrix_version": req.matrix.version,
        "sla": services.sla_view(req),
        "current_stage": nxt,
        "stages": [
            {
                "stage": s,
                "label": Stage(s).label,
                "weight": str(req.matrix.weight_of(s)),
                "completed_at": done[s].completed_at if s in done else None,
                "completed_by": _emp(done[s].completed_by) if s in done else None,
                "credit": str(done[s].credit) if s in done else None,
                "evidence_count": sum(1 for e in req.evidence.all() if e.stage == s),
            }
            for s in STAGE_ORDER
        ],
        "cancel_reason": req.cancel_reason,
        "cancelled_at": req.cancelled_at,
        "version": req.version,
    }
    if detail:
        d["jd_details"] = req.jd_details
        d["evidence"] = [
            {
                "id": e.pk,
                "stage": e.stage,
                "filename": e.original_filename,
                "size_bytes": e.size_bytes,
                "uploaded_at": e.uploaded_at,
                "uploaded_by": e.uploaded_by.full_name,
            }
            for e in req.evidence.all()
        ]
        d["holds"] = [
            {
                "id": h.pk,
                "status": h.status,
                "requested_by": h.requested_by.full_name,
                "request_reason": h.request_reason,
                "requested_at": h.requested_at,
                "decided_at": h.decided_at,
                "decision_reason": h.decision_reason,
                "hold_start": h.hold_start,
                "hold_end": h.hold_end,
                "extended_by_seconds": h.extended_by_seconds,
                "due_before": h.due_before,
                "due_after": h.due_after,
            }
            for h in req.holds.select_related("requested_by")
        ]
        d["events"] = [
            {
                "kind": e.kind,
                "actor": e.actor.get_username() if e.actor_id else "System",
                "detail": e.detail,
                "at": e.at,
            }
            for e in req.events.select_related("actor")
        ]
        reason = getattr(req, "reason", None)
        review = getattr(req, "review", None)
        d["overdue_reason"] = (
            {
                "reason": reason.reason,
                "submitted_at": reason.submitted_at,
                "review_status": review.status if review else None,
                "admin_comment": review.admin_comment if review else "",
                "reviewed_at": review.reviewed_at if review else None,
                "log": [
                    {
                        "kind": e.kind,
                        "status_after": e.status_after,
                        "comment": e.comment,
                        "at": e.created_at,
                    }
                    for e in review.log.all()
                ]
                if review
                else [],
            }
            if reason
            else None
        )
        d["abilities"] = {
            "can_work": access.is_hr(user)
            and access.employee_of(user) is not None
            and access.employee_of(user).pk == req.hr_owner_id,
            "can_manage": access.is_admin_writer(user),
        }
    return d
