"""Leave Phase 2 (pure rules, no database): employee leave entitlements.

HR enters an entitlement and a DIFFERENT authorised Admin verifies it; until it is verified the
paid entitlement is zero. These functions hold the rules that need no database so they can be
tested on their own:

- the leave year an entitlement belongs to (a year of ONE leave-year configuration, never one that
  would span two configurations - a mid-year transition needs a separate approved process);
- the effective date (the later of the leave-year start and the official date of joining) - a joiner
  receives the FULL annual entitlement from the joining date, nothing is pro-rated;
- the amount: annual and monthly values come from the applicable leave policy and cannot be
  overridden; only a manual (HR-entered) entitlement carries its own number;
- monthly accrual counts only COMPLETE calendar months in which the employee was employed for the
  whole month (a read-time calculation: no accrual job, no balance ledger exists in this phase);
- who may decide (never the person who prepared or edited it, never the employee concerned);
- the derived lifecycle (a verified record is never updated: it is "superseded" when a VERIFIED
  successor exists).
"""

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from . import policy

SCHEMA = "leave-entitlement/1"

ENTRY = "ENTRY"
CORRECTION = "CORRECTION"
REVOCATION = "REVOCATION"
KINDS = (ENTRY, CORRECTION, REVOCATION)

DRAFT = "DRAFT"
VERIFIED = "VERIFIED"
REJECTED = "REJECTED"

ANNUAL_UPFRONT = "ANNUAL_UPFRONT"
MONTHLY_ACCRUAL = "MONTHLY_ACCRUAL"
MANUAL_VERIFIED = "MANUAL_VERIFIED"
DERIVED_METHODS = (ANNUAL_UPFRONT, MONTHLY_ACCRUAL)

# derived lifecycle labels (never stored)
AWAITING = "AWAITING_VERIFICATION"
CURRENT = "CURRENT"
SUPERSEDED = "SUPERSEDED"
REVOKED = "REVOKED"
REJECTED_LABEL = "REJECTED"

SELF = "self"
MAKER = "maker"

JOINING_DATE_MISSING = "entitlement_joining_date_missing"
NOT_ALLOWED = "entitlement_not_allowed"


class EntitlementError(ValueError):
    """A rule refused the request: `field` is the input to show it under, `code` is stable."""

    def __init__(self, field: str, message: str, code: str = NOT_ALLOWED):
        super().__init__(message)
        self.field, self.message, self.code = field, message, code


# --- the leave year and the effective date ---


def year_window(config, year_start: date) -> tuple[date, date]:
    """(first, last) day of the leave year that starts on `year_start`, for this configuration.

    The date must be a year start of the configuration's own pattern and the whole year must lie
    inside the configuration's effective period; otherwise the entitlement would straddle two
    configurations, which this phase refuses (no transition rule is approved)."""
    if year_start is None:
        raise EntitlementError("year_start", "Give the first day of the leave year.")
    if (
        config.year_start_month is None
        or config.year_start_day is None
        or not policy.year_start_on(config, year_start)
    ):
        raise EntitlementError(
            "year_start",
            "This is not the first day of a leave year of the active leave-year setting.",
        )
    first, last = policy.year_containing(config, year_start)
    if config.effective_from is None or first < config.effective_from:
        raise EntitlementError(
            "year_start", "This leave year starts before the leave-year setting took effect."
        )
    if config.effective_to is not None and last > config.effective_to:
        raise EntitlementError(
            "year_start",
            "This leave year runs past the end of the leave-year setting; a change of leave year "
            "needs a separate approved process.",
        )
    return first, last


def effective_from_for(year_start: date, year_end: date, joining_date, leaving_date=None) -> date:
    """The date an entitlement takes effect: the later of the year start and the joining date.
    A missing official joining date blocks the entitlement; nothing is pro-rated."""
    if joining_date is None:
        raise EntitlementError(
            "employee",
            "The official date of joining is not recorded for this employee; it must be recorded "
            "before an entitlement can be entered.",
            JOINING_DATE_MISSING,
        )
    if joining_date > year_end:
        raise EntitlementError("employee", "The employee joined after the end of this leave year.")
    effective = max(year_start, joining_date)
    if leaving_date is not None and leaving_date < effective:
        raise EntitlementError("employee", "The employee left before this entitlement would start.")
    return effective


def check_effective_from(effective_from: date, earliest: date, year_end: date) -> None:
    """A correction may name a later effective date (to apply a policy version that took effect
    later in the year); it must stay inside the leave year and never precede the earliest date."""
    if effective_from < earliest or effective_from > year_end:
        raise EntitlementError(
            "effective_from",
            f"Must be between {earliest.isoformat()} and {year_end.isoformat()} (the employee's "
            "entitlement start and the end of the leave year).",
        )


# --- the amount ---


def policy_amount(policy_row) -> tuple[str, Decimal | None]:
    """(method, derived days or None for a manual entitlement) of the applicable policy version.
    Annual and monthly values are the policy's own; there is no per-employee override."""
    method = getattr(policy_row, "entitlement_method", "") or ""
    if method not in (*DERIVED_METHODS, MANUAL_VERIFIED):
        raise EntitlementError(
            "leave_type", "The applicable policy has no entitlement method configured."
        )
    if method == MANUAL_VERIFIED:
        return method, None
    value = (
        policy_row.annual_credit_days
        if method == ANNUAL_UPFRONT
        else policy_row.monthly_accrual_days
    )
    if value is None or Decimal(value) <= 0:
        raise EntitlementError(
            "leave_type", "The applicable policy has no entitlement amount configured."
        )
    return method, Decimal(value).quantize(Decimal("0.01"))


