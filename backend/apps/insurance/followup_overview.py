"""Combined Insurance Follow-ups view (4 Nov 2026, approved correction 2). READ ONLY.

One list over the EXISTING follow-up records of three Insurance sources. Nothing is copied into a
new table and nothing is written: every row is read from its original record and links back to
it, so each record stays owned (and is completed or changed) in its own module.

Sources and records:
- PROSPECT
  - PROSPECT_FOLLOW_UP: scheduled prospect follow-ups (InsuranceFollowUp). PENDING = open,
    COMPLETED = done, CANCELLED = cancelled. Only these can be completed or cancelled here,
    through the existing follow-up endpoints.
  - PROSPECT_CONTACT: the "next follow-up" date recorded on a prospect contact
    (InsuranceContact.next_followup_at). Shown only when no scheduled follow-up of the same
    prospect exists for the same date and time (completing a follow-up with a next date creates
    exactly that scheduled follow-up), so the same follow-up never appears twice.
- CLIENT_CALL: the next follow-up date of an Insurance Client call log entry
  (InsuranceClientCall.next_follow_up_on). Information only (approved D8-A): this view creates no
  task, reminder or notification from it.
- CFS_LEAD (Dec 2026): follow-ups of Insurance CFS Leads (sourcing.SourcingFollowUp), shown for the
  Insurance employee the lead is assigned to. This is a LINKED VIEW of the one lead follow-up
  record - nothing is copied, so completing / rescheduling / cancelling it in the lead workspace
  shows here at once and the audit trail stays on the lead. The row carries the lead reference
  and links to the lead; it is completed through the existing lead follow-up endpoints. Rows
  superseded by a reschedule are history of the same chain and are not listed again.
- RENEWAL: renewal follow-ups (RenewalFollowUp) with the case's client, policy, renewal due date
  and case status. SCHEDULED = open, COMPLETED = done, CANCELLED = cancelled.

A contact or call follow-up date is shown as DONE ("later contact / call logged") once a later
contact of the same prospect, or a later call of the same client, has been recorded; otherwise it
is OPEN. This is display only; the records are not changed.

Timing of an OPEN row: OVERDUE (date-time rows: before now; date rows: before today, IST), TODAY,
or UPCOMING. Sorting: open rows first by due date (overdue first, then today, then upcoming),
then done and cancelled rows, most recent first.

Access: the exact Insurance access rule (has_insurance_access) AND the assigned-only scope
(apps.insurance.scope): each source is read through the caller's scoped queryset, so a user sees
only the follow-ups of prospects, clients and renewal cases that are assigned to them.
"""

from datetime import date, datetime

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from apps.core.errors import FieldValidationError
from apps.core.timeutils import to_ist

from . import scope
from .access import has_insurance_access
from .errors import InsuranceAccessDenied
from .models import (
    InsuranceClientCall,
    InsuranceContact,
    InsuranceFollowUp,
    RenewalFollowUpStatus,
    format_serial,
)

SOURCES = {
    "prospect": "PROSPECT",
    "client_call": "CLIENT_CALL",
    "renewal": "RENEWAL",
    "lead": "CFS_LEAD",
}
SOURCE_LABEL = {
    "PROSPECT": "Prospect",
    "CLIENT_CALL": "Client call",
    "RENEWAL": "Renewal",
    "CFS_LEAD": "CFS Lead",
}
RECORD_LABEL = {
    "PROSPECT_FOLLOW_UP": "Scheduled prospect follow-up",
    "PROSPECT_CONTACT": "Next follow-up noted on a prospect contact",
    "CLIENT_CALL": "Next follow-up noted on a client call (information only)",
    "RENEWAL_FOLLOW_UP": "Renewal follow-up",
    "LEAD_FOLLOW_UP": "CFS Lead follow-up",
}
STATUSES = ("open", "overdue", "today", "upcoming", "done", "cancelled", "all")
OPEN, DONE, CANCELLED = "OPEN", "DONE", "CANCELLED"
STATE_LABEL = {OPEN: "Open", DONE: "Done", CANCELLED: "Cancelled"}
TIMING_LABEL = {"OVERDUE": "Overdue", "TODAY": "Due today", "UPCOMING": "Upcoming"}


