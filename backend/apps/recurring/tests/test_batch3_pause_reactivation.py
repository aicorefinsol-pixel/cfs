"""Batch 3 (B3-1): pause / reactivation (plan revision 2.2, tests T1-*).

An occurrence that fell due while the schedule or its responsibility was paused is neither
generated nor recorded (no task, no MISSED row, no warning, no notification). Paused periods come
from the append-only audit log. Today is exempt: a same-day reactivation after the run time still
generates today's task with its ORIGINAL timing (no fresh SLA window). Genuine scheduler-outage
catch-up outside paused periods is unchanged. A paused one-off gets one audit-only note, written
by the per-minute run only. Pauses always go through the real services, so the audit rows are real.

Company calendar (seeded): Sundays off; 2nd and 4th Saturdays off. Feed Upload: 10:00, 2 h.
"""

from datetime import date, time
from unittest import mock

import pytest
from django.forms.models import model_to_dict

from apps.audit.models import AuditLog
from apps.audit.services import record
from apps.command_center.heartbeat import GENERATOR_JOB
from apps.command_center.models import SchedulerHeartbeat
from apps.notifications.models import Notification
from apps.overdue.models import OverdueCase
from apps.performance.kra_engine import _expected_gaps
from apps.recurring import generator
from apps.recurring import services as rs
from apps.recurring.models import RecurringSchedule, ScheduleOccurrence
from apps.recurring.tasks import generate_recurring_tasks
from apps.tasks.models import Task, TaskTemplate

from .scheduled_helpers import at, clock, duty, ist, only, run, task_of, tick

pytestmark = pytest.mark.django_db
NOTE = "recurring.once_skipped_paused"


def _feed():
    return TaskTemplate.objects.get(code="FEED_UPLOAD")


def _set_schedule(admin_user, schedule, *parts, **changes):
    with at(*parts):
        schedule.refresh_from_db()
        rs.update_schedule(actor=admin_user, schedule=schedule, version=schedule.version, **changes)


def _pause(admin_user, schedule, *parts):
    _set_schedule(admin_user, schedule, *parts, is_active=False)


def _resume(admin_user, schedule, *parts):
    _set_schedule(admin_user, schedule, *parts, is_active=True)


def _set_responsibility(admin_user, responsibility, active, *parts):
    with at(*parts):
        responsibility.refresh_from_db()
        rs.update_responsibility(
            actor=admin_user,
            responsibility=responsibility,
            version=responsibility.version,
            is_active=active,
        )


def _ledger(schedule):
    return [
        (str(d), s)
        for d, s in ScheduleOccurrence.objects.filter(schedule=schedule)
        .order_by("occurrence_date")
        .values_list("occurrence_date", "status")
    ]


def _tasks(schedule):
    return [
        str(d)
        for d in Task.objects.filter(schedule=schedule)
        .order_by("occurrence_date")
        .values_list("occurrence_date", flat=True)
    ]


def _warnings():
    return Notification.objects.filter(kind="SCHEDULE_WARNING").count()


def _notes(schedule):
    return AuditLog.objects.filter(
        action=NOTE, entity_type="recurring_schedule", entity_id=str(schedule.pk)
    )


def _monthly(admin_user, ops, day=5, start=date(2026, 1, 1)):
    return only(
        duty(
            ops["rahul_emp"],
            admin_user,
            template=_feed(),
            frequency="MONTHLY",
            day_of_month=day,
            start=start,
            policy="NEXT_WORKING_DAY",
        )
    )


def _daily(admin_user, ops, start):
    return only(duty(ops["rahul_emp"], admin_user, template=_feed(), start=start))


def _once(admin_user, ops, run_date, start=date(2026, 10, 1), end=date(2026, 10, 31)):
    return only(
        duty(
            ops["rahul_emp"],
            admin_user,
            template=_feed(),
            frequency="ONCE",
            run_date=run_date,
            start=start,
            end=end,
        )
    )


# --- T1-1 .. T1-4: no back-fill, no MISSED, no warnings -------------------------------------------


