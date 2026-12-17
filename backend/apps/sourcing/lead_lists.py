"""The two employee views of the one Leads system, plus the RM client-profile entry point.

  Sent by Me : leads whose immutable source employee is me (read-only progress).
  Received   : leads I must work: assigned to me, or in my department's unassigned queue,
               or (RM) assigned to me as the responsible RM.
  All        : Admin only.
A lead I source and also process appears in both views: it is one record."""

from django.db.models import Q
from django.utils import timezone

from . import access, services, stages
from .models import LeadStageSla


def _emp(e):
    return None if e is None else {"id": e.pk, "full_name": e.full_name}


def queryset(user, view: str):
    base = services.visible(user)
    me = access.employee_of(user)
    if view == "sent":
        if me:
            return base.filter(source_employee=me)
        # an Admin without an employee record: the leads this Admin created (they have no source
        # employee)
        return (
            base.filter(created_by=user, source_employee__isnull=True)
            if access.is_admin(user)
            else base.none()
        )
    if view == "received":
        if me is None:
            return base.none()
        cond = Q(processing_employee=me) | Q(assigned_rm=me)
        if me.department_id:
            cond |= Q(
                processing_department_id=me.department_id,
                processing_employee__isnull=True,
                parent__isnull=False,
            ) | Q(
                processing_department_id=me.department_id,
                processing_employee__isnull=True,
                workflow__in=["STANDARD", "INS_V2"],
            )
        return base.filter(cond)
    if view == "all":
        if not access.is_admin(user):
            return base.none()
        return base
    return base.none()


def _payment_status(p):
    pay = getattr(p, "payment", None) if p.workflow == "INS_V2" else None
    return pay.status if pay is not None else None


def rows(qs, now=None):
    now = now or timezone.now()
    items = list(qs)
    clocks = {}
    ids = [p.pk for p in items]
    for c in LeadStageSla.objects.filter(prospect_id__in=ids, completed_at__isnull=True).order_by(
        "due_at"
    ):
        clocks.setdefault(c.prospect_id, c)
    out = []
    for p in items:
        c = clocks.get(p.pk)
        out.append(
            {
                "id": p.pk,
                "lead_no": p.lead_no,
                "name": p.name,
                "product": p.product,
                "workflow": p.workflow,
                "stage": p.stage,
                "stage_label": stages.label(p.product, p.stage),
                "status": p.status,
                "source_employee": _emp(p.source_employee),
                "created_by_name": (p.created_by.get_full_name() or p.created_by.get_username())
                if p.created_by_id
                else None,
                "assigned_rm": _emp(p.assigned_rm),
                "processing_employee": _emp(p.processing_employee),
                "parent_lead_no": p.parent.lead_no if p.parent_id else None,
                "expected_value": None if p.estimated_value is None else str(p.estimated_value),
                "current_clock": None
                if c is None
                else {
                    "stage": c.stage,
                    "label": c.get_stage_display(),
                    "due_at": c.due_at,
                    "seconds_remaining": max(0, int((c.due_at - now).total_seconds())),
                    "overdue": now > c.due_at,
                },
                "overdue": bool(c and now > c.due_at),
                "created_at": p.created_at,
                "actual_amount": None if p.actual_amount is None else str(p.actual_amount),
                "converted": p.status == "COMPLETED",
                "payment_status": _payment_status(p),
                "existing_client_id": p.existing_client_id,
                "origin": p.origin,
            }
        )
    return out
