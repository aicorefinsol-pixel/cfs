# ruff: noqa: F811  (the shared fixtures are imported, then requested by name)
"""What the scheduled Daily Progress close REPORTS (DK-6): explicit counters (employees processed,
snapshots written, skipped / already-closed days, failed employee closes) and an overall status;
`error` is the number of failed employee closes, so the heartbeat shows a partly or fully failed
close as FAILED (like the KRA jobs' failed items) and a clean one as HEALTHY. The next poll retries
the failed days and heals the status. Counts and employee ids only; no names or exception text."""

import json
from datetime import time

import pytest

from apps.calendars.models import BusinessCalendar
from apps.command_center import services
from apps.command_center.heartbeat import DAILY_PROGRESS_CLOSE_JOB, SchedulerHeartbeat
from apps.performance import daily_progress as daily
from apps.performance.daily_close_schedule import run_scheduled_close, summarize
from apps.performance.models import DailyProgressRecord
from apps.performance.tasks import daily_progress_day_close
from apps.performance.tests.daily_progress_support import (  # noqa: F401
    at,
    cast,
    ist,
    module_on,
    new_rm,
    people,
    rm_env,
    staff,
    world,
)

pytestmark = pytest.mark.django_db

SECRET = "a remark with personal data"


@pytest.fixture
def window():
    row = BusinessCalendar.objects.get(code="COMPANY")
    row.work_start, row.work_end = time(9, 30), time(18, 30)
    row.save()
    return row


@pytest.fixture
def two(rm_env):
    """Two RMs on the same plan: rm_env.rm and a second one."""
    return rm_env, new_rm(rm_env, "second.rm@example.com", "Sita Second")


def fail_for(monkeypatch, bad_ids):
    real = daily.compute_day

    def flaky(employee, day, now=None):
        if bad_ids is None or employee.pk in bad_ids:  # None: everyone fails
            raise RuntimeError(SECRET)
        return real(employee, day, now)

    monkeypatch.setattr(daily, "compute_day", flaky)


def job(minute=5):
    """The heartbeat row as the command centre shows it, a few minutes after the last run."""
    now = ist(2027, 6, 18, 19, minute)
    return {j["job"]: j for j in services.scheduler(now)}[DAILY_PROGRESS_CLOSE_JOB]


def test_a_clean_close_reports_every_counter_and_is_healthy(two, window):
    env, other = two
    with at(2027, 6, 18, 19, 0):
        result = daily_progress_day_close()
    days = len(result["closed"])
    assert result["status"] == "OK" and days >= 1
    assert result["failed_employees"] == 0 and result["error"] == 0
    assert result["closed_ok"] == sum(d["written"] for d in result["closed"]) >= 2 * days
    assert result["employees_processed"] == result["closed_ok"] + sum(
        d["existing"] + d["no_plan"] for d in result["closed"]
    )
    assert result["skipped_days"] == len(result["skipped"]) and result["already_closed_days"] == 0
    status = job()
    assert status["status"] == "HEALTHY"
    summary = SchedulerHeartbeat.objects.get(job=DAILY_PROGRESS_CLOSE_JOB).last_summary
    assert summary["closed_ok"] == result["closed_ok"] and summary["error"] == 0


def test_a_partial_failure_is_not_healthy_and_the_counts_are_exact(two, window, monkeypatch):
    env, other = two
    fail_for(monkeypatch, {env.rm.pk})
    with at(2027, 6, 18, 19, 0):
        result = daily_progress_day_close()  # returned, nothing raised
    days = len(result["closed"])
    assert result["status"] == "PARTIAL"
    assert result["failed_employees"] == result["error"] == days  # the one RM, on every day
    assert result["closed_ok"] >= days  # the other RM closed on every day
    assert all(d["failed_employee_ids"] == [env.rm.pk] for d in result["closed"])
    assert not DailyProgressRecord.objects.filter(employee=env.rm).exists()
    assert DailyProgressRecord.objects.filter(employee=other).count() == days
    status = job()
    assert status["status"] == "FAILED"
    assert f"{days} failed item(s)" in status["detail"]
    stored = json.dumps(SchedulerHeartbeat.objects.get(job=DAILY_PROGRESS_CLOSE_JOB).last_summary)
    assert SECRET not in stored and "Ravi" not in stored and "Sita" not in stored
    assert SECRET not in status["detail"]


