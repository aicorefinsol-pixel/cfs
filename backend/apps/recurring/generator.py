"""Automatic generation of responsibility work (Phase 5).

Called every minute by Celery Beat (recurring.generate_recurring_tasks) and by the
`generate_recurring_tasks` management command. It is idempotent: the occurrence ledger row
(unique schedule + business date) is written in the same transaction as the task, so any number
of runs, retries or concurrent workers produce at most one occurrence and one task.

Approved recovery rules:
- Daily: if the run time has passed today and today's occurrence does not exist yet, it is
  generated now (a late run still creates it once; the SLA engine starts its clocks at the
  scheduled time, so a late run never gives a fresh window). Fully missed earlier working days are
  recorded as MISSED, not generated (bounded look-back).
- Monthly: a missed occurrence is still generated when the scheduler resumes, for its resolved
  business date (the 20th, moved to the next working day when needed).
- Weekly (Phase B): each selected weekday's date (moved by the non-working-day policy) is
  generated on time; when the scheduler was down it is still generated late within one weekly
  cycle (7 days); older ones are recorded as MISSED, never backfilled. Two weekdays that move to
  the same business date give ONE occurrence.
- Batch 2 (S-06/S-07): a monthly schedule has at most ONE occurrence per calendar month and a
  weekly schedule at most one per selected weekday in a week (an occurrence counts whatever its
  status, under whichever configuration or calendar it was made), so a day / weekday change or a
  holiday declared afterwards never adds a back-dated one to a period that already has one. A
  weekday added to a week that already has an occurrence is not back-generated for dates that
  were due before the change. A period with NO occurrence is still generated as described above
  (late after an outage, or on the new day when that day has already passed).
- Batch 3 (B3-1): an occurrence that fell due while the schedule or its responsibility was paused
  (inactive) is neither generated nor recorded (no task, no MISSED row, no warning). The paused
  periods are read from the append-only audit log (activation/deactivation events). Today is
  exempt: a same-day reactivation after the run time still generates today's task with its
  original timing. A paused one-off (ONCE) date gets one audit-only note
  (recurring.once_skipped_paused), written by the per-minute run only.
- Specific date (ONCE, Phase B): generated once, on its business date after the run time, or
  late when the scheduler was down; never again once processed.
- No responsible employee: SKIPPED, audited and reported; never given to a guessed employee.
  If a valid owner is set later the SAME day (same-day correction), today's SKIPPED occurrence
  is recovered on its existing ledger row; earlier days and other skip reasons are not.
Manager login plays no part in any of this.

Owner changes (locked rule D): when HR / Admin assigns an owner who starts today,
generate_today() runs this same generation at once for that responsibility, for TODAY only
(earlier dates stay with the per-minute run and its catch-up rules). Each occurrence resolves its
owner while holding the responsibility row lock that an owner change also takes, so a task is
never created for an owner who was replaced in the same instant.

Arrival facts (approved S5-S7): the recurring.task_generated audit entry of every generated task
also records its scheduled time, when it arrived, whether its resolution and acknowledgment clocks
were already overdue on arrival, and the task type's own trigger. Written once, in the same
transaction as the task; the audit log is append-only, so they never change afterwards.
"""

import logging
import re
from collections import Counter
from datetime import date, datetime, time, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.audit.services import record
from apps.calendars.services import CalendarError, is_working_day, resolve_scheduled_date
from apps.core.timeutils import ist_datetime, to_ist
from apps.notifications.services import notify_schedule_warning, notify_task_generated
from apps.sla import services as sla
from apps.tasks.services import create_scheduled_task

from .models import (
    Frequency,
    OccurrenceStatus,
    RecurringSchedule,
    Responsibility,
    ScheduleOccurrence,
)
from .services import NO_OWNER_REASON, current_owner_row, resolve_owner

logger = logging.getLogger(__name__)

SCHEDULER_EMAIL = "scheduler@cfs.system"
DAILY_LOOKBACK_DAYS = 31
MONTHLY_LOOKBACK_MONTHS = 12
WEEKLY_LOOKBACK_DAYS = 31  # Phase B: older weekly dates are neither generated nor recorded
WEEKLY_CATCH_UP_DAYS = 7  # Phase B (B-D3): generated late within one weekly cycle, else MISSED
WEEKLY_LOOKAHEAD_DAYS = 7  # Phase B: a later nominal date can move back to today (PREVIOUS)


def scheduler_user() -> User:
    return User.objects.get(email=SCHEDULER_EMAIL)


def _in_effect(schedule, day: date) -> bool:
    return schedule.effective_from <= day and (
        schedule.effective_to is None or day <= schedule.effective_to
    )


