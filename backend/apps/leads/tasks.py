from celery import shared_task

from apps.command_center.heartbeat import LEAD_REMINDER_JOB, run_with_heartbeat

from .reminders import notify_due_followups


@shared_task(name="leads.notify_due_followups")
def notify_due_followups_task() -> dict:
    """Celery Beat, every minute: in-app reminder for each follow-up that has come due.
    Idempotent."""
    return run_with_heartbeat(LEAD_REMINDER_JOB, notify_due_followups)
