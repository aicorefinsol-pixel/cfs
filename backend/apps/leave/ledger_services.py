"""Leave Phase 3 services: the append-only balance ledger.

Six internal posting services (CREDIT, CREDIT_REVERSAL, RESERVE, RELEASE, CONSUME,
CONSUME_REVERSAL). Only the first two are called by anything in Phase 3: a verified entitlement
posts its credit (and, for a correction or revocation, the reversal of the credit it replaces) in
the SAME transaction as its verification. The other four have no caller until the Phase 4 leave
request workflow exists; nothing here creates a leave request, an accrual, an expiry or a
carry-forward. The balance is never stored: it is the sum of the entries (see ledger.py).

Transactions and locks. Every posting runs in one short transaction with its audit row. The lock
order is fixed and documented: the ENTITLEMENT key (leave_ent:...), taken by the entitlement
services, always comes BEFORE the LEDGER BUCKET key (leave_ledger:..., the same text the database
trigger locks on); a Phase 4 request posting takes only the bucket key. Because the entitlement
path never waits for anything that waits for it, the two paths cannot deadlock.

Idempotency. Every posting names a unique key. The same key with the same facts returns the entry
that already exists; the same key with different facts is a controlled 409. Only the key's own
unique constraint is translated; any other IntegrityError is left alone.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Case, DecimalField, F, Sum, Value, When

from apps.audit.services import record
from apps.core.errors import FieldValidationError

from . import ledger as lg
from . import perms
from . import services as base
from .errors import (
    LeaveNotFound,
    LeavePermissionDenied,
    LedgerCorrectionNotIndependent,
    LedgerIdempotencyConflict,
    LedgerInsufficientBalance,
    LedgerLimitExceeded,
)
from .models import LeaveEntitlement, LeaveLedgerEntry, LeaveType

LEDGER_ENTITY = "leave_ledger_entry"
IDEMPOTENCY_CONSTRAINT = "leave_led_idem_uniq"
REFUSED = "leave.ledger_refused"

_FOR = {  # which child types use up a parent of each type
    "RESERVE": ("RELEASE", "CONSUME"),
    "CONSUME": ("CONSUME_REVERSAL",),
    "CREDIT": ("CREDIT_REVERSAL",),
}


# --- the bucket ---


@dataclass
class Bucket:
    employee_id: int
    leave_type: LeaveType
    config: object
    year_start: date
    year_end: date

    @property
    def key(self) -> str:
        return bucket_key(self.employee_id, self.leave_type.pk, self.year_start)


def bucket_key(employee_id, leave_type_id, year_start) -> str:
    """The advisory-lock key of one bucket (the database trigger locks on exactly this text)."""
    return f"leave_ledger:{employee_id}:{leave_type_id}:{year_start.isoformat()}"


def _rule(error: lg.LedgerError):
    """A ledger rule refusal as the project's error: balance and limit problems are controlled
    409s, everything else a field validation error with a stable code."""
    if error.code == "leave_ledger_insufficient_balance":
        return LedgerInsufficientBalance(error.message)
    if error.code in ("leave_ledger_limit_exceeded", "leave_ledger_reversed"):
        return LedgerLimitExceeded(error.message, code=error.code)
    return FieldValidationError(
        error.message, code=error.code, fields={error.field: [error.message]}
    )


def _leave_type(code: str) -> LeaveType:
    leave_type = LeaveType.objects.filter(code=code, is_active=True).first()
    if leave_type is None:
        raise FieldValidationError(fields={"leave_type": ["Choose a leave type."]})
    if not leave_type.generates_balance:
        raise FieldValidationError(
            "Leave without pay never has a leave ledger.",
            code="leave_ledger_lwp",
            fields={"leave_type": ["Leave without pay never has a leave ledger."]},
        )
    return leave_type


def bucket_for_leave_date(employee_id, leave_type_code: str, leave_date: date) -> Bucket:
    """The bucket of one leave DAY: the leave year that contains the actual leave date, never the
    date of approval. Leave across a year end is posted per date, in each date's own bucket."""
    leave_type = _leave_type(code=leave_type_code)
    resolution = base.resolve_year(leave_date)
    if not resolution.configured:
        raise FieldValidationError(fields={"leave_date": [resolution.message]})
    try:
        first, last = lg.bucket_for_leave_date(resolution.version, leave_date)
    except lg.LedgerError as error:
        raise _rule(error) from error
    return Bucket(employee_id, leave_type, resolution.version, first, last)


def _bucket_of_entry(entry: LeaveLedgerEntry) -> Bucket:
    return Bucket(
        entry.employee_id, entry.leave_type, entry.leave_year, entry.year_start, entry.year_end
    )


