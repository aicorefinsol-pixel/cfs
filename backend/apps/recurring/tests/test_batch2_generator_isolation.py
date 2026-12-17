"""Batch 2 (12 Oct 2026), S-10: one responsibility's generator failure is isolated.

Before: an exception while working out one schedule's due dates (e.g. CalendarError) or while
recording a missed day aborted the whole pass, so every LATER schedule (by id) generated nothing
until the faulty one was fixed. Now each schedule is processed on its own; the failure is logged,
nothing of the failing schedule is half-written, the run is still reported as failed (exception
-> Celery task failure and FAILED heartbeat) after all other schedules were processed, and the
failing schedule is retried - and recovers - on the next run.
"""

import logging
from datetime import date, timedelta
from unittest import mock

import pytest

from apps.calendars import services as calendar_services
from apps.calendars.models import CalendarDay
from apps.command_center.heartbeat import GENERATOR_JOB
from apps.command_center.models import SchedulerHeartbeat
from apps.notifications.models import Notification
from apps.recurring import generator
from apps.recurring.models import RecurringSchedule, ScheduleOccurrence
from apps.recurring.tasks import generate_recurring_tasks
from apps.tasks.models import Task, TaskTemplate

from .scheduled_helpers import at, duty, run

pytestmark = pytest.mark.django_db


def _feed():
    return TaskTemplate.objects.get(code="FEED_UPLOAD")


def _pair(admin_user, ops):
    """A monthly schedule (lower id, processed first) and a daily schedule (processed after it)."""
    RecurringSchedule.objects.update(is_active=False)  # the seeded schedules stay out of the way
    broken = duty(
        ops["rahul_emp"],
        admin_user,
        template=_feed(),
        frequency="MONTHLY",
        day_of_month=21,
        start=date(2026, 10, 1),
        policy="NEXT_WORKING_DAY",
    )
    healthy = duty(ops["amit_emp"], admin_user, template=_feed(), start=date(2026, 10, 20))
    assert broken.pk < healthy.pk
    return broken, healthy


def _no_working_day_after_20_october():
    """61 holidays from 21 Oct: resolving 21 Oct to the next working day raises CalendarError."""
    calendar = calendar_services.company_calendar()
    CalendarDay.objects.bulk_create(
        CalendarDay(
            calendar=calendar,
            date=date(2026, 10, 21) + timedelta(days=n),
            kind="HOLIDAY",
            name="Misconfigured",
        )
        for n in range(calendar_services.SEARCH_LIMIT_DAYS + 1)
        if not CalendarDay.objects.filter(date=date(2026, 10, 21) + timedelta(days=n)).exists()
    )


def _remove_misconfiguration():
    CalendarDay.objects.filter(name="Misconfigured").delete()


def test_a_failing_schedule_does_not_stop_a_later_one(admin_user, ops, caplog):
    broken, healthy = _pair(admin_user, ops)
    _no_working_day_after_20_october()
    with caplog.at_level(logging.ERROR, logger="apps.recurring.generator"):
        with pytest.raises(generator.GenerationIncomplete) as failure:
            run(2026, 10, 20, 10, 5)
    assert failure.value.schedule_ids == [broken.pk]
    assert failure.value.summary["generated"] == 1
    # Before Batch 2 the later schedule generated nothing here.
    assert Task.objects.filter(schedule=healthy, occurrence_date=date(2026, 10, 20)).exists()
    assert not ScheduleOccurrence.objects.filter(schedule=broken).exists()  # nothing half-written
    assert any(
        f"Schedule {broken.pk} could not be processed" in r.getMessage()
        and r.exc_info
        and r.exc_info[0] is calendar_services.CalendarError
        for r in caplog.records
    )
    # Repeated runs stay idempotent for the healthy schedule and keep reporting the failure.
    with pytest.raises(generator.GenerationIncomplete):
        run(2026, 10, 20, 10, 6)
    assert Task.objects.filter(schedule=healthy).count() == 1


