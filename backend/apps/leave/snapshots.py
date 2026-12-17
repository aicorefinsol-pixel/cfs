"""Pure working-day snapshot computation (no database).

This is the KRA side of the two separate calculations: the business calendar decides which dates
are working dates, exclusions and approved leave reduce the ELIGIBLE working days. A weekend that a
leave type charges against a balance (policy.chargeable_dates) does not become a KRA working day
here, and the reverse.

Future KRA direction kept as data, not applied (Phase 1 changes no KRA code): an approved full-day
leave reduces the eligible working days by 1, each approved half-day by 0.5, and only dates that
are counted working dates can be reduced. Thresholds such as the R08 / R11 minimum of 10 eligible
days belong to the later KRA integration and are NOT applied here.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from .policy import (
    NON_WORKING_SATURDAY,
    PUBLIC_HOLIDAY,
    SPECIAL_WORKING_DAY,
    WEEKLY_OFF,
    WORKING_DAY,
    digest_of,
)

CALENDAR_SCHEMA = "cfs.leave.calendar/1"
WORKING_DAY_SCHEMA = "cfs.leave.working_days/1"
SATURDAY = 5
HOLIDAY = "HOLIDAY"
SPECIAL = "SPECIAL_WORKING_DAY"
FULL = "FULL"
HALF = "HALF"
FIRST_HALF = "FIRST_HALF"
SECOND_HALF = "SECOND_HALF"
SLOTS = (FIRST_HALF, SECOND_HALF)
MAX_PERIOD_DAYS = 400


class SnapshotError(ValueError):
    """A snapshot input is invalid; `field` names the input."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field
        self.message = message


@dataclass(frozen=True)
class CalendarFacts:
    """The live business calendar reduced to plain values, so everything below is deterministic."""

    code: str
    weekly_off: frozenset
    saturday_working: frozenset
    exceptions: tuple  # ((date, kind, name), ...) kind HOLIDAY / SPECIAL_WORKING_DAY
    # Dec 2026: the live Company Calendar uses the dynamic Saturday rule (4 Saturdays: 1st and 3rd
    # work; 5 Saturdays: 1st, 2nd and 4th work). False keeps the legacy fixed-occurrence list, which
    # old stored snapshots and the pure policy tests were built on.
    dynamic_saturday: bool = False

    def exception_map(self) -> dict:
        return {day: (kind, name) for day, kind, name in self.exceptions}

    def classify(self, day: date) -> str:
        entry = self.exception_map().get(day)
        if entry is not None:
            return PUBLIC_HOLIDAY if entry[0] == HOLIDAY else SPECIAL_WORKING_DAY
        if day.weekday() in self.weekly_off:
            return WEEKLY_OFF
        if day.weekday() == SATURDAY:
            if self.dynamic_saturday:
                from apps.calendars.services import saturday_is_working

                if not saturday_is_working(day):
                    return NON_WORKING_SATURDAY
            else:
                occurrence = (day.day - 1) // 7 + 1
                if occurrence not in self.saturday_working:
                    return NON_WORKING_SATURDAY
        return WORKING_DAY

    def is_working_day(self, day: date) -> bool:
        """Same rule as calendars.services.is_working_day: a special working day wins, a holiday
        and every weekly-off / non-working Saturday is off."""
        return self.classify(day) in (WORKING_DAY, SPECIAL_WORKING_DAY)

    def working_dates(self, start: date, end: date) -> list[date]:
        _check_period(start, end)
        return [
            start + timedelta(days=i)
            for i in range((end - start).days + 1)
            if self.is_working_day(start + timedelta(days=i))
        ]


def _check_period(start: date, end: date) -> None:
    if end < start:
        raise SnapshotError("period_end", "The period ends before it starts.")
    if (end - start).days + 1 > MAX_PERIOD_DAYS:
        raise SnapshotError("period_end", f"A period is at most {MAX_PERIOD_DAYS} days.")


def calendar_payload(facts: CalendarFacts, start: date, end: date) -> dict:
    """The calendar facts of one period, with their digest. Deterministic: same facts, same
    digest, whatever the order they were read in."""
    _check_period(start, end)
    exceptions = [
        {"date": day.isoformat(), "kind": kind, "name": name}
        for day, kind, name in sorted(facts.exceptions)
        if start <= day <= end
    ]
    body = {
        "schema": CALENDAR_SCHEMA,
        "calendar": facts.code,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "rules": {
            "weekly_off_weekdays": sorted(facts.weekly_off),
            "saturday_working_occurrences": sorted(facts.saturday_working),
            **({"saturday_rule": "DYNAMIC_V1"} if facts.dynamic_saturday else {}),
        },
        "exception_days": exceptions,
        "working_dates": [d.isoformat() for d in facts.working_dates(start, end)],
    }
    return {**body, "digest": digest_of(body)}


