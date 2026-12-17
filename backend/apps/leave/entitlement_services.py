"""Leave Phase 2 services: employee entitlements.

HR enters an entitlement (a DRAFT); a different authorised Admin verifies or rejects it. Every
write is one transaction with its audit row and re-checks its permission (the API checks it too).
Rules (pure, in entitlements.py): the amount of an annual or monthly entitlement is the applicable
policy's own and cannot be overridden; a manual entitlement needs a reason, evidence and the same
independent verification; the policy version in force on the effective date (and its digest) is
kept; a joiner receives the full annual entitlement from the joining date (no proration); a missing
official joining date blocks the entry; nobody enters, edits, verifies or rejects their own.

Verified and rejected records never change. A correction or a revocation is a NEW draft that
supersedes the current verified record and needs its own independent verification; a rejected
correction leaves the earlier verified record current. Nothing here creates a balance, a ledger
entry, a leave request or an accrual job.

One entitlement per employee, leave type and leave year can show only ONE policy version. If the
policy changes inside the leave year, the entitlement is NOT altered silently and nothing is
pro-rated: the entitlement keeps its version, the API warns, and a correction with a later
effective date (independently verified) is the way to apply the new version.
"""

import functools
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.audit.services import record
from apps.core.errors import FieldValidationError
from apps.org.models import Employee

from . import entitlements as ent
from . import ledger, ledger_services, perms, snapshots
from . import services as base
from .errors import (
    EntitlementChanged,
    EntitlementDraftExists,
    EntitlementExists,
    EntitlementMakerChecker,
    EntitlementPolicyChanged,
    EntitlementSelfService,
    LeaveNotFound,
    LeaveStateError,
)
from .models import (
    EntitlementKind,
    EntitlementStatus,
    LeaveEntitlement,
    LeavePolicyVersion,
    LeaveType,
)

ENTITLEMENT_ENTITY = "leave_entitlement"
REFUSED = "leave.entitlement_refused"
KEEP = snapshots.KEEP

DRAFT_CONSTRAINT = "leave_ent_one_draft"
ENTRY_CONSTRAINT = "leave_ent_one_verified_entry"
SUCCESSOR_CONSTRAINT = "leave_ent_successor_once"


@contextmanager
def _rules():
    """Turn a rule refusal into the project's field validation error (stable code, field)."""
    try:
        yield
    except ent.EntitlementError as error:
        raise FieldValidationError(
            error.message, code=error.code, fields={error.field: [error.message]}
        ) from error


def _key(employee_id, leave_type_id, year_start) -> str:
    return f"leave_ent:{employee_id}:{leave_type_id}:{year_start}"


def _refusing(attempted: str):
    """After a maker-checker or self-service refusal (raised inside the rolled-back transaction),
    write one audit row of its own, as the policy activation does."""

    def decorate(fn):
        @functools.wraps(fn)
        def wrapper(*, actor, **kwargs):
            try:
                return fn(actor=actor, **kwargs)
            except (EntitlementMakerChecker, EntitlementSelfService) as error:
                record(
                    action=REFUSED,
                    entity_type=ENTITLEMENT_ENTITY,
                    entity_id=kwargs.get("entitlement_id") or kwargs.get("employee_id") or "",
                    actor=actor,
                    new={"attempted": attempted, "refused": True, "reason": error.code},
                )
                raise

        return wrapper

    return decorate


# --- the facts of an entitlement (nothing is written here) ---


@dataclass
class Plan:
    employee: Employee
    leave_type: LeaveType
    config: object
    year_start: date
    year_end: date
    earliest: date
    effective_from: date
    policy_row: LeavePolicyVersion
    method: str
    derived_days: Decimal | None
    warnings: list = field(default_factory=list)


def change_warnings(leave_type_id, own_version, effective_from: date, year_end: date) -> list:
    """A note when another policy version also covers part of the rest of the leave year. The
    entitlement keeps its own version and nothing is pro-rated or changed silently."""
    later = ent.policy_changes_in_year(
        list(LeavePolicyVersion.objects.filter(leave_type_id=leave_type_id)),
        own_version.pk,
        effective_from,
        year_end,
    )
    if not later:
        return []
    versions = ", ".join(f"version {n}" for n in later)
    return [
        f"The policy changes inside this leave year ({versions} also applies later). This "
        f"entitlement keeps version {own_version.version} and nothing is pro-rated; to apply the "
        "other version, enter a correction with a later effective date."
    ]