# --- reading the balance (always a sum of the entries) ---


def balance_of(employee_id, leave_type_id, year_start: date) -> lg.Balance:
    totals = {
        row["entry_type"]: row["total"]
        for row in LeaveLedgerEntry.objects.filter(
            employee_id=employee_id, leave_type_id=leave_type_id, year_start=year_start
        )
        .values("entry_type")
        .annotate(total=Sum("days"))
    }
    balance = lg.Balance()
    for entry_type, total in totals.items():
        balance = lg.apply_entry(balance, entry_type, total or Decimal("0"))
    return balance


def _sum_of(entry_type):
    return Sum(
        Case(
            When(entry_type=entry_type, then=F("days")),
            default=Value(Decimal("0")),
            output_field=DecimalField(max_digits=12, decimal_places=2),
        )
    )


def balance_rows(*, employee_id=None, leave_type_code=None, year_start=None) -> list[dict]:
    """The balance of every bucket that has entries (one row per employee, leave type and year)."""
    rows = LeaveLedgerEntry.objects.all()
    if employee_id:
        rows = rows.filter(employee_id=employee_id)
    if leave_type_code:
        rows = rows.filter(leave_type__code=leave_type_code)
    if year_start:
        rows = rows.filter(year_start=year_start)
    grouped = (
        rows.values(
            "employee_id",
            "employee__full_name",
            "employee__employee_code",
            "leave_type_id",
            "leave_type__code",
            "leave_type__name",
            "year_start",
            "year_end",
        )
        .annotate(**{t.lower(): _sum_of(t) for t in lg.ENTRY_TYPES})
        .order_by("employee__full_name", "leave_type__code", "year_start")
    )
    out = []
    for g in grouped:
        balance = lg.Balance()
        for entry_type in lg.ENTRY_TYPES:
            balance = lg.apply_entry(balance, entry_type, g[entry_type.lower()] or Decimal("0"))
        out.append(
            {
                "employee": g["employee_id"],
                "employee_name": g["employee__full_name"],
                "employee_code": g["employee__employee_code"],
                "leave_type": g["leave_type__code"],
                "leave_type_name": g["leave_type__name"],
                "year_start": g["year_start"],
                "year_end": g["year_end"],
                "credited": balance.credited,
                "reserved": balance.reserved,
                "consumed": balance.consumed,
                "expired": balance.expired,
                "available": balance.available,
            }
        )
    return out


def history(*, employee_id=None, leave_type_code=None, year_start=None, entry_type=None, limit=500):
    rows = LeaveLedgerEntry.objects.select_related(
        "employee", "leave_type", "created_by", "verified_by", "entitlement", "policy_version"
    )
    if employee_id:
        rows = rows.filter(employee_id=employee_id)
    if leave_type_code:
        rows = rows.filter(leave_type__code=leave_type_code)
    if year_start:
        rows = rows.filter(year_start=year_start)
    if entry_type:
        rows = rows.filter(entry_type=entry_type)
    return list(rows.order_by("-id")[:limit])


def my_history(employee_id, limit=500):
    return list(
        LeaveLedgerEntry.objects.filter(employee_id=employee_id)
        .select_related("leave_type")
        .order_by("-id")[:limit]
    )


# --- the one posting path ---


def _children_used(parent: LeaveLedgerEntry) -> Decimal:
    total = LeaveLedgerEntry.objects.filter(
        reference_entry=parent, entry_type__in=_FOR[parent.entry_type]
    ).aggregate(total=Sum("days"))["total"]
    return total or Decimal("0")


def _same_or_conflict(existing: LeaveLedgerEntry, digest: str) -> LeaveLedgerEntry:
    if existing.entry_digest == digest:
        return existing  # an idempotent replay
    raise LedgerIdempotencyConflict()


def _check_reference(bucket: Bucket, entry_type: str, reference) -> None:
    wanted = lg.PARENT_TYPE.get(entry_type)
    if wanted is None:
        if reference is not None:
            raise lg.LedgerError("reference_entry", f"A {entry_type} entry has no parent entry.")
        return
    if (
        reference is None
        or reference.entry_type != wanted
        or reference.employee_id != bucket.employee_id
        or reference.leave_type_id != bucket.leave_type.pk
        or reference.year_start != bucket.year_start
    ):
        raise lg.LedgerError(
            "reference_entry",
            f"A {entry_type} entry refers to a {wanted} entry of the same employee, leave type "
            "and leave year.",
            "leave_ledger_wrong_bucket",
        )