def calendar_digest_from_stored(row) -> str:
    """The digest a stored CalendarSnapshot row SHOULD have, recomputed from its own columns with
    the same canonical form calendar_payload used. A mismatch means the row or its digest was
    altered outside the application."""
    return digest_of(
        {
            "schema": CALENDAR_SCHEMA,
            "calendar": row.calendar_code,
            "period_start": row.period_start.isoformat(),
            "period_end": row.period_end.isoformat(),
            "rules": row.rules,
            "exception_days": row.exception_days,
            "working_dates": row.working_dates,
        }
    )


def working_day_digest_from_stored(row, calendar_digest: str) -> str:
    """The digest a stored WorkingDaySnapshot row SHOULD have (see calendar_digest_from_stored);
    `calendar_digest` is the stored digest of its calendar snapshot."""
    eligible = Decimal(row.eligible_working_days)
    return digest_of(
        {
            "schema": WORKING_DAY_SCHEMA,
            "employee": row.employee_id,
            "metric": row.metric_code,
            "period_start": row.period_start.isoformat(),
            "period_end": row.period_end.isoformat(),
            "calendar_digest": calendar_digest,
            "counted_dates": row.counted_dates,
            "excluded_dates": row.excluded_dates,
            "leave_adjustments": row.leave_adjustments,
            "eligible_working_days": format(eligible.normalize(), "f"),
        }
    )


class _Keep:
    """The marker for 'this category was not supplied: keep the original'. It is a different thing
    from None and from an empty list (an explicit request to clear the category)."""

    def __repr__(self):
        return "KEEP"

    def __bool__(self):
        return False


KEEP = _Keep()
CATEGORIES = ("exclusions", "full_day_leave", "half_day_leave")


def _stored_exclusions(previous) -> dict:
    return {date.fromisoformat(row["date"]): row["reason"] for row in previous.excluded_dates}


def _stored_rows(previous, kind: str) -> list:
    return [
        {**row, "date": date.fromisoformat(row["date"])}
        for row in previous.leave_adjustments
        if row["kind"] == kind
    ]


def _kind_rows(value, kind: str, name: str) -> list:
    if value is None or not isinstance(value, (list, tuple)):
        raise SnapshotError(
            name,
            "Give a list; an empty list clears this category and leaving "
            "it out keeps the original.",
        )
    rows = []
    for item in value:
        if not isinstance(item, dict) or item.get("kind") not in (None, kind):
            raise SnapshotError(name, f"Every item here is a {kind} leave adjustment.")
        rows.append({**item, "kind": kind})
    return rows


def correction_inputs(
    previous, *, exclusions=KEEP, full_day_leave=KEEP, half_day_leave=KEEP, leave_adjustments=KEEP
):
    """The exclusions and leave adjustments a CORRECTION recalculates from.

    A category that is not supplied (KEEP) keeps what the original snapshot stored; an explicitly
    supplied empty value clears that category; a supplied non-empty value replaces that category
    only. None is never accepted as 'omitted' or as 'empty' (it is refused). `leave_adjustments` is
    the combined form (both kinds at once) and cannot be mixed with the per-kind arguments.

    Returns (exclusions {date: reason}, adjustments [dict], status {category: preserved |
    replaced | cleared}); `previous` needs excluded_dates and leave_adjustments as stored."""
    given = {
        "exclusions": exclusions,
        "full_day_leave": full_day_leave,
        "half_day_leave": half_day_leave,
        "leave_adjustments": leave_adjustments,
    }
    for name, value in given.items():
        if value is None:
            raise SnapshotError(
                name,
                "None is not accepted: leave this out to keep the original, "
                "or give an empty value to clear the category.",
            )
    if leave_adjustments is not KEEP and (full_day_leave is not KEEP or half_day_leave is not KEEP):
        raise SnapshotError(
            "leave_adjustments",
            "Give either leave_adjustments (both kinds) or "
            "full_day_leave / half_day_leave, not both.",
        )
    status = {}
    if exclusions is KEEP:
        kept_exclusions, status["exclusions"] = _stored_exclusions(previous), "preserved"
    elif isinstance(exclusions, dict) or (isinstance(exclusions, (list, tuple)) and not exclusions):
        kept_exclusions = dict(exclusions)
        status["exclusions"] = "replaced" if kept_exclusions else "cleared"
    else:
        raise SnapshotError(
            "exclusions",
            "Give the exclusions as {date: reason}; an empty value "
            "clears them and leaving it out keeps the original.",
        )
    if leave_adjustments is not KEEP:
        if not isinstance(leave_adjustments, (list, tuple)):
            raise SnapshotError("leave_adjustments", "Give a list of adjustments.")
        rows = [dict(row) for row in leave_adjustments]
        full = [row for row in rows if row.get("kind") == FULL]
        half = [row for row in rows if row.get("kind") == HALF]
        other = [row for row in rows if row.get("kind") not in (FULL, HALF)]
        status["full_day_leave"] = "replaced" if full else "cleared"
        status["half_day_leave"] = "replaced" if half else "cleared"
        return kept_exclusions, full + half + other, status
    rows_by_kind = {}
    for name, kind, value in (
        ("full_day_leave", FULL, full_day_leave),
        ("half_day_leave", HALF, half_day_leave),
    ):
        if value is KEEP:
            rows_by_kind[kind], status[name] = _stored_rows(previous, kind), "preserved"
        else:
            rows_by_kind[kind] = _kind_rows(value, kind, name)
            status[name] = "replaced" if rows_by_kind[kind] else "cleared"
    return kept_exclusions, rows_by_kind[FULL] + rows_by_kind[HALF], status