def plan_entitlement(employee_id, leave_type_code, year_start, *, effective_from=None) -> Plan:
    """Everything an entitlement for this employee, leave type and leave year would be, or the rule
    that refuses it. Used by the entry, the edit, the verification re-check and the preview."""
    employee = Employee.objects.filter(pk=employee_id).first() if employee_id else None
    if employee is None or not employee.is_active:
        raise ent.EntitlementError("employee", "Choose an active employee.")
    leave_type = LeaveType.objects.filter(code=leave_type_code, is_active=True).first()
    if leave_type is None:
        raise ent.EntitlementError("leave_type", "Choose a leave type.")
    if not leave_type.generates_balance:
        raise ent.EntitlementError(
            "leave_type", "Leave without pay never generates a paid entitlement.", "entitlement_lwp"
        )
    day = base._date(year_start, "year_start")
    if day is None:
        raise ent.EntitlementError("year_start", "Give the first day of the leave year.")
    resolution = base.resolve_year(day)
    if not resolution.configured:
        raise ent.EntitlementError("year_start", resolution.message)
    config = resolution.version
    first, last = ent.year_window(config, day)
    earliest = ent.effective_from_for(
        first, last, employee.date_of_joining, employee.date_of_leaving
    )
    chosen = earliest if effective_from is None else effective_from
    ent.check_effective_from(chosen, earliest, last)
    applicable = base.resolve_policy(leave_type.code, chosen)
    if not applicable.configured:
        raise ent.EntitlementError("leave_type", applicable.message)
    row = applicable.version
    method, derived = ent.policy_amount(row)
    warnings = change_warnings(leave_type.pk, row, chosen, last)
    return Plan(
        employee, leave_type, config, first, last, earliest, chosen, row, method, derived, warnings
    )


def _text(value, field_name: str, message: str, *, required: bool, limit: int = 1000) -> str:
    value = (value or "").strip() if isinstance(value, str) else ""
    if required and not value:
        raise ent.EntitlementError(field_name, message)
    if len(value) > limit:
        raise ent.EntitlementError(field_name, f"At most {limit} characters.")
    return value


def _half_day(value: Decimal, field_note: str = "") -> Decimal:
    """Entitlement days become ledger credits, and the ledger counts whole and half days only."""
    if not ledger.is_half_day(value):
        raise ent.EntitlementError(
            "days",
            f"Days are whole or half days (steps of 0.5){field_note}.",
            "entitlement_half_day",
        )
    return value


def _amount(plan: Plan, kind: str, days, reason, evidence) -> tuple[Decimal, str, str]:
    """(days, reason, evidence) for a record of this kind, applying the amount rules."""
    needs_words = kind != ent.ENTRY or plan.method == ent.MANUAL_VERIFIED
    reason = _text(reason, "reason", "Give the reason.", required=needs_words)
    evidence = _text(
        evidence, "evidence", "Give the evidence or reference.", required=needs_words, limit=300
    )
    if kind == ent.REVOCATION:
        return Decimal("0.00"), reason, evidence
    if plan.method == ent.MANUAL_VERIFIED:
        if days in (None, ""):
            raise ent.EntitlementError("days", "Enter the number of days.")
        return _half_day(ent.clean_days(days)), reason, evidence
    if days not in (None, "") and ent.clean_days(days) != plan.derived_days:
        raise ent.EntitlementError(
            "days",
            "Annual and monthly values come from the leave policy; they cannot be entered or "
            "changed here.",
            "entitlement_derived",
        )
    return _half_day(plan.derived_days, field_note=" (the leave policy value)"), reason, evidence