def test_t1_1_monthly_paused_months_are_not_back_generated(admin_user, ops):
    s = _monthly(admin_user, ops)
    for month in (1, 2, 3):
        run(2026, month, 9, 11, 0)
    _pause(admin_user, s, 2026, 3, 10, 9, 0)
    for month in (4, 5, 6, 7, 8, 9):
        run(2026, month, 9, 11, 0)  # the scheduler runs normally while the schedule is paused
    _resume(admin_user, s, 2026, 10, 12, 9, 0)
    w0 = _warnings()
    for minute in (1, 2):
        run(2026, 10, 12, 9, minute)
    tick(2026, 10, 12, 9, 3)
    assert _tasks(s) == ["2026-01-05", "2026-02-05", "2026-03-05"]  # nothing for Apr-Oct
    assert len(_ledger(s)) == 3
    assert _warnings() == w0
    assert (
        OverdueCase.objects.filter(
            task__schedule=s, task__occurrence_date__gt=date(2026, 3, 31)
        ).count()
        == 0
    )
    run(2026, 11, 5, 10, 0)
    assert _tasks(s)[-1] == "2026-11-05"  # normal again after the reactivation


def test_t1_2_responsibility_deactivated_and_reactivated(admin_user, ops):
    s = _monthly(admin_user, ops)
    run(2026, 1, 9, 11, 0)
    _set_responsibility(admin_user, s.responsibility, False, 2026, 1, 10, 9, 0)
    _set_responsibility(admin_user, s.responsibility, True, 2026, 10, 12, 9, 0)
    run(2026, 10, 12, 9, 1)
    assert _tasks(s) == ["2026-01-05"]
    assert _ledger(s) == [("2026-01-05", "GENERATED")]


def test_t1_3_daily_pause_records_no_missed_rows_and_today_is_generated(admin_user, ops):
    s = _daily(admin_user, ops, date(2026, 8, 31))
    run(2026, 8, 31, 11, 0)
    _pause(admin_user, s, 2026, 8, 31, 12, 0)
    _resume(admin_user, s, 2026, 10, 12, 9, 0)
    w0 = _warnings()
    run(2026, 10, 12, 9, 1)  # before today's run time
    assert _ledger(s) == [("2026-08-31", "GENERATED")]
    run(2026, 10, 12, 10, 0)
    assert _ledger(s) == [("2026-08-31", "GENERATED"), ("2026-10-12", "GENERATED")]
    assert _warnings() == w0


def test_t1_4_weekly_paused_slots_are_neither_missed_nor_late(admin_user, ops):
    s = only(
        duty(
            ops["rahul_emp"],
            admin_user,
            template=_feed(),
            frequency="WEEKLY",
            weekdays=[0, 3],
            start=date(2026, 9, 7),
            policy="NEXT_WORKING_DAY",
        )
    )
    run(2026, 9, 7, 11, 0)
    _pause(admin_user, s, 2026, 9, 7, 12, 0)
    _resume(admin_user, s, 2026, 10, 9, 9, 0)  # Friday
    run(2026, 10, 9, 9, 1)
    assert _ledger(s) == [("2026-09-07", "GENERATED")]
    run(2026, 10, 12, 10, 0)  # next Monday: normal
    assert _tasks(s) == ["2026-09-07", "2026-10-12"]


# --- T1-5: one-off inside a pause -----------------------------------------------------------------


@pytest.fixture
def paused_once(admin_user, ops):
    s = _once(admin_user, ops, date(2026, 10, 6))
    _pause(admin_user, s, 2026, 10, 2, 9, 0)
    _resume(admin_user, s, 2026, 10, 12, 9, 0)
    return s


def test_t1_5_paused_one_off_gets_one_audit_note_and_nothing_else(paused_once):
    s = paused_once
    w0, n0 = _warnings(), Notification.objects.count()
    run(2026, 10, 12, 9, 1)
    assert _tasks(s) == [] and _ledger(s) == []
    assert Notification.objects.count() == n0 and _warnings() == w0
    note = _notes(s).get()
    assert note.actor_user.email == generator.SCHEDULER_EMAIL
    assert note.old_value is None
    assert note.new_value == {
        "outcome": "NOT_GENERATED",
        "occurrence_date": "2026-10-06",
        "reason": "PAUSED",
    }
    ctx = note.context
    assert ctx["source"] == "scheduler" and ctx["schedule_id"] == s.pk
    assert ctx["responsibility_id"] == s.responsibility_id
    assert ctx["occurrence_date"] == "2026-10-06"
    assert ctx["scheduled_at"] == ist(2026, 10, 6, 10, 0).isoformat()
    assert ctx["paused_from"] == ist(2026, 10, 2, 9, 0).isoformat()
    assert ctx["paused_to"] == ist(2026, 10, 12, 9, 0).isoformat()
    assert ctx["detail"] == generator.ONCE_PAUSED_DETAIL


def test_t1_5a_note_is_written_once_however_many_runs(paused_once):
    s = paused_once
    for minute in range(1, 7):
        run(2026, 10, 12, 9, minute)
    with at(2026, 10, 12, 11, 0):
        generator.generate_today(s.responsibility)
    run(2026, 10, 13, 10, 0)
    assert _notes(s).count() == 1
    assert _tasks(s) == [] and _ledger(s) == []