def _months_back(day: date, months: int) -> tuple[int, int]:
    index = day.year * 12 + (day.month - 1) - months
    return index // 12, index % 12 + 1


def due_occurrences(schedule, now: datetime) -> list[tuple[date, bool]]:
    """(business date, generate?) pairs not yet in the ledger and due by `now`.
    generate=False means: record as MISSED (a daily occurrence of an earlier day)."""
    if schedule.frequency == Frequency.WEEKLY:  # Phase B
        return _weekly_due(schedule, now)
    if schedule.frequency == Frequency.ONCE:  # Phase B
        return _once_due(schedule, now)
    local = to_ist(now)
    today = local.date()
    done = set(schedule.occurrences.values_list("occurrence_date", flat=True))
    due = []
    if schedule.frequency == Frequency.DAILY:
        start = max(schedule.effective_from, today - timedelta(days=DAILY_LOOKBACK_DAYS))
        paused = _paused_intervals(schedule, since=start, now=now)  # Batch 3 (B3-1)
        day = start
        while day <= today:
            if day not in done and _in_effect(schedule, day) and is_working_day(day):
                if _due_while_paused(paused, day, schedule.run_time, today):
                    pass  # paused: neither generated nor recorded as MISSED
                elif day < today:
                    due.append((day, False))
                elif local.time() >= schedule.run_time:
                    due.append((day, True))
            day += timedelta(days=1)
        return due
    # Batch 2 (S-06/S-07): one occurrence per calendar month. Each month's business date under the
    # CURRENT day_of_month (one month either side as well, so a date moved across a month boundary
    # by the non-working-day policy is attributed to the right month) ...
    first, last = _months_back(today, MONTHLY_LOOKBACK_MONTHS), (today.year, today.month)
    months = []
    year, month = _months_back(today, MONTHLY_LOOKBACK_MONTHS + 1)
    while (year, month) <= _months_back(today, -1):
        months.append((year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    resolved_for: dict[tuple[int, int], date | None] = {}
    for year, month in months:
        target = date(year, month, schedule.day_of_month)
        if not _in_effect(schedule, target):
            resolved_for[(year, month)] = None
        elif first <= (year, month) <= last:
            resolved_for[(year, month)] = resolve_scheduled_date(
                target, schedule.non_working_day_policy
            )
        else:  # a neighbouring month, used for attribution only: never fails the run
            resolved_for[(year, month)] = _resolve_or_none(target, schedule.non_working_day_policy)
    owner = {day: period for period, day in resolved_for.items() if day is not None}
    # ... and under every EARLIER day_of_month (from the audit trail), with lower precedence.
    history = _audited_changes(schedule, "day_of_month", since=date(*months[0], 1))
    for earlier in dict.fromkeys(old for _, old in history if old and old != schedule.day_of_month):
        for year, month in months:
            target = date(year, month, earlier)
            if _in_effect(schedule, target):
                day = _resolve_or_none(target, schedule.non_working_day_policy)
                if day is not None:
                    owner.setdefault(day, (year, month))
    # Any other ledger date (e.g. one the calendar has since made non-working) counts for its own
    # calendar month.
    covered = {owner.get(day, (day.year, day.month)) for day in done}
    # Dec 2026: an occurrence moved by a calendar change keeps its original date; that date's month
    # is the month it covers (a move across a month boundary must not suppress the next month's
    # own).
    for original in schedule.occurrences.filter(original_date__isnull=False).values_list(
        "original_date", flat=True
    ):
        covered.add((original.year, original.month))
    paused = _paused_intervals(schedule, since=date(*months[0], 1), now=now)  # Batch 3 (B3-1)
    for year, month in months:
        if not first <= (year, month) <= last:
            continue
        resolved = resolved_for[(year, month)]
        on_time = resolved is not None and (
            resolved < today or (resolved == today and local.time() >= schedule.run_time)
        )
        # A month that already has an occurrence never gets a second one; a month with none is
        # still generated, late if need be (scheduler-outage catch-up, as before).
        if resolved is not None and _due_while_paused(paused, resolved, schedule.run_time, today):
            continue  # Batch 3 (B3-1): fell due while paused; neither generated nor recorded
        if on_time and resolved not in done and (year, month) not in covered:
            due.append((resolved, True))
            covered.add((year, month))
    return due


def _audited_changes(schedule, field: str, since: date) -> list[tuple[datetime, object]]:
    """(when, previous value) of every change of `field` from `since` on, oldest first.
    update_schedule() writes one append-only schedule.updated audit row per change, with the
    previous values. Earlier changes cannot affect any date the generator still looks at."""
    rows = (
        AuditLog.objects.filter(
            entity_type="recurring_schedule",
            entity_id=str(schedule.pk),
            action="schedule.updated",
            old_value__has_key=field,
            occurred_at__gte=ist_datetime(since, time(0, 0)),
        )
        .order_by("occurred_at", "id")
        .values_list("occurred_at", "old_value")
    )
    return [(changed_at, old[field]) for changed_at, old in rows]


def _in_force(history, current, moment: datetime):
    """The value that was in force at `moment`: the previous value of the first change after it."""
    for changed_at, previous in history:
        if changed_at > moment:
            return previous
    return current


SCHEDULE_STATE_ACTIONS = (
    "schedule.created",
    "schedule.updated",
    "schedule.activated",
    "schedule.deactivated",
)
RESPONSIBILITY_STATE_ACTIONS = ("responsibility.activated", "responsibility.deactivated")
ONCE_PAUSED_ACTION = "recurring.once_skipped_paused"
ONCE_PAUSED_DETAIL = (
    "One-off occurrence not generated: it fell due while the schedule or its responsibility "
    "was paused."
)


def _state_events(entity_type: str, entity_id, actions, since: datetime):
    """(when, is_active) active/paused events of ONE entity, oldest first: the latest event
    before `since` (the state at the start of the window) plus every event from `since` on.
    Only append-only audit rows whose new_value carries is_active are used."""
    rows = AuditLog.objects.filter(
        entity_type=entity_type,
        entity_id=str(entity_id),
        action__in=actions,
        new_value__has_key="is_active",
    )
    before = (
        rows.filter(occurred_at__lt=since)
        .order_by("-occurred_at", "-id")
        .values_list("occurred_at", "new_value")
        .first()
    )
    after = (
        rows.filter(occurred_at__gte=since)
        .order_by("occurred_at", "id")
        .values_list("occurred_at", "new_value")
    )
    events = ([before] if before else []) + list(after)
    return [(when, bool(value["is_active"])) for when, value in events]


def _intervals(events, now: datetime) -> list[tuple[datetime, datetime]]:
    """Half-open [from, to) paused intervals from (when, is_active) events. Before the first
    event the entity counts as active (no evidence of a pause); a pause still open ends at now."""
    out, paused_from = [], None
    for when, active in events:
        if not active and paused_from is None:
            paused_from = when
        elif active and paused_from is not None:
            out.append((paused_from, when))
            paused_from = None
    if paused_from is not None:
        out.append((paused_from, max(now, paused_from)))
    return out


def _paused_intervals(schedule, since: date, now: datetime) -> list[tuple[datetime, datetime]]:
    """Batch 3 (B3-1): the periods during which the schedule OR its responsibility was inactive,
    from the audit trail (each entity read separately)."""
    moment = ist_datetime(since, time(0, 0))
    return _intervals(
        _state_events("recurring_schedule", schedule.pk, SCHEDULE_STATE_ACTIONS, moment), now
    ) + _intervals(
        _state_events(
            "responsibility", schedule.responsibility_id, RESPONSIBILITY_STATE_ACTIONS, moment
        ),
        now,
    )


def _covering_pause(intervals, day: date, run_time, today: date):
    """The paused interval covering a PAST date's due moment (date + run time, IST), or None.
    Today is never treated as paused (a same-day reactivation still generates today)."""
    if day >= today:
        return None
    moment = ist_datetime(day, run_time)
    for paused_from, paused_to in intervals:
        if paused_from <= moment < paused_to:
            return paused_from, paused_to
    return None


def _due_while_paused(intervals, day: date, run_time, today: date) -> bool:
    return _covering_pause(intervals, day, run_time, today) is not None


def _resolve_or_none(target: date, policy: str) -> date | None:
    """resolve_scheduled_date() for a date used only to attribute ledger rows to a period."""
    try:
        return resolve_scheduled_date(target, policy)
    except CalendarError:
        return None


def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _weekly_due(schedule, now: datetime) -> list[tuple[date, bool]]:
    """Phase B. Nominal dates are the selected weekdays inside the effective window (checked on
    the nominal date, as for monthly). Each moves by the non-working-day policy; dates already in
    the ledger are skipped; two nominal dates that resolve to the same business date count once.
    Due when the business date is today (after the run time) or earlier; generated if within one
    weekly cycle, otherwise recorded as MISSED."""
    local = to_ist(now)
    today = local.date()
    done = set(schedule.occurrences.values_list("occurrence_date", flat=True))
    weekdays = set(schedule.weekdays or [])
    # Batch 2 (S-06/S-07): a week holds at most one occurrence per selected weekday ("slot").
    # Slots under the CURRENT configuration, one week either side of the scanned window, keyed by
    # business date -> nominal date (two nominal dates resolving to one business date count once).
    slots: dict[date, date] = {}
    day = today - timedelta(days=WEEKLY_LOOKBACK_DAYS + 7)
    while day <= today + timedelta(days=WEEKLY_LOOKAHEAD_DAYS + 7):
        if day.weekday() in weekdays and _in_effect(schedule, day):
            resolved = _resolve_or_none(day, schedule.non_working_day_policy)
            if resolved is not None:
                slots.setdefault(resolved, day)
        day += timedelta(days=1)
    capacity = Counter(_week_start(nominal) for nominal in slots.values())
    # Slots under every EARLIER weekday choice (from the audit trail), for attribution.
    history = _audited_changes(
        schedule, "weekdays", since=today - timedelta(days=WEEKLY_LOOKBACK_DAYS + 14)
    )
    earlier_slots: dict[date, date] = {}
    for chosen in {frozenset(previous or []) for _, previous in history} - {frozenset(weekdays)}:
        day = today - timedelta(days=WEEKLY_LOOKBACK_DAYS + 7)
        while day <= today + timedelta(days=WEEKLY_LOOKAHEAD_DAYS + 7):
            if day.weekday() in chosen and _in_effect(schedule, day):
                resolved = _resolve_or_none(day, schedule.non_working_day_policy)
                if resolved is not None:
                    earlier_slots.setdefault(resolved, day)
            day += timedelta(days=1)
    # A ledger date counts for the week of the slot it belongs to (current choice first, then
    # earlier ones); any other date (e.g. one the calendar has since made non-working) counts for
    # its own week.
    used = Counter(_week_start(slots.get(day, earlier_slots.get(day, day))) for day in done)
    had_occurrence = set(used)  # weeks with an occurrence in the ledger before this run
    paused = _paused_intervals(  # Batch 3 (B3-1)
        schedule, since=today - timedelta(days=WEEKLY_LOOKBACK_DAYS), now=now
    )
    found: dict[date, bool] = {}
    day = today - timedelta(days=WEEKLY_LOOKBACK_DAYS)
    while day <= today + timedelta(days=WEEKLY_LOOKAHEAD_DAYS):
        if day.weekday() in weekdays and _in_effect(schedule, day):
            resolved = resolve_scheduled_date(day, schedule.non_working_day_policy)
            if (
                resolved is not None
                and resolved not in done
                and resolved not in found
                and not _due_while_paused(paused, resolved, schedule.run_time, today)
            ):
                if resolved < today or (resolved == today and local.time() >= schedule.run_time):
                    week = _week_start(day)
                    # Only while the week still has a free slot (a week whose occurrences already
                    # fill its selected weekdays gets no extra one). In a week that already has an
                    # occurrence, a weekday added later is not back-generated for a date that was
                    # due before it was selected; a week with none is caught up as before.
                    in_reach = (today - resolved).days <= WEEKLY_LOOKBACK_DAYS
                    selected = week not in had_occurrence or day.weekday() in set(
                        _in_force(
                            history, schedule.weekdays, ist_datetime(resolved, schedule.run_time)
                        )
                        or []
                    )
                    if in_reach and selected and used[week] < capacity[week]:
                        found[resolved] = (today - resolved).days < WEEKLY_CATCH_UP_DAYS
                        used[week] += 1
        day += timedelta(days=1)
    return sorted(found.items())


def _once_due(schedule, now: datetime) -> list[tuple[date, bool]]:
    """Phase B. Only the chosen date, moved by the non-working-day policy. Due from its business
    date and run time onward (late if the scheduler was down) and never again once the ledger
    holds any occurrence for this schedule. Batch 3 (B3-1): a past date that fell due while
    paused is never due. Pure: writes nothing (the audit note is _record_once_paused)."""
    if schedule.run_date is None or schedule.occurrences.exists():
        return []
    local = to_ist(now)
    today = local.date()
    resolved = resolve_scheduled_date(schedule.run_date, schedule.non_working_day_policy)
    if resolved is None:
        return []
    if resolved < today and _once_pause(schedule, resolved, now) is not None:
        return []
    if resolved < today or (resolved == today and local.time() >= schedule.run_time):
        return [(resolved, True)]
    return []


def _once_pause(schedule, resolved: date, now: datetime):
    """The paused interval covering a one-off's past due moment, or None. Pure."""
    today = to_ist(now).date()
    return _covering_pause(
        _paused_intervals(schedule, since=resolved, now=now), resolved, schedule.run_time, today
    )


def _once_note_exists(schedule, occurrence_date: date) -> bool:
    return AuditLog.objects.filter(
        action=ONCE_PAUSED_ACTION,
        entity_type="recurring_schedule",
        entity_id=str(schedule.pk),
        context__occurrence_date=occurrence_date.isoformat(),
    ).exists()


def _paused_once(schedule, now: datetime):
    """Batch 3 (B3-1, pure): the marker (occurrence_date, scheduled_at, paused_from, paused_to)
    of a one-off that fell due while paused and has no note yet; None otherwise (also once the
    note exists - the early exit). Called by the per-minute run only, never by generate_today."""
    if (
        schedule.frequency != Frequency.ONCE
        or schedule.run_date is None
        or schedule.occurrences.exists()
    ):
        return None
    today = to_ist(now).date()
    resolved = resolve_scheduled_date(schedule.run_date, schedule.non_working_day_policy)
    if resolved is None or resolved >= today or _once_note_exists(schedule, resolved):
        return None  # the note check first: one cheap lookup once the note exists
    pause = _once_pause(schedule, resolved, now)
    if pause is None:
        return None
    return resolved, ist_datetime(resolved, schedule.run_time), pause[0], pause[1]


def _record_once_paused(schedule, marker, scheduler) -> bool:
    """Write the one audit-only note for a paused one-off, under the schedule row lock (so
    concurrent runs write it once). No task, no ledger row, no notification. True if written."""
    occurrence_date, scheduled_at, paused_from, paused_to = marker
    with transaction.atomic():
        RecurringSchedule.objects.select_for_update().get(pk=schedule.pk)
        if _once_note_exists(schedule, occurrence_date):
            return False
        record(
            action=ONCE_PAUSED_ACTION,
            entity_type="recurring_schedule",
            entity_id=schedule.pk,
            actor=scheduler,
            new={
                "outcome": "NOT_GENERATED",
                "occurrence_date": occurrence_date.isoformat(),
                "reason": "PAUSED",
            },
            use_request_user=False,
            extra={
                "source": "scheduler",
                "schedule_id": schedule.pk,
                "responsibility_id": schedule.responsibility_id,
                "occurrence_date": occurrence_date.isoformat(),
                "scheduled_at": scheduled_at.isoformat(),
                "paused_from": to_ist(paused_from).isoformat(),
                "paused_to": to_ist(paused_to).isoformat(),
                "detail": ONCE_PAUSED_DETAIL,
            },
        )
    return True


def _audit(action, occurrence, actor, *, new, extra=None):
    record(
        action=action,
        entity_type="schedule_occurrence",
        entity_id=occurrence.pk,
        actor=actor,
        new=new,
        use_request_user=False,
        extra={
            "source": "scheduler",
            "schedule_id": occurrence.schedule_id,
            "responsibility_id": occurrence.schedule.responsibility_id,
            "occurrence_date": occurrence.occurrence_date.isoformat(),
            **(extra or {}),
        },
    )


def _claim(schedule, day: date, status: str, **fields) -> ScheduleOccurrence | None:
    """Insert the ledger row; None if another run already holds this occurrence."""
    try:
        with transaction.atomic():
            return ScheduleOccurrence.objects.create(
                schedule=schedule, occurrence_date=day, status=status, **fields
            )
    except IntegrityError:
        return None


def _record_missed(schedule, day: date, scheduler) -> str:
    detail = "The scheduler did not run on this business day; not generated (daily backlog rule)."
    if schedule.frequency == Frequency.WEEKLY:  # Phase B
        detail = (
            "The scheduler did not run on this business day; not generated (older than one "
            "weekly cycle)."
        )
    with transaction.atomic():
        occurrence = _claim(schedule, day, OccurrenceStatus.MISSED, detail=detail)
        if occurrence is None:
            return "existing"
        _audit(
            "recurring.occurrence_missed",
            occurrence,
            scheduler,
            new={"status": "MISSED"},
            extra={"detail": detail},
        )
        notify_schedule_warning(occurrence, detail)
    return "missed"


def _owner_locked(schedule, day: date):
    """resolve_owner() under the responsibility row lock (taken by assign_owner too)."""
    list(
        Responsibility.objects.select_for_update()
        .filter(pk=schedule.responsibility_id)
        .values_list("pk", flat=True)
    )
    return resolve_owner(schedule.responsibility, day)


def _generate(schedule, day: date, now: datetime, scheduler) -> str:
    scheduled_at = ist_datetime(day, schedule.run_time)
    delay_seconds = max(0, int((now - scheduled_at).total_seconds()))
    with transaction.atomic():
        owner, reason = _owner_locked(schedule, day)
        if owner is None:
            occurrence = _claim(schedule, day, OccurrenceStatus.SKIPPED, detail=reason)
            if occurrence is None:
                return "existing"
            _audit(
                "recurring.occurrence_skipped",
                occurrence,
                scheduler,
                new={"status": "SKIPPED"},
                extra={"detail": reason},
            )
            notify_schedule_warning(occurrence, reason)
            return "skipped"
        occurrence = _claim(
            schedule, day, OccurrenceStatus.GENERATED, assignee=owner, generated_at=now
        )
        if occurrence is None:
            return "existing"
        task = create_scheduled_task(
            scheduler=scheduler,
            schedule=schedule,
            occurrence_date=day,
            assignee=owner,
            generated_at=now,
        )
        occurrence.task = task
        occurrence.save(update_fields=["task"])
        recovered = day < to_ist(now).date() or delay_seconds > 60
        _audit(
            "recurring.task_generated",
            occurrence,
            scheduler,
            new={"status": "GENERATED", "task_id": task.pk, "assigned_to_id": owner.pk},
            extra={
                "recovered": recovered,
                "delay_seconds": delay_seconds,
                **sla.arrival_facts(task),
            },
        )
        if recovered:
            _audit(
                "recurring.occurrence_recovered",
                occurrence,
                scheduler,
                new={"task_id": task.pk},
                extra={"scheduled_at": scheduled_at.isoformat(), "delay_seconds": delay_seconds},
            )
        notify_task_generated(task, recovered=recovered)  # Batch 3 (B3-2); same transaction
    return "generated"


# resolve_owner()'s two reasons (recurring/services.py): nobody owns the date, or the owner is
# inactive. Batch 3 (B3-3) recovers the second one only for the ORIGINAL owner (see below).
_INACTIVE_OWNER_REASON = re.compile(r"^The responsible employee \(.*\) is inactive\.$", re.S)


def _owner_skip(detail: str) -> str:
    """'none' (nobody owned it), 'inactive' (the owner was inactive) or 'other'."""
    if detail == NO_OWNER_REASON:
        return "none"
    if _INACTIVE_OWNER_REASON.match(detail or ""):
        return "inactive"
    return "other"


def _original_owner_reactivated(row, schedule, owner, day: date) -> bool:
    """Batch 3 (B3-3): an 'owner inactive' SKIPPED row is recovered only when the ORIGINAL owner
    became active again the same day - never for a replacement owner. Evidence (plan rev 2.2):
    1. today's owner record existed before the SKIPPED row was written (a replacement or a
       same-day correction always creates a NEW record, made after it);
    2. an employee.reactivated audit row for that employee is dated after the SKIPPED row
       (a reactivation outside the app has none: not recovered - fail-safe);
    3. no HR generation-gap decision on the row, and the owner's month is not FINALIZED
       (a reopened month is UNDER_REVIEW, so it is not blocked)."""
    from apps.performance.models import (  # noqa: PLC0415 - performance depends on recurring
        GenerationGapDecision,
        MonthlyPerformance,
        PerformanceStatus,
    )

    current = current_owner_row(schedule.responsibility, day)
    if current is None or current.employee_id != owner.pk:
        return False
    if GenerationGapDecision.objects.filter(occurrence=row).exists():
        return False
    month_finalized = MonthlyPerformance.objects.filter(
        employee=owner, year=day.year, month=day.month, status=PerformanceStatus.FINALIZED
    ).exists()
    if current.created_at > row.created_at:
        # Approved D-29: the inactive owner was REPLACED after the day was skipped. The new
        # owner's record was created after the SKIPPED row, so it is a genuine replacement (not
        # a stale record): today's task is generated for them on the same ledger row (never a
        # duplicate: the row is locked and must still be SKIPPED).
        return not month_finalized
    reactivated = AuditLog.objects.filter(
        action="employee.reactivated",
        entity_type="employee",
        entity_id=str(owner.pk),
        occurred_at__gt=row.created_at,
    ).exists()
    if not reactivated:
        return False
    return not month_finalized


def _recover_skipped(occurrence, now: datetime, scheduler) -> bool:
    """Today's occurrence SKIPPED because nobody owned it: if an owner now resolves (a same-day
    correction), generate it on the SAME ledger row (no duplicate, history kept in the audit).
    Batch 3 (B3-3): a row SKIPPED because the owner was inactive is recovered the same way, but
    only when that ORIGINAL owner became active again the same day (_original_owner_reactivated).
    The task's clocks start at the scheduled time (S1), so recovering late does not move the
    start or the deadline. FAILED rows are never recovered (S8)."""
    day = occurrence.occurrence_date
    if day != to_ist(now).date():
        return False  # only the current business date is ever recovered
    schedule = occurrence.schedule
    with transaction.atomic():
        owner, _ = _owner_locked(schedule, day)
        if owner is None:
            return False  # still nobody (or still inactive): stays SKIPPED
        row = ScheduleOccurrence.objects.select_for_update().get(pk=occurrence.pk)
        if row.status != OccurrenceStatus.SKIPPED:
            return False  # another run recovered it first
        kind = _owner_skip(row.detail)
        replaced = False
        if kind == "inactive":
            if not _original_owner_reactivated(row, schedule, owner, day):
                return False
            current = current_owner_row(schedule.responsibility, day)
            replaced = current is not None and current.created_at > row.created_at
        elif kind != "none":
            return False
        task = create_scheduled_task(
            scheduler=scheduler,
            schedule=schedule,
            occurrence_date=day,
            assignee=owner,
            generated_at=now,
        )
        previous_reason = row.detail
        row.status = OccurrenceStatus.GENERATED
        row.task = task
        row.assignee = owner
        row.generated_at = now
        if kind == "inactive" and replaced:  # D-29
            row.detail = (
                f"Recovered for the replacement owner the same day (was skipped: {previous_reason})"
            )
        elif kind == "inactive":
            row.detail = (
                "Recovered after the owner became active again the same day "
                f"(was skipped: {previous_reason})"
            )
        else:
            row.detail = (
                f"Recovered after a same-day owner correction (was skipped: {previous_reason})"
            )
        row.save(update_fields=["status", "task", "assignee", "generated_at", "detail"])
        scheduled_at = ist_datetime(day, schedule.run_time)
        delay_seconds = max(0, int((now - scheduled_at).total_seconds()))
        _audit(
            "recurring.task_generated",
            row,
            scheduler,
            new={"status": "GENERATED", "task_id": task.pk, "assigned_to_id": owner.pk},
            extra={"recovered": True, "delay_seconds": delay_seconds, **sla.arrival_facts(task)},
        )
        _audit(
            "recurring.occurrence_recovered",
            row,
            scheduler,
            new={"task_id": task.pk, "assigned_to_id": owner.pk},
            extra={
                "previous_status": "SKIPPED",
                "reason": previous_reason,
                "scheduled_at": scheduled_at.isoformat(),
                "delay_seconds": delay_seconds,
            },
        )
        notify_task_generated(task, recovered=True)  # Batch 3 (B3-2); same transaction
    return True


def _record_failure(schedule, day: date, scheduler, error: Exception) -> str:
    detail = f"Generation failed: {getattr(error, 'message', None) or error}"[:1000]
    with transaction.atomic():
        occurrence = _claim(schedule, day, OccurrenceStatus.FAILED, detail=detail)
        if occurrence is None:
            return "existing"
        _audit(
            "recurring.occurrence_failed",
            occurrence,
            scheduler,
            new={"status": "FAILED"},
            extra={"detail": detail},
        )
        notify_schedule_warning(occurrence, detail)
    return "failed"


def _active_schedules(today: date):
    return (
        RecurringSchedule.objects.filter(
            is_active=True, responsibility__is_active=True, effective_from__lte=today
        )
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=today - timedelta(days=400)))
        .select_related("responsibility")
        .order_by("id")
    )


