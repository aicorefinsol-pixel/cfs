"""All writes to Insurance prospects. Each public function:
- re-checks the access conditions AND the assigned-only scope (apps.insurance.scope): an id the
  caller may not see answers exactly like one that does not exist (third layer, after the view
  and the selector);
- runs in one transaction with a row lock and a version check (409 on a stale form);
- writes the prospect's append-only history and one audit row per kind of change.

A status change is recorded as its own STATUS_CHANGED event (old, new, actor, time). An edit that
does not change the status never writes a status event.
"""

import unicodedata
import zlib

from django.db import connection, transaction
from django.utils import timezone

from apps.audit.services import record
from apps.clients import confidentiality
from apps.core.errors import FieldValidationError
from apps.org.models import Employee

from . import scope
from .access import has_insurance_access, is_insurance_manager
from .errors import (
    DuplicateProspectFound,
    InsuranceAccessDenied,
    InsuranceFollowUpNotFound,
    ProspectNotFound,
    VersionConflict,
)
from .models import (
    EventKind,
    InsuranceContact,
    InsuranceFollowUp,
    InsuranceOption,
    OptionKind,
    Prospect,
    ProspectConversion,
    ProspectEvent,
    ProspectStatus,
)
from .premium import parse_premium

ENTITY = "insurance_prospect"
AUDIT_CREATED = "insurance.prospect_created"
AUDIT_UPDATED = "insurance.prospect_updated"
AUDIT_STATUS_CHANGED = "insurance.prospect_status_changed"

MAX_NAME = 150
MAX_DETAILS = 200
MAX_REMARKS = 2000
DUPLICATES_SHOWN = 10

_LOCK_NAMESPACE = 7201  # pg_advisory_xact_lock(namespace, key)

EDITABLE = (
    "name",
    "insurance_type",
    "insurance_type_details",
    "source_category",
    "source_details",
    "estimated_premium",
    "initial_remarks",
    "status",
    "responsible_employee",
)


def _require_access(actor) -> None:
    if not has_insurance_access(actor):
        raise InsuranceAccessDenied()


def name_key(name: str) -> str:
    """Duplicate-review key: Unicode-normalised (NFKC), case-folded, spaces collapsed."""
    return " ".join(unicodedata.normalize("NFKC", name).split()).casefold()


def _confirmed(data) -> bool:
    """`confirm_duplicate` must be a real boolean. The API serializer already converts JSON
    true/false; anything else reaching the service (e.g. the string "false") is refused rather
    than treated as truthy."""
    value = data.get("confirm_duplicate", False)
    if not isinstance(value, bool):
        raise FieldValidationError(fields={"confirm_duplicate": ["Must be true or false."]})
    return value


def _id(raw, field: str, message: str) -> int:
    """A positive whole-number id. Booleans and fractions are refused (int(True) would be 1)."""
    if isinstance(raw, bool) or isinstance(raw, float):
        raise FieldValidationError(fields={field: [message]})
    if isinstance(raw, str) and not (raw.strip().isascii() and raw.strip().isdigit()):
        raise FieldValidationError(fields={field: [message]})
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise FieldValidationError(fields={field: [message]}) from None
    if value < 1:
        raise FieldValidationError(fields={field: [message]})
    return value


def _text(data, key, max_len, *, required=False) -> str:
    value = data.get(key)
    value = "" if value is None else str(value).strip()
    if required and not value:
        raise FieldValidationError(fields={key: ["This field is required."]})
    if len(value) > max_len:
        raise FieldValidationError(fields={key: [f"At most {max_len} characters."]})
    return value


def _option(kind: str, raw, field: str, *, current: InsuranceOption | None = None):
    """An active option of `kind`. Keeping the CURRENT value is allowed even if it was
    deactivated since, so an old prospect can still be edited."""
    if raw in (None, ""):
        raise FieldValidationError(fields={field: ["This field is required."]})
    option_id = _id(raw, field, "Choose one of the listed options.")
    if current is not None and current.pk == option_id:
        return current
    option = InsuranceOption.objects.filter(kind=kind, pk=option_id, is_active=True).first()
    if option is None:
        raise FieldValidationError(fields={field: ["Choose one of the listed options."]})
    return option


def _details(option: InsuranceOption, value: str, field: str) -> str:
    if option.requires_details and not value:
        raise FieldValidationError(
            fields={field: [f'Describe it: "{option.label}" needs details.']}
        )
    return value


def _status(raw) -> str:
    if not isinstance(raw, str) or raw not in ProspectStatus.values:
        raise FieldValidationError(fields={"status": ["Not a valid status."]})
    return raw