def test_t1_5b_check_under_lock_refuses_a_second_note(paused_once):
    """Deterministic half of T1-5b: two runs compute the marker before either writes; the
    second one finds the note under the schedule lock and writes nothing. (The threaded half is
    in test_batch3_concurrency.py.)"""
    s = paused_once
    scheduler = generator.scheduler_user()
    with at(2026, 10, 12, 9, 1):
        first = generator._paused_once(s, generator.timezone.now())
        second = generator._paused_once(s, generator.timezone.now())
        assert first == second and first is not None
        assert generator._record_once_paused(s, first, scheduler) is True
        assert generator._record_once_paused(s, second, scheduler) is False
        assert generator._paused_once(s, generator.timezone.now()) is None  # early exit
    assert _notes(s).count() == 1


def test_t1_5c_note_failure_fails_the_run_then_the_retry_writes_one_note(
    admin_user, ops, paused_once
):
    s = paused_once
    other = duty(ops["amit_emp"], admin_user, template=_feed(), start=date(2026, 10, 12))
    real = generator.record

    def failing(*args, **kwargs):
        if kwargs.get("action") == NOTE:
            raise RuntimeError("audit store unavailable")
        return real(*args, **kwargs)

    with mock.patch.object(generator, "record", side_effect=failing):
        with at(2026, 10, 12, 10, 1), pytest.raises(generator.GenerationIncomplete) as failure:
            generate_recurring_tasks()
    assert failure.value.schedule_ids == [s.pk]
    assert _notes(s).count() == 0 and _tasks(s) == [] and _ledger(s) == []
    assert _tasks(other) == ["2026-10-12"]  # the other schedule was still processed
    beat = SchedulerHeartbeat.objects.get(job=GENERATOR_JOB)
    assert beat.last_status == SchedulerHeartbeat.STATUS_FAILED
    assert "first error: RuntimeError: audit store unavailable" in beat.last_error
    with at(2026, 10, 12, 10, 2):
        generate_recurring_tasks()
    beat.refresh_from_db()
    assert beat.last_status == SchedulerHeartbeat.STATUS_SUCCESS
    assert _notes(s).count() == 1 and _tasks(s) == [] and _ledger(s) == []


def test_t1_5d_generate_today_never_writes_the_note(paused_once):
    s = paused_once
    with at(2026, 10, 12, 11, 0):
        result = generator.generate_today(s.responsibility)
    assert [r["result"] for r in result] == ["not_due"]
    assert _notes(s).count() == 0 and _tasks(s) == [] and _ledger(s) == []


def test_t1_5e_one_off_missed_by_an_outage_only_is_generated_late(admin_user, ops):
    s = _once(admin_user, ops, date(2026, 10, 6))
    run(2026, 10, 12, 9, 1)  # the scheduler was down on 6 Oct; no pause
    assert _tasks(s) == ["2026-10-06"] and _notes(s).count() == 0


def test_t1_5f_one_off_today_reactivated_after_its_run_time_is_generated(admin_user, ops):
    s = _once(admin_user, ops, date(2026, 10, 12))
    _pause(admin_user, s, 2026, 10, 12, 9, 0)
    _resume(admin_user, s, 2026, 10, 12, 14, 0)
    run(2026, 10, 12, 14, 1)
    assert _tasks(s) == ["2026-10-12"] and _notes(s).count() == 0
    assert clock(task_of(s)).start_at == ist(2026, 10, 12, 10, 0)


# --- T1-6 .. T1-9 -------------------------------------------------------------------------------


def test_t1_6_same_day_reactivation_keeps_the_original_timing(admin_user, ops):
    s = _daily(admin_user, ops, date(2026, 10, 5))
    run(2026, 10, 5, 10, 0)
    _pause(admin_user, s, 2026, 10, 6, 9, 0)
    _resume(admin_user, s, 2026, 10, 6, 14, 0)
    run(2026, 10, 6, 14, 1)
    task = task_of(s, date(2026, 10, 6))
    res = clock(task)
    assert (res.start_at, res.due_at) == (ist(2026, 10, 6, 10, 0), ist(2026, 10, 6, 12, 0))
    facts = AuditLog.objects.get(
        action="recurring.task_generated",
        entity_id=str(
            ScheduleOccurrence.objects.get(schedule=s, occurrence_date=date(2026, 10, 6)).pk
        ),
    ).context
    assert facts["resolution_overdue_on_arrival"] is True and facts["recovered"] is True


