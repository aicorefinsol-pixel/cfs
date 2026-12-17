"""Leave Phase 3 (pure rules, no database): the append-only balance ledger.

One ledger entry is one immutable fact about one employee's balance of one leave type in one
leave-year bucket. Nothing is ever updated or deleted: a mistake is put right by a NEW entry that
refers to the old one. There is no stored balance anywhere; the balance is always the sum of the
entries, by these rules (Phase 3 posts the first six entry types only; expiry and carry-forward
belong to Phase 6 and are deliberately not posted):

    credited  = CREDIT - CREDIT_REVERSAL
    reserved  = RESERVE - RELEASE - CONSUME
    consumed  = CONSUME - CONSUME_REVERSAL
    expired   = 0 in Phase 3
    available = credited - reserved - consumed - expired

A reservation is not a final deduction. CONSUME moves days from reserved to consumed in ONE entry,
so the same days are never both an outstanding reservation and a final deduction. The available
balance never goes negative, a reservation is released or consumed at most up to its own days, a
consumption is reversed at most up to its own days, and a credit is reversed at most once. Every
amount is positive and a multiple of half a day (a full day is 1.0, a half day 0.5).

Lock order (documented and enforced by the services): the entitlement key (leave_ent:...) first,
then the ledger bucket (leave_ledger:...), then the rows. Phase 4 leave-request postings take only
the ledger bucket, so the two paths can never wait on each other in a cycle.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from . import policy

SCHEMA = "leave-ledger/1"

CREDIT = "CREDIT"
CREDIT_REVERSAL = "CREDIT_REVERSAL"
RESERVE = "RESERVE"
RELEASE = "RELEASE"
CONSUME = "CONSUME"
CONSUME_REVERSAL = "CONSUME_REVERSAL"
ENTRY_TYPES = (CREDIT, CREDIT_REVERSAL, RESERVE, RELEASE, CONSUME, CONSUME_REVERSAL)
# Entry types that need a parent entry, and the type of that parent.
PARENT_TYPE = {
    CREDIT_REVERSAL: CREDIT,
    RELEASE: RESERVE,
    CONSUME: RESERVE,
    CONSUME_REVERSAL: CONSUME,
}
NO_PARENT = (CREDIT, RESERVE)

SRC_ENTITLEMENT = "ENTITLEMENT"
SRC_LEAVE_REQUEST = "LEAVE_REQUEST"
SRC_ADMIN_CORRECTION = "ADMIN_CORRECTION"
SOURCE_TYPES = (SRC_ENTITLEMENT, SRC_LEAVE_REQUEST, SRC_ADMIN_CORRECTION)
# which source each entry type may come from
SOURCE_OF = {
    CREDIT: SRC_ENTITLEMENT,
    CREDIT_REVERSAL: SRC_ENTITLEMENT,
    RESERVE: SRC_LEAVE_REQUEST,
    RELEASE: SRC_LEAVE_REQUEST,
    CONSUME: SRC_LEAVE_REQUEST,
    CONSUME_REVERSAL: SRC_ADMIN_CORRECTION,
}

HALF = Decimal("0.5")
ZERO = Decimal("0.00")


class LedgerError(ValueError):
    """A ledger rule refused the posting: `field` is where to show it, `code` is stable."""

    def __init__(self, field: str, message: str, code: str = "leave_ledger_not_allowed"):
        super().__init__(message)
        self.field, self.message, self.code = field, message, code


# --- amounts ---


def is_half_day(value) -> bool:
    """True for 0.5, 1, 1.5 ... (any positive multiple of half a day)."""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return False
    return number > 0 and (number * 2) == (number * 2).to_integral_value()


def clean_days(raw, field: str = "days") -> Decimal:
    """A ledger amount: positive, in half-day steps, two decimals."""
    try:
        value = Decimal(str(raw)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise LedgerError(field, "Enter a number of days.") from None
    if value <= 0 or value >= Decimal("10000"):
        raise LedgerError(field, "Enter more than 0 and fewer than 10,000 days.")
    if not is_half_day(value):
        raise LedgerError(
            field,
            "Leave is counted in whole days and half days only (a full day is 1, a half day 0.5).",
            "leave_ledger_half_day",
        )
    return value


# --- the balance ---


@dataclass(frozen=True)
class Balance:
    credited: Decimal = ZERO
    reserved: Decimal = ZERO
    consumed: Decimal = ZERO
    expired: Decimal = ZERO

    @property
    def available(self) -> Decimal:
        return self.credited - self.reserved - self.consumed - self.expired


def apply_entry(balance: Balance, entry_type: str, days) -> Balance:
    """The balance after one more entry (the single place the accounting effect of each type is
    written down)."""
    d = Decimal(days)
    c, r, k, x = balance.credited, balance.reserved, balance.consumed, balance.expired
    if entry_type == CREDIT:
        c += d
    elif entry_type == CREDIT_REVERSAL:
        c -= d
    elif entry_type == RESERVE:
        r += d
    elif entry_type == RELEASE:
        r -= d
    elif entry_type == CONSUME:  # reserved -> consumed, never both
        r -= d
        k += d
    elif entry_type == CONSUME_REVERSAL:
        k -= d
    else:
        raise LedgerError("entry_type", f"{entry_type} is not posted in this phase.")
    return Balance(c, r, k, x)


def balance_of(entries) -> Balance:
    """The balance of a bucket from its entries (objects with .entry_type and .days)."""
    balance = Balance()
    for entry in entries:
        balance = apply_entry(balance, entry.entry_type, entry.days)
    return balance


def check_balance(balance: Balance) -> None:
    """Refuse a state in which anything is negative (no future borrowing, no conversion to LWP)."""
    if balance.reserved < 0 or balance.consumed < 0 or balance.available < 0:
        raise LedgerError(
            "days",
            "This would take the available balance below zero.",
            "leave_ledger_insufficient_balance",
        )


def after(balance: Balance, entry_type: str, days) -> Balance:
    """The balance after posting, or the refusal if it would go negative."""
    result = apply_entry(balance, entry_type, days)
    check_balance(result)
    return result


def parent_left(parent_days, used_by_children) -> Decimal:
    """How much of a parent entry (a reservation, a consumption or a credit) is still open."""
    return Decimal(parent_days) - Decimal(used_by_children)


def check_child(entry_type: str, days, parent_days, used_by_children) -> None:
    """A release or consume may use at most the reservation's own days between them; a consumption
    reversal at most the consumption's days; a credit reversal exactly the credit, once."""
    d, left = Decimal(days), parent_left(parent_days, used_by_children)
    if entry_type == CREDIT_REVERSAL:
        if Decimal(used_by_children) > 0:
            raise LedgerError(
                "reference_entry", "This credit has already been reversed.", "leave_ledger_reversed"
            )
        if d != Decimal(parent_days):
            raise LedgerError(
                "days", "A credit is reversed in full.", "leave_ledger_limit_exceeded"
            )
        return
    if d > left:
        raise LedgerError(
            "days",
            f"Only {left} day(s) of the original entry are still open.",
            "leave_ledger_limit_exceeded",
        )


