"""The single calendar service. Every working-day question in the system comes here.

Company Calendar rules (final, Dec 2026): Monday-Friday working; Sunday off; configured holidays
off; configured special working days on (an explicit CalendarDay always wins over the weekly
pattern). Saturdays follow the month's own Saturday count:

    4 Saturdays in the month:  1st working, 2nd OFF, 3rd working, 4th OFF
    5 Saturdays in the month:  1st working, 2nd working, 3rd OFF, 4th working, 5th OFF

The old stored list `saturday_working_occurrences` is kept only for history and is IGNORED here,
so it can never override the dynamic rule. Holidays and special working days are edited by HR only.
"""

import calendar as _pycalendar
from datetime import date, timedelta

from django.db import transaction

from apps.audit.services import record
from apps.core.errors import ConflictError, FieldValidationError

from .models import BusinessCalendar, CalendarDay, DayKind

COMPANY = "COMPANY"
SATURDAY = 5
SEARCH_LIMIT_DAYS = 60  # misconfiguration guard (v4): never search forever


class CalendarError(ConflictError):
    """The calendar is misconfigured (e.g. no working day within the search limit).

    Round 3: an application error (409, code ``calendar_misconfigured``) instead of a bare
    Exception, so an API call that needs working time (e.g. R10 on the RM dashboard or a KRA
    calculation) answers with a clear message rather than a server error. Callers that catch
    CalendarError (the generator) or Exception (scheduled jobs) behave exactly as before."""

    code = "calendar_misconfigured"
    message = "The company calendar is not configured for this calculation."


class ResolvePolicy:
    SKIP = "SKIP"
    NEXT_WORKING_DAY = "NEXT_WORKING_DAY"
    PREVIOUS_WORKING_DAY = "PREVIOUS_WORKING_DAY"
    CHOICES = [
        (SKIP, "Skip the occurrence"),
        (NEXT_WORKING_DAY, "Move to the next working day"),
        (PREVIOUS_WORKING_DAY, "Move to the previous working day"),
    ]


def company_calendar() -> BusinessCalendar:
    return BusinessCalendar.objects.get(code=COMPANY)


def occurrence_in_month(day: date) -> int:
    """1st..5th occurrence of that weekday in its month (days 1-7 = 1st, 8-14 = 2nd, ...)."""
    return (day.day - 1) // 7 + 1


# Working Saturdays (1st..5th occurrence) by how many Saturdays the month has.
SATURDAY_PATTERN = {4: (1, 3), 5: (1, 2, 4)}
SATURDAY_RULE_TEXT = (
    "Month with 4 Saturdays: 1st and 3rd work, 2nd and 4th are off. "
    "Month with 5 Saturdays: 1st, 2nd and 4th work, 3rd and 5th are off."
)


def saturdays_in_month(year: int, month: int) -> int:
    """How many Saturdays the month has (always 4 or 5)."""
    first_weekday, days = _pycalendar.monthrange(year, month)  # Monday = 0
    first_saturday = 1 + (SATURDAY - first_weekday) % 7
    return 1 + (days - first_saturday) // 7


def saturday_is_working(day: date) -> bool:
    """The dynamic Saturday rule for one Saturday. Pure: no database, no calendar row."""
    return occurrence_in_month(day) in SATURDAY_PATTERN[saturdays_in_month(day.year, day.month)]


def base_is_working(day: date, calendar: BusinessCalendar) -> bool:
    """The weekly pattern alone (no holiday / special-day exception)."""
    if day.weekday() in calendar.weekly_off_weekdays:
        return False
    if day.weekday() == SATURDAY:
        return saturday_is_working(day)
    return True


def is_working_day(day: date, calendar: BusinessCalendar | None = None) -> bool:
    calendar = calendar or company_calendar()
    entry = CalendarDay.objects.filter(calendar=calendar, date=day).first()
    if entry is not None:
        return entry.kind == DayKind.SPECIAL_WORKING_DAY
    return base_is_working(day, calendar)


def _step(day: date, direction: int, calendar) -> date:
    for offset in range(1, SEARCH_LIMIT_DAYS + 1):
        candidate = day + timedelta(days=direction * offset)
        if is_working_day(candidate, calendar):
            return candidate
    raise CalendarError(f"No working day within {SEARCH_LIMIT_DAYS} days of {day}.")


def next_working_day(day: date, calendar: BusinessCalendar | None = None) -> date:
    return _step(day, 1, calendar or company_calendar())


def previous_working_day(day: date, calendar: BusinessCalendar | None = None) -> date:
    return _step(day, -1, calendar or company_calendar())


def resolve_scheduled_date(target: date, policy: str, calendar=None) -> date | None:
    """The business date an occurrence planned for `target` really falls on (None = skipped)."""
    calendar = calendar or company_calendar()
    if is_working_day(target, calendar):
        return target
    if policy == ResolvePolicy.NEXT_WORKING_DAY:
        return next_working_day(target, calendar)
    if policy == ResolvePolicy.PREVIOUS_WORKING_DAY:
        return previous_working_day(target, calendar)
    return None


