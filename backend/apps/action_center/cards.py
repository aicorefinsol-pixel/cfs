"""N6 (27 Oct 2026): the RM Daily Action Center cards (Rev 2.1 design, decision register N6-1).

Read-only and additive. Every number comes from an EXISTING function, so the cards can never
disagree with the screens and the KRA metrics they summarise:
- "Awaiting first call": the RM's open leads whose CURRENT assignment has no valid call yet,
  with the response deadline and state judged by the R10 rule itself
  (`performance.metrics.rm.r10_outcome`: assigned_at + RM_RESPONSE_SECONDS in working time);
- "My work": today's generated responsibility tasks and the manual tasks assigned to the RM,
  counted by `tasks.monitoring` exactly as the operations monitor counts them.
Nothing here writes, schedules, notifies or escalates (reminders are Phase 2, not approved).
"""

from django.conf import settings
from django.utils import timezone

from apps.core.timeutils import to_ist

FIRST_CALL_DUE, FIRST_CALL_OVERDUE = "DUE", "OVERDUE"


def awaiting_first_call(user, now=None) -> dict:
    from apps.leads.models import LeadAssignment, LeadCall
    from apps.leads.selectors import rm_leads
    from apps.performance.metrics.rm import RESPONSE_SECONDS_DEFAULT, _valid_calls, r10_outcome

    now = now or timezone.now()
    limit = int(getattr(settings, "RM_RESPONSE_SECONDS", RESPONSE_SECONDS_DEFAULT))
    leads = {lead.pk: lead for lead in rm_leads(user)}  # own, open (ASSIGNED) leads only
    assignments = LeadAssignment.objects.filter(
        lead_id__in=leads, rm=user.employee, ended_at__isnull=True
    ).order_by("assigned_at", "pk")
    called = set(
        _valid_calls(LeadCall.objects.filter(assignment__in=assignments)).values_list(
            "assignment_id", flat=True
        )
    )
    rows = []
    for assignment in assignments:
        if assignment.pk in called:
            continue
        outcome, deadline = r10_outcome(assignment, limit, now)
        lead = leads[assignment.lead_id]
        rows.append(
            {
                "lead": lead.pk,
                "name": lead.name,
                "assigned_at": assignment.assigned_at,
                "due_at": deadline,
                "state": FIRST_CALL_DUE if outcome == "PENDING" else FIRST_CALL_OVERDUE,
            }
        )
    return {
        "limit_seconds": limit,
        "counts": {
            "total": len(rows),
            "due": sum(r["state"] == FIRST_CALL_DUE for r in rows),
            "overdue": sum(r["state"] == FIRST_CALL_OVERDUE for r in rows),
        },
        "results": rows,
    }


def my_work(user, now=None) -> dict:
    from apps.tasks import monitoring

    now = now or timezone.now()
    today = to_ist(now).date()
    employee = user.employee
    responsibilities = monitoring.my_daily_activities(user, today, now)  # carries over open ones
    tasks = [
        monitoring.assigned_row(task, today, now)
        for task in monitoring.assigned_workload_tasks([employee], today)
    ]
    return {
        "date": today,
        "responsibilities": monitoring.daily_counts(responsibilities),
        "tasks": monitoring.assigned_counts(tasks),
    }


def portfolio_updates(user, now=None, cap=200) -> dict:
    """Redemption Phase 5 (package 3): the RM's own outstanding portfolio updates - an OPEN or
    UNABLE obligation per kind, oldest first. Every figure comes from the redemption selectors
    (the same row the API shows), so the card can never disagree with the screens. Read-only:
    it neither notifies nor changes anything, and it shows the RM's own obligations only."""
    from apps.redemptions import selectors
    from apps.redemptions.models import ObligationStatus, PortfolioUpdateObligation

    now = now or timezone.now()
    today = to_ist(now).date()
    obligations = (
        PortfolioUpdateObligation.objects.select_related("client", "responsible_rm")
        .filter(
            responsible_rm=user.employee,
            status__in=(ObligationStatus.OPEN, ObligationStatus.UNABLE),
        )
        .order_by("opened_at", "pk")
    )
    rows = []
    for obligation in obligations[:cap]:
        row = selectors.portfolio_update_row(obligation, today)
        rows.append(
            {
                "id": row["id"],
                "kind": row["kind"],
                "status": row["status"],
                "client": row["client"],
                "pending_items": row["pending_items"],
                "outstanding_amount": row["outstanding_amount"],
                "oldest_outstanding_since": row["anchor_date"],
                "next_followup_on": row["next_followup_on"],
                "business_days_elapsed": row["business_days_elapsed"],
                "stage_due": row["stage_due"],
                "last_stage": row["last_stage"],
                "overdue": row["overdue"],
                "no_recipient": row["no_recipient"],
            }
        )
    return {
        "counts": {
            "total": len(rows),
            "overdue": sum(r["overdue"] for r in rows),
            "unable": sum(r["status"] == ObligationStatus.UNABLE for r in rows),
            "no_recipient": sum(r["no_recipient"] for r in rows),
        },
        "results": rows,
    }