def _snapshot(row: LeaveLedgerEntry) -> dict:
    return {
        "employee_id": row.employee_id,
        "leave_type": row.leave_type.code,
        "year_start": row.year_start.isoformat(),
        "entry_type": row.entry_type,
        "days": str(row.days),
        "effective_date": row.effective_date.isoformat(),
        "entitlement_id": row.entitlement_id,
        "reference_entry_id": row.reference_entry_id,
        "source_type": row.source_type,
        "source_id": row.source_id,
        "idempotency_key": row.idempotency_key,
        "policy_version_id": row.policy_version_id,
        "policy_digest": row.policy_digest,
        "entry_digest": row.entry_digest,
    }


def _post(
    *,
    actor,
    bucket: Bucket,
    entry_type,
    days,
    effective_date,
    source_type,
    source_id,
    key,
    entitlement=None,
    reference=None,
    policy_version=None,
    policy_digest="",
    reason="",
    evidence="",
    verified_by=None,
) -> LeaveLedgerEntry:
    """Post one entry. Idempotent; locks the bucket; checks the accounting before the database
    trigger enforces the same rules."""
    try:
        amount = lg.clean_days(days)
        _check_reference(bucket, entry_type, reference)
    except lg.LedgerError as error:
        raise _rule(error) from error
    if not key:
        raise FieldValidationError(fields={"idempotency_key": ["Give the idempotency key."]})
    digest = lg.entry_digest(
        lg.facts_payload(
            employee_id=bucket.employee_id,
            leave_type_code=bucket.leave_type.code,
            year_start=bucket.year_start,
            year_end=bucket.year_end,
            entry_type=entry_type,
            days=amount,
            effective_date=effective_date,
            entitlement_id=entitlement.pk if entitlement else None,
            reference_entry_id=reference.pk if reference else None,
            source_type=source_type,
            source_id=source_id,
            policy_version_id=policy_version.pk if policy_version else None,
            policy_digest=policy_digest,
            reason=reason,
            evidence=evidence,
        )
    )
    existing = LeaveLedgerEntry.objects.filter(idempotency_key=key).first()
    if existing is not None:
        return _same_or_conflict(existing, digest)
    try:
        with transaction.atomic():
            base._advisory_lock(bucket.key)
            existing = LeaveLedgerEntry.objects.filter(idempotency_key=key).first()
            if existing is not None:  # another request posted it while this one waited
                return _same_or_conflict(existing, digest)
            try:
                if reference is not None:
                    lg.check_child(entry_type, amount, reference.days, _children_used(reference))
                lg.after(
                    balance_of(bucket.employee_id, bucket.leave_type.pk, bucket.year_start),
                    entry_type,
                    amount,
                )
            except lg.LedgerError as error:
                raise _rule(error) from error
            row = LeaveLedgerEntry.objects.create(
                employee_id=bucket.employee_id,
                leave_type=bucket.leave_type,
                leave_year=bucket.config,
                year_start=bucket.year_start,
                year_end=bucket.year_end,
                entry_type=entry_type,
                days=amount,
                effective_date=effective_date,
                entitlement=entitlement,
                reference_entry=reference,
                source_type=source_type,
                source_id=source_id,
                idempotency_key=key,
                policy_version=policy_version,
                policy_digest=policy_digest,
                reason=(reason or "").strip(),
                evidence=(evidence or "").strip(),
                created_by=actor,
                verified_by=verified_by,
                entry_digest=digest,
            )
            record(
                action=f"leave.ledger_{entry_type.lower()}",
                entity_type=LEDGER_ENTITY,
                entity_id=row.pk,
                actor=actor,
                new=_snapshot(row),
            )
    except IntegrityError as error:
        if base._violated_constraint(error) == IDEMPOTENCY_CONSTRAINT:  # lost a race on the key
            winner = LeaveLedgerEntry.objects.filter(idempotency_key=key).first()
            if winner is not None:
                return _same_or_conflict(winner, digest)
        raise
    return row


# --- CREDIT and CREDIT_REVERSAL: driven by a verified entitlement ---


def entitlement_credit(entitlement_id) -> LeaveLedgerEntry | None:
    return (
        LeaveLedgerEntry.objects.filter(entitlement_id=entitlement_id, entry_type=lg.CREDIT)
        .select_related("leave_type", "leave_year")
        .first()
    )


def credit_is_reversed(credit: LeaveLedgerEntry) -> bool:
    return LeaveLedgerEntry.objects.filter(
        reference_entry=credit, entry_type=lg.CREDIT_REVERSAL
    ).exists()


def _entitlement_bucket(row: LeaveEntitlement) -> Bucket:
    return Bucket(row.employee_id, row.leave_type, row.leave_year, row.year_start, row.year_end)


