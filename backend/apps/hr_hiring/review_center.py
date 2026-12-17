"""Admin SLA Reason Review Center: ONE read model over the existing lead reason stack
(LeadStageSla -> SlaOverdueReason -> SlaOverdueReview -> SlaOverdueReviewLog) and HR Hiring's own
reason records. No data is copied; a review is dispatched to the service that owns the source, so
every source keeps its own append-only log and audit trail.

Sources: CFS_LEADS (SIP / Lump sum), INSURANCE_LEADS, LOAN_LEADS (by the prospect's product) and
HR_HIRING. A row reference is stable: LEAD_SLA:<id> or HIRING:<requirement id>.

Who: Admin (not Boss) reviews. Boss reads everything, writes nothing. HR sees only the reasons of
cases they answer for. The legacy lead-review routes keep their own permissions untouched."""

from apps.core.errors import FieldValidationError
from apps.sourcing import sla_services
from apps.sourcing.models import LeadStageSla, Product, SlaStage

from . import access, services
from .errors import HiringNotAllowed, HiringNotFound
from .models import Requirement

SOURCES = ("CFS_LEADS", "INSURANCE_LEADS", "LOAN_LEADS", "HR_HIRING")
SOURCE_LABEL = {
    "CFS_LEADS": "CFS Leads",
    "INSURANCE_LEADS": "Insurance Leads",
    "LOAN_LEADS": "Loan Leads",
    "HR_HIRING": "HR Hiring",
}
STATUSES = ("PENDING_REVIEW", "ACCEPTED", "REJECTED", "CLARIFICATION_REQUIRED", "NO_REASON")
MAX_PAGE_SIZE = 100


def _lead_source(product) -> str:
    return {Product.INSURANCE: "INSURANCE_LEADS", Product.LOAN: "LOAN_LEADS"}.get(
        product, "CFS_LEADS"
    )


def _emp_dict(emp):
    return (
        None
        if emp is None
        else {"id": emp.pk, "name": emp.full_name, "department": emp.department.name}
    )


def _reviewer_name(sla):
    rv = getattr(sla, "review", None) if hasattr(sla, "review") else None
    try:
        user = rv.reviewed_by if rv is not None else None
    except Exception:
        user = None
    return (user.get_full_name() or user.get_username()) if user else None


def _lead_row(sla) -> dict:
    d = sla_services.describe(sla)
    holder = sla_services.responsible(sla)
    reason = d.get("reason")
    review = d.get("review")
    return {
        "ref": f"LEAD_SLA:{sla.pk}",
        "source": _lead_source(sla.prospect.product),
        "source_id": sla.pk,
        "employee": _emp_dict(holder),
        "related": f"{sla.prospect.lead_no} · {sla.prospect.name}",
        "related_id": sla.prospect_id,
        "stage": sla.stage,
        "stage_label": SlaStage(sla.stage).label,
        "original_due_at": sla.due_at,
        "completed_at": sla.completed_at,
        "overdue_seconds": d["overdue_seconds"],
        "reason": reason["text"] if reason else None,
        "reason_submitted_at": reason["submitted_at"] if reason else None,
        "review_status": review["status"]
        if review
        else ("PENDING_REVIEW" if reason else "NO_REASON"),
        "reviewed_by": _reviewer_name(sla),
        "reviewed_at": review["reviewed_at"] if review else None,
        "admin_comment": review["admin_comment"] if review else "",
    }


def _hiring_row(req) -> dict:
    end = req.completed_at or None
    from django.utils import timezone

    late = max(0, int(((end or timezone.now()) - req.original_due_at).total_seconds()))
    reason = getattr(req, "reason", None)
    review = getattr(req, "review", None)
    return {
        "ref": f"HIRING:{req.pk}",
        "source": "HR_HIRING",
        "source_id": req.pk,
        "employee": _emp_dict(req.hr_owner),
        "related": f"{req.ref} · {req.title}",
        "related_id": req.pk,
        "stage": "HIRING_SLA",
        "stage_label": "Hiring requirement (7 working days)",
        "original_due_at": req.original_due_at,
        "completed_at": req.completed_at,
        "overdue_seconds": late,
        "reason": reason.reason if reason else None,
        "reason_submitted_at": reason.submitted_at if reason else None,
        "review_status": review.status if review else ("NO_REASON"),
        "reviewed_by": (review.reviewed_by.get_full_name() or review.reviewed_by.get_username())
        if review and review.reviewed_by_id
        else None,
        "reviewed_at": review.reviewed_at if review else None,
        "admin_comment": review.admin_comment if review else "",
        "due_at": req.due_at,
    }


