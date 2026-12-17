"""Leave Management Phase 1 services: policy versions, leave years, resolution and the
working-day snapshot foundation. Every write is one transaction with its audit row; every service
re-checks its permission (the API checks it too). Nothing here is granted to any role, creates a
request, a balance or a ledger entry, or touches performance.ApprovedLeave.
"""

from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.audit.services import record
from apps.core.errors import FieldValidationError

from . import perms, policy, snapshots
from .errors import (
    IncompleteConfiguration,
    LeaveNotFound,
    LeavePermissionDenied,
    LeaveStateError,
    LeaveYearVersionConflict,
    MakerCheckerViolation,
    PeriodOverlap,
    SnapshotExists,
    SnapshotIntegrityError,
)
from .models import (
    CalendarSnapshot,
    Consumption,
    EntitlementMethod,
    LapseRule,
    LeaveEntitlement,
    LeavePolicyVersion,
    LeaveType,
    LeaveYearConfig,
    LifecycleStatus,
    WorkingDaySnapshot,
)

POLICY_ENTITY = "leave_policy_version"
YEAR_ENTITY = "leave_year_config"
SNAPSHOT_ENTITY = "leave_working_day_snapshot"
REFUSED = "leave.configuration_refused"

_DECIMALS = ("annual_credit_days", "monthly_accrual_days", "carry_forward_limit_days")
_SMALL_INTS = ("notice_days", "emergency_window_days", "carry_forward_expiry_months")
_CHOICES = {
    "weekly_off_consumption": Consumption,
    "public_holiday_consumption": Consumption,
    "non_working_saturday_consumption": Consumption,
    "special_working_day_consumption": Consumption,
    "entitlement_method": EntitlementMethod,
    "lapse_rule": LapseRule,
}
_YEAR_INTS = policy.YEAR_CONFIG_FIELDS


# --- shared helpers ---

YEAR_VERSION_LOCK = "leave_year_version"
YEAR_LOCK = "leave_year"  # the key leave_year_overlap_guard (migration 0003) takes itself
YEAR_OVERLAP_TEXT = "two ACTIVE leave-year configurations never overlap in date"
YEAR_VERSION_CONSTRAINT = "leave_year_config_version"  # prefix of the unique-version constraint
ORIGINAL_SNAPSHOT_CONSTRAINT = "leave_wdsnap_one_original"


def _advisory_lock(key: str) -> None:
    """A transaction-scoped advisory lock (released at commit or rollback). It serialises only the
    operations that name the same key; PostgreSQL only (the tests that need it run there)."""
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [key])


def _violated_constraint(error: IntegrityError) -> str:
    """The name of the constraint a failed statement violated ('' when the driver gives none)."""
    return getattr(getattr(error.__cause__, "diag", None), "constraint_name", None) or ""


def _require(actor, perm: str, attempted: str, *, entity_type="leave", entity_id="") -> None:
    if actor is not None and getattr(actor, "is_authenticated", False) and actor.has_perm(perm):
        return
    if actor is not None and getattr(actor, "is_authenticated", False):
        record(
            action=REFUSED,
            entity_type=entity_type,
            entity_id=entity_id,
            actor=actor,
            new={"attempted": attempted, "refused": True, "permission": perm},
        )
    raise LeavePermissionDenied()


def _text(value, field: str, message: str, max_length: int = 1000) -> str:
    value = (value or "").strip() if isinstance(value, str) else ""
    if not value:
        raise FieldValidationError(fields={field: [message]})
    if len(value) > max_length:
        raise FieldValidationError(fields={field: [f"At most {max_length} characters."]})
    return value


def _date(value, field: str):
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise FieldValidationError(fields={field: ["Use a date as YYYY-MM-DD."]}) from None


def _clean_policy_values(values: dict) -> dict:
    """Validated, typed values for the keys given (a missing key is left alone)."""
    cleaned = {}
    for name, raw in values.items():
        if name in _CHOICES:
            if raw in (None, ""):
                cleaned[name] = ""
            elif raw not in _CHOICES[name].values:
                raise FieldValidationError(
                    fields={name: [f"Use one of: {', '.join(_CHOICES[name].values)}."]}
                )
            else:
                cleaned[name] = raw
        elif name in _DECIMALS:
            if raw in (None, ""):
                cleaned[name] = None
            else:
                try:
                    cleaned[name] = Decimal(str(raw)).quantize(Decimal("0.01"))
                except (InvalidOperation, ValueError):
                    raise FieldValidationError(fields={name: ["Enter a number of days."]}) from None
                if cleaned[name] < 0 or cleaned[name] >= Decimal("10000"):
                    raise FieldValidationError(
                        fields={name: ["Enter 0 or more days (below 10,000)."]}
                    )
        elif name in _SMALL_INTS:
            if raw in (None, ""):
                cleaned[name] = None
            elif (
                isinstance(raw, bool)
                or not str(raw).lstrip("-").isdigit()
                or int(raw) < 0
                or int(raw) > 32000
            ):
                raise FieldValidationError(fields={name: ["Enter a whole number, 0 or more."]})
            else:
                cleaned[name] = int(raw)
        elif name == "carry_forward_allowed":
            if raw in (None, ""):
                cleaned[name] = None
            elif isinstance(raw, bool):
                cleaned[name] = raw
            else:
                raise FieldValidationError(fields={name: ["Choose yes or no."]})
        else:
            raise FieldValidationError(fields={name: ["Unknown setting."]})
    return cleaned


