"""Read side. Marketing/Admin and Relationship Manager scopes are separate on purpose (C-1):
the RM queryset can only ever contain the RM's own, still-open leads."""

from django.db.models import Exists, OuterRef, Q, Subquery
from django.utils import timezone

from apps.core.timeutils import to_ist

from . import internal, perms
from .models import TERMINAL_STAGES, ClosureStatus, Lead, LeadCall, LeadClosureRequest, LeadStage


def can_see_source(user) -> bool:
    return bool(user.is_authenticated and user.has_perm(perms.VIEW_LEAD_SOURCE))


def marketing_leads(user):
    qs = Lead.objects.select_related("assigned_rm", "assigned_rm__user", "insurance_type").annotate(
        closure_pending=Exists(
            LeadClosureRequest.objects.filter(lead=OuterRef("pk"), status=ClosureStatus.PENDING)
        )
    )
    if can_see_source(user):
        qs = qs.select_related("original_source")
    # RM Add Client: removed from the base set, so counts, search, filters and detail (404) never
    # include an internal-entry lead for anyone but an Admin without Digital Marketing access.
    if not internal.can_see_internal_leads(user):
        qs = qs.exclude(internal.internal_q())
    return qs


def apply_marketing_filters(qs, user, params):
    # Search: `q` is the API parameter; `search` is accepted as an alias (fix for the Leads page,
    # which sent `search=` while only `q` was read, so its search box filtered nothing).
    q = (params.get("q") or params.get("search") or "").strip()
    if q:
        digits = "".join(c for c in q if c.isdigit())
        cond = Q(name__icontains=q)
        if digits:
            cond |= Q(phone_normalized__contains=digits)
            if q.upper().startswith("L-") and digits.lstrip("0"):
                cond |= Q(pk=int(digits))
        qs = qs.filter(cond)
    stage = params.get("stage")
    if stage in LeadStage.values:
        qs = qs.filter(stage=stage)
    elif params.get("include_converted") not in ("1", "true"):
        # Stage C: converted leads leave the default Marketing / Admin list (they are clients
        # now); ?stage=CONVERTED or ?include_converted=1 shows them.
        qs = qs.exclude(stage=LeadStage.CONVERTED)
    rm = params.get("assigned_rm")
    if rm and str(rm).isdigit():
        qs = qs.filter(assigned_rm_id=int(rm))
    if params.get("unassigned") in ("1", "true"):
        qs = qs.filter(assigned_rm__isnull=True)
    source = params.get("source")
    if source and can_see_source(user):  # silently ignored for everyone else: no side channel
        qs = qs.filter(original_source__source_code=source)
    return qs


def rm_leads(user):
    """Only the caller's own open leads. Converted, closed, others' and missing leads are absent."""
    employee = getattr(user, "employee", None)
    if employee is None:
        return Lead.objects.none()
    return Lead.objects.filter(assigned_rm=employee, stage=LeadStage.ASSIGNED).select_related(
        "insurance_type"
    )


def rm_assigned_leads(user):
    """The RM's Assigned Leads LIST: own open leads that have NOT moved into the pipeline. A lead
    the
    RM marked Interested (live pipeline parent: active or waiting for a Not Interested decision)
    appears in the RM Pipeline, never in both. One indexed EXISTS, no per-row query. The detail,
    call and follow-up endpoints keep using rm_leads() so a deep link to the lead still works."""
    from apps.crm.models import Opportunity

    live = Opportunity.objects.filter(
        lead_id=OuterRef("pk"),
        pipeline_origin="DM_LEAD",
        stage__in=["OPEN", "NOT_INTERESTED_PENDING"],
    )
    return rm_leads(user).exclude(Exists(live))


def rm_inactive_reason(lead) -> str | None:
    """Computed on read (C-8). No automatic reassignment and no blocking."""
    rm = lead.assigned_rm
    if rm is None or lead.stage in TERMINAL_STAGES:
        return None
    if not rm.is_active:
        return "RM_DEACTIVATED"
    user = rm.user
    if user is None or not user.is_active:
        return "RM_LOGIN_INACTIVE"
    if not user.has_perm(perms.WORK_OWN_LEADS):
        return "RM_ROLE_REMOVED"
    return None