NOT_DUE = "not_due"  # today's run time has not come, or the schedule has no occurrence today
TASK_DELETED = "task_deleted"
TASK_DELETED_DETAIL = (
    "Today's task was generated earlier and has since been deleted. It is not generated again."
)


def _today_row_result(schedule, today: date, now: datetime, scheduler) -> tuple[str, str | None]:
    """(result, detail) for a schedule whose today's occurrence is already in the ledger."""
    row = schedule.occurrences.filter(occurrence_date=today).first()
    if row is None:
        return NOT_DUE, None
    if row.status == OccurrenceStatus.SKIPPED and _owner_skip(row.detail) in ("none", "inactive"):
        if _recover_skipped(row, now, scheduler):
            return "recovered", None
        row.refresh_from_db()
    if row.status == OccurrenceStatus.GENERATED:
        if row.task_id is not None:
            return "existing", None
        # The ledger keeps a deleted task's occurrence (so it is never regenerated) but loses the
        # link; that is NOT a successful generation and must not be reported as one.
        return TASK_DELETED, TASK_DELETED_DETAIL
    # Not recovered by the existing rules (e.g. skipped because its owner was inactive or failed
    # earlier): reported as it is, never as an existing task.
    return row.status.lower(), row.detail or None


def generate_today(responsibility, now: datetime | None = None) -> list[dict]:
    """Locked rule D: generate (or recover) TODAY's due occurrences of one responsibility at once,
    through the same _generate / _recover_skipped as the per-minute run (same eligibility,
    working-day, idempotency and S1 clock rules). Dates before today are left to the per-minute
    run. Never raises: each schedule's outcome is returned as it happened, and a generation
    failure is recorded as FAILED exactly as the per-minute run records it.
    [{schedule_id, occurrence_date, result, detail}]; result is generated, recovered, existing
    (a task exists), task_deleted (generated earlier, then deleted; not regenerated), skipped /
    missed / failed (today's ledger row, with its detail) or not_due."""
    now = now or timezone.now()
    today = to_ist(now).date()
    results = []
    try:
        scheduler = scheduler_user()
        schedules = list(_active_schedules(today).filter(responsibility_id=responsibility.pk))
    except Exception:  # e.g. the scheduler account is missing: nothing was written
        logger.exception("Immediate generation for responsibility %s failed", responsibility.pk)
        return [
            {
                "schedule_id": None,
                "occurrence_date": today,
                "result": "failed",
                "detail": "Immediate generation could not start; see the server log.",
            }
        ]
    for schedule in schedules:
        detail = None
        try:
            if (today, True) in due_occurrences(schedule, now):
                try:
                    result = _generate(schedule, today, now, scheduler)
                except Exception as error:  # recorded, audited and reported; never lost
                    logger.exception("Generating %s for %s failed", schedule, today)
                    result = _record_failure(schedule, today, scheduler, error)
                if result == "failed":
                    detail = (
                        schedule.occurrences.filter(occurrence_date=today)
                        .values_list("detail", flat=True)
                        .first()
                    )
                elif result == "skipped":
                    detail = NO_OWNER_REASON
            else:
                result, detail = _today_row_result(schedule, today, now, scheduler)
        except Exception:  # never turn a committed owner change into an error response
            logger.exception("Immediate generation of %s for %s failed", schedule, today)
            result, detail = "failed", "Immediate generation failed; see the server log."
        results.append(
            {
                "schedule_id": schedule.pk,
                "occurrence_date": today,
                "result": result,
                "detail": detail,
            }
        )
    return results


