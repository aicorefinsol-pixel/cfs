from celery import shared_task

from .reminders import notify_due_followups


@shared_task(name="sourcing.notify_due_followups")
def notify_due_followups_task() -> dict:
    """Celery Beat, every minute: in-app reminder for each business-sourcing follow-up that has
    come due. Idempotent (unique dedup_key per follow-up)."""
    return notify_due_followups()


@shared_task(name="sourcing.flag_overdue_stages")
def flag_overdue_stages_task() -> dict:
    """Celery Beat, every minute: mark every lead stage clock that has passed its due time (once),
    record the event and notify the employee (reason needed) and Admin. Idempotent."""
    from . import loan_flow
    from .sla_services import flag_overdue

    opened = loan_flow.sweep()  # P4.4 after 2 working days of client silence
    return {**flag_overdue(), **opened}


@shared_task(name="sourcing.loan_day_end_control")
def loan_day_end_control_task() -> dict:
    """Celery Beat, 17:30 IST: tell Admin and the Loan team which Loan cases are past standard.
    A notification only; it never records a review."""
    from .loan_flow import day_end_notice

    return day_end_notice()


@shared_task(name="sourcing.loan_wednesday_review_reminder")
def loan_wednesday_review_reminder_task() -> dict:
    """Celery Beat, Wednesday 11:30 IST: reminder of the pipeline review (not a record of it)."""
    from .loan_flow import wednesday_notice

    return wednesday_notice()