def test_t1_7_paused_yesterday_reactivated_today(admin_user, ops):
    s = _daily(admin_user, ops, date(2026, 10, 5))
    run(2026, 10, 5, 10, 0)
    _pause(admin_user, s, 2026, 10, 6, 9, 0)
    _resume(admin_user, s, 2026, 10, 7, 11, 0)
    run(2026, 10, 7, 11, 1)
    assert _ledger(s) == [("2026-10-05", "GENERATED"), ("2026-10-07", "GENERATED")]
    assert clock(task_of(s, date(2026, 10, 7))).start_at == ist(2026, 10, 7, 10, 0)


def test_t1_8_outage_outside_the_pause_is_handled_as_today(admin_user, ops):
    s = _daily(admin_user, ops, date(2026, 10, 5))
    _pause(admin_user, s, 2026, 10, 7, 9, 0)  # scheduler down 5-6 Oct, before the pause
    _resume(admin_user, s, 2026, 10, 8, 9, 0)
    run(2026, 10, 8, 10, 0)
    assert _ledger(s) == [
        ("2026-10-05", "MISSED"),
        ("2026-10-06", "MISSED"),
        ("2026-10-08", "GENERATED"),
    ]  # 7 Oct (paused) not recorded


def test_t1_9_several_pause_cycles_and_an_outage(admin_user, ops):
    s = _monthly(admin_user, ops)
    _pause(admin_user, s, 2026, 2, 1, 9, 0)
    _resume(admin_user, s, 2026, 4, 1, 9, 0)
    _pause(admin_user, s, 2026, 5, 1, 9, 0)
    _resume(admin_user, s, 2026, 7, 1, 9, 0)
    run(2026, 10, 12, 9, 1)  # the scheduler was down all year: genuine catch-up outside pauses
    assert _tasks(s) == [
        "2026-01-05",
        "2026-04-06",
        "2026-07-06",
        "2026-08-05",
        "2026-09-05",
        "2026-10-05",
    ]  # Feb, Mar, May, Jun fell in pauses
    run(2026, 10, 12, 9, 2)
    assert len(_tasks(s)) == 6  # idempotent


# --- T1-10 .. T1-12: interval reconstruction ------------------------------------------------------


def test_t1_10_exact_boundaries(admin_user, ops):
    paused_at_due = _daily(admin_user, ops, date(2026, 10, 5))
    run(2026, 10, 5, 10, 0)
    _pause(admin_user, paused_at_due, 2026, 10, 6, 10, 0)  # exactly the due moment
    _resume(admin_user, paused_at_due, 2026, 10, 7, 9, 0)
    run(2026, 10, 7, 9, 1)
    assert _ledger(paused_at_due) == [("2026-10-05", "GENERATED")]  # 6 Oct: paused, nothing
    resumed_at_due = duty(ops["amit_emp"], admin_user, template=_feed(), start=date(2026, 10, 5))
    run(2026, 10, 5, 10, 1)
    _pause(admin_user, resumed_at_due, 2026, 10, 5, 12, 0)
    _resume(admin_user, resumed_at_due, 2026, 10, 6, 10, 0)  # exactly the due moment
    run(2026, 10, 7, 9, 1)  # the scheduler was down on 6 Oct after the reactivation
    assert ("2026-10-06", "MISSED") in _ledger(resumed_at_due)  # not paused: outage rule


@pytest.mark.usefixtures("second_saturday_off")
def test_t1_11_pre_window_state_is_read_per_entity(admin_user, ops):
    s = _daily(admin_user, ops, date(2026, 7, 1))
    _pause(admin_user, s, 2026, 8, 1, 9, 0)  # both pauses begin before the 31-day window
    _set_responsibility(admin_user, s.responsibility, False, 2026, 8, 15, 9, 0)
    _set_responsibility(admin_user, s.responsibility, True, 2026, 10, 1, 9, 0)
    _resume(admin_user, s, 2026, 10, 5, 9, 0)
    run(2026, 10, 12, 10, 0)
    assert _ledger(s) == [
        ("2026-10-05", "MISSED"),
        ("2026-10-06", "MISSED"),
        ("2026-10-07", "MISSED"),
        ("2026-10-08", "MISSED"),
        ("2026-10-09", "MISSED"),
        ("2026-10-12", "GENERATED"),
    ]


