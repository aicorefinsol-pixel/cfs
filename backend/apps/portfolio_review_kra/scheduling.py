"""The quarterly job (Celery Beat, daily 00:30 IST; Package 4). Thin and idempotent:

- every started quarter from Q4 2026 on gets its quarter-start snapshots (a missing one is rebuilt
  from the recorded history as of the quarter-start instant, never from current ownership);
- every CLOSED quarter gets its stored result once.
Repeating the job, running it late, or running two at once creates nothing twice: snapshots are
unique
per (quarter, RM) and results per (snapshot, sequence), and an existing row is never touched.
A no-op while PORTFOLIO_REVIEW_TRACKER_ENABLED is off. Nothing here touches a KRA table."""

import logging

from django.utils import timezone

from apps.org.models import Employee

from . import completion, quarters, snapshots
from .flags import tracker_enabled
from .models import QuarterAssignmentSnapshot

logger = logging.getLogger(__name__)


def _quarters_up_to(current):
    quarter = quarters.Quarter(quarters.FIRST_INFORMATIONAL)
    while quarter.start <= current.start:
        yield quarter
        quarter = quarters.Quarter(quarter.next_start)


def _needs_snapshots(quarter) -> bool:
    """Cheap check so the daily run does not rebuild a finished quarter every day: nothing exists
    yet, or an active RM-department employee employed by then has no snapshot."""
    present = set(
        QuarterAssignmentSnapshot.objects.filter(quarter_start=quarter.start).values_list(
            "rm_id", flat=True
        )
    )
    if not present:
        return True
    expected = Employee.objects.filter(
        is_active=True, department__code=snapshots.RM_DEPARTMENT_CODE
    ).exclude(date_of_joining__gte=quarter.next_start)
    return expected.exclude(pk__in=present).exists()


def run_quarter_job(now=None) -> dict:
    if not tracker_enabled():
        return {"enabled": False}
    now = now or timezone.now()
    current = quarters.at(now)
    summary = {
        "enabled": True,
        "quarter": current.label,
        "snapshots_created": 0,
        "results_created": 0,
        "error": 0,
    }
    for quarter in _quarters_up_to(current):
        try:
            if _needs_snapshots(quarter):
                summary["snapshots_created"] += snapshots.ensure_snapshots(quarter, now)["created"]
            if quarter.is_closed(now):
                summary["results_created"] += completion.close_quarter(quarter, now)["created"]
        except Exception:  # one quarter's failure never stops the others; the heartbeat shows it
            summary["error"] += 1
            logger.exception("Portfolio review quarter job failed for %s", quarter.label)
    return summary