def generate_due_occurrences(now: datetime | None = None) -> dict:
    """One pass of the generator. Safe to run any number of times."""
    now = now or timezone.now()
    today = to_ist(now).date()
    scheduler = scheduler_user()
    summary = {"generated": 0, "skipped": 0, "missed": 0, "failed": 0, "existing": 0}
    broken, first_error = [], None
    for schedule in _active_schedules(today):
        # Batch 2 (S-10): one schedule's error (e.g. a calendar misconfiguration while working
        # out its due dates, or a failure while recording a missed day) must not stop the other
        # schedules. Every write below is its own transaction, so nothing is half-applied; the
        # schedule is simply tried again on the next run.
        try:
            _run_schedule(schedule, today, now, scheduler, summary)
        except Exception as error:
            logger.exception(
                "Schedule %s could not be processed; the other schedules continue", schedule.pk
            )
            broken.append(schedule.pk)
            first_error = first_error or f"{type(error).__name__}: {error}"
    if broken:
        # Still reported as a failed run (Celery task and scheduler heartbeat), after every
        # other schedule has been processed.
        raise GenerationIncomplete(broken, summary, first_error)
    return summary


class GenerationIncomplete(Exception):
    """Some schedules could not be processed in this pass (the others were)."""

    def __init__(self, schedule_ids, summary, first_error=None):
        self.schedule_ids = list(schedule_ids)
        self.summary = dict(summary)
        self.first_error = first_error
        super().__init__(
            f"{len(self.schedule_ids)} schedule(s) could not be processed; first error: "
            f"{first_error}; ids {self.schedule_ids}; the other schedules were processed: "
            f"{self.summary}"
        )


