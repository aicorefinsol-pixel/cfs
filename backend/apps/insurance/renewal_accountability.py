"""Who is answerable for a renewal outcome (7 Dec 2026): a client's genuine, documented refusal is
NOT an employee failure; an employee who did not do the timely work IS answerable.

Facts used (all recorded, none invented): the renewal due date; every recorded contact (when it
happened, the client's response, who recorded it); the follow-ups completed; when and how the case
closed; who was responsible. `classify` returns the class and the facts it rests on, so a KPI
report and a screen show the same evidence.

Classes (penalised = counts against the responsible employee in I01 / D_RENEWAL):
  TIMELY_RENEWAL            renewed on or before the due date                          no
  CLIENT_DECLINED           declined; at least one contact was recorded on or before    no
                            the due date (the decision may be recorded after it)
  CLOSED_IN_TIME            lost / declined with the case closed by the due date        no
  EMPLOYEE_NO_TIMELY_CONTACT  declined or lost AFTER the due date, no contact by it     yes
  RENEWED_LATE              renewed after the due date                                  yes
                            (late_client_response=True when contact was timely: whether
                            that is excused is a business decision, left penalised)
  MISSED_DEADLINE           still open after the due date                               yes
"""

from django.conf import settings

from .models import RenewalCaseEvent, RenewalCaseStatus

S = RenewalCaseStatus


def _flag() -> bool:
    return bool(getattr(settings, "INSURANCE_I01_DOCUMENTED_DECLINE_NOT_PENALISED", True))


def _contacts(case, events):
    from django.utils.dateparse import parse_datetime

    out = []
    for e in events:
        if e.event_type != "CONTACT_RECORDED":
            continue
        raw = (e.changes or {}).get("contacted_at")
        when = parse_datetime(raw) if raw else None
        out.append(
            {
                "at": when or e.created_at,
                "response": (e.changes or {}).get("client_response", ""),
                "by": getattr(e.actor, "full_name", None) or str(e.actor_id),
                "recorded_at": e.created_at,
            }
        )
    return out


def classify(case, *, cutoff, tz, events=None) -> dict:
    """`cutoff`: the report's cut-off instant; `tz`: the company timezone for day comparisons."""
    events = list(
        events
        if events is not None
        else RenewalCaseEvent.objects.filter(case=case).select_related("actor").order_by("id")
    )
    contacts = _contacts(case, events)
    due = case.due_date
    timely = [c for c in contacts if c["at"].astimezone(tz).date() <= due]
    closed_on = case.closed_at.astimezone(tz).date() if case.closed_at else None
    closed_by_cutoff = case.closed_at is not None and case.closed_at <= cutoff
    refusal = next((c for c in contacts if c["response"] == "NOT_INTERESTED"), None)
    facts = {
        "due_date": due.isoformat(),
        "closed_on": closed_on.isoformat() if closed_on else None,
        "status": case.status,
        "contacts": len(contacts),
        "first_contact_on": contacts[0]["at"].astimezone(tz).date().isoformat()
        if contacts
        else None,
        "last_contact_on": contacts[-1]["at"].astimezone(tz).date().isoformat()
        if contacts
        else None,
        "timely_contacts": len(timely),
        "client_decision_on": (
            refusal["at"].astimezone(tz).date().isoformat() if refusal else None
        ),
        "responsible": getattr(
            getattr(case, "outcome_owner", None) or getattr(case, "assigned_to", None),
            "full_name",
            None,
        ),
        "late_client_response": False,
    }
    if closed_by_cutoff and case.status == S.RENEWED:
        late = closed_on > due
        return {
            **facts,
            "class": "RENEWED_LATE" if late else "TIMELY_RENEWAL",
            "penalised": late,
            "late_client_response": bool(late and timely),
        }
    if closed_by_cutoff and case.status in (S.DECLINED, S.LOST):
        if closed_on <= due:
            return {**facts, "class": "CLOSED_IN_TIME", "penalised": False}
        if case.status == S.DECLINED and timely and _flag():
            return {**facts, "class": "CLIENT_DECLINED", "penalised": False}
        return {**facts, "class": "EMPLOYEE_NO_TIMELY_CONTACT", "penalised": True}
    return {**facts, "class": "MISSED_DEADLINE", "penalised": True}
