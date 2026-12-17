"""Calendar change -> recurring occurrences (Dec 2026).

How the generator works matters here: an occurrence is created only when its business date arrives
(daily / monthly / weekly / once all resolve the date through calendars.services at that moment).
So a holiday or special working day declared BEFORE a future date needs no rewriting: the date is
simply resolved with the new calendar when it comes, and no future task can be left on a
non-working day. The only rows a calendar change can affect are occurrences that ALREADY exist for
today or a later date (e.g. today's task, generated this morning, when HR declares today a holiday
in the afternoon). Those are handled here, in the calendar change's own transaction:

  * only occurrences whose task has NOT started are touched (PENDING, not acknowledged, not
    started, not completed / cancelled); a started, acknowledged or finished task is never moved;
  * past dates are never touched (history, finalized months);
  * the schedule's own non-working-day policy decides the new date (NEXT / PREVIOUS working day;
    SKIP, and every DAILY schedule, suppress the occurrence: its task is cancelled and its ledger
    row kept as SKIPPED);
  * the SAME ledger row and task move (identity kept): occurrence_date becomes the new business
  date,
    `original_date` keeps the date it was generated for, the task title / date follow, the current
    SLA
    clocks are stopped as RESCHEDULED (history kept) and equivalent clocks start at the new
    scheduled
    time. Nothing is deleted and no second task or ledger row is created;
  * two occurrences of one schedule that would land on one date: the one already there is kept and
  the
    moved one is suppressed (deterministic, audited, never a duplicate task);
  * a moved occurrence returns to its original date when the calendar makes that date working again;
  * every decision is audited with the old and new date and the actor.
"""

from django.db import transaction
from django.utils import timezone

from apps.calendars.services import CalendarError, is_working_day, resolve_scheduled_date
from apps.core.timeutils import ist_datetime, to_ist

from .models import Frequency, OccurrenceStatus, ScheduleOccurrence


def _unstarted(task) -> bool:
    from apps.tasks.models import TaskStatus

    return (
        task is not None
        and task.status == TaskStatus.PENDING
        and task.acknowledged_at is None
        and task.started_at is None
        and task.completed_at is None
        and task.source == "SCHEDULED"
    )


def _audit(action, occ, actor, **extra):
    from .generator import _audit as audit

    audit(
        action,
        occ,
        actor,
        new={"status": occ.status, "occurrence_date": occ.occurrence_date.isoformat()},
        extra=extra,
    )


def _restart_clocks(task, old_date, new_date, now):
    """Stop the task's current clocks as RESCHEDULED (kept for history) and start equivalent clocks
    at the new scheduled time. Same rule, snapshot, trigger and assignment as before."""
    from apps.sla import engine
    from apps.sla.models import StopReason, TaskSla

    for clock in list(TaskSla.objects.select_for_update().filter(task=task, is_current=True)):
        snap = clock.rule_snapshot
        kind, rule, trigger, assignment = clock.kind, clock.rule, clock.trigger, clock.assignment
        clock.stopped_at, clock.stop_reason, clock.is_current = now, StopReason.RESCHEDULED, False
        clock.save(update_fields=["stopped_at", "stop_reason", "is_current"])
        start = ist_datetime(new_date, task.schedule.run_time)
        TaskSla.objects.create(
            task=task,
            kind=kind,
            rule=rule,
            rule_snapshot=snap,
            trigger=trigger,
            assignment=assignment,
            start_at=start,
            due_at=engine.compute_due(snap, start),
        )


def _move(occ, task, new_date, actor, now, summary, reason):
    from apps.tasks.services import _audit as task_audit
    from apps.tasks.services import _save

    old = occ.occurrence_date
    occ.original_date = None if new_date == occ.original_date else (occ.original_date or old)
    occ.occurrence_date, occ.rescheduled_at = new_date, now
    occ.save(update_fields=["occurrence_date", "original_date", "rescheduled_at"])
    task.occurrence_date = new_date
    task.title = task.title.replace(f"{old:%d %b %Y}", f"{new_date:%d %b %Y}")
    _save(task, ["occurrence_date", "title"])
    _restart_clocks(task, old, new_date, now)
    task_audit(
        "task.rescheduled",
        task,
        actor,
        old={"occurrence_date": old.isoformat()},
        new={"occurrence_date": new_date.isoformat()},
        extra={"reason": reason},
    )
    _audit(
        "recurring.occurrence_rescheduled",
        occ,
        actor,
        old_date=old.isoformat(),
        new_date=new_date.isoformat(),
        reason=reason,
        task_id=task.pk,
    )
    summary["moved"] += 1
    summary["details"].append(
        {"schedule": occ.schedule_id, "from": old.isoformat(), "to": new_date.isoformat()}
    )