def _values(plan: Plan, kind, supersedes, days, reason, evidence) -> dict:
    payload = ent.facts_payload(
        employee_id=plan.employee.pk,
        leave_type_code=plan.leave_type.code,
        year_start=plan.year_start,
        year_end=plan.year_end,
        effective_from=plan.effective_from,
        joining_date=plan.employee.date_of_joining,
        kind=kind,
        supersedes_id=supersedes.pk if supersedes else None,
        policy_version_id=plan.policy_row.pk,
        policy_digest=plan.policy_row.params_digest,
        method=plan.method,
        days=days,
        reason=reason,
        evidence=evidence,
    )
    return {
        "employee": plan.employee,
        "leave_type": plan.leave_type,
        "leave_year": plan.config,
        "year_start": plan.year_start,
        "year_end": plan.year_end,
        "effective_from": plan.effective_from,
        "joining_date": plan.employee.date_of_joining,
        "kind": kind,
        "supersedes": supersedes,
        "policy_version": plan.policy_row,
        "policy_digest": plan.policy_row.params_digest,
        "method": plan.method,
        "days": days,
        "reason": reason,
        "evidence": evidence,
        "facts_digest": ent.facts_digest(payload),
    }


def _snapshot(row: LeaveEntitlement) -> dict:
    return {
        "employee_id": row.employee_id,
        "leave_type": row.leave_type.code,
        "year_start": row.year_start.isoformat(),
        "year_end": row.year_end.isoformat(),
        "effective_from": row.effective_from.isoformat(),
        "kind": row.kind,
        "supersedes_id": row.supersedes_id,
        "method": row.method,
        "days": str(row.days),
        "policy_version": row.policy_version.version,
        "policy_digest": row.policy_digest,
        "status": row.status,
        "facts_digest": row.facts_digest,
    }


def _translate(error: IntegrityError):
    """The expected unique-index conflicts become controlled 409s; anything else is re-raised."""
    name = base._violated_constraint(error)
    if name == DRAFT_CONSTRAINT:
        raise EntitlementDraftExists() from error
    if name == ENTRY_CONSTRAINT:
        raise EntitlementExists() from error
    if name == SUCCESSOR_CONSTRAINT:
        raise LeaveStateError("This entitlement has already been corrected.") from error
    raise error


def _locked(entitlement_id) -> LeaveEntitlement:
    row = (
        LeaveEntitlement.objects.select_for_update(of=("self",))
        .select_related("employee", "leave_type", "policy_version", "created_by")
        .filter(pk=entitlement_id)
        .first()
    )
    if row is None:
        raise LeaveNotFound()
    return row


def _identity(entitlement_id) -> tuple:
    found = (
        LeaveEntitlement.objects.filter(pk=entitlement_id)
        .values_list("employee_id", "leave_type_id", "year_start")
        .first()
    )
    if found is None:
        raise LeaveNotFound()
    return found


def _employee_user_id(employee: Employee):
    return employee.user_id


def has_verified_successor(entitlement_id) -> bool:
    return LeaveEntitlement.objects.filter(
        supersedes_id=entitlement_id, status=EntitlementStatus.VERIFIED
    ).exists()


def current_entitlement(employee_id, leave_type_id, year_start) -> LeaveEntitlement | None:
    """The VERIFIED record nothing verified supersedes (it may be a revocation), or None."""
    return (
        LeaveEntitlement.objects.filter(
            employee_id=employee_id,
            leave_type_id=leave_type_id,
            year_start=year_start,
            status=EntitlementStatus.VERIFIED,
        )
        .exclude(successors__status=EntitlementStatus.VERIFIED)
        .select_related("leave_type", "policy_version")
        .order_by("-id")
        .first()
    )


def verified_days(employee_id, leave_type_id, year_start) -> Decimal:
    """The paid entitlement: ZERO unless a current VERIFIED, non-revoked record exists."""
    return ent.paid_days(current_entitlement(employee_id, leave_type_id, year_start))


# --- HR: enter, edit, discard ---