def _policy_snapshot(row) -> dict:
    data = policy.policy_payload(row, row.leave_type.code)
    data.update(
        {
            "status": row.status,
            "effective_to": row.effective_to.isoformat() if row.effective_to else None,
            "note": row.note,
        }
    )
    return data


def _year_snapshot(row) -> dict:
    data = policy.year_payload(row)
    data.update(
        {
            "status": row.status,
            "effective_to": row.effective_to.isoformat() if row.effective_to else None,
            "note": row.note,
        }
    )
    return data


def _check_period(effective_from, effective_to) -> None:
    if effective_to is not None and effective_from is None:
        raise FieldValidationError(
            fields={"effective_from": ["Give the start date before an end date."]}
        )
    if effective_to is not None and effective_to < effective_from:
        raise FieldValidationError(fields={"effective_to": ["Must be on or after the start."]})


def _raise_missing(missing: dict) -> None:
    raise IncompleteConfiguration(fields={k: [v] for k, v in missing.items()})


# --- leave policy versions ---


def _locked_policy(pk) -> LeavePolicyVersion:
    row = (
        LeavePolicyVersion.objects.select_for_update(of=("self",))
        .select_related("leave_type")
        .filter(pk=pk)
        .first()
    )
    if row is None:
        raise LeaveNotFound()
    return row


def _apply_policy_values(row, *, values, effective_from, effective_to, note, set_period):
    cleaned = _clean_policy_values(values)
    for name, value in cleaned.items():
        setattr(row, name, value)
    if set_period:
        row.effective_from, row.effective_to = effective_from, effective_to
    if note is not None:
        row.note = (note or "").strip()[:2000]
    _check_period(row.effective_from, row.effective_to)
    bad = policy.inconsistencies(row, generates_balance=row.leave_type.generates_balance)
    if bad:
        raise FieldValidationError(fields={k: [v] for k, v in bad.items()})
    if not row.leave_type.generates_balance:
        # Leave without pay: carry-forward is NOT APPLICABLE, stored as false. A request for true
        # was refused above; an omitted or null value is normalised here, so no user ever has to
        # configure it and activation never waits on it.
        row.carry_forward_allowed = False


def create_draft_policy(
    *,
    actor,
    leave_type_code: str,
    values: dict | None = None,
    effective_from=None,
    effective_to=None,
    note: str = "",
) -> LeavePolicyVersion:
    _require(actor, perms.CONFIGURE_POLICY, "create_leave_policy_draft", entity_type=POLICY_ENTITY)
    with transaction.atomic():
        leave_type = LeaveType.objects.select_for_update().filter(code=leave_type_code).first()
        if leave_type is None or not leave_type.is_active:
            raise FieldValidationError(fields={"leave_type": ["Choose an active leave type."]})
        last = (
            LeavePolicyVersion.objects.filter(leave_type=leave_type)
            .order_by("-version")
            .values_list("version", flat=True)
            .first()
            or 0
        )
        row = LeavePolicyVersion(
            leave_type=leave_type, version=last + 1, created_by=actor, editor_ids=[actor.pk]
        )
        row.leave_type = leave_type
        _apply_policy_values(
            row,
            values=values or {},
            effective_from=_date(effective_from, "effective_from"),
            effective_to=_date(effective_to, "effective_to"),
            note=note,
            set_period=True,
        )
        row.save()
        record(
            action="leave.policy_created",
            entity_type=POLICY_ENTITY,
            entity_id=row.pk,
            actor=actor,
            new=_policy_snapshot(row),
        )
    return row


