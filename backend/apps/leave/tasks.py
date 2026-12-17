from celery import shared_task

from apps.command_center.heartbeat import (
    LEAVE_CONSUME_JOB,
    LEAVE_ESCALATION_JOB,
    LEAVE_REMINDER_JOB,
    run_with_heartbeat,
)

from . import request_services as svc


@shared_task(name="leave.consume_ended_days")
def consume_ended_days_task() -> dict:
    """Celery Beat, hourly: consume every reserved leave day whose IST day has ended (catch-up
    included). Idempotent; does nothing while LEAVE_REQUESTS_ENABLED is off."""
    return run_with_heartbeat(LEAVE_CONSUME_JOB, svc.consume_ended_days)


@shared_task(name="leave.pending_reminders")
def pending_reminders_task() -> dict:
    """Celery Beat, every 15 minutes: the daily in-app reminder (from 10:00 IST) for each pending
    request. Idempotent; honours the stored reminder calendar."""
    return run_with_heartbeat(LEAVE_REMINDER_JOB, svc.send_reminders)


@shared_task(name="leave.escalation_sweep")
def escalation_sweep_task() -> dict:
    """Celery Beat, hourly: open, keep or close escalations of requests with no reviewer."""
    return run_with_heartbeat(LEAVE_ESCALATION_JOB, svc.sweep_escalations)
