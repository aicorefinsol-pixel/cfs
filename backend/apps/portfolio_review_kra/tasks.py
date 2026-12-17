from celery import shared_task

from apps.command_center.heartbeat import PORTFOLIO_REVIEW_QUARTER_JOB, run_with_heartbeat

from .scheduling import run_quarter_job


@shared_task(name="portfolio_review_kra.quarter_job")
def quarter_job() -> dict:
    """Celery Beat, daily at 00:30 IST (Package 4): quarter-start snapshots and the stored result of
    every closed quarter. Idempotent; does nothing while PORTFOLIO_REVIEW_TRACKER_ENABLED is off."""
    return run_with_heartbeat(PORTFOLIO_REVIEW_QUARTER_JOB, run_quarter_job)