def update_draft_policy(
    *,
    actor,
    policy_id: int,
    values: dict | None = None,
    effective_from="__keep__",
    effective_to="__keep__",
    note: str | None = None,
) -> LeavePolicyVersion:
    _require(
        actor,
        perms.CONFIGURE_POLICY,
        "update_leave_policy_draft",
        entity_type=POLICY_ENTITY,
        entity_id=policy_id,
    )
    with transaction.atomic():
        row = _locked_policy(policy_id)
        if row.status != LifecycleStatus.DRAFT:
            raise LeaveStateError(
                "Only a DRAFT policy version can be edited; an active version "
                "never changes - prepare a new version."
            )
        old = _policy_snapshot(row)
        if actor.pk not in (row.editor_ids or []):
            row.editor_ids = [*(row.editor_ids or []), actor.pk]  # maker-checker: an editor too
        keep = "__keep__"
        _apply_policy_values(
            row,
            values=values or {},
            effective_from=row.effective_from
            if effective_from == keep
            else _date(effective_from, "effective_from"),
            effective_to=row.effective_to
            if effective_to == keep
            else _date(effective_to, "effective_to"),
            note=note,
            set_period=True,
        )
        row.save()
        record(
            action="leave.policy_updated",
            entity_type=POLICY_ENTITY,
            entity_id=row.pk,
            actor=actor,
            old=old,
            new=_policy_snapshot(row),
        )
    return row


def delete_draft_policy(*, actor, policy_id: int, reason: str) -> None:
    _require(
        actor,
        perms.CONFIGURE_POLICY,
        "delete_leave_policy_draft",
        entity_type=POLICY_ENTITY,
        entity_id=policy_id,
    )
    reason = _text(reason, "reason", "Give the reason for discarding the draft.")
    with transaction.atomic():
        row = _locked_policy(policy_id)
        if row.status != LifecycleStatus.DRAFT:
            raise LeaveStateError("Only a DRAFT policy version can be discarded.")
        old = _policy_snapshot(row)
        row.delete()
        record(
            action="leave.policy_draft_discarded",
            entity_type=POLICY_ENTITY,
            entity_id=policy_id,
            actor=actor,
            old=old,
            new={"reason": reason},
        )


def _overlapping_active_policy(row):
    return (
        LeavePolicyVersion.objects.filter(leave_type=row.leave_type, status=LifecycleStatus.ACTIVE)
        .exclude(pk=row.pk)
        .select_for_update(of=("self",))
    )


class _MakerChecker(Exception):
    """Raised inside the activation transaction so it rolls back; the refusal is audited after."""


def activate_policy(*, actor, policy_id: int, reason: str) -> LeavePolicyVersion:
    """Activate a DRAFT policy version. Maker-checker: the user who prepared or edited it (any
    recorded editor) can never activate it. A refused attempt changes nothing - the version stays
    a DRAFT with no digest - and is audited in its own write after the rollback."""
    _require(
        actor,
        perms.ACTIVATE_POLICY,
        "activate_leave_policy",
        entity_type=POLICY_ENTITY,
        entity_id=policy_id,
    )
    try:
        return _activate_policy(actor=actor, policy_id=policy_id, reason=reason)
    except _MakerChecker:
        record(
            action=REFUSED,
            entity_type=POLICY_ENTITY,
            entity_id=policy_id,
            actor=actor,
            new={"attempted": "activate_leave_policy", "refused": True, "reason": "maker_checker"},
        )
        raise MakerCheckerViolation() from None


def _activate_policy(*, actor, policy_id: int, reason: str) -> LeavePolicyVersion:
    reason = _text(reason, "reason", "Give the reason for activating this version.")
    with transaction.atomic():
        # serialise activations per leave type (the database trigger enforces it as well)
        locked_type = LeaveType.objects.select_for_update().get(
            pk=LeavePolicyVersion.objects.values_list("leave_type_id", flat=True).get(pk=policy_id)
        )
        row = _locked_policy(policy_id)
        row.leave_type = locked_type
        if row.status != LifecycleStatus.DRAFT:
            raise LeaveStateError("Only a DRAFT policy version can be activated.")
        if policy.is_maker(actor.pk, row.created_by_id, row.editor_ids):
            raise _MakerChecker()
        missing = policy.missing_for_activation(
            row, generates_balance=locked_type.generates_balance
        )
        if missing:
            _raise_missing(missing)
        for other in _overlapping_active_policy(row):
            if policy.periods_overlap(
                row.effective_from, row.effective_to, other.effective_from, other.effective_to
            ):
                raise PeriodOverlap(
                    f"Version {other.version} is active from {other.effective_from} "
                    f"{'to ' + str(other.effective_to) if other.effective_to else 'with no end'}"
                    "; end-date it before activating a version that overlaps it."
                )
        old = _policy_snapshot(row)
        row.status = LifecycleStatus.ACTIVE
        row.activated_by, row.activated_at = actor, timezone.now()
        row.activation_reason = reason
        row.params_digest = policy.digest_of(policy.policy_payload(row, locked_type.code))
        row.save()
        record(
            action="leave.policy_activated",
            entity_type=POLICY_ENTITY,
            entity_id=row.pk,
            actor=actor,
            old=old,
            new={**_policy_snapshot(row), "reason": reason, "params_digest": row.params_digest},
        )
    return row


