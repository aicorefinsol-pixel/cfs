from celery import shared_task


@shared_task(name="hr_hiring.flag_overdue")
def flag_overdue_task() -> dict:
    """Celery Beat, every minute: mark each hiring requirement that passed its (hold-adjusted)
    deadline, once, and ask HR for the reason. Idempotent."""
    from .services import flag_overdue

    return flag_overdue()
