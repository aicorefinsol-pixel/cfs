# ruff: noqa: F811  (the shared fixtures are imported, then requested by name)
"""The automatic Daily Progress close: it follows the COMPANY calendar's working day end (work_end),
closes only company working days that have ended, is idempotent, catches up a missed run, retries a
day that had errors, never rewrites a closed snapshot and never writes to tasks or monthly KRA.

June 2027 (see daily_progress_support): Sundays off; 5 and 19 June are working Saturdays, 12 and
26 June are not. The company window is set to 09:30-18:30 by calendars 0003."""

from datetime import date, time

import pytest
from celery.schedules import crontab
from django.conf import settings

from apps.audit.models import AuditLog
from apps.calendars.models import BusinessCalendar, CalendarDay, DayKind
from apps.command_center.heartbeat import DAILY_PROGRESS_CLOSE_JOB, JOBS, SchedulerHeartbeat
from apps.performance import daily_progress as daily
from apps.performance.daily_close_schedule import LOOKBACK_DAYS, run_scheduled_close
from apps.performance.models import DailyProgressRecord, MonthlyPerformance
from apps.performance.tasks import daily_progress_day_close
from apps.performance.tests.daily_progress_support import (  # noqa: F401
    FULL_LEAVE,
    HOLIDAY,
    SAT_OFF,
    SUN,
    approve,
    at,
    cast,
    full,
    module_on,
    people,
    request_leave,
    rm_env,
    staff,
    world,
)
from apps.tasks.models import Task

pytestmark = pytest.mark.django_db

TUE = date(2027, 6, 15)
WED = date(2027, 6, 16)
THU = date(2027, 6, 17)
FRI = date(2027, 6, 18)


@pytest.fixture
def window():
    """The COMPANY working window explicitly 09:30-18:30 (the approved D-13 hours)."""
    row = BusinessCalendar.objects.get(code="COMPANY")
    row.work_start, row.work_end = time(9, 30), time(18, 30)
    row.save()
    return row


def snapshots(rm_env, day=None):
    rows = DailyProgressRecord.objects.filter(employee=rm_env.rm)
    return rows.filter(business_date=day) if day else rows


def dates_of(rm_env):
    return sorted(r.business_date for r in snapshots(rm_env))


def close_audits():
    return AuditLog.objects.filter(action="daily_progress.day_closed").count()


# --- the schedule itself: a poll, no hard-coded clock time ------------------------------------


def test_the_close_is_polled_by_beat_and_monitored_with_a_heartbeat():
    entries = [
        e
        for e in settings.CELERY_BEAT_SCHEDULE.values()
        if e["task"] == "performance.daily_progress_day_close"
    ]
    assert len(entries) == 1
    # every 15 minutes, all day: the closing time is decided in code from the calendar
    assert entries[0]["schedule"] == crontab(minute="*/15")
    assert JOBS[DAILY_PROGRESS_CLOSE_JOB] == "Daily progress day close"
    assert daily_progress_day_close.name == DAILY_PROGRESS_CLOSE_JOB


# --- when a day is closed ---------------------------------------------------------------------


def test_today_is_closed_only_from_the_company_closing_time(rm_env, window):
    with at(2027, 6, 18, 18, 29):
        before = run_scheduled_close()
    assert before["status"] == "OK" and before["closing_time"] == "18:30"
    assert FRI not in dates_of(rm_env)  # one minute before the working day ends
    assert {"date": "2027-06-18", "reason": "before_closing_time"} in before["skipped"]
    with at(2027, 6, 18, 18, 30):
        after = run_scheduled_close()
    assert [d["date"] for d in after["closed"] if d["written"]][-1] == "2027-06-18"
    assert FRI in dates_of(rm_env)


def test_the_closing_time_comes_from_the_calendar_not_from_the_job(rm_env, window):
    window.work_end = time(20, 0)
    window.save()
    with at(2027, 6, 18, 19, 0):
        result = run_scheduled_close()
    assert result["closing_time"] == "20:00" and FRI not in dates_of(rm_env)
    with at(2027, 6, 18, 20, 0):
        run_scheduled_close()
    assert FRI in dates_of(rm_env)


def test_without_a_closing_time_nothing_is_closed_and_no_time_is_guessed(rm_env, window):
    window.work_start = window.work_end = None
    window.save()
    with at(2027, 6, 19, 23, 59):
        result = run_scheduled_close()
    assert result["status"] == "NO_CLOSING_TIME" and result["closed"] == []
    assert not snapshots(rm_env).exists()


def test_only_company_working_days_are_closed(rm_env, window):
    CalendarDay.objects.create(
        calendar=window, date=HOLIDAY, kind=DayKind.HOLIDAY, name="Test holiday"
    )
    with at(2027, 6, 23, 19, 0):  # the day after the holiday, after the closing time
        run_scheduled_close()
    closed = set(dates_of(rm_env))
    assert HOLIDAY not in closed  # a company holiday
    assert date(2027, 6, 23) in closed
    with at(2027, 6, 14, 19, 0):
        run_scheduled_close()
    assert SUN not in set(dates_of(rm_env)) and SAT_OFF not in set(dates_of(rm_env))


