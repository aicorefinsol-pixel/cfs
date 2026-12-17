"""N2 (27 Oct 2026): every Beat job reports a heartbeat, each with its own staleness window, and a
run that finished with failed items is shown as FAILED, never as a clean success. Observability
only: the business functions and their results are unchanged."""

import pytest
import time_machine

from apps.command_center import services
from apps.command_center.heartbeat import (
    DAILY_PROGRESS_CLOSE_JOB,
    INSURANCE_RENEWAL_JOB,
    JOBS,
    KRA_DAILY_JOB,
    KRA_MONTH_CLOSE_JOB,
    LEAD_REMINDER_JOB,
    LEAVE_CONSUME_JOB,
    LEAVE_ESCALATION_JOB,
    LEAVE_REMINDER_JOB,
    PORTFOLIO_REVIEW_QUARTER_JOB,
)
from apps.leads.tasks import notify_due_followups_task
from apps.performance.tasks import daily_kra_calculation, kra_month_close

pytestmark = pytest.mark.django_db
SUMMARY = "/api/v1/command-center/summary/"


def _scheduler(client):
    return {j["job"]: j for j in client.get(SUMMARY).json()["scheduler"]}


def _status_at(when):
    """The same computation the summary API serves, evaluated at a given moment (keeps the
    long time jumps away from the session middleware)."""
    return {j["job"]: j for j in services.scheduler(when)}


def test_all_ten_beat_jobs_are_listed_and_never_run_at_first(admin_client):
    jobs = _scheduler(admin_client)
    # the six earlier jobs (+ the portfolio-update reminders), the three Leave Phase 4 jobs and the
    # Insurance renewal schedule (friend-project integration)
    assert (
        set(jobs)
        == set(JOBS)
        == {
            "recurring.generate_recurring_tasks",
            "sla.evaluate_sla_clocks",
            "leads.notify_due_followups",
            "performance.daily_kra_calculation",
            "performance.kra_month_close",
            "redemptions.portfolio_update_reminders",
            "leave.consume_ended_days",
            "leave.pending_reminders",
            "leave.escalation_sweep",
            "portfolio_review_kra.quarter_job",
            "insurance.run_renewal_schedule",
            "performance.daily_progress_day_close",
        }
    )
    never_run = (
        LEAD_REMINDER_JOB,
        KRA_DAILY_JOB,
        KRA_MONTH_CLOSE_JOB,
        LEAVE_CONSUME_JOB,
        LEAVE_REMINDER_JOB,
        LEAVE_ESCALATION_JOB,
        PORTFOLIO_REVIEW_QUARTER_JOB,
        INSURANCE_RENEWAL_JOB,
        DAILY_PROGRESS_CLOSE_JOB,
    )
    assert {jobs[j]["status"] for j in never_run} == {"NEVER_RUN"}


def test_lead_reminders_report_success_and_go_stale_after_five_minutes(admin_client, ist):
    with time_machine.travel(ist(2026, 10, 27, 10, 0), tick=False):
        result = notify_due_followups_task()
    assert result == {"due": 0, "created": 0, "skipped": 0}  # business result unchanged
    with time_machine.travel(ist(2026, 10, 27, 10, 4), tick=False):
        job = _scheduler(admin_client)[LEAD_REMINDER_JOB]
    assert job["status"] == "HEALTHY" and job["last_summary"] == result
    with time_machine.travel(ist(2026, 10, 27, 10, 6), tick=False):
        assert _scheduler(admin_client)[LEAD_REMINDER_JOB]["status"] == "UNKNOWN"


def test_a_lead_reminder_failure_is_reported_and_still_raised(admin_client, monkeypatch):
    def broken():
        raise RuntimeError("notifications table unavailable")

    monkeypatch.setattr("apps.leads.tasks.notify_due_followups", broken)
    with pytest.raises(RuntimeError):
        notify_due_followups_task()
    job = _scheduler(admin_client)[LEAD_REMINDER_JOB]
    assert job["status"] == "FAILED" and "notifications table unavailable" in job["detail"]


def test_kra_daily_is_healthy_for_a_day_and_partial_failures_show_as_failed(monkeypatch, ist):
    clean = {"current": {"calculated": 3}, "previous": {}}
    monkeypatch.setattr("apps.performance.tasks.run_daily", lambda: clean)
    with time_machine.travel(ist(2026, 10, 27, 1, 0), tick=False):
        assert daily_kra_calculation() == clean
    assert _status_at(ist(2026, 10, 28, 2, 30))[KRA_DAILY_JOB]["status"] == "HEALTHY"  # 25.5 h
    assert _status_at(ist(2026, 10, 28, 3, 30))[KRA_DAILY_JOB]["status"] == "UNKNOWN"  # 26.5 h

    partial = {"current": {"calculated": 3, "error": 2}, "previous": {"error": 1}}
    monkeypatch.setattr("apps.performance.tasks.run_daily", lambda: partial)
    with time_machine.travel(ist(2026, 10, 28, 1, 0), tick=False):
        assert daily_kra_calculation() == partial  # returned unchanged, nothing raised
    job = _status_at(ist(2026, 10, 28, 1, 5))[KRA_DAILY_JOB]
    assert job["status"] == "FAILED" and "3 failed item(s)" in job["detail"]


def test_month_close_reports_its_own_errors(monkeypatch, ist):
    monkeypatch.setattr(
        "apps.performance.tasks.run_month_close",
        lambda: {"year": 2026, "month": 9, "calculated": 4, "error": 1},
    )
    with time_machine.travel(ist(2026, 10, 1, 2, 0), tick=False):
        kra_month_close()
    job = _status_at(ist(2026, 10, 1, 2, 5))[KRA_MONTH_CLOSE_JOB]
    assert job["status"] == "FAILED" and "1 failed item(s)" in job["detail"]
    monkeypatch.setattr(
        "apps.performance.tasks.run_month_close",
        lambda: {"year": 2026, "month": 10, "calculated": 4},
    )
    with time_machine.travel(ist(2026, 11, 1, 2, 0), tick=False):
        kra_month_close()
    assert _status_at(ist(2026, 11, 20, 2, 0))[KRA_MONTH_CLOSE_JOB]["status"] == "HEALTHY"
    assert _status_at(ist(2026, 12, 4, 2, 0))[KRA_MONTH_CLOSE_JOB]["status"] == "UNKNOWN"