# --- identity, idempotency and what the digest covers ---


def idempotency_key(source_type: str, source_id, action: str, part=None) -> str:
    """`entitlement:12:credit`, `leave_request:7:reserve`, `entitlement:13:reverse:5` ..."""
    key = f"{source_type.lower()}:{source_id}:{action}"
    return key if part is None else f"{key}:{part}"


def facts_payload(
    *,
    employee_id,
    leave_type_code,
    year_start,
    year_end,
    entry_type,
    days,
    effective_date,
    entitlement_id,
    reference_entry_id,
    source_type,
    source_id,
    policy_version_id,
    policy_digest,
    reason,
    evidence,
) -> dict:
    """What an entry states. The author and the time are not part of it: the same event posted
    twice has the same facts, so a replay is recognised and a different event is a conflict."""
    return {
        "schema": SCHEMA,
        "employee_id": employee_id,
        "leave_type": leave_type_code,
        "year_start": year_start.isoformat(),
        "year_end": year_end.isoformat(),
        "entry_type": entry_type,
        "days": str(Decimal(days).quantize(Decimal("0.01"))),
        "effective_date": effective_date.isoformat(),
        "entitlement_id": entitlement_id,
        "reference_entry_id": reference_entry_id,
        "source_type": source_type,
        "source_id": source_id,
        "policy_version_id": policy_version_id,
        "policy_digest": policy_digest or "",
        "reason": (reason or "").strip(),
        "evidence": (evidence or "").strip(),
    }


def entry_digest(payload: dict) -> str:
    """The individual SHA-256 digest of one entry (no hash chain)."""
    return policy.digest_of(payload)


# --- the leave-year bucket ---


def bucket_for_leave_date(config, day: date) -> tuple[date, date]:
    """The bucket of one leave DAY: the leave year of the configuration that contains that actual
    date (never the approval date). A leave that crosses a year end is therefore split per date."""
    if config is None or config.year_start_month is None or config.year_start_day is None:
        raise LedgerError("leave_date", "No leave year is configured for this date.")
    return policy.year_containing(config, day)


# --- reconciliation of historical entitlements (dry run only) ---


@dataclass(frozen=True)
class EntitlementFact:
    """What reconciliation needs to know about one VERIFIED entitlement."""

    id: int
    kind: str
    method: str
    days: Decimal
    superseded: bool  # a VERIFIED record supersedes it
    credit_id: int | None  # its CREDIT entry, if any
    credit_days: Decimal | None
    credit_reversed: bool


def reconcile(facts) -> dict:
    """Classify verified entitlements against the ledger. Nothing is written.

    - missing_credit: the CURRENT annual or manual entitlement has no CREDIT (it would be posted);
    - already_credited: it has one (and the days agree);
    - superseded / revoked: no credit is expected for the record itself (a superseded record that
      still has an unreversed credit is reported as stale);
    - excluded_monthly: monthly entitlements wait for Phase 6, never reported as missing;
    - anomalies: a credit whose days differ, or a stale credit."""
    report = {
        "missing_credit": [],
        "already_credited": [],
        "superseded": [],
        "revoked": [],
        "excluded_monthly": [],
        "anomalies": [],
    }
    for fact in facts:
        if fact.superseded:
            report["superseded"].append(fact.id)
            if fact.credit_id is not None and not fact.credit_reversed:
                report["anomalies"].append(
                    {"entitlement": fact.id, "problem": "superseded but its credit is not reversed"}
                )
        elif fact.kind == "REVOCATION":
            report["revoked"].append(fact.id)
        elif fact.method == "MONTHLY_ACCRUAL":
            report["excluded_monthly"].append(fact.id)
        elif fact.credit_id is None:
            report["missing_credit"].append(fact.id)
        else:
            report["already_credited"].append(fact.id)
            if fact.credit_days != fact.days:
                report["anomalies"].append(
                    {"entitlement": fact.id, "problem": "the credit and the entitlement differ"}
                )
    return report