def _suppress(occ, task, actor, now, summary, reason, merged_into=None):
    from apps.sla import services as sla
    from apps.tasks.models import TaskStatus
    from apps.tasks.services import _audit as task_audit
    from apps.tasks.services import _save

    old_status = task.status
    task.status, task.cancelled_reason, task.cancelled_at = TaskStatus.CANCELLED, reason[:500], now
    _save(task, ["status", "cancelled_reason", "cancelled_at"])
    sla.on_cancelled(task, now)
    task_audit(
        "task.cancelled",
        task,
        actor,
        old={"status": old_status},
        new={"status": task.status, "reason": reason},
        extra={"source": "calendar_change"},
    )
    occ.status, occ.detail = OccurrenceStatus.SKIPPED, reason[:500]
    occ.save(update_fields=["status", "detail"])
    _audit(
        "recurring.occurrence_suppressed",
        occ,
        actor,
        reason=reason,
        task_id=task.pk,
        merged_into=merged_into,
    )
    summary["suppressed"] += 1
    summary["details"].append(
        {
            "schedule": occ.schedule_id,
            "date": occ.occurrence_date.isoformat(),
            "suppressed": True,
            "merged_into": merged_into,
        }
    )


def apply_calendar_change(*, actor, dates, now=None) -> dict:
    """Re-evaluate the existing, unstarted occurrences affected by a change of `dates`. Returns
    {"moved", "suppressed", "kept", "details"}. Safe to call twice (idempotent)."""
    from apps.tasks.models import Task

    now = now or timezone.now()
    today = to_ist(now).date()
    summary = {"moved": 0, "suppressed": 0, "kept": 0, "details": []}
    dates = {d for d in dates if d >= today}
    if not dates:
        return summary
    with transaction.atomic():
        # 1. Occurrences sitting on a date that is now NON-working.
        for day in sorted(dates):
            if is_working_day(day):
                continue
            rows = (
                ScheduleOccurrence.objects.select_for_update(of=("self",))
                .select_related("schedule")
                .filter(occurrence_date=day, status=OccurrenceStatus.GENERATED, task__isnull=False)
                .order_by("id")
            )
            for occ in rows:
                task = (
                    Task.objects.select_for_update(of=("self",))
                    .select_related("schedule")
                    .get(pk=occ.task_id)
                )
                if not _unstarted(task):
                    summary["kept"] += 1
                    continue
                try:
                    target = resolve_scheduled_date(day, occ.schedule.non_working_day_policy)
                except CalendarError:
                    summary["kept"] += 1
                    continue
                if occ.schedule.frequency == Frequency.DAILY:
                    # A daily responsibility is generated only on working days and has its own
                    # occurrence on the next one, so the non-working day's task is suppressed, not
                    # moved.
                    _suppress(
                        occ,
                        task,
                        actor,
                        now,
                        summary,
                        f"{day:%d %b %Y} became a non-working day; "
                        "daily work is generated on working days only.",
                    )
                elif target is None:
                    _suppress(
                        occ,
                        task,
                        actor,
                        now,
                        summary,
                        f"{day:%d %b %Y} became a non-working day "
                        "and the schedule skips such days.",
                    )
                elif target < today:
                    summary["kept"] += 1  # a past date is never a valid new date
                elif ScheduleOccurrence.objects.filter(
                    schedule=occ.schedule, occurrence_date=target
                ).exists():
                    _suppress(
                        occ,
                        task,
                        actor,
                        now,
                        summary,
                        f"Merged into the occurrence already on {target:%d %b %Y}.",
                        merged_into=target.isoformat(),
                    )
                else:
                    _move(
                        occ,
                        task,
                        target,
                        actor,
                        now,
                        summary,
                        f"{day:%d %b %Y} became a non-working day "
                        f"({occ.schedule.non_working_day_policy}).",
                    )
        # 2. Moved occurrences whose ORIGINAL date is working again go back to it.
        back = (
            ScheduleOccurrence.objects.select_for_update(of=("self",))
            .select_related("schedule")
            .filter(
                original_date__in=dates,
                status=OccurrenceStatus.GENERATED,
                task__isnull=False,
                occurrence_date__gte=today,
            )
            .order_by("id")
        )
        for occ in back:
            original = occ.original_date
            if not is_working_day(original) or original < today:
                continue
            if ScheduleOccurrence.objects.filter(
                schedule=occ.schedule, occurrence_date=original
            ).exists():
                continue
            task = (
                Task.objects.select_for_update(of=("self",))
                .select_related("schedule")
                .get(pk=occ.task_id)
            )
            if not _unstarted(task):
                summary["kept"] += 1
                continue
            _move(
                occ,
                task,
                original,
                actor,
                now,
                summary,
                f"{original:%d %b %Y} is a working day again.",
            )
    return summary