def clean_days(raw, field: str = "days") -> Decimal:
    """A manual number of days: more than 0 and below 10,000, two decimals."""
    try:
        value = Decimal(str(raw)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise EntitlementError(field, "Enter a number of days.") from None
    if value <= 0 or value >= Decimal("10000"):
        raise EntitlementError(field, "Enter more than 0 and fewer than 10,000 days.")
    return value


def _month_end(month_start: date) -> date:
    return (month_start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def complete_months(effective_from: date, year_end: date, as_of: date, leaving_date=None) -> int:
    """Complete calendar months, within the leave year and up to `as_of`, in which the employee was
    employed for the WHOLE month: a month counts only if it starts on or after the effective date
    (a joiner after the 1st gets nothing for the joining month) and has fully elapsed (and, for a
    leaver, ended on or before the last working day)."""
    first = (
        effective_from
        if effective_from.day == 1
        else _month_end(effective_from) + timedelta(days=1)
    )
    bound = min(year_end, as_of, leaving_date or date.max)
    count, month = 0, first
    while _month_end(month) <= bound:
        count += 1
        month = _month_end(month) + timedelta(days=1)
    return count


def accrued_days(rate: Decimal, months: int) -> Decimal:
    return (Decimal(rate) * months).quantize(Decimal("0.01"))


# --- who may decide ---


def entry_problem(actor_id, employee_user_id):
    """SELF when the actor is the employee the entitlement is for (nobody enters their own)."""
    if (
        actor_id is not None
        and employee_user_id is not None
        and int(actor_id) == int(employee_user_id)
    ):
        return SELF
    return None


def decision_problem(decider_id, created_by_id, editor_ids, employee_user_id):
    """Why this user may not verify or reject: SELF (the employee concerned) or MAKER (prepared or
    edited it), else None."""
    if entry_problem(decider_id, employee_user_id):
        return SELF
    if policy.is_maker(decider_id, created_by_id, editor_ids):
        return MAKER
    return None


# --- lifecycle and the chain of corrections ---


def lifecycle(status: str, kind: str, has_verified_successor: bool) -> str:
    """The state shown to people. A verified record is never changed to SUPERSEDED: it is derived
    from the existence of a VERIFIED successor, so the verified record stays exactly as verified."""
    if status == DRAFT:
        return AWAITING
    if status == REJECTED:
        return REJECTED_LABEL
    if has_verified_successor:
        return SUPERSEDED
    return REVOKED if kind == REVOCATION else CURRENT


def current_of_chain(rows) -> object | None:
    """The VERIFIED row that no VERIFIED row supersedes (None when nothing is verified)."""
    verified = [r for r in rows if r.status == VERIFIED]
    superseded = {r.supersedes_id for r in verified if r.supersedes_id is not None}
    current = [r for r in verified if r.id not in superseded]
    return max(current, key=lambda r: r.id) if current else None


def paid_days(row) -> Decimal:
    """The paid entitlement a record gives: zero unless it is a current VERIFIED, non-revoked one.
    (`row` is the record returned by current_of_chain, or None.)"""
    if row is None or row.status != VERIFIED or row.kind == REVOCATION:
        return Decimal("0.00")
    return Decimal(row.days)


def policy_changes_in_year(rows, own_version_id, effective_from: date, year_end: date) -> list[int]:
    """Version numbers of OTHER policy versions that also cover part of the rest of the leave year.
    The entitlement keeps its own version (nothing is changed silently, nothing is pro-rated); a
    correction with a later effective date is how a changed policy is applied."""
    later = []
    for row in rows:
        if row.id == own_version_id or row.status not in ("ACTIVE", "RETIRED"):
            continue
        if row.effective_from is None:
            continue
        if policy.periods_overlap(effective_from, year_end, row.effective_from, row.effective_to):
            later.append(row.version)
    return sorted(later)


# --- what is frozen for verification ---


def facts_payload(
    *,
    employee_id,
    leave_type_code,
    year_start,
    year_end,
    effective_from,
    joining_date,
    kind,
    supersedes_id,
    policy_version_id,
    policy_digest,
    method,
    days,
    reason,
    evidence,
) -> dict:
    return {
        "schema": SCHEMA,
        "employee_id": employee_id,
        "leave_type": leave_type_code,
        "year_start": year_start.isoformat(),
        "year_end": year_end.isoformat(),
        "effective_from": effective_from.isoformat(),
        "joining_date": joining_date.isoformat(),
        "kind": kind,
        "supersedes_id": supersedes_id,
        "policy_version_id": policy_version_id,
        "policy_digest": policy_digest,
        "method": method,
        "days": str(Decimal(days).quantize(Decimal("0.01"))),
        "reason": (reason or "").strip(),
        "evidence": (evidence or "").strip(),
    }


def facts_digest(payload: dict) -> str:
    return policy.digest_of(payload)