def _responsible(actor, raw, *, current_id=None, create=False):
    """The responsible employee of a prospect, client or policy (assigned-only model).
    - an Insurance Manager may choose any ACTIVE employee of the Insurance department (INS) who has
      valid Insurance access (active login), keep the current value, or (on edit) leave it empty
      (explicit unassign: manager only);
    - everyone else may choose only themselves (the default on creation), and on edit may not
      change it at all (a hand-over, a claim or an unassign is a manager action).
    Keeping the current value unchanged is always allowed, even if that owner has since lost
    access: only a CHANGE to a bad target is rejected."""
    from apps.org.models import Employee

    from .access import INSURANCE_DEPARTMENT_CODE
    from .renewal_services import assignee_problem

    me = scope.acting_employee(actor)
    if me is None:
        raise InsuranceAccessDenied()
    manager = is_insurance_manager(actor)
    if raw in (None, ""):
        if create:
            return me
        if manager:
            return None
        if current_id is None:
            return None  # blank equals the current state (no owner): nothing is claimed
        raise FieldValidationError(
            fields={
                "responsible_employee": [
                    "Only an Insurance Manager can change the responsible employee."
                ]
            }
        )
    employee_id = _id(raw, "responsible_employee", "Choose an employee from the list.")
    if current_id is not None and employee_id == current_id:
        return Employee.objects.get(pk=employee_id)
    if employee_id == me.pk and (create or manager):
        return me
    if not manager:
        raise FieldValidationError(
            fields={
                "responsible_employee": [
                    "You can assign records only to yourself. An Insurance Manager can assign "
                    "to other employees."
                ]
            }
        )
    employee = (
        Employee.objects.select_related("user", "department")
        .filter(pk=employee_id, is_active=True, department__code=INSURANCE_DEPARTMENT_CODE)
        .first()
    )
    if employee is None or assignee_problem(employee) is not None:
        raise FieldValidationError(
            fields={
                "responsible_employee": [
                    "Choose an active Insurance-department employee with Insurance access."
                ]
            }
        )
    return employee


def _lock_duplicate_key(key: str, type_id: int) -> None:
    """Serialise create/edit for the same name + type, so two concurrent saves cannot both pass
    the duplicate review. Transaction-scoped advisory lock (same technique as leads)."""
    digest = zlib.crc32(f"{type_id}:{key}".encode()) - 2**31
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [_LOCK_NAMESPACE, digest])


def _duplicates(actor, key: str, type_id: int, exclude_id=None) -> list[Prospect]:
    """Only prospects the caller may see: another user's prospects are never revealed."""
    qs = scope.prospects(actor).filter(name_key=key, insurance_type_id=type_id)
    if exclude_id is not None:
        qs = qs.exclude(pk=exclude_id)
    return list(qs.order_by("id")[:DUPLICATES_SHOWN])


def _duplicate_payload(rows) -> list[dict]:
    return [{"id": p.pk, "serial": p.serial, "name": p.name, "status": p.status} for p in rows]


def _review_duplicates(actor, key, type_id, *, confirmed: bool, exclude_id=None) -> list[str]:
    _lock_duplicate_key(key, type_id)
    rows = _duplicates(actor, key, type_id, exclude_id=exclude_id)
    if rows and not confirmed:
        raise DuplicateProspectFound(fields={"duplicates": _duplicate_payload(rows)})
    return [p.serial for p in rows]


def _values(prospect: Prospect) -> dict:
    """Comparable values (ids, not labels)."""
    return {
        "name": prospect.name,
        "insurance_type": prospect.insurance_type_id,
        "insurance_type_details": prospect.insurance_type_details,
        "source_category": prospect.source_category_id,
        "source_details": prospect.source_details,
        "estimated_premium": (
            None if prospect.estimated_premium is None else str(prospect.estimated_premium)
        ),
        "estimated_premium_input": prospect.estimated_premium_input,
        "initial_remarks": prospect.initial_remarks,
        "status": prospect.status,
        "responsible_employee": prospect.responsible_employee_id,
    }


def _display(prospect: Prospect) -> dict:
    """The same values as people read them (labels and names), for history and audit."""
    values = _values(prospect)
    values["insurance_type"] = prospect.insurance_type.label
    values["source_category"] = prospect.source_category.label
    values["responsible_employee"] = (
        prospect.responsible_employee.full_name if prospect.responsible_employee_id else None
    )
    return values


# Audit rows carry no personal data: ids, status and field NAMES only. The full old/new text lives
# in the prospect history (ProspectEvent), which is shown only to users in scope.
_AUDIT_ID_FIELDS = ("insurance_type", "source_category", "responsible_employee")


