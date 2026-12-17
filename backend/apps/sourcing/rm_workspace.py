"""RM Workspace: ONE combined follow-up dashboard over the two follow-up models that stay separate.

  * DM_ASSIGNED: the existing leads.selectors.followup_queue (current active assignment only, no
    voided / corrected calls). It is reused as is, never re-implemented.
  * BUSINESS: PENDING SourcingFollowUp rows assigned to the caller, on a lead the caller can see and
    that is still open. A proposal callback is ONE row (rm_flow.record_response -> _add_followup),
    so
    nothing is duplicated; a reschedule closes the old row, so only the live one is read.

The IST classification and the counts are computed here, on the server."""

from datetime import datetime, time, timedelta

from django.db.models import Q
from django.utils import timezone

from apps.core.timeutils import to_ist

from . import access, services
from .models import OPEN_STATUSES, FollowUpStatus, SourcingFollowUp

CAP = 200


def _business_qs(user):
    emp = access.employee_of(user)
    if emp is None:
        return None
    visible_ids = services.visible(user).filter(status__in=OPEN_STATUSES).values("pk")
    return SourcingFollowUp.objects.filter(
        status=FollowUpStatus.PENDING, assigned_employee=emp, prospect_id__in=visible_ids
    )


def _row(f):
    return {
        "lead_type": "BUSINESS",
        "lead_id": f.prospect_id,
        "ref": f.prospect.lead_no,
        "name": f.prospect.name,
        "phone": f.prospect.mobile,
        "city": "",
        "product": f.prospect.product,
        "due_at": f.due_at,
        "call_id": None,
        "followup_id": f.pk,
        "note": f.note,
        "outcome": f.outcome or None,
    }


def business_sections(user, now, cap, offset=0):
    """Exact counts per bucket (one COUNT each) and the earliest `offset + cap` rows per bucket
        (the caller slices).
    IST day boundaries are the same ones leads.selectors.followup_queue uses."""
    sections = {"overdue": [], "today": [], "upcoming": []}
    counts = {"overdue": 0, "today": 0, "upcoming": 0}
    base = _business_qs(user)
    if base is None:
        return sections, counts
    tomorrow = datetime.combine(
        to_ist(now).date() + timedelta(days=1), time.min, tzinfo=to_ist(now).tzinfo
    )
    buckets = {
        "overdue": Q(due_at__lt=now),
        "today": Q(due_at__gte=now, due_at__lt=tomorrow),
        "upcoming": Q(due_at__gte=tomorrow),
    }
    for key, cond in buckets.items():
        qs = base.filter(cond)
        counts[key] = qs.count()
        sections[key] = [
            _row(f) for f in qs.select_related("prospect").order_by("due_at", "id")[: offset + cap]
        ]
    return sections, counts


def _dm_row(i):
    return {
        "lead_type": "DM_ASSIGNED",
        "lead_id": i["lead"].pk,
        "ref": i["lead"].ref,
        "name": i["lead"].name,
        "phone": i["lead"].phone_raw,
        "city": i["lead"].city or "",
        "product": None,
        "due_at": i["next_followup_at"],
        "call_id": i["call_id"],
        "followup_id": None,
        "note": "",
        "outcome": i["last_outcome"],
    }


def follow_ups(user, now=None, cap=CAP, offset=0, section=None) -> dict:
    """Exact totals from both sources. Each section returns at most `cap` rows starting at `offset`
        of the merged,
    due-time-ordered list. Each source is asked only for its earliest `offset + cap` rows, so a
    load-more page costs
    a bounded amount and the merge is exact: the first `offset + cap` merged rows are always the
    first rows of the
    sources. With `section`, only that section is filled (the others are empty) and the counts
    stay exact for all."""
    from apps.leads import selectors

    now = now or timezone.now()
    keys = ("overdue", "today", "upcoming")
    want = [section] if section in keys else list(keys)
    _, dm_sections, dm_counts = selectors.followup_queue(user, now=now, cap=offset + cap)
    biz_sections, biz_counts = business_sections(user, now, cap, offset)
    out = {
        "as_of": now,
        "counts": {k: dm_counts[k] + biz_counts[k] for k in keys},
        "overdue": [],
        "today": [],
        "upcoming": [],
    }
    for key in want:
        merged = [_dm_row(i) for i in dm_sections[key]] + biz_sections[key]
        merged.sort(key=lambda r: (r["due_at"], r["lead_type"], r["lead_id"]))
        out[key] = merged[offset : offset + cap]
    return out