def _adjustment_rows(leave_adjustments, counted: set) -> tuple[list, Decimal]:
    """Validate approved leave adjustments and return (normalised rows, total reduction)."""
    per_day = {}
    rows = []
    for raw in leave_adjustments or []:
        day, kind = raw.get("date"), raw.get("kind")
        if not isinstance(day, date):
            raise SnapshotError("leave_adjustments", "Each adjustment needs a date.")
        if day not in counted:
            raise SnapshotError(
                "leave_adjustments",
                f"{day.isoformat()} is not a counted working date; only eligible working dates "
                "are reduced.",
            )
        slot = raw.get("slot") or ""
        if kind == FULL:
            if slot:
                raise SnapshotError("leave_adjustments", "A full-day leave has no half-day slot.")
        elif kind == HALF:
            if slot not in SLOTS:
                raise SnapshotError(
                    "leave_adjustments", "A half-day leave is FIRST_HALF or SECOND_HALF."
                )
        else:
            raise SnapshotError("leave_adjustments", "An adjustment is FULL or HALF.")
        held = per_day.setdefault(day, [])
        if kind == FULL and held or kind == HALF and (FULL in held or slot in held):
            raise SnapshotError(
                "leave_adjustments", f"{day.isoformat()} already carries conflicting leave."
            )
        held.append(FULL if kind == FULL else slot)
        rows.append(
            {
                "date": day.isoformat(),
                "kind": kind,
                "slot": slot,
                "reference": str(raw.get("reference") or ""),
            }
        )
    total = sum((Decimal("1") if r["kind"] == FULL else Decimal("0.5") for r in rows), Decimal("0"))
    return sorted(rows, key=lambda r: (r["date"], r["slot"])), total


def working_day_payload(
    facts: CalendarFacts,
    start: date,
    end: date,
    *,
    exclusions=None,
    leave_adjustments=None,
    employee_id=None,
    metric_code: str = "",
) -> dict:
    """The exact dates counted for one employee and period.

    `exclusions` is {date: reason}: calendar working dates the caller removes (for example before
    joining), each with a non-blank reason. `leave_adjustments` is a list of
    {date, kind FULL|HALF, slot, reference} for approved leave; each date must be a counted
    working date. eligible_working_days = counted dates - 1 per full day - 0.5 per half-day."""
    working = facts.working_dates(start, end)
    working_set = set(working)
    excluded_rows = []
    for day, reason in sorted((exclusions or {}).items()):
        if day not in working_set:
            raise SnapshotError(
                "exclusions",
                f"{day.isoformat()} is not a calendar working date, so it cannot be excluded.",
            )
        if not str(reason or "").strip():
            raise SnapshotError("exclusions", f"Give the reason for excluding {day.isoformat()}.")
        excluded_rows.append({"date": day.isoformat(), "reason": str(reason).strip()})
    excluded_set = {date.fromisoformat(r["date"]) for r in excluded_rows}
    counted = [d for d in working if d not in excluded_set]
    adjustments, reduction = _adjustment_rows(leave_adjustments, set(counted))
    eligible = Decimal(len(counted)) - reduction
    body = {
        "schema": WORKING_DAY_SCHEMA,
        "employee": employee_id,
        "metric": metric_code,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "calendar_digest": calendar_payload(facts, start, end)["digest"],
        "counted_dates": [d.isoformat() for d in counted],
        "excluded_dates": excluded_rows,
        "leave_adjustments": adjustments,
        "eligible_working_days": format(eligible.normalize(), "f"),
    }
    return {**body, "eligible_working_days_value": eligible, "digest": digest_of(body)}