def _credit_days(row: LeaveEntitlement) -> Decimal:
    """What a verified entitlement credits in Phase 3: its days for an annual or manual
    entitlement; nothing for a revocation or a monthly accrual (monthly credits are Phase 6)."""
    if row.kind == "REVOCATION" or row.method == "MONTHLY_ACCRUAL":
        return Decimal("0.00")
    try:
        return lg.clean_days(row.days)
    except lg.LedgerError as error:
        raise _rule(error) from error


def _unreversed_prior_credit(row: LeaveEntitlement) -> LeaveLedgerEntry | None:
    if row.supersedes_id is None:
        return None
    credit = entitlement_credit(row.supersedes_id)
    if credit is None or credit_is_reversed(credit):
        return None
    return credit


def check_entitlement_posting(row: LeaveEntitlement) -> None:
    """Before a verification is written: the FINAL balance after crediting the entitlement and
    reversing the credit it replaces must not be negative (D4: a correction below what is already
    reserved plus consumed is refused). The two postings are computed together, so a valid
    correction is never judged by an intermediate state. Takes the bucket lock so the check holds
    until the transaction ends. Writes nothing."""
    bucket = _entitlement_bucket(row)
    base._advisory_lock(bucket.key)
    new = _credit_days(row)
    prior = _unreversed_prior_credit(row)
    balance = balance_of(bucket.employee_id, bucket.leave_type.pk, bucket.year_start)
    final = lg.Balance(
        credited=balance.credited + new - (prior.days if prior else Decimal("0")),
        reserved=balance.reserved,
        consumed=balance.consumed,
        expired=balance.expired,
    )
    if final.available < 0 or final.credited < 0:
        raise LedgerInsufficientBalance(
            f"This would leave {final.credited} credited day(s) against {final.reserved} reserved "
            f"and {final.consumed} consumed; reduce or release those first. Nothing was changed."
        )


def post_for_verified_entitlement(*, actor, row: LeaveEntitlement) -> list[LeaveLedgerEntry]:
    """Called in the transaction that verifies the entitlement. The NEW credit is posted first and
    the old credit is reversed second, so no intermediate state is ever negative; a refusal rolls
    the whole verification back."""
    bucket = _entitlement_bucket(row)
    posted = []
    new = _credit_days(row)
    prior = _unreversed_prior_credit(row)
    if new > 0:
        posted.append(
            _post(
                actor=actor,
                bucket=bucket,
                entry_type=lg.CREDIT,
                days=new,
                effective_date=row.effective_from,
                entitlement=row,
                source_type=lg.SRC_ENTITLEMENT,
                source_id=row.pk,
                key=lg.idempotency_key(lg.SRC_ENTITLEMENT, row.pk, "credit"),
                policy_version=row.policy_version,
                policy_digest=row.policy_digest,
            )
        )
    if prior is not None:
        posted.append(
            _post(
                actor=actor,
                bucket=_bucket_of_entry(prior),
                entry_type=lg.CREDIT_REVERSAL,
                days=prior.days,
                effective_date=row.effective_from,
                entitlement=row,
                reference=prior,
                source_type=lg.SRC_ENTITLEMENT,
                source_id=row.pk,
                key=lg.idempotency_key(lg.SRC_ENTITLEMENT, row.pk, "reverse", prior.pk),
            )
        )
    return posted


# --- RESERVE, RELEASE, CONSUME, CONSUME_REVERSAL: internal, no caller until Phase 4 ---


def reserve(
    *, actor, employee_id, leave_type_code, leave_date, days, source_id, idempotency_key, reason=""
) -> LeaveLedgerEntry:
    """Reserve days of the bucket that contains `leave_date` (not the approval date). The days may
    not exceed the available balance. Internal: the Phase 4 approval will call it."""
    bucket = bucket_for_leave_date(employee_id, leave_type_code, leave_date)
    return _post(
        actor=actor,
        bucket=bucket,
        entry_type=lg.RESERVE,
        days=days,
        effective_date=leave_date,
        source_type=lg.SRC_LEAVE_REQUEST,
        source_id=source_id,
        key=idempotency_key,
        reason=reason,
    )


def _entry(entry_id) -> LeaveLedgerEntry:
    row = (
        LeaveLedgerEntry.objects.select_related("leave_type", "leave_year")
        .filter(pk=entry_id)
        .first()
    )
    if row is None:
        raise LeaveNotFound()
    return row


