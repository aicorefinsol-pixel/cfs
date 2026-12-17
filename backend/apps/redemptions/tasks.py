from celery import shared_task

from apps.command_center.heartbeat import PORTFOLIO_UPDATE_JOB, run_with_heartbeat

from .portfolio_reminders import run_portfolio_update_reminders


@shared_task(name="redemptions.portfolio_update_reminders")
def portfolio_update_reminders_task() -> dict:
    """Celery Beat, hourly: the reminder / escalation stages of the open portfolio updates (in-app).
    Idempotent and safe under retries and concurrent workers; a failure is raised, not swallowed."""
    return run_with_heartbeat(PORTFOLIO_UPDATE_JOB, run_portfolio_update_reminders)