def working_days(start: date, end: date, calendar=None) -> list[date]:
    calendar = calendar or company_calendar()
    if end < start or (end - start).days > 366:
        raise FieldValidationError(fields={"to": ["Use a range of at most one year."]})
    return [
        start + timedelta(days=i)
        for i in range((end - start).days + 1)
        if is_working_day(start + timedelta(days=i), calendar)
    ]


# --- Working hours (approved D-13) -------------------------------------------------------------


def working_window(calendar=None):
    """(work_start, work_end) of the calendar, or None when no window is configured."""
    calendar = calendar or company_calendar()
    if calendar.work_start is None or calendar.work_end is None:
        return None
    if calendar.work_end <= calendar.work_start:
        raise CalendarError("The working window must end after it starts.")
    return calendar.work_start, calendar.work_end


def _day_windows(start, end, calendar):
    """[(window_start, window_end)] of every working day overlapping [start, end) (IST)."""
    from apps.core.timeutils import ist_datetime, to_ist

    window = working_window(calendar)
    if window is None:
        raise CalendarError("No working window is configured for the company calendar.")
    day = to_ist(start).date()
    last = to_ist(end).date()
    if (last - day).days > 400:
        raise CalendarError("Working-time spans are limited to about a year.")
    while day <= last:
        if is_working_day(day, calendar):
            yield ist_datetime(day, window[0]), ist_datetime(day, window[1])
        day += timedelta(days=1)


def working_seconds_between(start, end, calendar=None) -> int:
    """Seconds of working time (working days, inside the working window) in [start, end).
    Nights, off days and holidays count nothing. 0 when end <= start."""
    calendar = calendar or company_calendar()
    if end <= start:
        return 0
    total = 0
    for a, b in _day_windows(start, end, calendar):
        lo, hi = max(a, start), min(b, end)
        if hi > lo:
            total += int((hi - lo).total_seconds())
    return total


def add_working_seconds(start, seconds: int, calendar=None):
    """The instant `seconds` of working time after `start`. A start outside the window begins at
    the next window opening (an RM is never charged for the night). The answer is always inside
    a window, or exactly at a window's end."""
    from apps.core.timeutils import ist_datetime, to_ist

    calendar = calendar or company_calendar()
    window = working_window(calendar)
    if window is None:
        raise CalendarError("No working window is configured for the company calendar.")
    remaining = max(0, int(seconds))
    day = to_ist(start).date()
    for _ in range(SEARCH_LIMIT_DAYS * 7):
        if is_working_day(day, calendar):
            a, b = ist_datetime(day, window[0]), ist_datetime(day, window[1])
            lo = max(a, start)
            if lo < b:
                available = int((b - lo).total_seconds())
                if remaining <= available:
                    return lo + timedelta(seconds=remaining)
                remaining -= available
        day += timedelta(days=1)
    raise CalendarError("No working time found within the search limit.")


# --- HR configuration (audited) ---------------------------------------------------------------


class CalendarPeriodFinalized(ConflictError):
    """The date falls in a month whose performance is FINALIZED: changing the working days of that
    month would silently change finalized scores (working-day targets), so it is refused."""

    code = "calendar_period_finalized"
    message = "This date is in a finalized performance month and cannot be changed."


def _day_snapshot(entry: CalendarDay) -> dict:
    return {"date": entry.date.isoformat(), "kind": entry.kind, "name": entry.name}


def _assert_not_finalized(day: date) -> None:
    from apps.performance.models import MonthlyPerformance, PerformanceStatus

    if MonthlyPerformance.objects.filter(
        year=day.year, month=day.month, status=PerformanceStatus.FINALIZED
    ).exists():
        raise CalendarPeriodFinalized(
            f"{day:%B %Y} performance is finalized, so {day:%d %b %Y} cannot be changed. "
            "Ask for the month to be reopened first."
        )


def _clean(name, kind):
    name = (name or "").strip()
    if not name:
        raise FieldValidationError(fields={"name": ["This field is required."]})
    if kind not in DayKind.values:
        raise FieldValidationError(fields={"kind": ["Choose HOLIDAY or SPECIAL_WORKING_DAY."]})
    return name


def _exists_error(entry: CalendarDay) -> ConflictError:
    return ConflictError(
        f"{entry.date:%d %b %Y} is already configured as {entry.get_kind_display().lower()} "
        f"'{entry.name}'. A date can be only one of them: edit that entry instead.",
        code="calendar_day_exists",
    )


def _reschedule(actor, dates) -> dict:
    """Future unstarted recurring tasks on the changed dates are re-evaluated (see
    apps.recurring.reschedule). Runs in the calendar change's own transaction."""
    from apps.recurring import reschedule

    return reschedule.apply_calendar_change(actor=actor, dates=sorted(set(dates)))


