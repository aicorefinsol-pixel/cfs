import logging

from celery import shared_task

from apps.command_center.heartbeat import INSURANCE_RENEWAL_JOB, run_with_heartbeat

from .renewal_services import run_renewal_schedule
from .work import sweep

logger = logging.getLogger(__name__)


@shared_task(name="insurance.run_renewal_schedule")
def run_renewal_schedule_task() -> dict:
    """Celery Beat, every 5 minutes: open renewal cases at the 30-day workflow start, send the
    60/30/15/7/1/0-day reminders and flag overdue cases. Idempotent; recovers missed runs.

    The same existing job then tends Insurance verification work (apps.insurance.work.sweep):
    creates any missing item, assigns, replaces unavailable reviewers and escalates. It runs
    even if the renewal schedule fails, and its own failures are logged, not raised."""
    try:
        return run_with_heartbeat(INSURANCE_RENEWAL_JOB, run_renewal_schedule)
    finally:
        try:
            sweep()
        except Exception:
            logger.exception("Insurance verification work could not be tended.")