def _run_schedule(schedule, today: date, now: datetime, scheduler, summary: dict) -> None:
    if schedule.frequency == Frequency.ONCE:  # Batch 3 (B3-1): paused one-off -> audit note only
        marker = _paused_once(schedule, now)
        if marker is not None:
            _record_once_paused(schedule, marker, scheduler)
    for day, generate in due_occurrences(schedule, now):
        if not generate:
            summary[_record_missed(schedule, day, scheduler)] += 1
            continue
        try:
            summary[_generate(schedule, day, now, scheduler)] += 1
        except Exception as error:  # recorded, audited and reported; never silently lost
            logger.exception("Generating %s for %s failed", schedule, day)
            summary[_record_failure(schedule, day, scheduler, error)] += 1
    skipped_today = [
        occurrence
        for occurrence in schedule.occurrences.filter(
            occurrence_date=today, status=OccurrenceStatus.SKIPPED
        )
        if _owner_skip(occurrence.detail) in ("none", "inactive")  # Batch 3 (B3-3)
    ]
    for occurrence in skipped_today:
        try:
            if _recover_skipped(occurrence, now, scheduler):
                summary["generated"] += 1
        except Exception:  # the row stays SKIPPED (rolled back); retried on the next run
            logger.exception("Recovering %s for %s failed", schedule, occurrence.occurrence_date)
            summary["failed"] += 1
