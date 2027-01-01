"""Central Follow-ups panel for the Leads page (Dec 2026): Loan and Operations only.

A READ model over the SourcingFollowUp rows that `log_contact` / `_add_followup` already
create. It writes nothing and adds no table. Done / Reschedule stay on the existing follow-up
endpoints, which keep their own permission checks.

Scope, enforced here and not in the browser:
  * the prospects the caller may already see (`services.visible`), and then
  * only the caller's own processing department: a Loan employee gets Loan leads only, an
    Operations employee gets Operations leads only (a Loan employee who sourced an Operations
    lead still does not see it here), Admin gets both, and everybody else gets nothing
    (`enabled` is false)."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone

from . import access, services
from .models import OPEN_STATUSES, FollowUpStatus, SourcingFollowUp

PANEL_DEPARTMENTS = ("LOAN", "OPS")
ROW_LIMIT = 200
IST = ZoneInfo("Asia/Kolkata")


def panel_departments(user) -> list[str]:
    """The departments whose follow-ups this caller may list. Empty: the panel is not for them."""
    if access.is_admin(user):
        return list(PANEL_DEPARTMENTS)
    emp = access.employee_of(user)
    if emp is not None and emp.department is not None and emp.department.code in PANEL_DEPARTMENTS:
        return [emp.department.code]
    return []


def _end_of_ist_day(now):
    local = now.astimezone(IST)
    return datetime.combine(local.date() + timedelta(days=1), time.min, tzinfo=IST)


def _emp(e):
    return None if e is None else {"id": e.pk, "full_name": e.full_name}


def _can_manage(user, fu, p) -> bool:
    """Mirror of workflow_services._managing_access + _open + _pending, for the buttons only. The
    endpoints re-check every time."""
    if fu.status != FollowUpStatus.PENDING or p.status not in OPEN_STATUSES:
        return False
    return bool(
        access.is_admin(user) or access.is_processor(user, p) or access.can_assign(user, p.product)
    )


def follow_up_panel(user, *, completed: bool = False, department: str | None = None, now=None):
    now = now or timezone.now()
    allowed = panel_departments(user)
    if not allowed:
        return {
            "enabled": False,
            "as_of": now,
            "departments": [],
            "view": "completed" if completed else "pending",
            "counts": {"overdue": 0, "today": 0, "upcoming": 0, "completed": 0},
            "truncated": False,
            "results": [],
        }
    depts = [d for d in allowed if d == department] if department else allowed
    prospects = services.visible(user).filter(processing_department__code__in=depts)
    base = SourcingFollowUp.objects.filter(prospect_id__in=prospects.values("pk"))
    pending = base.filter(status=FollowUpStatus.PENDING)
    end_today = _end_of_ist_day(now)
    counts = {
        "overdue": pending.filter(due_at__lt=now).count(),
        "today": pending.filter(due_at__gte=now, due_at__lt=end_today).count(),
        "upcoming": pending.filter(due_at__gte=end_today).count(),
        "completed": base.filter(status=FollowUpStatus.COMPLETED).count(),
    }
    if completed:
        qs = base.filter(status=FollowUpStatus.COMPLETED).order_by("-closed_at", "-id")
    else:
        qs = pending.order_by("due_at", "id")  # overdue (past) first, then nearest due
    rows = list(
        qs.select_related("prospect", "prospect__processing_department", "assigned_employee")[
            : ROW_LIMIT + 1
        ]
    )
    truncated = len(rows) > ROW_LIMIT
    out = []
    for fu in rows[:ROW_LIMIT]:
        p = fu.prospect
        if fu.status == FollowUpStatus.COMPLETED:
            state = "COMPLETED"
        elif fu.due_at < now:
            state = "OVERDUE"
        elif fu.due_at < end_today:
            state = "TODAY"
        else:
            state = "UPCOMING"
        out.append(
            {
                "id": fu.pk,
                "lead_id": p.pk,
                "lead_no": p.lead_no,
                "name": p.name,
                "department": {
                    "code": p.processing_department.code,
                    "name": p.processing_department.name,
                },
                "product": p.product,
                "assigned_employee": _emp(fu.assigned_employee),
                "due_at": fu.due_at,
                "note": fu.note,
                "outcome": fu.outcome,
                "status": fu.status,
                "state": state,
                "closed_at": fu.closed_at,
                "can_manage": _can_manage(user, fu, p),
            }
        )
    return {
        "enabled": True,
        "as_of": now,
        "departments": depts,
        "view": "completed" if completed else "pending",
        "counts": counts,
        "truncated": truncated,
        "results": out,
    }