def end_date_policy(*, actor, policy_id: int, effective_to, reason: str) -> LeavePolicyVersion:
    """End an ACTIVE version on a date (once). It stays ACTIVE for the dates it covered."""
    _require(
        actor,
        perms.ACTIVATE_POLICY,
        "end_date_leave_policy",
        entity_type=POLICY_ENTITY,
        entity_id=policy_id,
    )
    reason = _text(reason, "reason", "Give the reason for ending this version.")
    day = _date(effective_to, "effective_to")
    if day is None:
        raise FieldValidationError(fields={"effective_to": ["Give the last day."]})
    with transaction.atomic():
        row = _locked_policy(policy_id)
        if row.status != LifecycleStatus.ACTIVE:
            raise LeaveStateError("Only an ACTIVE policy version can be end-dated.")
        if row.effective_to is not None:
            raise LeaveStateError("This version already has an end date.")
        if day < row.effective_from:
            raise FieldValidationError(
                fields={"effective_to": ["Must be on or after the start of the version."]}
            )
        if LeaveEntitlement.objects.filter(
            policy_version=row, status__in=["DRAFT", "VERIFIED"], effective_from__gt=day
        ).exists():
            raise FieldValidationError(
                fields={
                    "effective_to": [
                        "Employee entitlements already keep this version after that date; end-date "
                        "it no earlier than their effective dates (or have them corrected first)."
                    ]
                }
            )
        old = _policy_snapshot(row)
        row.effective_to, row.ended_by, row.ended_at = day, actor, timezone.now()
        row.save()
        record(
            action="leave.policy_end_dated",
            entity_type=POLICY_ENTITY,
            entity_id=row.pk,
            actor=actor,
            old=old,
            new={**_policy_snapshot(row), "reason": reason},
        )
    return row


def retire_policy(*, actor, policy_id: int, reason: str) -> LeavePolicyVersion:
    _require(
        actor,
        perms.ACTIVATE_POLICY,
        "retire_leave_policy",
        entity_type=POLICY_ENTITY,
        entity_id=policy_id,
    )
    reason = _text(reason, "reason", "Give the reason for retiring this version.")
    with transaction.atomic():
        row = _locked_policy(policy_id)
        if row.status != LifecycleStatus.ACTIVE:
            raise LeaveStateError("Only an ACTIVE policy version can be retired.")
        old = _policy_snapshot(row)
        row.status = LifecycleStatus.RETIRED
        row.retired_by, row.retired_at, row.retirement_reason = actor, timezone.now(), reason
        row.save()
        record(
            action="leave.policy_retired",
            entity_type=POLICY_ENTITY,
            entity_id=row.pk,
            actor=actor,
            old=old,
            new={**_policy_snapshot(row), "reason": reason},
        )
    return row


def resolve_policy(leave_type_code: str, day: date) -> policy.Resolution:
    """The ONE active policy version covering `day`, or an UNCONFIGURED / CONFLICT state."""
    leave_type = LeaveType.objects.filter(code=leave_type_code).first()
    if leave_type is None:
        return policy.Resolution(policy.UNCONFIGURED, None, "Unknown leave type.")
    rows = list(
        LeavePolicyVersion.objects.filter(leave_type=leave_type, status=LifecycleStatus.ACTIVE)
    )
    return policy.resolve(rows, day, what=f"{leave_type.code} policy")


# --- leave year ---


def _locked_year(pk) -> LeaveYearConfig:
    row = LeaveYearConfig.objects.select_for_update().filter(pk=pk).first()
    if row is None:
        raise LeaveNotFound()
    return row


def _clean_year_values(values: dict) -> dict:
    cleaned = {}
    for name, raw in values.items():
        if name not in _YEAR_INTS:
            raise FieldValidationError(fields={name: ["Unknown setting."]})
        if raw in (None, ""):
            cleaned[name] = None
        elif isinstance(raw, bool) or not str(raw).isdigit():
            raise FieldValidationError(fields={name: ["Enter a whole number."]})
        else:
            cleaned[name] = int(raw)
    return cleaned


def _apply_year_values(row, *, values, effective_from, effective_to, note):
    for name, value in _clean_year_values(values).items():
        setattr(row, name, value)
    row.effective_from, row.effective_to = effective_from, effective_to
    if note is not None:
        row.note = (note or "").strip()[:2000]
    _check_period(row.effective_from, row.effective_to)
    bad = policy.year_problems(row)
    if bad:
        raise FieldValidationError(fields={k: [v] for k, v in bad.items()})


