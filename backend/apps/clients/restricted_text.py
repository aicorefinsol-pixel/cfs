"""Typed text on records with NO reliable client link (RM-internal client confidentiality).

A task, an overdue reason, a leave reason, an IAP record or a notice can mention a client, and
nothing in the data says which one. Text is never searched for names, numbers or PANs. Instead,
for a Digital Marketing holder (apps.clients.confidentiality), what people typed on those
records is replaced by one fixed placeholder - including their own, because later edits by
others cannot be told apart reliably. The record itself, its dates, status and owner stay, so
work can still be tracked.

There are two exceptions. Text PROVEN to be recurring-task setup: a scheduled task whose title or
description still equals, exactly, what its schedule or responsibility generates. If it was
edited, or the setup changed since, it is hidden (fail closed). And a task the reader is the
assignee or creator of (approved Dec 2026, apps/tasks/policy.reads_own_task_text): its title,
description, every comment (colleagues' too) and attachment file names are readable, and PNG/JPG
files can be previewed inline. Downloads stay refused, the text stays read-only for them, and a
task seen only through a team or all-tasks permission keeps the placeholder.

Everyone else sees everything, unchanged. Nothing stored is modified."""

from apps.core.request_context import current_request_context

from . import confidentiality

HIDDEN_TEXT = "Not available"


def viewer_is_restricted(context=None) -> bool:
    """Whether the reader of the current response is restricted. Taken from the serializer's
    request, else the request being served; remembered on that request only. With no request
    (a scheduled job) there is no reader to restrict."""
    request = (context or {}).get("request") or current_request_context().request
    if request is None:
        return False
    cached = getattr(request, "_cfs_text_restricted", None)
    if cached is None:
        cached = confidentiality.is_restricted_viewer(getattr(request, "user", None))
        if getattr(request, "user", None) is not None and request.user.is_authenticated:
            request._cfs_text_restricted = cached
    return cached


def placeholder(value):
    """The hidden form of a value, keeping its shape; empty values stay empty."""
    if value in (None, "", [], {}):
        return value
    if isinstance(value, str):
        return HIDDEN_TEXT
    if isinstance(value, dict):
        return {}
    if isinstance(value, list):
        return []
    return None


class HidesTypedText:
    """Serializer mixin (list it first). `typed_text_fields` are replaced for a restricted
    reader unless `keeps_text` proves the value is safe."""

    typed_text_fields: tuple = ()

    def keeps_text(self, instance, field: str) -> bool:
        return False

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if viewer_is_restricted(self.context):
            for field in self.typed_text_fields:
                if field in data and not self.keeps_text(instance, field):
                    data[field] = placeholder(data[field])
        return data


def is_setup_text(task, field: str) -> bool:
    """True only when this scheduled task's `field` is exactly what the recurring setup
    generates (recurring task generation: "<schedule title> - <date>"; the schedule's
    description, else the responsibility's)."""
    from apps.tasks.models import TaskSource

    if (
        task is None
        or task.source != TaskSource.SCHEDULED
        or task.schedule_id is None
        or task.occurrence_date is None
    ):
        return False
    schedule = task.schedule
    if field == "title":
        return task.title == f"{schedule.title} \u2014 {task.occurrence_date:%d %b %Y}"
    if field == "description":
        responsibility = task.responsibility
        generated = schedule.description or (responsibility.description if responsibility else "")
        return task.description == generated
    return False


# --- audit values ------------------------------------------------------------------------------

# Entity types whose recorded values are mostly typed by people: no value is shown at all.
TYPED_AUDIT_PREFIXES = ("task", "overdue_case", "leave_", "approved_leave", "crm_iap")
# Context keys that say who acted; everything else in such a row's context is dropped.
AUDIT_ACTOR_KEYS = ("actor_email", "user_agent")
# For every other entity type: the keys under which typed text is recorded.
TYPED_AUDIT_KEYS = frozenset(
    """title description reason note notes remark remarks comment body evidence evidence_ref
    evidence_reference explanation review_remark decision_note decision_reason blocked_reason
    cancelled_reason cancel_reason close_reason reversal_reason rejection_reason
    withdrawal_reason resolution_note added_reason removed_reason correction_reason
    corrective_action discussion work_completed topic venue company attendees address
    contact_name contact_mobile contact_email original_filename filename detail""".split()
)


def _scrub(value):
    if isinstance(value, dict):
        return {
            key: placeholder(item) if str(key).lower() in TYPED_AUDIT_KEYS else _scrub(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    return value


def redact_audit_row(entity_type: str, data: dict) -> dict:
    """An audit row as a restricted reader gets it: who did what, to which record and when.
    `data` is the serialized row; the stored row is untouched."""
    cleaned = dict(data)
    typed = str(entity_type).startswith(TYPED_AUDIT_PREFIXES)
    for field in ("old_value", "new_value"):
        if field in cleaned:
            cleaned[field] = None if typed else _scrub(cleaned[field])
    context = cleaned.get("context")
    if isinstance(context, dict):
        if typed:
            cleaned["context"] = {k: v for k, v in context.items() if k in AUDIT_ACTOR_KEYS}
        else:
            cleaned["context"] = _scrub(context)
    for field in ("reason", "note"):  # serializers that lift a typed value out of the row
        if field in cleaned:
            cleaned[field] = placeholder(cleaned[field])
    return cleaned