def _audit_ids(values: dict, names) -> dict:
    return {k: values[k] for k in _AUDIT_ID_FIELDS if k in names}


# --- writes -----------------------------------------------------------------------------------


@transaction.atomic
def create_prospect(*, actor, data: dict, sourced_by=None, admin_sourced: bool = False) -> Prospect:
    """Create a prospect. The ORIGINAL source employee is recorded and never changes.

    `sourced_by` is used only by the company-wide sourcing flow (apps.sourcing): an employee of ANY
    department submits an insurance prospect. It then needs no Insurance access, is created
    unassigned (the Insurance Manager routes it to a processing employee), and `sourced_by` is the
    permanent source employee. Without it, the caller must have Insurance access and is both the
    source and (by default) the processing employee, as before."""
    # `admin_sourced` (apps.sourcing, Dec 2026): an Admin without an employee record created the
    # lead. It is
    # routed exactly like a company-wide lead but has NO source employee, so nobody is credited.
    routed = sourced_by is not None or admin_sourced
    if not routed:
        _require_access(actor)
    # Dec 2026 (DM Insurance lead bug): the guard exists because the DIRECT path runs a duplicate
    # lookup (_review_duplicates) whose answer could depend on a hidden RM-internal record. The
    # routed path (company-wide lead form, any department incl. Digital Marketing, or an Admin
    # without an employee) runs NO lookup, creates the prospect unassigned and reads nothing
    # hidden, so refusing a Digital Marketing user there only broke their Insurance leads.
    if not routed:
        confidentiality.require_unrestricted(actor)  # prospects have no verified CRM link
    name = _text(data, "name", MAX_NAME, required=True)
    insurance_type = _option(
        OptionKind.INSURANCE_TYPE, data.get("insurance_type"), "insurance_type"
    )
    type_details = _details(
        insurance_type,
        _text(data, "insurance_type_details", MAX_DETAILS),
        "insurance_type_details",
    )
    source = _option(OptionKind.SOURCE_CATEGORY, data.get("source_category"), "source_category")
    source_details = _details(source, _text(data, "source_details", MAX_DETAILS), "source_details")
    premium, premium_input = parse_premium(data.get("estimated_premium"))
    remarks = _text(data, "initial_remarks", MAX_REMARKS)
    status = _status(data.get("status") or ProspectStatus.NEW)
    key = name_key(name)
    if not routed:
        responsible = _responsible(actor, data.get("responsible_employee"), create=True)
        source_employee = scope.acting_employee(actor)
        matched = _review_duplicates(actor, key, insurance_type.pk, confirmed=_confirmed(data))
    else:
        status = ProspectStatus.NEW
        responsible, source_employee, matched = None, sourced_by, []
    prospect = Prospect.objects.create(
        name=name,
        name_key=key,
        insurance_type=insurance_type,
        insurance_type_details=type_details,
        source_category=source,
        source_details=source_details,
        estimated_premium=premium,
        estimated_premium_input=premium_input,
        initial_remarks=remarks,
        status=status,
        responsible_employee=responsible,
        source_employee=source_employee,
        created_by=actor,
        updated_by=actor,
    )
    snapshot = _display(prospect)
    changes = {"values": snapshot}
    if matched:
        changes["duplicate_confirmed"] = matched
    ProspectEvent.objects.create(
        prospect=prospect,
        kind=EventKind.CREATED,
        old_status="",
        new_status=prospect.status,
        changes=changes,
        actor=actor,
    )
    record(
        action=AUDIT_CREATED,
        entity_type=ENTITY,
        entity_id=prospect.pk,
        actor=actor,
        new={
            "fields": sorted(_values(prospect)),
            "status": prospect.status,
            **_audit_ids(_values(prospect), _AUDIT_ID_FIELDS),
        },
        extra={"duplicate_confirmed": matched} if matched else None,
    )
    return prospect