def create_draft_year(
    *, actor, values: dict | None = None, effective_from=None, effective_to=None, note: str = ""
) -> LeaveYearConfig:
    _require(actor, perms.CONFIGURE_YEAR, "create_leave_year_draft", entity_type=YEAR_ENTITY)
    try:
        with transaction.atomic():
            # The next version is read under a lock that every creator takes: locking the newest
            # row does not help (with no row yet there is nothing to lock, and after a commit a
            # waiting creator would still read the old newest row), so two creators used to
            # compute the same number.
            _advisory_lock(YEAR_VERSION_LOCK)
            last = (
                LeaveYearConfig.objects.order_by("-version")
                .values_list("version", flat=True)
                .first()
                or 0
            )
            row = LeaveYearConfig(version=last + 1, created_by=actor)
            _apply_year_values(
                row,
                values=values or {},
                effective_from=_date(effective_from, "effective_from"),
                effective_to=_date(effective_to, "effective_to"),
                note=note,
            )
            row.save()
            record(
                action="leave.year_created",
                entity_type=YEAR_ENTITY,
                entity_id=row.pk,
                actor=actor,
                new=_year_snapshot(row),
            )
    except IntegrityError as error:  # the transaction is already rolled back here
        if _violated_constraint(error).startswith(YEAR_VERSION_CONSTRAINT):
            raise LeaveYearVersionConflict() from error
        raise
    return row


def update_draft_year(
    *,
    actor,
    year_id: int,
    values: dict | None = None,
    effective_from="__keep__",
    effective_to="__keep__",
    note: str | None = None,
) -> LeaveYearConfig:
    _require(
        actor,
        perms.CONFIGURE_YEAR,
        "update_leave_year_draft",
        entity_type=YEAR_ENTITY,
        entity_id=year_id,
    )
    with transaction.atomic():
        row = _locked_year(year_id)
        if row.status != LifecycleStatus.DRAFT:
            raise LeaveStateError("Only a DRAFT leave-year configuration can be edited.")
        old = _year_snapshot(row)
        keep = "__keep__"
        _apply_year_values(
            row,
            values=values or {},
            effective_from=row.effective_from
            if effective_from == keep
            else _date(effective_from, "effective_from"),
            effective_to=row.effective_to
            if effective_to == keep
            else _date(effective_to, "effective_to"),
            note=note,
        )
        row.save()
        record(
            action="leave.year_updated",
            entity_type=YEAR_ENTITY,
            entity_id=row.pk,
            actor=actor,
            old=old,
            new=_year_snapshot(row),
        )
    return row


def delete_draft_year(*, actor, year_id: int, reason: str) -> None:
    _require(
        actor,
        perms.CONFIGURE_YEAR,
        "delete_leave_year_draft",
        entity_type=YEAR_ENTITY,
        entity_id=year_id,
    )
    reason = _text(reason, "reason", "Give the reason for discarding the draft.")
    with transaction.atomic():
        row = _locked_year(year_id)
        if row.status != LifecycleStatus.DRAFT:
            raise LeaveStateError("Only a DRAFT leave-year configuration can be discarded.")
        old = _year_snapshot(row)
        row.delete()
        record(
            action="leave.year_draft_discarded",
            entity_type=YEAR_ENTITY,
            entity_id=year_id,
            actor=actor,
            old=old,
            new={"reason": reason},
        )


def activate_year(*, actor, year_id: int, reason: str) -> LeaveYearConfig:
    """Activate a leave-year configuration. It starts on a year boundary of ITS OWN pattern. No
    balance is read, reset or rewritten (none exists in Phase 1, and a later phase must keep
    balances across a change of leave year)."""
    _require(
        actor,
        perms.ACTIVATE_YEAR,
        "activate_leave_year",
        entity_type=YEAR_ENTITY,
        entity_id=year_id,
    )
    reason = _text(reason, "reason", "Give the reason for activating this configuration.")
    try:
        with transaction.atomic():
            row = _locked_year(year_id)
            if row.status != LifecycleStatus.DRAFT:
                raise LeaveStateError("Only a DRAFT leave-year configuration can be activated.")
            missing = policy.missing_year_fields(row)
            bad = policy.year_problems(row)
            if not missing and not policy.year_start_on(row, row.effective_from):
                bad["effective_from"] = (
                    "A leave-year configuration takes effect on the first "
                    "day of a leave year of its own pattern."
                )
            if missing or bad:
                _raise_missing({**bad, **missing})
            _refuse_overlapping_year(row, lock_rows=True)
            # The database guard serialises on this key only when the row is SAVED, after the
            # check above, so two activations could both pass it. Taking the same key here and
            # looking again makes the loser see the winner's committed row and be refused in the
            # normal way (the lock order stays rows first, then this key, as in the guard).
            _advisory_lock(YEAR_LOCK)
            _refuse_overlapping_year(row, lock_rows=False)
            old = _year_snapshot(row)
            row.status = LifecycleStatus.ACTIVE
            row.activated_by, row.activated_at, row.activation_reason = (
                actor,
                timezone.now(),
                reason,
            )
            row.params_digest = policy.digest_of(policy.year_payload(row))
            row.save()
            record(
                action="leave.year_activated",
                entity_type=YEAR_ENTITY,
                entity_id=row.pk,
                actor=actor,
                old=old,
                new={**_year_snapshot(row), "reason": reason, "params_digest": row.params_digest},
            )
    except IntegrityError as error:  # rolled back; only the overlap guard's refusal is expected
        if YEAR_OVERLAP_TEXT in str(error):
            raise PeriodOverlap(
                "Another active leave-year configuration covers part of this "
                "period; end-date it before activating this one."
            ) from error
        raise
    return row