@_refusing("enter_leave_entitlement")
def create_entitlement(
    *, actor, employee_id, leave_type_code, year_start, days=None, reason="", evidence=""
) -> LeaveEntitlement:
    base._require(
        actor, perms.ENTER_ENTITLEMENT, "enter_leave_entitlement", entity_type=ENTITLEMENT_ENTITY
    )
    with _rules():
        plan = plan_entitlement(employee_id, leave_type_code, year_start)
        amount, reason, evidence = _amount(plan, ent.ENTRY, days, reason, evidence)
    if ent.entry_problem(actor.pk, _employee_user_id(plan.employee)):
        raise EntitlementSelfService()
    values = _values(plan, ent.ENTRY, None, amount, reason, evidence)
    try:
        with transaction.atomic():
            base._advisory_lock(_key(plan.employee.pk, plan.leave_type.pk, plan.year_start))
            if LeaveEntitlement.objects.filter(
                employee=plan.employee,
                leave_type=plan.leave_type,
                year_start=plan.year_start,
                status=EntitlementStatus.VERIFIED,
                kind=EntitlementKind.ENTRY,
            ).exists():
                raise EntitlementExists()
            if LeaveEntitlement.objects.filter(
                employee=plan.employee,
                leave_type=plan.leave_type,
                year_start=plan.year_start,
                status=EntitlementStatus.DRAFT,
            ).exists():
                raise EntitlementDraftExists()
            row = LeaveEntitlement.objects.create(
                **values, created_by=actor, editor_ids=[actor.pk], status=EntitlementStatus.DRAFT
            )
            record(
                action="leave.entitlement_entered",
                entity_type=ENTITLEMENT_ENTITY,
                entity_id=row.pk,
                actor=actor,
                new=_snapshot(row),
            )
    except IntegrityError as error:
        _translate(error)
    return row


@_refusing("edit_leave_entitlement")
def update_draft_entitlement(
    *, actor, entitlement_id, days=KEEP, reason=KEEP, evidence=KEEP, effective_from=KEEP
) -> LeaveEntitlement:
    base._require(
        actor,
        perms.ENTER_ENTITLEMENT,
        "edit_leave_entitlement",
        entity_type=ENTITLEMENT_ENTITY,
        entity_id=entitlement_id,
    )
    employee_id, type_id, year_start = _identity(entitlement_id)
    try:
        with transaction.atomic():
            base._advisory_lock(_key(employee_id, type_id, year_start))
            row = _locked(entitlement_id)
            if row.status != EntitlementStatus.DRAFT:
                raise LeaveStateError("Only an entitlement awaiting verification can be edited.")
            if ent.entry_problem(actor.pk, _employee_user_id(row.employee)):
                raise EntitlementSelfService()
            wanted_from = row.effective_from
            if effective_from is not KEEP:
                if row.kind == ent.ENTRY:
                    raise FieldValidationError(
                        fields={
                            "effective_from": [
                                "The effective date of an entitlement is derived from the leave "
                                "year and the joining date; use a correction to choose a later one."
                            ]
                        }
                    )
                wanted_from = base._date(effective_from, "effective_from") or row.effective_from
            with _rules():
                plan = plan_entitlement(
                    row.employee_id, row.leave_type.code, row.year_start, effective_from=wanted_from
                )
                amount, new_reason, new_evidence = _amount(
                    plan,
                    row.kind,
                    row.days if days is KEEP else days,
                    row.reason if reason is KEEP else reason,
                    row.evidence if evidence is KEEP else evidence,
                )
            if (
                plan.config.pk != row.leave_year_id
                or plan.employee.date_of_joining != row.joining_date
            ):
                raise EntitlementChanged(
                    "The leave-year setting or the employee's official date of joining changed "
                    "since this draft was prepared; discard it and prepare it again."
                )
            old = _snapshot(row)
            values = _values(plan, row.kind, row.supersedes, amount, new_reason, new_evidence)
            for name, value in values.items():
                setattr(row, name, value)
            row.editor_ids = [*dict.fromkeys([*row.editor_ids, actor.pk])]
            row.save()
            record(
                action="leave.entitlement_updated",
                entity_type=ENTITLEMENT_ENTITY,
                entity_id=row.pk,
                actor=actor,
                old=old,
                new=_snapshot(row),
            )
    except IntegrityError as error:
        _translate(error)
    return row