@transaction.atomic
def update_prospect(*, actor, prospect_id: int, version: int, data: dict) -> Prospect:
    _require_access(actor)
    unknown = sorted(set(data) - set(EDITABLE) - {"confirm_duplicate"})
    if unknown:
        raise FieldValidationError(fields={k: ["This field cannot be changed."] for k in unknown})
    prospect = (
        # of=("self",): lock only the prospect row. PostgreSQL refuses FOR UPDATE on the nullable
        # side of the outer join that select_related("responsible_employee") needs.
        Prospect.objects.select_for_update(of=("self",))
        .select_related("insurance_type", "source_category", "responsible_employee")
        .filter(pk=prospect_id, pk__in=scope.prospects(actor).values("pk"))
        .first()
    )
    if prospect is None:
        raise ProspectNotFound()
    if prospect.version != version:
        raise VersionConflict()

    confirmed = _confirmed(data)
    before, shown_before = _values(prospect), _display(prospect)
    if "name" in data:
        prospect.name = _text(data, "name", MAX_NAME, required=True)
        prospect.name_key = name_key(prospect.name)
    if "insurance_type" in data:
        prospect.insurance_type = _option(
            OptionKind.INSURANCE_TYPE,
            data["insurance_type"],
            "insurance_type",
            current=prospect.insurance_type,
        )
    if "insurance_type" in data or "insurance_type_details" in data:
        value = (
            _text(data, "insurance_type_details", MAX_DETAILS)
            if "insurance_type_details" in data
            else prospect.insurance_type_details
        )
        prospect.insurance_type_details = _details(
            prospect.insurance_type, value, "insurance_type_details"
        )
    if "source_category" in data:
        prospect.source_category = _option(
            OptionKind.SOURCE_CATEGORY,
            data["source_category"],
            "source_category",
            current=prospect.source_category,
        )
    if "source_category" in data or "source_details" in data:
        value = (
            _text(data, "source_details", MAX_DETAILS)
            if "source_details" in data
            else prospect.source_details
        )
        prospect.source_details = _details(prospect.source_category, value, "source_details")
    if "estimated_premium" in data:
        premium, premium_input = parse_premium(data["estimated_premium"])
        if premium != prospect.estimated_premium:
            prospect.estimated_premium, prospect.estimated_premium_input = premium, premium_input
    if "initial_remarks" in data:
        prospect.initial_remarks = _text(data, "initial_remarks", MAX_REMARKS)
    if "status" in data:
        new_status = _status(data["status"])
        if (
            new_status != prospect.status
            and ProspectConversion.objects.filter(prospect_id=prospect.pk).exists()
        ):
            raise FieldValidationError(
                fields={
                    "status": [
                        "This prospect was converted to a client (policy issued); "
                        "its status can no longer change."
                    ]
                }
            )
        prospect.status = new_status
    if "responsible_employee" in data:
        prospect.responsible_employee = _responsible(
            actor, data["responsible_employee"], current_id=prospect.responsible_employee_id
        )

    after, shown_after = _values(prospect), _display(prospect)
    changed = [k for k in after if after[k] != before[k]]
    if not changed:
        raise FieldValidationError(fields={"non_field_errors": ["Nothing was changed."]})
    details = [k for k in changed if k != "status"]

    matched = []
    if "name" in changed or "insurance_type" in changed:
        matched = _review_duplicates(
            actor,
            prospect.name_key,
            prospect.insurance_type_id,
            confirmed=confirmed,
            exclude_id=prospect.pk,
        )

    prospect.version += 1
    prospect.updated_by = actor
    prospect.save()

    if details:
        diff = {k: {"old": shown_before[k], "new": shown_after[k]} for k in details}
        changes = {"fields": diff}
        if matched:
            changes["duplicate_confirmed"] = matched
        ProspectEvent.objects.create(
            prospect=prospect, kind=EventKind.DETAILS_UPDATED, changes=changes, actor=actor
        )
        record(
            action=AUDIT_UPDATED,
            entity_type=ENTITY,
            entity_id=prospect.pk,
            actor=actor,
            old=_audit_ids(before, details) or None,
            new={"fields": sorted(details), **_audit_ids(after, details)},
            extra={"duplicate_confirmed": matched} if matched else None,
        )
    if "status" in changed:
        ProspectEvent.objects.create(
            prospect=prospect,
            kind=EventKind.STATUS_CHANGED,
            old_status=before["status"],
            new_status=after["status"],
            actor=actor,
        )
        record(
            action=AUDIT_STATUS_CHANGED,
            entity_type=ENTITY,
            entity_id=prospect.pk,
            actor=actor,
            old={"status": before["status"]},
            new={"status": after["status"]},
        )
    return prospect


def create_insurance_contact(*, actor, prospect_id: int, data: dict) -> InsuranceContact:
    """Append an immutable contact log for an insurance prospect."""
    _require_access(actor)

    with transaction.atomic():
        prospect = (
            Prospect.objects.select_for_update(of=("self",))
            .filter(pk=prospect_id, pk__in=scope.prospects(actor).values("pk"))
            .first()
        )
        if prospect is None:
            raise ProspectNotFound()

        contact = InsuranceContact.objects.create(
            prospect=prospect,
            contacted_at=data["contacted_at"],
            mode=data["mode"],
            outcome=data["outcome"],
            notes=data["notes"],
            next_followup_at=data.get("next_followup_at"),
            logged_by=actor,
        )

        record(
            action="insurance.contact_logged",
            entity_type="insurance_contact",
            entity_id=contact.pk,
            actor=actor,
            new={
                "prospect_id": prospect.pk,
                "contacted_at": contact.contacted_at.isoformat(),
                "mode": contact.mode,
                "outcome": contact.outcome,
                "next_followup_at": (
                    contact.next_followup_at.isoformat() if contact.next_followup_at else None
                ),
            },
        )

        return contact