def _require_access(actor) -> None:
    if not has_insurance_access(actor):
        raise InsuranceAccessDenied()


def _date_param(params, name):
    raw = (params.get(name) or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise FieldValidationError(fields={name: ["Use a real date as YYYY-MM-DD."]}) from None


def _choice(params, name, allowed, default):
    value = (params.get(name) or default).strip().lower()
    if value not in allowed:
        raise FieldValidationError(fields={name: [f"Use one of: {', '.join(allowed)}."]})
    return value


def _person(user):
    return None if user is None else (user.get_full_name() or user.email)


def _employee(employee):
    return None if employee is None else employee.full_name


def _timing(state, due_on, due_at, now, today):
    if state != OPEN:
        return None
    if due_at is not None and due_at < now:
        return "OVERDUE"
    if due_at is None and due_on < today:
        return "OVERDUE"
    return "TODAY" if due_on == today else "UPCOMING"


def _row(
    *,
    source,
    record_type,
    record_id,
    due_on,
    due_at,
    state,
    state_detail,
    name,
    reference,
    link_kind,
    link_id,
    now,
    today,
    **details,
):
    timing = _timing(state, due_on, due_at, now, today)
    return {
        "id": f"{record_type}-{record_id}",
        "source": source,
        "source_label": SOURCE_LABEL[source],
        "record_type": record_type,
        "record_label": RECORD_LABEL[record_type],
        "record_id": record_id,
        "due_on": due_on.isoformat(),
        "due_at": due_at.isoformat() if due_at is not None else None,
        "state": state,
        "state_label": STATE_LABEL[state],
        "state_detail": state_detail,
        "timing": timing,
        "timing_label": TIMING_LABEL.get(timing),
        "actionable": record_type == "PROSPECT_FOLLOW_UP" and state == OPEN,
        "name": name,
        "reference": reference,
        "link": {"kind": link_kind, "id": link_id},
        "contact_person": details.get("contact_person"),
        "context_at": details.get("context_at"),
        "outcome_label": details.get("outcome_label"),
        "notes": details.get("notes") or "",
        "assigned_to_name": details.get("assigned_to_name"),
        "policy_number": details.get("policy"),  # read only (see the single-writer guard)
        "insurer": details.get("insurer"),
        "renewal_due_date": details.get("renewal_due_date"),
        "case_status_label": details.get("case_status_label"),
    }


def _date_range(qs, field, start, end):
    if start is not None:
        qs = qs.filter(**{f"{field}__gte": start})
    if end is not None:
        qs = qs.filter(**{f"{field}__lte": end})
    return qs


# --- the three sources ------------------------------------------------------------------------


def _prospect_follow_ups(actor, start, end, now, today):
    qs = scope.prospect_follow_ups(actor).select_related(
        "prospect", "assigned_employee", "completed_by", "cancelled_by"
    )
    qs = _date_range(qs, "scheduled_at__date", start, end)
    state_of = {"PENDING": OPEN, "COMPLETED": DONE, "CANCELLED": CANCELLED}
    for f in qs:
        state = state_of.get(f.status, OPEN)
        detail = None
        if state == DONE:
            detail = f"Completed by {_person(f.completed_by) or '—'}"
        elif state == CANCELLED:
            detail = f"Cancelled by {_person(f.cancelled_by) or '—'}"
        yield _row(
            source="PROSPECT",
            record_type="PROSPECT_FOLLOW_UP",
            record_id=f.pk,
            due_on=to_ist(f.scheduled_at).date(),
            due_at=f.scheduled_at,
            state=state,
            state_detail=detail,
            name=f.prospect.name,
            reference=format_serial(f.prospect_id),
            link_kind="prospect",
            link_id=f.prospect_id,
            now=now,
            today=today,
            assigned_to_name=_employee(f.assigned_employee),
        )


def _prospect_contacts(actor, start, end, now, today):
    later = InsuranceContact.objects.filter(prospect_id=OuterRef("prospect_id")).filter(
        Q(contacted_at__gt=OuterRef("contacted_at"))
        | Q(contacted_at=OuterRef("contacted_at"), pk__gt=OuterRef("pk"))
    )
    scheduled = InsuranceFollowUp.objects.filter(
        prospect_id=OuterRef("prospect_id"), scheduled_at=OuterRef("next_followup_at")
    )
    qs = (
        scope.prospect_contacts(actor)
        .filter(next_followup_at__isnull=False)
        .annotate(has_later=Exists(later), is_scheduled=Exists(scheduled))
        .filter(is_scheduled=False)  # the scheduled follow-up is shown instead (no duplicate)
        .select_related("prospect", "prospect__responsible_employee", "logged_by")
    )
    qs = _date_range(qs, "next_followup_at__date", start, end)
    for c in qs:
        yield _row(
            source="PROSPECT",
            record_type="PROSPECT_CONTACT",
            record_id=c.pk,
            due_on=to_ist(c.next_followup_at).date(),
            due_at=c.next_followup_at,
            state=DONE if c.has_later else OPEN,
            state_detail="A later contact was logged" if c.has_later else None,
            name=c.prospect.name,
            reference=format_serial(c.prospect_id),
            link_kind="prospect",
            link_id=c.prospect_id,
            now=now,
            today=today,
            context_at=c.contacted_at.isoformat(),
            outcome_label=c.get_outcome_display(),
            notes=c.notes,
            assigned_to_name=_employee(c.prospect.responsible_employee),
        )


def _client_calls(actor, start, end, now, today):
    later = InsuranceClientCall.objects.filter(client_id=OuterRef("client_id")).filter(
        Q(called_at__gt=OuterRef("called_at"))
        | Q(called_at=OuterRef("called_at"), pk__gt=OuterRef("pk"))
    )
    qs = (
        scope.calls(actor)
        .filter(next_follow_up_on__isnull=False)
        .annotate(has_later=Exists(later))
        .select_related("client", "client__responsible_employee", "called_by")
    )
    qs = _date_range(qs, "next_follow_up_on", start, end)
    for c in qs:
        yield _row(
            source="CLIENT_CALL",
            record_type="CLIENT_CALL",
            record_id=c.pk,
            due_on=c.next_follow_up_on,
            due_at=None,
            state=DONE if c.has_later else OPEN,
            state_detail="A later call was logged" if c.has_later else None,
            name=c.client.name,
            reference=None,
            link_kind="client",
            link_id=c.client_id,
            now=now,
            today=today,
            contact_person=c.contact_person,
            context_at=c.called_at.isoformat(),
            outcome_label=c.get_outcome_display(),
            notes=c.notes,
            assigned_to_name=_person(c.called_by),
        )


def _lead_follow_ups(actor, start, end, now, today):
    from apps.sourcing.models import FollowUpStatus, Product, SourcingFollowUp

    me = scope.acting_employee(actor)
    if me is None:
        return
    qs = (
        SourcingFollowUp.objects.filter(prospect__product=Product.INSURANCE, assigned_employee=me)
        .exclude(status=FollowUpStatus.RESCHEDULED)
        .select_related("prospect", "assigned_employee", "closed_by")
    )
    qs = _date_range(qs, "due_at__date", start, end)
    state_of = {
        FollowUpStatus.PENDING: OPEN,
        FollowUpStatus.COMPLETED: DONE,
        FollowUpStatus.CANCELLED: CANCELLED,
    }
    for f in qs:
        state = state_of.get(f.status, OPEN)
        detail = None
        if state != OPEN:
            who = _person(f.closed_by) or "—"
            detail = f"{'Completed' if state == DONE else 'Cancelled'} by {who}"
        p = f.prospect
        row = _row(
            source="CFS_LEAD",
            record_type="LEAD_FOLLOW_UP",
            record_id=f.pk,
            due_on=to_ist(f.due_at).date(),
            due_at=f.due_at,
            state=state,
            state_detail=detail,
            name=p.name,
            reference=p.lead_no,
            link_kind="lead",
            link_id=p.pk,
            now=now,
            today=today,
            outcome_label=f.outcome or None,
            notes=f.note,
            assigned_to_name=_employee(f.assigned_employee),
            context_at=f.created_at.isoformat(),
        )
        row["actionable"] = False  # acted on in the lead workspace (the single source of truth)
        row["lead_status"] = p.status
        yield row


def _renewal_follow_ups(actor, start, end, now, today):
    qs = scope.case_follow_ups(actor).select_related(
        "case",
        "case__term",
        "case__policy",
        "case__policy__client",
        "case__policy__company",
        "assigned_to",
    )
    qs = _date_range(qs, "scheduled_on", start, end)
    state_of = {
        RenewalFollowUpStatus.SCHEDULED: OPEN,
        RenewalFollowUpStatus.COMPLETED: DONE,
        RenewalFollowUpStatus.CANCELLED: CANCELLED,
    }
    for f in qs:
        case = f.case
        state = state_of.get(f.status, OPEN)
        detail = None
        if state == DONE:
            detail = f"Completed on {f.completed_on.isoformat()}" if f.completed_on else "Completed"
        elif state == CANCELLED:
            detail = "Cancelled"
        yield _row(
            source="RENEWAL",
            record_type="RENEWAL_FOLLOW_UP",
            record_id=f.pk,
            due_on=f.scheduled_on,
            due_at=None,
            state=state,
            state_detail=detail,
            name=case.policy.client.name,
            reference=case.term.policy_number,
            link_kind="renewal_case",
            link_id=case.pk,
            now=now,
            today=today,
            outcome_label=f.outcome or None,
            notes=f.notes,
            assigned_to_name=_employee(f.assigned_to),
            policy=case.term.policy_number,
            insurer=case.policy.company.name,
            renewal_due_date=case.due_date.isoformat(),
            case_status_label=case.get_status_display(),
        )


# --- combined list ----------------------------------------------------------------------------


def _wanted(row, status, today_iso):
    if status == "all":
        return True
    if status in ("done", "cancelled"):
        return row["state"] == status.upper()
    if row["state"] != OPEN:
        return False
    if status == "open":
        return True
    if status == "today":
        return row["due_on"] == today_iso
    if status == "upcoming":
        return row["due_on"] > today_iso
    return row["timing"] == "OVERDUE"  # overdue


def _sorted(rows):
    """Open rows earliest first (overdue, today, upcoming); then done / cancelled, latest first."""

    def key(row):
        return (row["due_on"], row["due_at"] or "", row["id"])

    open_rows = sorted((r for r in rows if r["state"] == OPEN), key=key)
    closed = sorted((r for r in rows if r["state"] != OPEN), key=key, reverse=True)
    return open_rows + closed


def combined_follow_ups(*, actor, params, now: datetime | None = None) -> list[dict]:
    """Filters: source (all, prospect, client_call, renewal), status (open [default], overdue,
    today, upcoming, done, cancelled, all), date_from / date_to (due date, IST, inclusive)."""
    _require_access(actor)
    source = _choice(params, "source", ("all", *SOURCES), "all")
    status = _choice(params, "status", STATUSES, "open")
    start, end = _date_param(params, "date_from"), _date_param(params, "date_to")
    if start and end and start > end:
        raise FieldValidationError(fields={"date_to": ["Must be on or after the start date."]})
    now = now or timezone.now()
    today = to_ist(now).date()
    readers = {
        "PROSPECT": (_prospect_follow_ups, _prospect_contacts),
        "CLIENT_CALL": (_client_calls,),
        "RENEWAL": (_renewal_follow_ups,),
        "CFS_LEAD": (_lead_follow_ups,),
    }
    chosen = readers if source == "all" else {SOURCES[source]: readers[SOURCES[source]]}
    rows = [
        row
        for group in chosen.values()
        for reader in group
        for row in reader(actor, start, end, now, today)
    ]
    today_iso = today.isoformat()
    rows = [row for row in rows if _wanted(row, status, today_iso)]
    return _sorted(rows)
