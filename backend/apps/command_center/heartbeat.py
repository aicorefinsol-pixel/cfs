"""Records scheduler heartbeats around the existing Celery jobs (observability only).

run_with_heartbeat(job, fn) calls the UNCHANGED business function and returns its result or
re-raises its exception exactly as before. Every heartbeat write is isolated (own savepoint, all
errors caught and logged), so a heartbeat problem can never make the business task fail.
"""

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .models import SchedulerHeartbeat

logger = logging.getLogger(__name__)

GENERATOR_JOB = "recurring.generate_recurring_tasks"
SLA_JOB = "sla.evaluate_sla_clocks"
# N2 (27 Oct 2026): the other three Beat jobs report too (observability only).
LEAD_REMINDER_JOB = "leads.notify_due_followups"
KRA_DAILY_JOB = "performance.daily_kra_calculation"
KRA_MONTH_CLOSE_JOB = "performance.kra_month_close"
# Redemption Phase 5 (package 3): the portfolio-update reminder / escalation job.
PORTFOLIO_UPDATE_JOB = "redemptions.portfolio_update_reminders"
# Leave Phase 4: day-end consumption, pending-request reminders, escalation sweep.
LEAVE_CONSUME_JOB = "leave.consume_ended_days"
LEAVE_REMINDER_JOB = "leave.pending_reminders"
LEAVE_ESCALATION_JOB = "leave.escalation_sweep"
# Package 4: quarter-start snapshots and quarter-close results of the Portfolio Review Completion.
PORTFOLIO_REVIEW_QUARTER_JOB = "portfolio_review_kra.quarter_job"
INSURANCE_RENEWAL_JOB = "insurance.run_renewal_schedule"
# Daily Progress: closes each company working day once the company working day has ended.
DAILY_PROGRESS_CLOSE_JOB = "performance.daily_progress_day_close"
JOBS = {
    GENERATOR_JOB: "Recurring task generator",
    SLA_JOB: "SLA checker",
    LEAD_REMINDER_JOB: "Lead follow-up reminders",
    KRA_DAILY_JOB: "KRA daily calculation",
    KRA_MONTH_CLOSE_JOB: "KRA month close",
    PORTFOLIO_UPDATE_JOB: "Portfolio update reminders",
    LEAVE_CONSUME_JOB: "Leave day-end consumption",
    LEAVE_REMINDER_JOB: "Leave pending-request reminders",
    LEAVE_ESCALATION_JOB: "Leave escalation sweep",
    PORTFOLIO_REVIEW_QUARTER_JOB: "Portfolio review quarter snapshots",
    INSURANCE_RENEWAL_JOB: "Insurance renewal schedule",
    DAILY_PROGRESS_CLOSE_JOB: "Daily progress day close",
}
# How old the last success may be before it no longer proves the job is running. Derived from
# each job's Beat schedule (config/settings/base.py CELERY_BEAT_SCHEDULE) plus a margin; this is
# operational monitoring, not business policy.
STALE_AFTER = {
    GENERATOR_JOB: timedelta(minutes=5),  # every 60 s
    SLA_JOB: timedelta(minutes=5),  # every 60 s
    LEAD_REMINDER_JOB: timedelta(minutes=5),  # every 60 s
    KRA_DAILY_JOB: timedelta(hours=26),  # daily at 01:00 IST
    KRA_MONTH_CLOSE_JOB: timedelta(days=32),  # 02:00 IST on the 1st
    PORTFOLIO_UPDATE_JOB: timedelta(minutes=90),  # hourly at :10
    LEAVE_CONSUME_JOB: timedelta(minutes=90),  # hourly at :05
    LEAVE_REMINDER_JOB: timedelta(minutes=40),  # every 15 minutes
    LEAVE_ESCALATION_JOB: timedelta(minutes=90),  # hourly at :20
    PORTFOLIO_REVIEW_QUARTER_JOB: timedelta(hours=26),  # daily at 00:30 IST
    INSURANCE_RENEWAL_JOB: timedelta(minutes=20),  # every 5 minutes
    DAILY_PROGRESS_CLOSE_JOB: timedelta(minutes=40),  # every 15 minutes
}
# A run summary with a positive count under this key finished, but some items failed inside it
# (each KRA calculation is isolated and logged). It must not look like a clean success.
ERROR_COUNT_KEY = "error"


def _write(job: str, **fields) -> None:
    try:
        with transaction.atomic():
            SchedulerHeartbeat.objects.update_or_create(job=job, defaults=fields)
    except Exception:  # observability must never break the business job
        logger.warning("Could not record the scheduler heartbeat for %s", job, exc_info=True)


def run_with_heartbeat(job: str, fn):
    _write(job, last_started_at=timezone.now(), last_status=SchedulerHeartbeat.STATUS_RUNNING)
    try:
        result = fn()
    except Exception as error:
        _write(
            job,
            last_finished_at=timezone.now(),
            last_status=SchedulerHeartbeat.STATUS_FAILED,
            last_error=f"{type(error).__name__}: {error}"[:2000],
        )
        raise
    finished = timezone.now()
    _write(
        job,
        last_finished_at=finished,
        last_success_at=finished,
        last_status=SchedulerHeartbeat.STATUS_SUCCESS,
        last_summary=result if isinstance(result, dict) else {},
        last_error="",
    )
    return result