def create_insurance_followup(*, actor, prospect_id: int, scheduled_at) -> InsuranceFollowUp:
    """Create a pending follow-up and snapshot its responsible employee."""
    _require_access(actor)

    with transaction.atomic():
        prospect = (
            Prospect.objects.select_for_update(of=("self",))
            .filter(pk=prospect_id, pk__in=scope.prospects(actor).values("pk"))
            .first()
        )
        if prospect is None:
            raise ProspectNotFound()

        employee = None
        if prospect.responsible_employee_id:
            employee = (
                Employee.objects.select_related("department")
                .filter(pk=prospect.responsible_employee_id)
                .first()
            )

        if employee is None or not employee.is_active:
            raise FieldValidationError(
                fields={
                    "prospect": [
                        "Assign an active employee to this prospect before scheduling a follow-up."
                    ]
                }
            )

        followup = InsuranceFollowUp.objects.create(
            prospect=prospect,
            scheduled_at=scheduled_at,
            assigned_employee=employee,
            status="PENDING",
            created_by=actor,
        )

        record(
            action="insurance.followup_created",
            entity_type="insurance_follow_up",
            entity_id=followup.pk,
            actor=actor,
            new={
                "prospect_id": prospect.pk,
                "scheduled_at": followup.scheduled_at.isoformat(),
                "assigned_employee_id": employee.pk,
                "status": followup.status,
            },
        )

        return followup


def complete_insurance_followup(
    *, actor, followup_id: int, contact_data: dict
) -> InsuranceFollowUp:
    """Complete a pending follow-up, log its contact, and optionally schedule another."""
    _require_access(actor)

    with transaction.atomic():
        followup = (
            InsuranceFollowUp.objects.select_for_update(of=("self",))
            .filter(pk=followup_id, pk__in=scope.prospect_follow_ups(actor).values("pk"))
            .first()
        )
        if followup is None:
            raise InsuranceFollowUpNotFound()

        if followup.status != "PENDING":
            raise FieldValidationError(
                fields={"followup": ["Only pending follow-ups can be completed."]}
            )

        contact = create_insurance_contact(
            actor=actor,
            prospect_id=followup.prospect_id,
            data=contact_data,
        )

        followup.status = "COMPLETED"
        followup.completed_contact = contact
        followup.completed_by = actor
        followup.completed_at = timezone.now()
        followup.save(
            update_fields=[
                "status",
                "completed_contact",
                "completed_by",
                "completed_at",
            ]
        )

        record(
            action="insurance.followup_completed",
            entity_type="insurance_follow_up",
            entity_id=followup.pk,
            actor=actor,
            new={
                "status": followup.status,
                "completed_contact_id": contact.pk,
                "completed_by_id": actor.pk,
                "completed_at": followup.completed_at.isoformat(),
            },
        )

        next_followup_at = contact.next_followup_at
        if next_followup_at is not None:
            create_insurance_followup(
                actor=actor,
                prospect_id=followup.prospect_id,
                scheduled_at=next_followup_at,
            )

        return followup


def cancel_insurance_followup(*, actor, followup_id: int) -> InsuranceFollowUp:
    """Cancel a pending follow-up without deleting its history."""
    _require_access(actor)

    with transaction.atomic():
        followup = (
            InsuranceFollowUp.objects.select_for_update(of=("self",))
            .filter(pk=followup_id, pk__in=scope.prospect_follow_ups(actor).values("pk"))
            .first()
        )
        if followup is None:
            raise InsuranceFollowUpNotFound()

        if followup.status != "PENDING":
            raise FieldValidationError(
                fields={"followup": ["Only pending follow-ups can be cancelled."]}
            )

        followup.status = "CANCELLED"
        followup.cancelled_by = actor
        followup.cancelled_at = timezone.now()
        followup.save(update_fields=["status", "cancelled_by", "cancelled_at"])

        record(
            action="insurance.followup_cancelled",
            entity_type="insurance_follow_up",
            entity_id=followup.pk,
            actor=actor,
            new={
                "status": followup.status,
                "cancelled_by_id": actor.pk,
                "cancelled_at": followup.cancelled_at.isoformat(),
            },
        )

        return followup
