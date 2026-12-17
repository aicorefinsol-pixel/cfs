"""Insurance Client call log / call history (4 Nov 2026, approved plan Part E, D4-D8).

A call is always recorded against an existing Insurance Client (the Insurance Client Master,
separate from apps.clients). Nothing here reads or writes CRM activities, lead calls, prospect
contacts, prospect follow-ups, renewal follow-ups or tasks, and nothing creates a call row
automatically: rows are created only by an explicit "Add call log" request.

Rules (approved):
- view and add: only for a client the caller may see (apps.insurance.scope). Entries are listed to
  the client's responsible employee (all of them) and otherwise only to whoever logged them;
- `called_by` is the signed-in user and `called_at` the time of logging, both set here;
- edit (D5-A): the creator edits their own entries, except the call date and time; an Insurance
  Manager (apps.insurance.renewal_services.is_renewal_manager) edits any entry, including the call
  date and time. Nobody deletes (database trigger, migration 0013);
- every edit runs in one transaction, locks the row, checks its version (409 on a stale form) and
  writes an append-only InsuranceClientEvent "CALL_LOG_EDITED" with old and new values (D7-A:
  creations are not repeated in the client history; the call list is their record);
- `next_follow_up_on` is informational only (D8-A).
General audit rows carry ids and field names only (no personal data, as for client changes).
"""

from datetime import date, datetime

from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.core.errors import FieldValidationError
from apps.core.timeutils import to_ist

from . import scope
from .access import has_insurance_access
from .errors import (
    InsuranceAccessDenied,
    InsuranceClientCallEditDenied,
    InsuranceClientCallNotFound,
    InsuranceClientNotFound,
    InsuranceRecordVersionConflict,
)
from .models import InsuranceClient, InsuranceClientCall, InsuranceClientEvent
from .renewal_services import is_renewal_manager

CALL_LOG_EDITED = "CALL_LOG_EDITED"
MAX_NOTES = 2000
MAX_CONTACT = 150
CREATE_FIELDS = (
    "call_type",
    "contact_person",
    "duration_minutes",
    "notes",
    "outcome",
    "next_follow_up_on",
)
EDIT_FIELDS = CREATE_FIELDS + ("called_at",)


def _require_access(actor) -> None:
    if not has_insurance_access(actor):
        raise InsuranceAccessDenied()


def can_edit(actor, call) -> bool:
    return call.called_by_id == actor.pk or is_renewal_manager(actor)


def can_correct_time(actor) -> bool:
    return is_renewal_manager(actor)


def _client_or_404(actor, client_id) -> InsuranceClient:
    client = scope.clients(actor).filter(pk=client_id).first()
    if client is None:
        raise InsuranceClientNotFound()
    return client


def _choice(data, key, choices, label) -> str:
    value = data.get(key)
    if value not in dict(choices):
        raise FieldValidationError(fields={key: [f"Choose a valid {label}."]})
    return value


def _required_text(data, key, max_len, label) -> str:
    value = "" if data.get(key) is None else str(data.get(key)).strip()
    if not value:
        raise FieldValidationError(fields={key: [f"{label} is required."]})
    if len(value) > max_len:
        raise FieldValidationError(fields={key: [f"At most {max_len} characters."]})
    return value


def _duration(data):
    value = data.get("duration_minutes")
    if value in (None, ""):
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise FieldValidationError(fields={"duration_minutes": ["Enter whole minutes."]})
    if value < 0 or value > InsuranceClientCall.MAX_DURATION_MINUTES:
        raise FieldValidationError(
            fields={
                "duration_minutes": [
                    f"Enter 0 to {InsuranceClientCall.MAX_DURATION_MINUTES} minutes."
                ]
            }
        )
    return value


def _called_at(value, now) -> datetime:
    if not isinstance(value, datetime) or timezone.is_naive(value):
        raise FieldValidationError(fields={"called_at": ["Enter the date and time of the call."]})
    if value > now:
        raise FieldValidationError(fields={"called_at": ["The call time cannot be in the future."]})
    return value


def _follow_up(value, called_at) -> date | None:
    if value in (None, ""):
        return None
    if not isinstance(value, date) or isinstance(value, datetime):
        raise FieldValidationError(fields={"next_follow_up_on": ["Enter a date."]})
    if value < to_ist(called_at).date():
        raise FieldValidationError(
            fields={"next_follow_up_on": ["The next follow-up cannot be before the call date."]}
        )
    return value