def release(*, actor, reservation_id, days, source_id, idempotency_key) -> LeaveLedgerEntry:
    """Give reserved days back (an approved leave revoked before it is taken). Together with the
    consumptions, never more than the reservation."""
    parent = _entry(reservation_id)
    return _post(
        actor=actor,
        bucket=_bucket_of_entry(parent),
        entry_type=lg.RELEASE,
        days=days,
        effective_date=parent.effective_date,
        reference=parent,
        source_type=lg.SRC_LEAVE_REQUEST,
        source_id=source_id,
        key=idempotency_key,
    )


def consume(*, actor, reservation_id, days, source_id, idempotency_key) -> LeaveLedgerEntry:
    """Leave actually taken: the days move from reserved to consumed in this ONE entry."""
    parent = _entry(reservation_id)
    return _post(
        actor=actor,
        bucket=_bucket_of_entry(parent),
        entry_type=lg.CONSUME,
        days=days,
        effective_date=parent.effective_date,
        reference=parent,
        source_type=lg.SRC_LEAVE_REQUEST,
        source_id=source_id,
        key=idempotency_key,
    )


def reverse_consumption(
    *, actor, verified_by, consume_id, days, reason, evidence, source_id, idempotency_key
) -> LeaveLedgerEntry:
    """Correct consumed leave: a separate Admin-controlled entry with a mandatory reason and
    evidence, prepared by one Admin and independently verified by another (both must hold the
    correction permission). It restores balance only up to the consumption itself."""
    for user in (actor, verified_by):
        if (
            user is None
            or not getattr(user, "is_authenticated", False)
            or not user.has_perm(perms.CORRECT_CONSUMED)
        ):
            raise LeavePermissionDenied()
    if actor.pk == verified_by.pk:
        record(
            action=REFUSED,
            entity_type=LEDGER_ENTITY,
            entity_id=consume_id,
            actor=actor,
            new={"attempted": "reverse_consumption", "refused": True, "reason": "not_independent"},
        )
        raise LedgerCorrectionNotIndependent()
    reason = base._text(reason, "reason", "Give the reason for the correction.")
    evidence = base._text(evidence, "evidence", "Give the evidence or reference.", max_length=300)
    parent = _entry(consume_id)
    return _post(
        actor=actor,
        verified_by=verified_by,
        bucket=_bucket_of_entry(parent),
        entry_type=lg.CONSUME_REVERSAL,
        days=days,
        effective_date=parent.effective_date,
        reference=parent,
        source_type=lg.SRC_ADMIN_CORRECTION,
        source_id=source_id,
        key=idempotency_key,
        reason=reason,
        evidence=evidence,
    )


# --- historical reconciliation: a dry run only ---


def reconciliation_report() -> dict:
    """Which VERIFIED entitlements would need a ledger credit. Read-only: there is no apply mode.

    Monthly entitlements are excluded until Phase 6, a superseded or revoked record is not given a
    credit of its own, and an entitlement that already has its credit is never reported missing."""
    verified = list(
        LeaveEntitlement.objects.filter(status="VERIFIED").select_related("employee", "leave_type")
    )
    superseded = set(
        LeaveEntitlement.objects.filter(status="VERIFIED", supersedes__isnull=False).values_list(
            "supersedes_id", flat=True
        )
    )
    credits = {c.entitlement_id: c for c in LeaveLedgerEntry.objects.filter(entry_type=lg.CREDIT)}
    reversed_ids = set(
        LeaveLedgerEntry.objects.filter(entry_type=lg.CREDIT_REVERSAL).values_list(
            "reference_entry_id", flat=True
        )
    )
    facts = [
        lg.EntitlementFact(
            id=e.pk,
            kind=e.kind,
            method=e.method,
            days=e.days,
            superseded=e.pk in superseded,
            credit_id=credits[e.pk].pk if e.pk in credits else None,
            credit_days=credits[e.pk].days if e.pk in credits else None,
            credit_reversed=e.pk in credits and credits[e.pk].pk in reversed_ids,
        )
        for e in verified
    ]
    report = lg.reconcile(facts)
    by_id = {e.pk: e for e in verified}
    report["would_post"] = [
        {
            "entitlement": i,
            "employee": by_id[i].employee.full_name,
            "leave_type": by_id[i].leave_type.code,
            "year_start": by_id[i].year_start.isoformat(),
            "days": str(by_id[i].days),
            "effective_date": by_id[i].effective_from.isoformat(),
            "idempotency_key": lg.idempotency_key(lg.SRC_ENTITLEMENT, i, "credit"),
        }
        for i in report["missing_credit"]
    ]
    report["totals"] = {
        name: len(value) for name, value in report.items() if isinstance(value, list)
    }
    return report