def assignable_rms():
    """Active employees whose active login holds the RM permission."""
    from apps.org.models import Employee

    return [
        e
        for e in Employee.objects.filter(is_active=True, user__is_active=True)
        .select_related("user")
        .order_by("full_name")
        if e.user.has_perm(perms.WORK_OWN_LEADS)
    ]


# ---- calls and follow-ups (S4/S5) -----------------------------------------------------------
def _current_assignment_calls():
    """Calls made under the lead's CURRENT assignment, newest first (used inside a Subquery).
    A call voided as a duplicate (item I) never carries the open follow-up."""
    return LeadCall.objects.filter(
        lead=OuterRef("pk"), assignment__ended_at__isnull=True, correction__isnull=True
    ).order_by("-id")


def with_open_followup(qs):
    """Annotate fu_call_id / fu_at: the latest call under the current assignment and its follow-up
    time. A later call with no follow-up clears it. Reassignment starts a fresh assignment, so the
    previous RM's follow-up is not current for anyone."""
    calls = _current_assignment_calls()
    return qs.annotate(
        fu_call_id=Subquery(calls.values("id")[:1]),
        fu_at=Subquery(calls.values("next_followup_at")[:1]),
    )


def lead_next_followup(lead):
    call = (
        lead.calls.filter(assignment__ended_at__isnull=True, correction__isnull=True)
        .order_by("-id")
        .first()
    )
    return call.next_followup_at if call else None


def lead_calls(lead):
    """Full call history newest first; API serializers control actor-name visibility."""
    return lead.calls.select_related("logged_by", "correction").order_by("-id")


def followup_queue(user, now=None, cap=200):
    """The RM's follow-up queue, classified in IST. Only leads assigned to this RM right now.

    overdue  = follow-up time already passed (strictly before now);
    today    = not yet passed and on today's IST calendar date;
    upcoming = a later IST calendar date.
    Each section is sorted by follow-up time (oldest first) and capped at `cap` rows; `counts`
    always carries the true totals.
    """
    now = now or timezone.now()
    today = to_ist(now).date()
    qs = (
        with_open_followup(rm_assigned_leads(user))
        .filter(fu_at__isnull=False)
        .order_by("fu_at", "id")
    )
    sections = {"overdue": [], "today": [], "upcoming": []}
    counts = {"overdue": 0, "today": 0, "upcoming": 0}
    outcomes = dict(
        LeadCall.objects.filter(pk__in=[row.fu_call_id for row in qs]).values_list("id", "outcome")
    )
    for lead in qs:
        if lead.fu_at < now:
            key = "overdue"
        elif to_ist(lead.fu_at).date() == today:
            key = "today"
        else:
            key = "upcoming"
        counts[key] += 1
        if len(sections[key]) < cap:
            sections[key].append(
                {
                    "lead": lead,
                    "call_id": lead.fu_call_id,
                    "next_followup_at": lead.fu_at,
                    "last_outcome": outcomes.get(lead.fu_call_id),
                }
            )
    return now, sections, counts


# ---- Not Interested closure requests (S6) ----
def pending_closure(lead):
    return (
        lead.closure_requests.filter(status=ClosureStatus.PENDING)
        .select_related("requested_by")
        .first()
    )


def last_rejected_closure(lead):
    """The most recent rejection, so the RM can read Marketing's note."""
    return lead.closure_requests.filter(status=ClosureStatus.REJECTED).order_by("-id").first()


def closure_history(lead):
    return lead.closure_requests.select_related("requested_by", "decided_by").order_by("-id")


def pending_closure_queue():
    """Pending requests for Marketing/Admin, oldest first. No source, no remarks."""
    return (
        LeadClosureRequest.objects.filter(status=ClosureStatus.PENDING)
        .exclude(lead__stage__in=TERMINAL_STAGES)  # defence in depth (Stage C, D3)
        .exclude(internal.internal_q("lead_id"))  # defence in depth (RM Add Client)
        .select_related("lead", "lead__assigned_rm", "requested_by")
        .order_by("requested_at", "id")
    )
