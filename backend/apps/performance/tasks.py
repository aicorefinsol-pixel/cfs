from celery import shared_task

from apps.command_center.heartbeat import (
    DAILY_PROGRESS_CLOSE_JOB,
    KRA_DAILY_JOB,
    KRA_MONTH_CLOSE_JOB,
    run_with_heartbeat,
)

from .daily_close_schedule import run_scheduled_close
from .scheduling import run_daily, run_month_close


@shared_task(name="performance.daily_kra_calculation")
def daily_kra_calculation() -> dict:
    """Celery Beat, daily (Phase 7.3, E17): provisional current month + previous month."""
    return run_with_heartbeat(KRA_DAILY_JOB, run_daily)


@shared_task(name="performance.kra_month_close")
def kra_month_close() -> dict:
    """Celery Beat, the 1st of each month (Phase 7.3, E17): final previous month."""
    return run_with_heartbeat(KRA_MONTH_CLOSE_JOB, run_month_close)


@shared_task(name="performance.daily_progress_day_close")
def daily_progress_day_close() -> dict:
    """Celery Beat, every 15 minutes: write the Daily Progress day-close snapshot of every company
    working day that has ended (today only after the COMPANY calendar's work_end). Idempotent;
    closed snapshots never change; a no-op when no closing time is configured."""
    return run_with_heartbeat(DAILY_PROGRESS_CLOSE_JOB, run_scheduled_close)
