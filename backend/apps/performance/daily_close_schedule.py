"""Automatic Daily Progress close, driven by the company's working-day closing time.

The closing time is NOT invented here: it is the COMPANY calendar's `work_end` (IST; seeded
09:30-18:30 by calendars 0003, editable by Admin). Celery Beat only polls (every 15 minutes, like
the Leave reminders); the decision is made here from the live calendar:

- a date is closed only when it is a COMPANY working day (weekends, holidays and non-working
  Saturdays are never closed) and it is over: an earlier date, or today at or after `work_end`;
- when the calendar has no working window, nothing is closed and the result says so (no guessed
  time);
- idempotent: an employee who already has a snapshot is never touched (capture_day), and a day
  whose close already ran cleanly (audit row `daily_progress.day_closed` with no errors) is
  skipped without recomputing anything, so the 15-minute polling writes nothing new;
- a missed run is caught up for the last LOOKBACK_DAYS days; a day whose close had errors is
  retried; closed snapshots are never rewritten (a correction stays an explicit, audited act);
- approved Leave and holidays are handled by the formula itself (weights), and nothing here
  writes to tasks, monthly KRA records, targets or Leave.
"""

from datetime import timedelta

from django.utils import timezone

from apps.audit.models import AuditLog
from apps.calendars import services as calendar
from apps.core.timeutils import to_ist

from .daily_progress import capture_day

LOOKBACK_DAYS = 7
CLOSED_ACTION = "daily_progress.day_closed"


def already_closed(day) -> bool:
    """True when a close of `day` ran and finished with no error (so nothing is left to retry)."""
    rows = AuditLog.objects.filter(
        action=CLOSED_ACTION, context__business_date=day.isoformat()
    ).values_list("new_value", flat=True)
    return any(not (counts or {}).get("error") for counts in rows)


def run_scheduled_close(now=None) -> dict:
    from apps.recurring.generator import scheduler_user

    now = now or timezone.now()
    ist_now = to_ist(now)
    window = calendar.working_window()
    if window is None:
        return {
            "status": "NO_CLOSING_TIME",
            "detail": "The company calendar has no working window (work_end); nothing is closed.",
            "employees_processed": 0,
            "closed_ok": 0,
            "skipped_days": 0,
            "already_closed_days": 0,
            "failed_employees": 0,
            "error": 0,
            "closed": [],
            "skipped": [],
        }
    work_end = window[1]
    company = calendar.company_calendar()
    today = ist_now.date()
    closed, skipped = [], []
    for back in range(LOOKBACK_DAYS, -1, -1):
        day = today - timedelta(days=back)
        if not calendar.is_working_day(day, company):
            continue
        if day == today and ist_now.time() < work_end:
            skipped.append({"date": day.isoformat(), "reason": "before_closing_time"})
            continue
        if already_closed(day):
            skipped.append({"date": day.isoformat(), "reason": "already_closed"})
            continue
        closed.append(capture_day(day, actor=scheduler_user(), now=now))
    return {
        "closing_time": work_end.strftime("%H:%M"),
        **summarize(closed, skipped),
        "closed": closed,
        "skipped": skipped,
    }


def summarize(closed: list, skipped: list) -> dict:
    """The run's counters. `error` is the number of failed employee closes: the heartbeat
    (command_center.heartbeat.ERROR_COUNT_KEY) reads that top-level count, so a partly failed
    close shows as FAILED there and a clean one as HEALTHY. Counts only: the per-employee ids sit
    in each closed day's failed_employee_ids; no names or exception text are put in the summary.

    employees_processed  employees looked at on the days closed in this run (not-employed ones
                         excluded): written + already had a snapshot + no plan + failed
    closed_ok            snapshots written in this run
    skipped_days         days left alone (already closed cleanly, or not yet closing time)
    already_closed_days  the part of skipped_days that were closed cleanly before
    failed_employees     employee closes that raised (retried by the next poll)
    status               OK (no failure), PARTIAL (some failed), FAILED (every employee failed)"""
    written = sum(d["written"] for d in closed)
    failed = sum(d["error"] for d in closed)
    processed = sum(d["written"] + d["existing"] + d["no_plan"] + d["error"] for d in closed)
    if not failed:
        status = "OK"
    elif failed == processed:
        status = "FAILED"
    else:
        status = "PARTIAL"
    return {
        "status": status,
        "employees_processed": processed,
        "closed_ok": written,
        "skipped_days": len(skipped),
        "already_closed_days": sum(1 for s in skipped if s["reason"] == "already_closed"),
        "failed_employees": failed,
        "error": failed,
    }