def test_the_failing_schedule_recovers_once_the_cause_is_fixed(admin_user, ops):
    broken, healthy = _pair(admin_user, ops)
    _no_working_day_after_20_october()
    with pytest.raises(generator.GenerationIncomplete):
        run(2026, 10, 20, 10, 5)
    _remove_misconfiguration()
    summary = run(2026, 10, 21, 10, 5)
    assert summary["generated"] == 2
    assert Task.objects.filter(schedule=broken, occurrence_date=date(2026, 10, 21)).exists()
    assert Task.objects.filter(schedule=healthy).count() == 2


def test_the_celery_task_still_fails_and_the_heartbeat_says_so(admin_user, ops):
    broken, healthy = _pair(admin_user, ops)
    _no_working_day_after_20_october()
    with at(2026, 10, 20, 10, 5):
        with pytest.raises(generator.GenerationIncomplete):
            generate_recurring_tasks()
    beat = SchedulerHeartbeat.objects.get(job=GENERATOR_JOB)
    assert beat.last_status == SchedulerHeartbeat.STATUS_FAILED
    assert beat.last_error.startswith("GenerationIncomplete: 1 schedule(s) could not be processed")
    assert str(broken.pk) in beat.last_error
    assert "first error: CalendarError: No working day" in beat.last_error  # the root cause
    assert Task.objects.filter(schedule=healthy).count() == 1  # processed in the same run
    _remove_misconfiguration()
    with at(2026, 10, 21, 10, 5):
        generate_recurring_tasks()
    beat.refresh_from_db()
    assert beat.last_status == SchedulerHeartbeat.STATUS_SUCCESS and beat.last_error == ""


def test_a_failure_while_recording_a_missed_day_is_isolated_and_retried(admin_user, ops):
    """The missed-day row and its warning are one transaction: a failing warning leaves no
    MISSED row behind, the other schedule is unaffected, and the next run records it."""
    RecurringSchedule.objects.update(is_active=False)
    first = duty(ops["rahul_emp"], admin_user, template=_feed(), start=date(2026, 10, 5))
    second = duty(ops["amit_emp"], admin_user, template=_feed(), start=date(2026, 10, 5))
    real = generator.notify_schedule_warning

    def failing_for_first(occurrence, reason):
        if occurrence.schedule_id == first.pk:
            raise RuntimeError("notification store unavailable")
        return real(occurrence, reason)

    with mock.patch.object(generator, "notify_schedule_warning", side_effect=failing_for_first):
        with pytest.raises(generator.GenerationIncomplete) as failure:
            run(2026, 10, 7, 10, 5)  # the scheduler was down on 5 and 6 Oct
    assert failure.value.schedule_ids == [first.pk]
    assert not ScheduleOccurrence.objects.filter(schedule=first).exists()
    assert sorted(
        ScheduleOccurrence.objects.filter(schedule=second).values_list("occurrence_date", "status")
    ) == [
        (date(2026, 10, 5), "MISSED"),
        (date(2026, 10, 6), "MISSED"),
        (date(2026, 10, 7), "GENERATED"),
    ]
    run(2026, 10, 7, 10, 6)
    assert sorted(
        ScheduleOccurrence.objects.filter(schedule=first).values_list("occurrence_date", "status")
    ) == [
        (date(2026, 10, 5), "MISSED"),
        (date(2026, 10, 6), "MISSED"),
        (date(2026, 10, 7), "GENERATED"),
    ]
    first_rows = ScheduleOccurrence.objects.filter(schedule=first, status="MISSED")
    warned = Notification.objects.filter(kind="SCHEDULE_WARNING")
    assert all(
        warned.filter(dedup_key__startswith=f"schedule:{row.pk}:").exists() for row in first_rows
    )


def test_a_generation_error_is_still_recorded_as_failed_without_failing_the_run(admin_user, ops):
    """The existing per-occurrence rule is unchanged: an error inside task creation is recorded
    as a FAILED occurrence (audited, reported) and the run itself succeeds."""
    RecurringSchedule.objects.update(is_active=False)
    schedule = duty(ops["rahul_emp"], admin_user, template=_feed(), start=date(2026, 10, 7))
    with mock.patch.object(generator, "create_scheduled_task", side_effect=RuntimeError("boom")):
        summary = run(2026, 10, 7, 10, 5)
    assert summary["failed"] == 1
    row = ScheduleOccurrence.objects.get(schedule=schedule)
    assert row.status == "FAILED"