def _refuse_overlapping_year(row, *, lock_rows: bool) -> None:
    others = LeaveYearConfig.objects.filter(status=LifecycleStatus.ACTIVE).exclude(pk=row.pk)
    for other in others.select_for_update() if lock_rows else others:
        if policy.periods_overlap(
            row.effective_from, row.effective_to, other.effective_from, other.effective_to
        ):
            raise PeriodOverlap(
                f"Version {other.version} is active from {other.effective_from} "
                f"{'to ' + str(other.effective_to) if other.effective_to else 'with no end'}"
                "; end-date it before activating a configuration that overlaps it."
            )


def end_date_year(*, actor, year_id: int, effective_to, reason: str) -> LeaveYearConfig:
    _require(
        actor,
        perms.ACTIVATE_YEAR,
        "end_date_leave_year",
        entity_type=YEAR_ENTITY,
        entity_id=year_id,
    )
    reason = _text(reason, "reason", "Give the reason for ending this configuration.")
    day = _date(effective_to, "effective_to")
    if day is None:
        raise FieldValidationError(fields={"effective_to": ["Give the last day."]})
    with transaction.atomic():
        row = _locked_year(year_id)
        if row.status != LifecycleStatus.ACTIVE:
            raise LeaveStateError("Only an ACTIVE leave-year configuration can be end-dated.")
        if row.effective_to is not None:
            raise LeaveStateError("This configuration already has an end date.")
        if day < row.effective_from:
            raise FieldValidationError(
                fields={"effective_to": ["Must be on or after the start of the configuration."]}
            )
        boundary = policy.year_end_problem(row, day)
        if boundary:
            raise FieldValidationError(fields={"effective_to": [boundary]})
        old = _year_snapshot(row)
        row.effective_to, row.ended_by, row.ended_at = day, actor, timezone.now()
        row.save()
        record(
            action="leave.year_end_dated",
            entity_type=YEAR_ENTITY,
            entity_id=row.pk,
            actor=actor,
            old=old,
            new={**_year_snapshot(row), "reason": reason},
        )
    return row


def retire_year(*, actor, year_id: int, reason: str) -> LeaveYearConfig:
    _require(
        actor, perms.ACTIVATE_YEAR, "retire_leave_year", entity_type=YEAR_ENTITY, entity_id=year_id
    )
    reason = _text(reason, "reason", "Give the reason for retiring this configuration.")
    with transaction.atomic():
        row = _locked_year(year_id)
        if row.status != LifecycleStatus.ACTIVE:
            raise LeaveStateError("Only an ACTIVE leave-year configuration can be retired.")
        old = _year_snapshot(row)
        row.status = LifecycleStatus.RETIRED
        row.retired_by, row.retired_at, row.retirement_reason = actor, timezone.now(), reason
        row.save()
        record(
            action="leave.year_retired",
            entity_type=YEAR_ENTITY,
            entity_id=row.pk,
            actor=actor,
            old=old,
            new={**_year_snapshot(row), "reason": reason},
        )
    return row


def resolve_year(day: date) -> policy.Resolution:
    rows = list(LeaveYearConfig.objects.filter(status=LifecycleStatus.ACTIVE))
    result = policy.resolve(rows, day, what="leave-year")
    if result.configured:
        start, end = policy.year_containing(result.version, day)
        return policy.Resolution(
            policy.CONFIGURED,
            result.version,
            f"Leave year {start.isoformat()} to {end.isoformat()}.",
        )
    return result


def audit_history(entity_type: str, entity_id: int) -> list:
    return list(
        AuditLog.objects.filter(entity_type=entity_type, entity_id=str(entity_id))
        .select_related("actor_user")
        .order_by("-id")
    )


# --- calendar and working-day snapshots (service foundation; no API in Phase 1) ---