@_refusing("discard_leave_entitlement")
def discard_draft_entitlement(*, actor, entitlement_id, reason) -> None:
    base._require(
        actor,
        perms.ENTER_ENTITLEMENT,
        "discard_leave_entitlement",
        entity_type=ENTITLEMENT_ENTITY,
        entity_id=entitlement_id,
    )
    reason = base._text(reason, "reason", "Give the reason for discarding the draft.")
    employee_id, type_id, year_start = _identity(entitlement_id)
    with transaction.atomic():
        base._advisory_lock(_key(employee_id, type_id, year_start))
        row = _locked(entitlement_id)
        if row.status != EntitlementStatus.DRAFT:
            raise LeaveStateError("Only an entitlement awaiting verification can be discarded.")
        if ent.entry_problem(actor.pk, _employee_user_id(row.employee)):
            raise EntitlementSelfService()
        old = _snapshot(row)
        row.delete()
        record(
            action="leave.entitlement_discarded",
            entity_type=ENTITLEMENT_ENTITY,
            entity_id=entitlement_id,
            actor=actor,
            old=old,
            new={"reason": reason},
        )


def _start_successor(*, actor, entitlement_id, kind, days, reason, evidence, effective_from):
    employee_id, type_id, year_start = _identity(entitlement_id)
    try:
        with transaction.atomic():
            base._advisory_lock(_key(employee_id, type_id, year_start))
            prior = _locked(entitlement_id)
            if prior.status != EntitlementStatus.VERIFIED:
                raise LeaveStateError("Only a verified entitlement can be corrected or revoked.")
            if has_verified_successor(prior.pk):
                raise LeaveStateError(
                    "This entitlement has already been corrected; correct the current one."
                )
            if kind == ent.REVOCATION and prior.kind == ent.REVOCATION:
                raise LeaveStateError("This entitlement is already revoked.")
            if ent.entry_problem(actor.pk, _employee_user_id(prior.employee)):
                raise EntitlementSelfService()
            with _rules():
                plan = plan_entitlement(
                    prior.employee_id,
                    prior.leave_type.code,
                    prior.year_start,
                    effective_from=effective_from or prior.effective_from,
                )
                amount, reason, evidence = _amount(plan, kind, days, reason, evidence)
            if LeaveEntitlement.objects.filter(
                employee_id=employee_id,
                leave_type_id=type_id,
                year_start=year_start,
                status=EntitlementStatus.DRAFT,
            ).exists():
                raise EntitlementDraftExists()
            row = LeaveEntitlement.objects.create(
                **_values(plan, kind, prior, amount, reason, evidence),
                created_by=actor,
                editor_ids=[actor.pk],
                status=EntitlementStatus.DRAFT,
            )
            record(
                action="leave.entitlement_correction_entered"
                if kind == ent.CORRECTION
                else "leave.entitlement_revocation_entered",
                entity_type=ENTITLEMENT_ENTITY,
                entity_id=row.pk,
                actor=actor,
                old=_snapshot(prior),
                new=_snapshot(row),
            )
    except IntegrityError as error:
        _translate(error)
    return row


@_refusing("correct_leave_entitlement")
def start_correction(
    *, actor, entitlement_id, days=None, reason="", evidence="", effective_from=None
) -> LeaveEntitlement:
    """A NEW draft that supersedes the current verified entitlement once it is independently
    verified. For an annual or monthly entitlement the value is re-derived from the policy in force
    on the (possibly later) effective date; HR cannot type a different number."""
    base._require(
        actor,
        perms.ENTER_ENTITLEMENT,
        "correct_leave_entitlement",
        entity_type=ENTITLEMENT_ENTITY,
        entity_id=entitlement_id,
    )
    return _start_successor(
        actor=actor,
        entitlement_id=entitlement_id,
        kind=ent.CORRECTION,
        days=days,
        reason=reason,
        evidence=evidence,
        effective_from=base._date(effective_from, "effective_from"),
    )


