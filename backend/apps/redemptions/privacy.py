"""What the redemption APIs show of people and of event history (privacy policy, Phase 5 final).

Rules, enforced here in the backend and never left to the screens:

- People are shown by DISPLAY NAME only. No user id, employee id, recipient id, review id or
  revision identifier is ever returned (the ids stay in the database and the audit log).
- An event's free-text `reason` and business `reference` are business information and are shown to
  everyone who may read the record.
- The single-person exception (kind, reason, evidence reference) and the `exception_noted` rows are
  GOVERNANCE information: shown only to the Operations handlers and the holders of the existing
  `clients.view_all_clients` permission (Admin, Boss, MIS), never to an RM. No role or permission
  is added; the same two existing rules already decide who may read a request at all.
- The raw `details` JSON of a portfolio-update event is never returned. Each action has an explicit
  allow-list of safe business keys (`OUTCOME_KEYS`); everything else is dropped, and the two
  employee references of a responsibility transfer are turned into display names.
"""

from apps.clients import perms as client_perms
from apps.org.models import Employee

from . import access

EXCEPTION_NOTED = "redemption.exception_noted"
SYSTEM = "System"

# portfolio-update event action -> the only `details` keys that may be shown for it
OUTCOME_KEYS = {
    "pu.item_added": ("amount", "reference", "execution_date", "product_category"),
    "pu.item_voided": ("amount", "reference", "execution_date", "product_category"),
    "pu.correction_added": ("amount", "reference", "execution_date", "product_category"),
    "pu.unable": ("next_followup_on", "requested_followup_on", "moved_to_working_day"),
    "pu.followup_due_sent": (
        "stage",
        "number",
        "threshold_business_days",
        "business_days_elapsed",
        "anchor_date",
    ),
    "pu.reminder_sent": (
        "stage",
        "number",
        "threshold_business_days",
        "business_days_elapsed",
        "anchor_date",
    ),
    "pu.escalation_sent": (
        "stage",
        "number",
        "threshold_business_days",
        "business_days_elapsed",
        "anchor_date",
    ),
    "pu.no_recipient": (
        "stage",
        "number",
        "threshold_business_days",
        "business_days_elapsed",
        "anchor_date",
    ),
    "pu.stage_skipped": ("stage", "number", "threshold_business_days", "sent_instead"),
}


def person_name(user) -> str:
    """A user display name: employee full name, else the login name, else Staff member."""
    if user is None:
        return SYSTEM
    employee = getattr(user, "employee", None)
    if employee is not None and employee.full_name:
        return employee.full_name
    return f"{user.first_name} {user.last_name}".strip() or "Staff member"


def sees_governance(user) -> bool:
    """Existing rules only: an Operations handler, or a holder of clients.view_all_clients."""
    return bool(
        user is not None
        and user.is_authenticated
        and (access.is_handler(user) or user.has_perm(client_perms.VIEW_ALL_CLIENTS))
    )


def request_event(event, governance: bool) -> dict | None:
    """One request / execution event as the API shows it; None when this reader may not see it."""
    if event.action == EXCEPTION_NOTED and not governance:
        return None
    row = {
        "id": event.pk,
        "action": event.action,
        "from_status": event.from_status,
        "to_status": event.to_status,
        "actor": {"name": person_name(event.actor)},
        "reason": event.reason,
        "reference": event.reference,
        "created_at": event.created_at,
        "exception_kind": "",
        "exception_reason": "",
        "exception_reference": "",
    }
    if governance:
        row.update(
            exception_kind=event.exception_kind,
            exception_reason=event.exception_reason,
            exception_reference=event.exception_reference,
        )
    return row


def request_events(queryset, user) -> list[dict]:
    governance = sees_governance(user)
    rows = (
        request_event(e, governance)
        for e in queryset.select_related("actor", "actor__employee").order_by("created_at", "pk")
    )
    return [r for r in rows if r is not None]


def _employee_names(ids) -> dict:
    ids = {int(i) for i in ids if i is not None}
    return {e.pk: e.full_name for e in Employee.objects.filter(pk__in=ids)}


def portfolio_events(events) -> list[dict]:
    """Portfolio-update events with an allow-listed `outcome` instead of the raw details."""
    events = list(events)
    transfers = [e.details or {} for e in events if e.action == "pu.responsibility_transferred"]
    names = _employee_names(
        [d.get("from_rm") for d in transfers] + [d.get("to_rm") for d in transfers]
    )
    rows = []
    for e in events:
        details = e.details or {}
        if e.action == "pu.responsibility_transferred":
            outcome = {
                "from_rm_name": names.get(details.get("from_rm"), ""),
                "to_rm_name": names.get(details.get("to_rm"), ""),
            }
        else:
            outcome = {k: details[k] for k in OUTCOME_KEYS.get(e.action, ()) if k in details}
        rows.append(
            {
                "id": e.pk,
                "action": e.action,
                "stage_key": e.stage_key,
                "from_status": e.from_status,
                "to_status": e.to_status,
                "reason": e.reason,
                "reference": e.reference,
                "actor_name": person_name(e.actor),
                "outcome": outcome or None,
                "created_at": e.created_at,
            }
        )
    return rows
