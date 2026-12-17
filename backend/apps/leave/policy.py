"""Pure leave-policy logic (no database): validation, canonical digest, effective-date resolution,
leave-year arithmetic and the balance-chargeable dates of a policy.

Nothing here invents a value: a blank / None setting is 'not configured' and is reported, never
replaced by a default. The inputs are plain objects with the model's attribute names, so the same
functions run on model rows and on test doubles.

Two calculations stay separate on purpose: chargeable_dates() decides what a leave costs against
a BALANCE (per leave type); the KRA 'eligible working dates' are computed in snapshots.py from the
business calendar and approved leave only.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

POLICY_SCHEMA = "cfs.leave.policy/1"
YEAR_SCHEMA = "cfs.leave.year/1"

CONSUMPTION_FIELDS = (
    "weekly_off_consumption",
    "public_holiday_consumption",
    "non_working_saturday_consumption",
    "special_working_day_consumption",
)
POLICY_CONFIG_FIELDS = (
    *CONSUMPTION_FIELDS,
    "notice_days",
    "emergency_window_days",
    "entitlement_method",
    "annual_credit_days",
    "monthly_accrual_days",
    "carry_forward_allowed",
    "carry_forward_limit_days",
    "carry_forward_expiry_months",
    "lapse_rule",
)
YEAR_CONFIG_FIELDS = ("year_start_month", "year_start_day", "year_end_month", "year_end_day")

ANNUAL_UPFRONT = "ANNUAL_UPFRONT"
MONTHLY_ACCRUAL = "MONTHLY_ACCRUAL"
MANUAL_VERIFIED = "MANUAL_VERIFIED"
CHARGED = "CHARGED"
NOT_CHARGED = "NOT_CHARGED"

ACTIVE = "ACTIVE"
CONFIGURED = "CONFIGURED"
UNCONFIGURED = "UNCONFIGURED"
CONFLICT = "CONFLICT"


class PolicyNotConfigured(Exception):
    """A value a calculation needs is not configured in the policy (never defaulted)."""

    def __init__(self, field: str):
        super().__init__(f"The policy value '{field}' is not configured.")
        self.field = field


# --- canonical digest ---


def _plain(value):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, Decimal):
        text = format(value.normalize(), "f")
        return "0" if text in ("-0", "") else text
    if isinstance(value, date):
        return value.isoformat()
    return value


def canonical_json(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest_of(payload: dict) -> str:
    return hashlib.sha256(canonical_json(payload).encode("ascii")).hexdigest()


def policy_payload(policy, leave_type_code: str) -> dict:
    """What an activation freezes. effective_to is NOT part of it: end-dating an ACTIVE version is
    the one allowed change and must not alter the digest recorded at activation."""
    payload = {
        "schema": POLICY_SCHEMA,
        "leave_type": leave_type_code,
        "version": policy.version,
        "effective_from": _plain(policy.effective_from),
    }
    for name in POLICY_CONFIG_FIELDS:
        payload[name] = _plain(getattr(policy, name))
    return payload


def year_payload(config) -> dict:
    payload = {
        "schema": YEAR_SCHEMA,
        "version": config.version,
        "effective_from": _plain(config.effective_from),
    }
    for name in YEAR_CONFIG_FIELDS:
        payload[name] = _plain(getattr(config, name))
    return payload


# --- maker-checker -------------------------------------------------------------------------------


def makers_of(created_by_id, editor_ids) -> set:
    """Every user who prepared or edited a draft: the creator and each recorded editor."""
    makers = {int(i) for i in (editor_ids or [])}
    if created_by_id is not None:
        makers.add(int(created_by_id))
    return makers


def is_maker(user_id, created_by_id, editor_ids) -> bool:
    """True when this user prepared or edited the draft and so may not activate it."""
    return user_id is not None and int(user_id) in makers_of(created_by_id, editor_ids)


# --- policy validation ---


def _blank(value) -> bool:
    return value is None or value == ""


def inconsistencies(policy, *, generates_balance: bool) -> dict:
    """Values that contradict each other or the leave type; refused even in a DRAFT."""
    problems = {}
    method = policy.entitlement_method
    if not generates_balance:
        for name in (
            "entitlement_method",
            "annual_credit_days",
            "monthly_accrual_days",
            "carry_forward_limit_days",
            "carry_forward_expiry_months",
            "lapse_rule",
        ):
            if not _blank(getattr(policy, name)):
                problems[name] = "Leave without pay never generates a paid leave balance."
        if policy.carry_forward_allowed is True:
            problems["carry_forward_allowed"] = "Leave without pay has no balance to carry forward."
        return problems
    if method == ANNUAL_UPFRONT and not _blank(policy.monthly_accrual_days):
        problems["monthly_accrual_days"] = "Not used with an annual upfront credit."
    if method == MONTHLY_ACCRUAL and not _blank(policy.annual_credit_days):
        problems["annual_credit_days"] = "Not used with monthly accrual."
    if method == MANUAL_VERIFIED:
        for name in ("annual_credit_days", "monthly_accrual_days"):
            if not _blank(getattr(policy, name)):
                problems[name] = "Not used when HR enters the entitlement and an Admin verifies it."
    if policy.carry_forward_allowed is False:
        for name in ("carry_forward_limit_days", "carry_forward_expiry_months"):
            if not _blank(getattr(policy, name)):
                problems[name] = "Carry-forward is switched off."
    for name in ("annual_credit_days", "monthly_accrual_days", "carry_forward_limit_days"):
        value = getattr(policy, name)
        if value is not None and value < 0:
            problems[name] = "Cannot be negative."
    return problems


def missing_for_activation(policy, *, generates_balance: bool) -> dict:
    """{field: message} of everything that must be configured before activation. Empty = ready.
    Includes inconsistencies()."""
    missing = dict(inconsistencies(policy, generates_balance=generates_balance))

    def need(name, message):
        if _blank(getattr(policy, name)) and name not in missing:
            missing[name] = message

    need("effective_from", "Give the date this version takes effect.")
    for name, label in (
        ("weekly_off_consumption", "weekly offs"),
        ("public_holiday_consumption", "public holidays"),
        ("non_working_saturday_consumption", "non-working Saturdays"),
        ("special_working_day_consumption", "special working days"),
    ):
        need(name, f"Choose whether {label} count against the balance.")
    need("notice_days", "Give the advance-notice period in days.")
    need("emergency_window_days", "Give the emergency retrospective window in days.")
    if generates_balance:
        need("carry_forward_allowed", "Say whether carry-forward is allowed.")
    else:
        # Leave without pay: carry-forward is Not Applicable and is stored as false by the
        # service whenever the draft is saved. Only a draft stored before that (NULL) is flagged,
        # and the fix is to save it once, not to configure anything.
        if policy.carry_forward_allowed is None and "carry_forward_allowed" not in missing:
            missing["carry_forward_allowed"] = (
                "Save the draft once: leave without pay stores carry-forward as Not Applicable."
            )
        return missing
    need("entitlement_method", "Choose the entitlement method.")
    if policy.entitlement_method == ANNUAL_UPFRONT:
        need("annual_credit_days", "Give the annual credit in days.")
    if policy.entitlement_method == MONTHLY_ACCRUAL:
        need("monthly_accrual_days", "Give the monthly accrual in days.")
    if policy.carry_forward_allowed is True:
        need("carry_forward_limit_days", "Give the carry-forward limit in days.")
        need("carry_forward_expiry_months", "Give the carry-forward expiry in months.")
    need("lapse_rule", "Choose the lapse rule.")
    return missing


# --- periods and resolution ---


def periods_overlap(a_from, a_to, b_from, b_to) -> bool:
    """Inclusive date ranges; None as an end = open-ended."""
    a_end = a_to or date.max
    b_end = b_to or date.max
    return a_from <= b_end and b_from <= a_end


@dataclass(frozen=True)
class Resolution:
    state: str  # CONFIGURED / UNCONFIGURED / CONFLICT
    version: object = None
    message: str = ""

    @property
    def configured(self) -> bool:
        return self.state == CONFIGURED


def resolve(rows, day: date, *, what: str = "policy") -> Resolution:
    """Exactly one ACTIVE version covering `day`, or a clear unconfigured / conflict state. There
    is never a fallback to an older or newer version."""
    active = [r for r in rows if r.status == ACTIVE and r.effective_from is not None]
    covering = [
        r
        for r in active
        if r.effective_from <= day and (r.effective_to is None or day <= r.effective_to)
    ]
    if len(covering) == 1:
        return Resolution(CONFIGURED, covering[0])
    if len(covering) > 1:
        ids = ", ".join(f"v{r.version}" for r in sorted(covering, key=lambda r: r.version))
        return Resolution(
            CONFLICT, None, f"More than one active {what} version covers {day}: {ids}."
        )
    if not active:
        return Resolution(UNCONFIGURED, None, f"No active {what} version is configured.")
    return Resolution(
        UNCONFIGURED,
        None,
        f"No active {what} version covers {day}; there is no fallback to another version.",
    )


# --- leave year ---


def _valid_day(month, day, *, reference_year=2023) -> bool:
    """A start must exist in a non-leap year (29 February cannot start a recurring year); an end
    may be 29 February (the last day of a leap year that begins on 1 March)."""
    try:
        date(reference_year, month, day)
    except (TypeError, ValueError):
        return False
    return True


def year_end_problem(config, effective_to) -> str | None:
    """Why `effective_to` is not an allowed last day of this leave-year configuration, or None.

    A configuration may only end on the last day of a leave year of ITS OWN pattern (the day
    before one of its year starts), so a mid-year change always needs a separate approved process.
    Leave-policy versions are a different matter: they may end on any date. Nothing is adjusted:
    a date that is not a year end is refused. With no end date, or no usable start day yet (a
    partial draft), there is nothing to judge here."""
    month, day = config.year_start_month, config.year_start_day
    if effective_to is None or month is None or day is None or not _valid_day(month, day):
        return None
    last_day = year_containing(config, effective_to)[1]
    if last_day == effective_to:
        return None
    return (
        "A leave-year configuration can only end on the last day of a leave year of its own "
        f"pattern; for {effective_to.isoformat()} that day is {last_day.isoformat()}. A "
        "mid-year change needs a separate approved process."
    )


def year_problems(config) -> dict:
    """{field: message}: incomplete is not an error here (a DRAFT may be partial); contradictory or
    impossible values are."""
    problems = {}
    for month, day, label in (
        ("year_start_month", "year_start_day", "start"),
        ("year_end_month", "year_end_day", "end"),
    ):
        m, d = getattr(config, month), getattr(config, day)
        reference = 2023 if label == "start" else 2024
        if m is not None and d is not None and not _valid_day(m, d, reference_year=reference):
            problems[day] = (
                f"The leave-year {label} is not a valid day of every year "
                "(29 February cannot be a year boundary)."
            )
    if not problems and all(getattr(config, n) is not None for n in YEAR_CONFIG_FIELDS):
        expected = set()
        for reference_year in (2023, 2024):
            before = date(
                reference_year, config.year_start_month, config.year_start_day
            ) - timedelta(days=1)
            expected.add((before.month, before.day))
        if (config.year_end_month, config.year_end_day) not in expected:
            problems["year_end_day"] = (
                "The leave year must run without a gap or overlap: it "
                "must end the day before the next year starts."
            )
    if not problems:
        end_problem = year_end_problem(config, getattr(config, "effective_to", None))
        if end_problem:
            problems["effective_to"] = end_problem
    return problems


def missing_year_fields(config) -> dict:
    missing = {}
    if config.effective_from is None:
        missing["effective_from"] = "Give the date this configuration takes effect."
    for name in YEAR_CONFIG_FIELDS:
        if getattr(config, name) is None:
            missing[name] = "Give the leave-year boundary."
    return missing


def year_start_on(config, effective_from) -> bool:
    return (
        effective_from is not None
        and effective_from.month == config.year_start_month
        and effective_from.day == config.year_start_day
    )


def year_containing(config, day: date) -> tuple[date, date]:
    """(first day, last day) of the leave year of this configuration that contains `day`."""
    start = date(day.year, config.year_start_month, config.year_start_day)
    if day < start:
        start = date(day.year - 1, config.year_start_month, config.year_start_day)
    nxt = date(start.year + 1, config.year_start_month, config.year_start_day)
    return start, nxt - timedelta(days=1)


# --- what a leave costs against a BALANCE (per leave type) ---

WORKING_DAY = "WORKING_DAY"
WEEKLY_OFF = "WEEKLY_OFF"
NON_WORKING_SATURDAY = "NON_WORKING_SATURDAY"
PUBLIC_HOLIDAY = "PUBLIC_HOLIDAY"
SPECIAL_WORKING_DAY = "SPECIAL_WORKING_DAY"

_KIND_FIELD = {
    WEEKLY_OFF: "weekly_off_consumption",
    NON_WORKING_SATURDAY: "non_working_saturday_consumption",
    PUBLIC_HOLIDAY: "public_holiday_consumption",
    SPECIAL_WORKING_DAY: "special_working_day_consumption",
}


@dataclass(frozen=True)
class ChargeableDay:
    day: date
    kind: str
    charged: bool


def chargeable_dates(policy, facts, start: date, end: date) -> list[ChargeableDay]:
    """Each date of [start, end] with its calendar class and whether THIS policy charges it
    against the balance. A normal working day is always charged. A class whose setting is not
    configured raises PolicyNotConfigured (never a default). This is the balance calculation only;
    it says nothing about KRA working days."""
    if end < start:
        raise ValueError("The period ends before it starts.")
    rows = []
    day = start
    while day <= end:
        kind = facts.classify(day)
        if kind == WORKING_DAY:
            charged = True
        else:
            field = _KIND_FIELD[kind]
            setting = getattr(policy, field)
            if _blank(setting):
                raise PolicyNotConfigured(field)
            charged = setting == CHARGED
        rows.append(ChargeableDay(day, kind, charged))
        day += timedelta(days=1)
    return rows
