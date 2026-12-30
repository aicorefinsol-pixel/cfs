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
        result = run_with_heartbeat(INSURANCE_RENEWAL_JOB, run_renewal_schedule)
        # Recurring premium dues are separate from expiry renewals. Failures in the new
        # feature must never prevent the established renewal workflow or verification sweep.
        try:
            from .premium_installments import ensure_current_policy_schedules

            result.update(ensure_current_policy_schedules())
        except Exception:
            logger.exception("Insurance premium instalment schedules could not be generated.")
        try:
            from .premium_installments import send_installment_reminders

            result.update(send_installment_reminders())
        except Exception:
            logger.exception("Insurance premium instalment reminders could not be sent.")
        return result
    finally:
        try:
            sweep()
        except Exception:
            logger.exception("Insurance verification work could not be tended.")