def test_t1_12_combined_edit_and_defensive_created_paused(admin_user, ops):
    combined = _daily(admin_user, ops, date(2026, 10, 5))
    run(2026, 10, 5, 10, 0)
    _set_schedule(admin_user, combined, 2026, 10, 5, 12, 0, is_active=False, title="Renamed")
    assert AuditLog.objects.filter(
        entity_type="recurring_schedule",
        entity_id=str(combined.pk),
        action="schedule.updated",
        new_value__is_active=False,
    ).exists()
    _set_schedule(admin_user, combined, 2026, 10, 8, 9, 0, is_active=True, title="Back")
    run(2026, 10, 8, 10, 0)
    assert _ledger(combined) == [("2026-10-05", "GENERATED"), ("2026-10-08", "GENERATED")]
    # Defensive: a schedule created paused (not possible through the app's API) whose
    # schedule.created row says is_active=false.
    created = duty(ops["amit_emp"], admin_user, template=_feed(), start=date(2026, 10, 5))
    RecurringSchedule.objects.filter(pk=created.pk).update(is_active=False)
    with at(2026, 10, 5, 8, 0):
        record(
            action="schedule.created",
            entity_type="recurring_schedule",
            entity_id=created.pk,
            actor=admin_user,
            new={"is_active": False},
        )
    _resume(admin_user, created, 2026, 10, 8, 9, 0)
    run(2026, 10, 8, 10, 1)
    assert _ledger(created) == [("2026-10-08", "GENERATED")]


# --- T1-13 .. T1-15: KRA, history, idempotency ---------------------------------------------------


class _Component:
    def __init__(self, responsibility):
        self.responsibility_id = responsibility.pk
        self.responsibility = responsibility


def test_t1_13_paused_period_creates_no_kra_generation_gaps(admin_user, ops):
    s = _daily(admin_user, ops, date(2026, 9, 1))
    run(2026, 9, 1, 11, 0)
    _pause(admin_user, s, 2026, 9, 1, 12, 0)
    _resume(admin_user, s, 2026, 10, 12, 9, 0)
    run(2026, 10, 12, 10, 0)
    component = _Component(s.responsibility)
    assert _expected_gaps(ops["rahul_emp"], component, date(2026, 9, 1), date(2026, 9, 30)) == []
    assert _expected_gaps(ops["rahul_emp"], component, date(2026, 10, 1), date(2026, 10, 31)) == []


def test_t1_14_existing_missed_rows_and_audit_history_are_unchanged(admin_user, ops):
    s = _daily(admin_user, ops, date(2026, 10, 1))
    run(2026, 10, 7, 10, 0)  # an earlier outage: 1, 2, 3, 5, 6 Oct recorded MISSED
    before_rows = [
        model_to_dict(r) for r in ScheduleOccurrence.objects.filter(schedule=s).order_by("id")
    ]
    before_audit = list(AuditLog.objects.order_by("id").values_list("id", "action", "new_value"))
    _pause(admin_user, s, 2026, 10, 7, 12, 0)
    _resume(admin_user, s, 2026, 10, 9, 9, 0)
    for minute in (1, 2):
        run(2026, 10, 9, 10, minute)
    after_rows = [
        model_to_dict(r) for r in ScheduleOccurrence.objects.filter(schedule=s).order_by("id")
    ]
    assert after_rows[: len(before_rows)] == before_rows  # field for field
    after_audit = list(AuditLog.objects.order_by("id").values_list("id", "action", "new_value"))
    assert after_audit[: len(before_audit)] == before_audit  # only grows
    assert len(after_audit) > len(before_audit)


def test_t1_15_repeated_runs_and_generate_today_agree(admin_user, ops):
    s = _monthly(admin_user, ops, start=date(2026, 9, 1))
    run(2026, 9, 7, 11, 0)
    _pause(admin_user, s, 2026, 9, 8, 9, 0)
    _resume(admin_user, s, 2026, 10, 12, 9, 0)
    for minute in (1, 2, 3):
        run(2026, 10, 12, 9, minute)
    ledger = _ledger(s)
    with at(2026, 10, 12, 11, 0):
        result = generator.generate_today(s.responsibility)
    assert [r["result"] for r in result] == ["not_due"]
    assert _ledger(s) == ledger == [("2026-09-05", "GENERATED")]  # 5 Sep: a working Saturday
    assert Task.objects.filter(schedule=s).count() == 1


def test_t1_15b_schedule_never_paused_is_unaffected(admin_user, ops):
    s = _daily(admin_user, ops, date(2026, 10, 5))
    run(2026, 10, 7, 10, 0)
    assert _ledger(s) == [
        ("2026-10-05", "MISSED"),
        ("2026-10-06", "MISSED"),
        ("2026-10-07", "GENERATED"),
    ]
    assert time(10, 0) == s.run_time