def _scope_check(user):
    if access.can_read_all(user) or access.is_hr(user):
        return
    raise HiringNotAllowed()


def queue(
    user, *, source=None, status=None, employee=None, department=None, page=1, page_size=25
) -> dict:
    """Paginated, filterable queue. Admin/Boss see everything; HR only their own cases."""
    _scope_check(user)
    me = None if access.can_read_all(user) else access.employee_of(user)
    if source and source not in SOURCES:
        raise FieldValidationError(fields={"source": ["Unknown source."]})
    if status and status not in STATUSES:
        raise FieldValidationError(fields={"status": ["Unknown status."]})
    rows: list[dict] = []
    if source in (None, "", "CFS_LEADS", "INSURANCE_LEADS", "LOAN_LEADS"):
        qs = LeadStageSla.objects.filter(overdue_at__isnull=False).select_related(
            "prospect", "prospect__processing_employee", "employee", "completed_by"
        )
        for sla in qs.order_by("-overdue_at")[:2000]:
            row = _lead_row(sla)
            if source and row["source"] != source:
                continue
            rows.append(row)
    if source in (None, "", "HR_HIRING"):
        late_qs = Requirement.objects.filter(overdue_at__isnull=False).select_related(
            "hr_owner", "hr_owner__department", "department"
        )
        for req in late_qs.order_by("-overdue_at")[:2000]:
            rows.append(_hiring_row(req))
    if me is not None:
        rows = [r for r in rows if r["employee"] and r["employee"]["id"] == me.pk]
    if status:
        rows = [r for r in rows if r["review_status"] == status]
    if employee:
        rows = [r for r in rows if r["employee"] and r["employee"]["id"] == int(employee)]
    if department:
        rows = [r for r in rows if r["employee"] and r["employee"]["department"] == department]
    rows.sort(
        key=lambda r: (
            r["reason_submitted_at"] is None,
            -(r["reason_submitted_at"] or r["original_due_at"]).timestamp(),
        )
    )
    try:
        page, page_size = max(1, int(page)), max(1, min(MAX_PAGE_SIZE, int(page_size)))
    except (TypeError, ValueError):
        page, page_size = 1, 25
    total = len(rows)
    return {
        "count": total,
        "page": page,
        "page_size": page_size,
        "results": rows[(page - 1) * page_size : page * page_size],
        "can_review": access.is_admin_writer(user),
        "read_only": not access.is_admin_writer(user),
    }


def _parse(ref: str):
    kind, _, ident = (ref or "").partition(":")
    if kind not in ("LEAD_SLA", "HIRING") or not ident.isdigit():
        raise HiringNotFound()
    return kind, int(ident)


def case(user, ref: str) -> dict:
    """One case with its full append-only history."""
    _scope_check(user)
    kind, ident = _parse(ref)
    if kind == "HIRING":
        req = (
            Requirement.objects.select_related("hr_owner", "hr_owner__department")
            .filter(pk=ident)
            .first()
        )
        if req is None:
            raise HiringNotFound()
        row = _hiring_row(req)
        review = getattr(req, "review", None)
        log = (
            [
                {
                    "kind": e.kind,
                    "status_after": e.status_after,
                    "comment": e.comment,
                    "by": e.actor.get_username(),
                    "at": e.created_at,
                }
                for e in review.log.select_related("actor")
            ]
            if review
            else []
        )
    else:
        sla = (
            LeadStageSla.objects.select_related("prospect", "employee", "completed_by")
            .filter(pk=ident)
            .first()
        )
        if sla is None:
            raise HiringNotFound()
        row = _lead_row(sla)
        try:
            log = [
                {
                    "kind": e.kind,
                    "status_after": e.status_after,
                    "comment": e.comment,
                    "by": e.actor.get_username(),
                    "at": e.created_at,
                }
                for e in sla.review.log.select_related("actor")
            ]
        except Exception:  # no review yet
            log = []
    if not access.can_read_all(user):
        me = access.employee_of(user)
        if me is None or not row["employee"] or row["employee"]["id"] != me.pk:
            raise HiringNotFound()
    return {**row, "log": log, "can_review": access.is_admin_writer(user)}


def review(*, actor, ref: str, decision: str, comment: str = "") -> dict:
    """Admin only (Boss is read-only here). Dispatches to the owning source's review service."""
    if not access.is_admin_writer(actor):
        raise HiringNotAllowed()
    kind, ident = _parse(ref)
    if kind == "HIRING":
        services.review_reason(actor=actor, req_id=ident, decision=decision, comment=comment)
    else:
        sla_services.review_overdue_reason(
            actor=actor, sla_id=ident, decision=decision, comment=comment
        )
    return case(actor, ref)