def _values(call) -> dict:
    return {
        "called_at": call.called_at.isoformat(),
        "call_type": call.call_type,
        "contact_person": call.contact_person,
        "duration_minutes": call.duration_minutes,
        "notes": call.notes,
        "outcome": call.outcome,
        "next_follow_up_on": call.next_follow_up_on.isoformat() if call.next_follow_up_on else None,
    }


def _audit(action, call, actor, fields=None) -> None:
    record(
        action=action,
        entity_type="insurance_client_call",
        entity_id=call.pk,
        actor=actor,
        new={"fields": sorted(fields)} if fields else None,
        extra={"client_id": call.client_id},
    )


def calls_for_client(*, actor, client_id):
    """Newest first. 404 when the client does not exist."""
    _require_access(actor)
    _client_or_404(actor, client_id)
    return (
        scope.calls(actor)
        .filter(client_id=client_id)
        .select_related("called_by", "updated_by")
        .order_by("-called_at", "-id")
    )


@transaction.atomic
def log_call(*, actor, client_id, data: dict) -> InsuranceClientCall:
    _require_access(actor)
    unknown = sorted(set(data) - set(CREATE_FIELDS))
    if unknown:
        raise FieldValidationError(fields={k: ["This field cannot be set."] for k in unknown})
    client = _client_or_404(actor, client_id)
    now = timezone.now()
    call = InsuranceClientCall.objects.create(
        client=client,
        called_at=now,
        called_by=actor,
        call_type=_choice(data, "call_type", InsuranceClientCall.CallType.choices, "call type"),
        contact_person=_required_text(data, "contact_person", MAX_CONTACT, "Contact person"),
        duration_minutes=_duration(data),
        notes=_required_text(data, "notes", MAX_NOTES, "Discussion notes"),
        outcome=_choice(data, "outcome", InsuranceClientCall.Outcome.choices, "outcome"),
        next_follow_up_on=_follow_up(data.get("next_follow_up_on"), now),
        updated_by=actor,
    )
    _audit("insurance.client_call_logged", call, actor)
    return call


@transaction.atomic
def edit_call(*, actor, client_id, call_id, version, data: dict) -> InsuranceClientCall:
    _require_access(actor)
    unknown = sorted(set(data) - set(EDIT_FIELDS))
    if unknown:
        raise FieldValidationError(fields={k: ["This field cannot be changed."] for k in unknown})
    call = (
        InsuranceClientCall.objects.select_for_update(of=("self",))
        .filter(pk=call_id, client_id=client_id, pk__in=scope.calls(actor).values("pk"))
        .first()
    )
    if call is None:  # also when the call belongs to another client: no existence leak
        raise InsuranceClientCallNotFound()
    if not can_edit(actor, call):
        raise InsuranceClientCallEditDenied()
    if "called_at" in data and not can_correct_time(actor):
        raise InsuranceClientCallEditDenied(
            message="Only an Insurance Manager can correct the call date and time."
        )
    if call.version != version:
        raise InsuranceRecordVersionConflict()
    before = _values(call)
    if "called_at" in data:
        call.called_at = _called_at(data["called_at"], timezone.now())
    if "call_type" in data:
        call.call_type = _choice(
            data, "call_type", InsuranceClientCall.CallType.choices, "call type"
        )
    if "contact_person" in data:
        call.contact_person = _required_text(data, "contact_person", MAX_CONTACT, "Contact person")
    if "duration_minutes" in data:
        call.duration_minutes = _duration(data)
    if "notes" in data:
        call.notes = _required_text(data, "notes", MAX_NOTES, "Discussion notes")
    if "outcome" in data:
        call.outcome = _choice(data, "outcome", InsuranceClientCall.Outcome.choices, "outcome")
    if "next_follow_up_on" in data:
        call.next_follow_up_on = _follow_up(data["next_follow_up_on"], call.called_at)
    elif "called_at" in data and call.next_follow_up_on is not None:
        _follow_up(call.next_follow_up_on, call.called_at)  # still on or after the call date
    after = _values(call)
    changes = {k: {"old": before[k], "new": after[k]} for k in after if before[k] != after[k]}
    if not changes:
        raise FieldValidationError(fields={"non_field_errors": ["Nothing was changed."]})
    call.version += 1
    call.updated_by = actor
    call.save()
    InsuranceClientEvent.objects.create(
        client_id=call.client_id,
        event_type=CALL_LOG_EDITED,
        changes={"call_id": call.pk, "fields": changes},
        actor=actor,
    )
    _audit("insurance.client_call_edited", call, actor, fields=changes)
    return call