def add_day(*, actor, day: date, kind: str, name: str) -> CalendarDay:
    calendar = company_calendar()
    name = _clean(name, kind)
    with transaction.atomic():
        # Serialises concurrent edits of the calendar row; the unique constraint is the last guard.
        BusinessCalendar.objects.select_for_update().get(pk=calendar.pk)
        existing = CalendarDay.objects.filter(calendar=calendar, date=day).first()
        if existing is not None:
            raise _exists_error(existing)
        _assert_not_finalized(day)
        entry = CalendarDay.objects.create(calendar=calendar, date=day, kind=kind, name=name)
        record(
            action="calendar.day_added",
            entity_type="calendar_day",
            entity_id=entry.pk,
            actor=actor,
            new=_day_snapshot(entry),
            extra={"calendar": calendar.code},
        )
        entry.reschedule = _reschedule(actor, [day])
    return entry


def update_day(
    *,
    actor,
    entry: CalendarDay,
    day: date | None = None,
    kind: str | None = None,
    name: str | None = None,
) -> CalendarDay:
    """Edit a holiday / special working day: its name, kind or date. Old and new values are
    audited."""
    with transaction.atomic():
        BusinessCalendar.objects.select_for_update().get(pk=entry.calendar_id)
        entry = CalendarDay.objects.select_for_update().get(pk=entry.pk)
        old = _day_snapshot(entry)
        new_day = day or entry.date
        new_kind = kind or entry.kind
        new_name = _clean(entry.name if name is None else name, new_kind)
        if (new_day, new_kind, new_name) == (entry.date, entry.kind, entry.name):
            entry.reschedule = {"moved": 0, "suppressed": 0, "restored": 0}
            return entry
        clash = (
            CalendarDay.objects.filter(calendar_id=entry.calendar_id, date=new_day)
            .exclude(pk=entry.pk)
            .first()
        )
        if clash is not None:
            raise _exists_error(clash)
        _assert_not_finalized(entry.date)
        _assert_not_finalized(new_day)
        entry.date, entry.kind, entry.name = new_day, new_kind, new_name
        entry.save(update_fields=["date", "kind", "name"])
        record(
            action="calendar.day_updated",
            entity_type="calendar_day",
            entity_id=entry.pk,
            actor=actor,
            old=old,
            new=_day_snapshot(entry),
            extra={"calendar": entry.calendar.code},
        )
        entry.reschedule = _reschedule(actor, [date.fromisoformat(old["date"]), new_day])
    return entry


def remove_day(*, actor, entry: CalendarDay) -> dict:
    """Configuration row, not business history: removed physically, the audit keeps it."""
    with transaction.atomic():
        BusinessCalendar.objects.select_for_update().get(pk=entry.calendar_id)
        entry = CalendarDay.objects.select_for_update().get(pk=entry.pk)
        _assert_not_finalized(entry.date)
        day = entry.date
        record(
            action="calendar.day_removed",
            entity_type="calendar_day",
            entity_id=entry.pk,
            actor=actor,
            old=_day_snapshot(entry),
            extra={"calendar": entry.calendar.code},
        )
        entry.delete()
        return _reschedule(actor, [day])


# --- Month read model (HR calendar screen) ------------------------------------------------------


def month_view(year: int, month: int, today: date | None = None) -> dict:
    """Every date of the month with its status, plus the counts and the next holidays. One query for
    the month's exceptions; the weekly pattern is computed, not read."""
    if not (1 <= month <= 12 and 1990 <= year <= 2100):
        raise FieldValidationError(fields={"month": ["Use a real year and month."]})
    calendar = company_calendar()
    first = date(year, month, 1)
    last = date(year, month, _pycalendar.monthrange(year, month)[1])
    exceptions = {
        e.date: e for e in CalendarDay.objects.filter(calendar=calendar, date__range=(first, last))
    }
    n_sat = saturdays_in_month(year, month)
    days, counts = [], {"working": 0, "holidays": 0, "special_working_days": 0, "weekly_off": 0}
    d = first
    while d <= last:
        entry = exceptions.get(d)
        base = base_is_working(d, calendar)
        if entry is not None:
            working = entry.kind == DayKind.SPECIAL_WORKING_DAY
            status = "HOLIDAY" if entry.kind == DayKind.HOLIDAY else "SPECIAL_WORKING_DAY"
        else:
            working = base
            status = "WORKING" if base else "WEEKLY_OFF"
        counts["working"] += working
        counts["holidays"] += status == "HOLIDAY"
        counts["special_working_days"] += status == "SPECIAL_WORKING_DAY"
        counts["weekly_off"] += status == "WEEKLY_OFF"
        days.append(
            {
                "date": d,
                "weekday": d.weekday(),
                "working": working,
                "status": status,
                "base_working": base,
                "entry_id": entry.pk if entry else None,
                "name": entry.name if entry else "",
                "kind": entry.kind if entry else None,
                "saturday_occurrence": occurrence_in_month(d) if d.weekday() == SATURDAY else None,
            }
        )
        d += timedelta(days=1)
    today = today or date.today()
    upcoming = [
        {"id": e.pk, "date": e.date, "name": e.name, "kind": e.kind}
        for e in CalendarDay.objects.filter(calendar=calendar, date__gte=today).order_by("date")[:8]
    ]
    return {
        "year": year,
        "month": month,
        "saturdays_in_month": n_sat,
        "saturday_rule": SATURDAY_RULE_TEXT,
        "counts": counts,
        "days": days,
        "upcoming": upcoming,
    }