def test_an_employee_with_approved_leave_is_closed_with_the_leave_weighted_in(rm_env, window):
    request_leave(rm_env, full(FULL_LEAVE))
    with at(2027, 6, 14, 19, 0):
        run_scheduled_close()
    row = snapshots(rm_env, FULL_LEAVE).get()
    weights = {w["date"]: w for w in row.inputs["day_weights"]}
    assert weights["2027-06-14"]["kind"] == "FULL_DAY_LEAVE"
    assert row.inputs["total_eligible_units"] == "23.000000"


# --- idempotency, catch-up, retry, history ----------------------------------------------------


def test_a_second_poll_changes_nothing_and_writes_no_new_audit_row(rm_env, window):
    with at(2027, 6, 18, 19, 0):
        first = run_scheduled_close()
    count, audits = snapshots(rm_env).count(), close_audits()
    assert count >= 1 and first["closed"]
    with at(2027, 6, 18, 19, 15):
        second = run_scheduled_close()
    assert second["closed"] == []
    assert {s["reason"] for s in second["skipped"]} == {"already_closed"}
    assert snapshots(rm_env).count() == count and close_audits() == audits


def test_a_missed_run_is_caught_up_but_only_within_the_lookback(rm_env, window):
    with at(2027, 6, 25, 10, 0):  # nothing was closed for days
        run_scheduled_close()
    closed = set(dates_of(rm_env))
    assert date(2027, 6, 24) in closed and date(2027, 6, 18) in closed  # within 7 days
    assert date(2027, 6, 17) not in closed  # 8 days back: older than the lookback
    assert date(2027, 6, 25) not in closed  # today, before the closing time
    assert LOOKBACK_DAYS == 7


def test_a_day_closed_with_errors_is_retried_and_existing_snapshots_stay(
    rm_env, window, monkeypatch
):
    def broken(*args, **kwargs):
        raise RuntimeError("source unavailable")

    with at(2027, 6, 18, 19, 0), monkeypatch.context() as patched:
        patched.setattr(daily, "compute_day", broken)
        failed = run_scheduled_close()
    assert any(d["error"] for d in failed["closed"]) and not snapshots(rm_env).exists()
    with at(2027, 6, 18, 19, 15):
        retried = run_scheduled_close()
    assert any(d["written"] for d in retried["closed"]) and FRI in dates_of(rm_env)


def test_a_closed_snapshot_is_never_rewritten_by_a_later_poll(rm_env, window):
    pending = request_leave(rm_env, full(date(2027, 6, 16)), decide=None)
    with at(2027, 6, 18, 19, 0):
        run_scheduled_close()
    before = {r.pk: (r.digest, r.inputs, r.results) for r in snapshots(rm_env)}
    approve(pending, rm_env.cast.hr)  # approved AFTER the close
    with at(2027, 6, 19, 19, 0):
        run_scheduled_close()
    after = {r.pk: (r.digest, r.inputs, r.results) for r in snapshots(rm_env)}
    assert all(after[pk] == value for pk, value in before.items())  # untouched
    assert all(r.revision == 1 for r in snapshots(rm_env))  # no automatic correction


def test_the_close_writes_nothing_to_tasks_or_monthly_kra(rm_env, window):
    tasks = list(Task.objects.values_list("pk", "status", "version"))
    kra = list(MonthlyPerformance.objects.values_list("pk", "status", "version"))
    with at(2027, 6, 18, 19, 0):
        run_scheduled_close()
    assert list(Task.objects.values_list("pk", "status", "version")) == tasks
    assert list(MonthlyPerformance.objects.values_list("pk", "status", "version")) == kra


def test_the_task_records_a_heartbeat_and_runs_the_same_close(rm_env, window):
    with at(2027, 6, 18, 19, 0):
        result = daily_progress_day_close()
    assert result["status"] == "OK" and FRI in dates_of(rm_env)
    beat = SchedulerHeartbeat.objects.get(job=DAILY_PROGRESS_CLOSE_JOB)
    assert beat.last_status == SchedulerHeartbeat.STATUS_SUCCESS


# --- the manual command / service follow the same closing time ---------------------------------


def test_today_can_be_closed_by_hand_only_after_the_closing_time(rm_env, window):
    from apps.core.errors import FieldValidationError

    hr = rm_env.people["hr"]
    with at(2027, 6, 18, 12, 0), pytest.raises(FieldValidationError):
        daily.capture_day(FRI, actor=hr)
    with at(2027, 6, 18, 18, 45):
        assert daily.capture_day(FRI, actor=hr)["written"] >= 1