def test_when_every_employee_fails_the_status_is_failed(rm_env, window, monkeypatch):
    fail_for(monkeypatch, None)
    with at(2027, 6, 18, 19, 0):
        result = daily_progress_day_close()
    assert result["status"] == "FAILED"
    assert result["closed_ok"] == 0 and result["failed_employees"] > 0
    assert result["failed_employees"] == result["error"] > 0
    assert result["employees_processed"] == result["failed_employees"] + sum(
        d["no_plan"] for d in result["closed"]
    )
    assert job()["status"] == "FAILED"


def test_the_next_poll_retries_the_failed_days_and_heals_the_status(two, window, monkeypatch):
    env, other = two
    with at(2027, 6, 18, 19, 0), monkeypatch.context() as patched:
        fail_for(patched, {env.rm.pk})
        first = daily_progress_day_close()
    assert first["status"] == "PARTIAL" and job()["status"] == "FAILED"
    with at(2027, 6, 18, 19, 15):
        healed = daily_progress_day_close()
    assert healed["status"] == "OK" and healed["failed_employees"] == 0
    assert len(healed["closed"]) == len(first["closed"])  # every failed day was retried
    assert healed["closed_ok"] == len(first["closed"])  # only the missing snapshots were written
    assert DailyProgressRecord.objects.filter(employee=env.rm).count() == len(first["closed"])
    assert job(20)["status"] == "HEALTHY"
    with at(2027, 6, 18, 19, 30):  # and a third poll has nothing left to do
        quiet = daily_progress_day_close()
    assert quiet["closed"] == [] and quiet["employees_processed"] == 0 and quiet["error"] == 0
    assert job(35)["status"] == "HEALTHY"


def test_already_closed_days_count_as_skipped_never_as_failures(rm_env, window):
    with at(2027, 6, 18, 19, 0):
        first = run_scheduled_close()
    with at(2027, 6, 18, 19, 15):
        second = run_scheduled_close()
    assert second["already_closed_days"] == len(first["closed"]) >= 1
    assert second["skipped_days"] == len(second["skipped"]) == second["already_closed_days"]
    assert second["failed_employees"] == 0 and second["error"] == 0 and second["status"] == "OK"
    assert second["employees_processed"] == 0 and second["closed_ok"] == 0


def test_before_the_closing_time_the_day_is_skipped_not_failed(rm_env, window):
    with at(2027, 6, 18, 18, 0):
        result = run_scheduled_close()
    assert any(s["reason"] == "before_closing_time" for s in result["skipped"])
    assert result["already_closed_days"] == len(
        [s for s in result["skipped"] if s["reason"] == "already_closed"]
    )
    assert result["error"] == 0 and result["status"] == "OK"


def test_without_a_closing_time_the_report_is_empty_and_clean(rm_env, window):
    window.work_start = window.work_end = None
    window.save()
    with at(2027, 6, 19, 23, 59):
        result = run_scheduled_close()
    assert result["status"] == "NO_CLOSING_TIME"
    assert all(result[k] == 0 for k in ("employees_processed", "closed_ok", "error"))
    assert result["failed_employees"] == 0 and result["closed"] == [] and result["skipped"] == []


def test_the_summary_math_distinguishes_ok_partial_and_failed():
    day = {"written": 0, "existing": 0, "no_plan": 0, "error": 0}
    assert summarize([], [])["status"] == "OK"
    assert summarize([{**day, "written": 3}], [])["status"] == "OK"
    partial = summarize([{**day, "written": 2, "error": 1}], [{"reason": "already_closed"}])
    assert partial["status"] == "PARTIAL" and partial["error"] == partial["failed_employees"] == 1
    assert partial["employees_processed"] == 3 and partial["already_closed_days"] == 1
    assert summarize([{**day, "error": 2}], [])["status"] == "FAILED"