@_refusing("revoke_leave_entitlement")
def start_revocation(*, actor, entitlement_id, reason, evidence) -> LeaveEntitlement:
    """A NEW draft that, once independently verified, takes the paid entitlement back to zero."""
    base._require(
        actor,
        perms.ENTER_ENTITLEMENT,
        "revoke_leave_entitlement",
        entity_type=ENTITLEMENT_ENTITY,
        entity_id=entitlement_id,
    )
    return _start_successor(
        actor=actor,
        entitlement_id=entitlement_id,
        kind=ent.REVOCATION,
        days=None,
        reason=reason,
        evidence=evidence,
        effective_from=None,
    )


# --- Admin: verify or reject ---


def _decide(*, actor, entitlement_id, new_status, digest, note):
    employee_id, type_id, year_start = _identity(entitlement_id)
    with transaction.atomic():
        base._advisory_lock(_key(employee_id, type_id, year_start))
        row = _locked(entitlement_id)
        if row.status != EntitlementStatus.DRAFT:
            raise LeaveStateError("This entitlement has already been decided.")
        problem = ent.decision_problem(
            actor.pk, row.created_by_id, row.editor_ids, _employee_user_id(row.employee)
        )
        if problem == ent.SELF:
            raise EntitlementSelfService()
        if problem == ent.MAKER:
            raise EntitlementMakerChecker()
        if digest and digest != row.facts_digest:
            raise EntitlementChanged()
        if new_status == EntitlementStatus.VERIFIED:
            _check_still_valid(row)
            # lock order: the entitlement key (taken above) first, then the ledger bucket (inside
            # this call); a correction below what is reserved plus consumed is refused here,
            # before anything is written
            ledger_services.check_entitlement_posting(row)
        old = _snapshot(row)
        row.status = new_status
        row.decided_by, row.decided_at, row.decision_note = actor, timezone.now(), note
        row.save()
        record(
            action="leave.entitlement_verified"
            if new_status == EntitlementStatus.VERIFIED
            else "leave.entitlement_rejected",
            entity_type=ENTITLEMENT_ENTITY,
            entity_id=row.pk,
            actor=actor,
            old=old,
            new={**_snapshot(row), "note": note, "decided_by": actor.pk},
        )
        if new_status == EntitlementStatus.VERIFIED:
            # the credit (and the reversal of the credit this one replaces) in the SAME transaction
            ledger_services.post_for_verified_entitlement(actor=actor, row=row)
    return row


def _check_still_valid(row: LeaveEntitlement) -> None:
    """Before verifying: the facts the verifier saw must still be true. The policy version in force
    on the effective date, its digest and the derived amount must be what the record kept, the
    official joining date must be unchanged, and the record it corrects must still be current."""
    if row.employee.date_of_joining != row.joining_date:
        raise EntitlementChanged(
            "The employee's official date of joining changed; prepare it again."
        )
    try:
        plan = plan_entitlement(
            row.employee_id, row.leave_type.code, row.year_start, effective_from=row.effective_from
        )
    except ent.EntitlementError as error:
        raise EntitlementChanged(error.message) from error
    if plan.config.pk != row.leave_year_id:
        raise EntitlementChanged("The leave-year setting changed; prepare it again.")
    if (
        plan.policy_row.pk != row.policy_version_id
        or plan.policy_row.params_digest != row.policy_digest
        or plan.method != row.method
        or (
            row.kind != ent.REVOCATION
            and plan.method != ent.MANUAL_VERIFIED
            and plan.derived_days != row.days
        )
    ):
        raise EntitlementPolicyChanged()
    if row.supersedes_id is not None:
        prior = LeaveEntitlement.objects.filter(pk=row.supersedes_id).first()
        if prior is None or prior.status != EntitlementStatus.VERIFIED:
            raise LeaveStateError("The entitlement it corrects is no longer verified.")
        if has_verified_successor(prior.pk):
            raise LeaveStateError("The entitlement it corrects has already been corrected.")


