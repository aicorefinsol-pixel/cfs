"""Leave Phase 4 rules for leave REQUESTS, as pure functions (no database, no Django models).

A request is one employee-facing application made of one row per date (and half-day slot). Nothing
here reads or writes anything: dates, settings and facts are passed in, so every rule is testable
without a database. The services (request_services.py) fetch the facts, call these rules and
post to the Phase 3 ledger.

Approved rules this module implements: IST dates; Mon-Sun weekly offs, public holidays and
non-working Saturdays are NOT eligible (a special working day follows its policy); full day 1.0,
half day 0.5 (FIRST_HALF / SECOND_HALF); notice, short notice and retrospective classification with
every past date checked on its own against the emergency window; the official leaving date is
inclusive; reviewer independence by applicant category (Boss > Admin > HR > Regular).
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from apps.core.timeutils import to_ist

from . import ledger as lg
from . import policy

# --- request and day states ---------------------------------------------------------------

DRAFT = "DRAFT"
SUBMITTED = "SUBMITTED"
APPROVED = "APPROVED"
REJECTED = "REJECTED"
WITHDRAWN = "WITHDRAWN"
PARTIALLY_REVOKED = "PARTIALLY_REVOKED"
REVOKED = "REVOKED"
COMPLETED = "COMPLETED"
REQUEST_STATUSES = (
    DRAFT,
    SUBMITTED,
    APPROVED,
    REJECTED,
    WITHDRAWN,
    PARTIALLY_REVOKED,
    REVOKED,
    COMPLETED,
)
# Statuses that carry a decision (a decider and a time).
DECIDED = (REJECTED, APPROVED, PARTIALLY_REVOKED, REVOKED, COMPLETED)
# Where a request may go next (nothing else is allowed, in the service or the database).
REQUEST_TRANSITIONS = {
    DRAFT: (SUBMITTED, WITHDRAWN),
    SUBMITTED: (APPROVED, REJECTED, WITHDRAWN, COMPLETED),
    APPROVED: (PARTIALLY_REVOKED, REVOKED, COMPLETED),
    PARTIALLY_REVOKED: (COMPLETED, REVOKED),
    REJECTED: (),
    WITHDRAWN: (),
    REVOKED: (),
    COMPLETED: (),
}

REQUESTED = "REQUESTED"
RESERVED = "RESERVED"
TAKEN = "TAKEN"
RELEASED = "RELEASED"
DAY_REJECTED = "REJECTED"
DAY_WITHDRAWN = "WITHDRAWN"
DAY_STATUSES = (REQUESTED, RESERVED, TAKEN, RELEASED, DAY_REJECTED, DAY_WITHDRAWN)
# A day in one of these states occupies its date and slot (no other request may take it).
OCCUPYING = (REQUESTED, RESERVED, TAKEN)
DAY_TRANSITIONS = {
    REQUESTED: (RESERVED, DAY_REJECTED, DAY_WITHDRAWN),
    RESERVED: (TAKEN, RELEASED),
    TAKEN: (),
    RELEASED: (),
    DAY_REJECTED: (),
    DAY_WITHDRAWN: (),
}

# --- slots ----------------------------------------------------------------------------------

FULL = "FULL"
FIRST_HALF = "FIRST_HALF"
SECOND_HALF = "SECOND_HALF"
SLOTS = (FULL, FIRST_HALF, SECOND_HALF)
SLOT_MASK = {FIRST_HALF: 1, SECOND_HALF: 2, FULL: 3}
SLOT_DAYS = {FULL: Decimal("1.0"), FIRST_HALF: Decimal("0.5"), SECOND_HALF: Decimal("0.5")}
MAX_DAYS_PER_REQUEST = 400  # a technical bound on one submission (about a year of dates)

# --- notice classes and applicant categories ------------------------------------------------

NORMAL = "NORMAL"
SHORT_NOTICE = "SHORT_NOTICE"
RETROSPECTIVE = "RETROSPECTIVE"
NOTICE_CLASSES = (NORMAL, SHORT_NOTICE, RETROSPECTIVE)

REGULAR = "REGULAR"
HR = "HR"
ADMIN = "ADMIN"
BOSS = "BOSS"
CATEGORIES = (REGULAR, HR, ADMIN, BOSS)

# the review permission that goes with each applicant category (codenames, app label `leave`)
REVIEW_PERMISSION = {
    REGULAR: "review_leave_request",
    HR: "review_hr_leave_request",
    ADMIN: "review_admin_boss_leave_request",
    BOSS: "review_admin_boss_leave_request",
}

# the day classes that may carry leave (G9 / U9); everything else is refused outright
ELIGIBLE_KINDS = (policy.WORKING_DAY, policy.SPECIAL_WORKING_DAY)

# --- events ---------------------------------------------------------------------------------

EVENT_SUBMITTED = "SUBMITTED"
EVENT_WITHDRAWN = "WITHDRAWN"
EVENT_APPROVED = "APPROVED"
EVENT_REJECTED = "REJECTED"
EVENT_PARTIALLY_REVOKED = "PARTIALLY_REVOKED"
EVENT_REVOKED = "REVOKED"
EVENT_DAY_TAKEN = "DAY_TAKEN"
EVENT_COMPLETED = "COMPLETED"
EVENT_ESCALATED = "ESCALATED"
EVENT_ESCALATION_RESOLVED = "ESCALATION_RESOLVED"
EVENT_REMINDER = "REMINDER_SENT"
EVENT_CATEGORY_MISMATCH = "CATEGORY_MISMATCH_FLAGGED"
EVENT_LEAVING_FLAG = "LEAVING_DATE_FLAGGED"
EVENT_TYPES = (
    EVENT_SUBMITTED,
    EVENT_WITHDRAWN,
    EVENT_APPROVED,
    EVENT_REJECTED,
    EVENT_PARTIALLY_REVOKED,
    EVENT_REVOKED,
    EVENT_DAY_TAKEN,
    EVENT_COMPLETED,
    EVENT_ESCALATED,
    EVENT_ESCALATION_RESOLVED,
    EVENT_REMINDER,
    EVENT_CATEGORY_MISMATCH,
    EVENT_LEAVING_FLAG,
)

# --- reminder calendar ------------------------------------------------------------------------

ALL_DAYS = "ALL_DAYS"
WORKING_DAYS = "WORKING_DAYS"
REMINDER_MODES = (ALL_DAYS, WORKING_DAYS)
REMINDER_TIME = time(10, 0)  # 10:00 IST, every day the mode allows

# the entry types / source this module speaks to in the Phase 3 ledger
SOURCE_TYPE = "leave_request"


class RequestRuleError(Exception):
    """A rule refusal. `field` and `code` are stable (the service turns them into a 4xx)."""

    def __init__(self, field: str, message: str, code: str = "leave_request_rule"):
        super().__init__(message)
        self.field, self.message, self.code = field, message, code


# --- dates and slots ------------------------------------------------------------------------


def ist_date(moment: datetime) -> date:
    """The IST calendar date of an aware moment."""
    return to_ist(moment).date()


def day_ended(leave_date: date, now: datetime) -> bool:
    """Leave is deemed taken at the END of its IST calendar day: true once today (IST) is later."""
    return leave_date < ist_date(now)


def slot_days(slot: str) -> Decimal:
    if slot not in SLOT_DAYS:
        raise RequestRuleError("days", "A day is FULL, FIRST_HALF or SECOND_HALF.", "leave_slot")
    return SLOT_DAYS[slot]


def slots_conflict(slot_a: str, slot_b: str) -> bool:
    """FULL conflicts with every slot; a half conflicts with the same half only."""
    return bool(SLOT_MASK[slot_a] & SLOT_MASK[slot_b])


def normalise_days(items) -> list[tuple[date, str]]:
    """The requested (date, slot) pairs, sorted. Refuses an empty list, a wrong slot, an
    over-long list and any two entries that overlap (a FULL day and either half; the same half)."""
    pairs = []
    for item in items or []:
        day, slot = item
        if not isinstance(day, date) or isinstance(day, datetime):
            raise RequestRuleError("days", "Each day needs a calendar date.", "leave_date")
        slot_days(slot)
        pairs.append((day, slot))
    if not pairs:
        raise RequestRuleError("days", "Choose at least one day.", "leave_no_days")
    if len(pairs) > MAX_DAYS_PER_REQUEST:
        raise RequestRuleError(
            "days", f"A request holds at most {MAX_DAYS_PER_REQUEST} days.", "leave_too_many_days"
        )
    pairs.sort()
    for index, (day, slot) in enumerate(pairs):
        for other_day, other_slot in pairs[index + 1 :]:
            if other_day != day:
                break
            if slots_conflict(slot, other_slot):
                raise RequestRuleError(
                    "days",
                    f"{day.isoformat()} is listed twice or a full day overlaps a half day.",
                    "leave_days_overlap",
                )
    return pairs


def bucket_of(config, day: date) -> tuple[date, date]:
    """The leave-year bucket (first, last day) of the leave year that contains the ACTUAL date."""
    return lg.bucket_for_leave_date(config, day)


# --- eligibility and cost -------------------------------------------------------------------


def check_eligible_kind(day: date, kind: str) -> None:
    """Weekly offs, public holidays and non-working Saturdays accept no leave (backend rule)."""
    if kind not in ELIGIBLE_KINDS:
        raise RequestRuleError(
            "days",
            f"{day.isoformat()} is not a working day ({kind.replace('_', ' ').lower()}); "
            "leave cannot be requested for it.",
            "leave_date_not_eligible",
        )


def charged_days(*, generates_balance: bool, kind: str, special_setting: str, days: Decimal):
    """The paid-balance days one request day reserves: nothing for leave without pay, the whole
    amount on a normal working day and, on a special working day, what the policy says."""
    if not generates_balance:
        return Decimal("0.00")
    if kind == policy.WORKING_DAY:
        return Decimal(days)
    if kind == policy.SPECIAL_WORKING_DAY:
        if special_setting not in (policy.CHARGED, policy.NOT_CHARGED):
            raise RequestRuleError(
                "days", "The special-working-day setting is not configured.", "leave_policy_gap"
            )
        return Decimal(days) if special_setting == policy.CHARGED else Decimal("0.00")
    raise RequestRuleError("days", "This day cannot carry leave.", "leave_date_not_eligible")


# --- employment dates ----------------------------------------------------------------------


def employment_problem(days, date_of_joining):
    """(field message, code) when a requested date lies before the joining date; else None."""
    for day in days:
        if date_of_joining is not None and day < date_of_joining:
            return (f"{day.isoformat()} is before the joining date.", "leave_before_joining")
    return None


def submission_after_leaving(today: date, date_of_leaving) -> bool:
    """U10: a NEW submission is blocked once today (IST) is after the official, inclusive leaving
    date. Before that, the requested dates MAY lie after it: such a request is flagged and can
    never be approved (G4); the employee withdraws it and submits a valid one."""
    return date_of_leaving is not None and today > date_of_leaving


def beyond_leaving_date(days, date_of_leaving) -> bool:
    """True when ANY requested date is after the official, inclusive leaving date (G4)."""
    return date_of_leaving is not None and any(d > date_of_leaving for d in days)


# --- notice classification (G5) -------------------------------------------------------------


def classify_notice(today: date, days, notice_days, emergency_window_days) -> str:
    """NORMAL, SHORT_NOTICE or RETROSPECTIVE. Each past date is checked on its OWN against the
    emergency window; one date outside it blocks the whole request. Today is not a past date.
    If any valid past date exists the request is RETROSPECTIVE, otherwise the EARLIEST date and
    the notice period decide between NORMAL and SHORT_NOTICE."""
    if notice_days is None or emergency_window_days is None:
        raise RequestRuleError(
            "leave_type", "The notice settings are not configured.", "leave_policy_gap"
        )
    dates = sorted(set(days))
    past = [d for d in dates if d < today]
    for day in past:
        if (today - day).days > emergency_window_days:
            raise RequestRuleError(
                "days",
                f"{day.isoformat()} is more than {emergency_window_days} day(s) in the past; "
                "a request for it can no longer be submitted.",
                "leave_outside_emergency_window",
            )
    if past:
        return RETROSPECTIVE
    return NORMAL if (dates[0] - today).days >= notice_days else SHORT_NOTICE


def reason_needed(notice_class: str) -> bool:
    return notice_class in (SHORT_NOTICE, RETROSPECTIVE)


# --- applicant category and reviewer independence -----------------------------------------


def category_of(*, is_boss: bool, is_admin: bool, hr_group: bool, hr_department: bool):
    """(category, flags). Precedence Boss > Admin > HR > Regular. HR when EITHER the department
    code is HR OR the explicit HR role is held: where the two sources disagree the stricter HR
    classification applies and the mismatch is flagged for administrative review."""
    flags = []
    if is_boss:
        return BOSS, flags
    if is_admin:
        if hr_department:
            flags.append("admin_in_hr_department")
        return ADMIN, flags
    if hr_group or hr_department:
        if hr_group != hr_department:
            flags.append("hr_source_mismatch")
        return HR, flags
    return REGULAR, flags


def reviewer_problem(
    *,
    applicant_category: str,
    applicant_user_id,
    reviewer_user_id,
    reviewer_category: str,
    holds_permission: bool,
    reviewer_active: bool,
):
    """Why this person may NOT review the request, or None when eligible. Independence first:
    nobody reviews their own request."""
    if reviewer_user_id is None or not reviewer_active:
        return "inactive"
    if applicant_user_id is not None and reviewer_user_id == applicant_user_id:
        return "self"
    if not holds_permission:
        return "no_permission"
    if applicant_category in (HR, ADMIN) and reviewer_category not in (ADMIN, BOSS):
        return "wrong_category"
    if applicant_category == BOSS and reviewer_category != ADMIN:
        return "wrong_category"  # another Boss never reviews a Boss
    return None


def stricter(a: str, b: str) -> str:
    """The higher-authority applicant category (so a role change after submission cannot lower
    the review the request needs)."""
    return a if CATEGORIES.index(a) >= CATEGORIES.index(b) else b


# --- state ---------------------------------------------------------------------------------


def request_transition_allowed(current: str, new: str) -> bool:
    return new in REQUEST_TRANSITIONS.get(current, ())


def day_transition_allowed(current: str, new: str) -> bool:
    return new in DAY_TRANSITIONS.get(current, ())


def derive_status(day_statuses) -> str:
    """The status of an APPROVED-family request from its days. Still waiting (RESERVED) days keep
    it open: APPROVED, or PARTIALLY_REVOKED once any day was released. With none waiting: all
    taken is COMPLETED, all released REVOKED, a mix PARTIALLY_REVOKED."""
    live = [s for s in day_statuses if s in (RESERVED, TAKEN, RELEASED)]
    if not live:
        raise RequestRuleError("status", "The request has no approved days.", "leave_state")
    released = RELEASED in live
    if RESERVED in live:
        return PARTIALLY_REVOKED if released else APPROVED
    if all(s == TAKEN for s in live):
        return COMPLETED
    if all(s == RELEASED for s in live):
        return REVOKED
    return PARTIALLY_REVOKED


def revocable(day_status: str, leave_date: date, now: datetime) -> bool:
    """Only a still-RESERVED day whose IST day has not ended can be revoked."""
    return day_status == RESERVED and not day_ended(leave_date, now)


# --- keys and reminders -------------------------------------------------------------------


def ledger_key(request_id, day_id, action: str) -> str:
    """The ledger idempotency key of one request day, e.g. `leave_request:7:reserve:day9`."""
    return lg.idempotency_key(SOURCE_TYPE, request_id, action, f"day{day_id}")


def reminder_key(request_id, on: date, user_id) -> str:
    return f"leave-reminder:{request_id}:{on.isoformat()}:{user_id}"


def event_key_reminder(on: date) -> str:
    return f"reminder:{on.isoformat()}"


def reminder_due(now: datetime, mode: str, is_working_day: bool) -> bool:
    """A pending-request reminder goes out at or after 10:00 IST on a day the configured reminder
    calendar allows (every calendar day, or working days only). The immediate submission notice
    is not governed by this."""
    if mode not in REMINDER_MODES:
        return False
    moment = to_ist(now)
    if moment.time() < REMINDER_TIME:
        return False
    return mode == ALL_DAYS or is_working_day


def ist_window(on: date) -> tuple[date, date]:
    """(date, next date): an IST day as a half-open pair, for readable range queries."""
    return on, on + timedelta(days=1)


@dataclass(frozen=True)
class DayPlan:
    """One requested date after validation, before it is saved."""

    leave_date: date
    slot: str
    days: Decimal
    kind: str
    charge: Decimal
    year_start: date
    year_end: date