def load_calendar_facts(code: str = "COMPANY") -> snapshots.CalendarFacts:
    from apps.calendars.models import BusinessCalendar, CalendarDay

    calendar = BusinessCalendar.objects.get(code=code)
    days = tuple(
        (d.date, d.kind, d.name)
        for d in CalendarDay.objects.filter(calendar=calendar).order_by("date")
    )
    return snapshots.CalendarFacts(
        code=calendar.code,
        weekly_off=frozenset(calendar.weekly_off_weekdays or []),
        saturday_working=frozenset(),  # legacy list is ignored since Dec 2026
        exceptions=days,
        dynamic_saturday=True,
    )


def _calendar_snapshot(facts, start, end, actor):
    payload = snapshots.calendar_payload(facts, start, end)
    row, _ = CalendarSnapshot.objects.get_or_create(
        calendar_code=facts.code,
        period_start=start,
        period_end=end,
        digest=payload["digest"],
        defaults={
            "rules": payload["rules"],
            "exception_days": payload["exception_days"],
            "working_dates": payload["working_dates"],
            "created_by": actor,
        },
    )
    return row


def create_working_day_snapshot(
    *,
    employee,
    period_start: date,
    period_end: date,
    metric_code: str = "",
    exclusions=None,
    leave_adjustments=None,
    actor=None,
    facts=None,
) -> WorkingDaySnapshot:
    """Record the exact working dates counted for an employee and period (immutable). Internal
    foundation for the later KRA integration: no API, no permission check (system or service
    callers). A second ORIGINAL for the same employee, period and metric is refused."""
    facts = facts or load_calendar_facts()
    try:
        payload = snapshots.working_day_payload(
            facts,
            period_start,
            period_end,
            exclusions=exclusions,
            leave_adjustments=leave_adjustments,
            employee_id=employee.pk,
            metric_code=metric_code,
        )
    except snapshots.SnapshotError as error:
        raise FieldValidationError(fields={error.field: [error.message]}) from error
    try:
        with transaction.atomic():
            # One lock per employee, period and metric: the second creator waits, then finds the
            # committed original and is refused in the normal way. Different identities do not
            # wait for each other.
            _advisory_lock(f"leave_wdsnap:{employee.pk}:{period_start}:{period_end}:{metric_code}")
            if WorkingDaySnapshot.objects.filter(
                employee=employee,
                period_start=period_start,
                period_end=period_end,
                metric_code=metric_code,
                supersedes__isnull=True,
            ).exists():
                raise SnapshotExists()
            calendar_row = _calendar_snapshot(facts, period_start, period_end, actor)
            row = WorkingDaySnapshot.objects.create(
                employee=employee,
                period_start=period_start,
                period_end=period_end,
                metric_code=metric_code,
                calendar_snapshot=calendar_row,
                counted_dates=payload["counted_dates"],
                excluded_dates=payload["excluded_dates"],
                leave_adjustments=payload["leave_adjustments"],
                eligible_working_days=payload["eligible_working_days_value"],
                digest=payload["digest"],
                created_by=actor,
            )
            record(
                action="leave.working_days_snapshot_created",
                entity_type=SNAPSHOT_ENTITY,
                entity_id=row.pk,
                actor=actor,
                use_request_user=actor is not None,
                new={
                    "employee_id": employee.pk,
                    "period": [period_start.isoformat(), period_end.isoformat()],
                    "metric": metric_code,
                    "digest": row.digest,
                    "eligible_working_days": payload["eligible_working_days"],
                },
            )
    except IntegrityError as error:  # rolled back; the unique original index is the backstop
        if _violated_constraint(error) == ORIGINAL_SNAPSHOT_CONSTRAINT:
            raise SnapshotExists() from error
        raise
    return row