@_refusing("verify_leave_entitlement")
def verify_entitlement(*, actor, entitlement_id, digest, note="") -> LeaveEntitlement:
    """Verify exactly the version the verifier saw (`digest` is the record's facts digest): an
    edit made meanwhile makes this a controlled conflict."""
    base._require(
        actor,
        perms.VERIFY_ENTITLEMENT,
        "verify_leave_entitlement",
        entity_type=ENTITLEMENT_ENTITY,
        entity_id=entitlement_id,
    )
    if not digest:
        raise FieldValidationError(
            fields={"digest": ["Send the digest of the version you reviewed."]}
        )
    try:
        return _decide(
            actor=actor,
            entitlement_id=entitlement_id,
            new_status=EntitlementStatus.VERIFIED,
            digest=digest,
            note=(note or "").strip()[:1000],
        )
    except IntegrityError as error:
        _translate(error)


@_refusing("reject_leave_entitlement")
def reject_entitlement(*, actor, entitlement_id, reason, digest=None) -> LeaveEntitlement:
    """Reject a draft with a reason. An earlier verified entitlement (for a rejected correction or
    revocation) stays current: nothing about it is touched."""
    base._require(
        actor,
        perms.VERIFY_ENTITLEMENT,
        "reject_leave_entitlement",
        entity_type=ENTITLEMENT_ENTITY,
        entity_id=entitlement_id,
    )
    reason = base._text(reason, "reason", "Give the reason for rejecting it.")
    return _decide(
        actor=actor,
        entitlement_id=entitlement_id,
        new_status=EntitlementStatus.REJECTED,
        digest=digest,
        note=reason,
    )


# --- reading ---


def history(entitlement_id) -> list:
    return base.audit_history(ENTITLEMENT_ENTITY, entitlement_id)


def employee_choices(query: str = "", limit: int = 50) -> list:
    """Active employees HR may enter an entitlement for, with what blocks them (no joining date)."""
    rows = (
        Employee.objects.filter(is_active=True).select_related("department").order_by("full_name")
    )
    query = (query or "").strip()
    if query:
        rows = rows.filter(Q(full_name__icontains=query) | Q(employee_code__icontains=query))
    return list(rows[:limit])


def my_summary(user, on_date: date | None = None) -> dict:
    """The signed-in employee's OWN verified entitlement for the current leave year. Nothing that is
    awaiting verification, rejected or about anyone else is shown; with no verified entitlement a
    leave type shows zero. Monthly accrual is calculated to the date (complete months only)."""
    on_date = on_date or timezone.localdate()
    employee = Employee.objects.filter(user=user).select_related("department").first()
    if employee is None:
        return {"employee": None, "as_of": on_date, "leave_year": None, "entitlements": []}
    resolution = base.resolve_year(on_date)
    summary = {
        "employee": {"id": employee.pk, "full_name": employee.full_name},
        "as_of": on_date,
        "leave_year": {
            "state": resolution.state,
            "message": resolution.message,
            "start": None,
            "end": None,
        },
        "entitlements": [],
    }
    if not resolution.configured:
        return summary
    first, last = base.policy.year_containing(resolution.version, on_date)
    summary["leave_year"].update({"start": first, "end": last})
    for leave_type in LeaveType.objects.filter(is_active=True, generates_balance=True).order_by(
        "sort_order"
    ):
        current = current_entitlement(employee.pk, leave_type.pk, first)
        days = ent.paid_days(current)
        balance = ledger_services.balance_of(employee.pk, leave_type.pk, first)
        item = {
            "credited": balance.credited,
            "reserved": balance.reserved,
            "consumed": balance.consumed,
            "available": balance.available,
            "leave_type": leave_type.code,
            "leave_type_name": leave_type.name,
            "verified": bool(current is not None and current.kind != ent.REVOCATION),
            "method": current.method if current else "",
            "days": days,
            "effective_from": current.effective_from if current else None,
            "policy_version": current.policy_version.version if current else None,
            "months_counted": None,
            "accrued_to_date": None,
        }
        if item["verified"] and current.method == ent.MONTHLY_ACCRUAL:
            months = ent.complete_months(
                current.effective_from, last, on_date, employee.date_of_leaving
            )
            item["months_counted"] = months
            item["accrued_to_date"] = ent.accrued_days(current.days, months)
        summary["entitlements"].append(item)
    return summary