def correct_working_day_snapshot(
    *,
    actor,
    snapshot_id: int,
    reason: str,
    evidence: str,
    exclusions=snapshots.KEEP,
    full_day_leave=snapshots.KEEP,
    half_day_leave=snapshots.KEEP,
    leave_adjustments=snapshots.KEEP,
    facts=None,
) -> WorkingDaySnapshot:
    """The separately audited correction: a NEW snapshot that supersedes the current one, computed
    from the calendar as it is now. The original row, its calendar snapshot and its digest stay as
    they were; the audit row carries both digests and what happened to each category.

    Each category - exclusions, full-day leave, half-day leave - is KEPT from the original when it
    is not supplied (the default), CLEARED when an explicit empty value is supplied, and REPLACED
    (that category only) when a non-empty value is supplied. None is refused. `leave_adjustments`
    is the combined form for both leave kinds and cannot be mixed with the per-kind arguments."""
    _require(
        actor,
        perms.CORRECT_WORKING_DAYS,
        "correct_working_day_snapshot",
        entity_type=SNAPSHOT_ENTITY,
        entity_id=snapshot_id,
    )
    reason = _text(reason, "reason", "Give the reason for the correction.")
    evidence = _text(evidence, "evidence", "Give the evidence or reference.", max_length=300)
    facts = facts or load_calendar_facts()
    with transaction.atomic():
        previous = (
            WorkingDaySnapshot.objects.select_for_update()
            .select_related("employee")
            .filter(pk=snapshot_id)
            .first()
        )
        if previous is None:
            raise LeaveNotFound()
        if previous.superseded_by.exists():
            raise LeaveStateError(
                "This snapshot has already been corrected; correct the latest one."
            )
        broken = verify_working_day_snapshot(previous)
        if broken:  # never build a correction on a snapshot that no longer matches its digest
            raise SnapshotIntegrityError("; ".join(broken))
        try:
            kept_exclusions, adjustments, categories = snapshots.correction_inputs(
                previous,
                exclusions=exclusions,
                full_day_leave=full_day_leave,
                half_day_leave=half_day_leave,
                leave_adjustments=leave_adjustments,
            )
        except snapshots.SnapshotError as error:
            raise FieldValidationError(fields={error.field: [error.message]}) from error
        try:
            payload = snapshots.working_day_payload(
                facts,
                previous.period_start,
                previous.period_end,
                exclusions=kept_exclusions,
                leave_adjustments=adjustments,
                employee_id=previous.employee_id,
                metric_code=previous.metric_code,
            )
        except snapshots.SnapshotError as error:
            kept = sorted(name for name, state in categories.items() if state == "preserved")
            hint = (
                f" (kept from the original snapshot: {', '.join(kept)}; give a category "
                "explicitly to change or clear it)"
                if kept
                else ""
            )
            raise FieldValidationError(fields={error.field: [error.message + hint]}) from error
        if payload["digest"] == previous.digest:
            raise LeaveStateError(
                "The correction would not change the snapshot: the same dates, "
                "exclusions and leave give the same digest."
            )
        calendar_row = _calendar_snapshot(facts, previous.period_start, previous.period_end, actor)
        row = WorkingDaySnapshot.objects.create(
            employee=previous.employee,
            period_start=previous.period_start,
            period_end=previous.period_end,
            metric_code=previous.metric_code,
            calendar_snapshot=calendar_row,
            counted_dates=payload["counted_dates"],
            excluded_dates=payload["excluded_dates"],
            leave_adjustments=payload["leave_adjustments"],
            eligible_working_days=payload["eligible_working_days_value"],
            digest=payload["digest"],
            created_by=actor,
            supersedes=previous,
            correction_reason=reason,
            correction_evidence=evidence,
        )
        record(
            action="leave.working_days_snapshot_corrected",
            entity_type=SNAPSHOT_ENTITY,
            entity_id=row.pk,
            actor=actor,
            old={
                "snapshot_id": previous.pk,
                "digest": previous.digest,
                "eligible_working_days": str(previous.eligible_working_days),
            },
            new={
                "snapshot_id": row.pk,
                "digest": row.digest,
                "eligible_working_days": payload["eligible_working_days"],
                "reason": reason,
                "evidence": evidence,
                "categories": categories,
                "counts": {
                    "excluded": len(payload["excluded_dates"]),
                    "leave_adjustments": len(payload["leave_adjustments"]),
                },
            },
        )
    return row


def verify_calendar_snapshot(row) -> list[str]:
    """Read-only: [] when the stored digest matches the stored calendar facts, else the problem.
    (PostgreSQL cannot recompute this: the canonical JSON is Python's, so the application does.)"""
    if snapshots.calendar_digest_from_stored(row) != row.digest:
        return [f"calendar snapshot {row.pk}: the stored digest does not match its data"]
    return []


def verify_working_day_snapshot(row) -> list[str]:
    """Read-only: [] when the snapshot and its calendar snapshot both match their digests and the
    eligible days equal the counted dates minus the recorded leave."""
    problems = verify_calendar_snapshot(row.calendar_snapshot)
    expected = snapshots.working_day_digest_from_stored(row, row.calendar_snapshot.digest)
    if expected != row.digest:
        problems.append(f"working-day snapshot {row.pk}: the stored digest does not match its data")
    reduction = sum(
        (
            Decimal("1") if a["kind"] == snapshots.FULL else Decimal("0.5")
            for a in row.leave_adjustments
        ),
        Decimal("0"),
    )
    if Decimal(len(row.counted_dates)) - reduction != row.eligible_working_days:
        problems.append(
            f"working-day snapshot {row.pk}: the eligible days do not equal the "
            "counted dates minus the recorded leave"
        )
    return problems


def current_working_day_snapshot(employee, period_start, period_end, metric_code=""):
    """The latest (not superseded) snapshot, or None."""
    return WorkingDaySnapshot.objects.filter(
        employee=employee,
        period_start=period_start,
        period_end=period_end,
        metric_code=metric_code,
        superseded_by__isnull=True,
    ).first()
