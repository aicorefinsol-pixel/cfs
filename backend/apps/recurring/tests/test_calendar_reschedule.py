"""Dec 2026: a calendar change and the recurring responsibilities (generation on future dates,
rescheduling of existing unstarted occurrences, ledger identity, audit)."""

from datetime import date

import pytest
import time_machine

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.calendars import services as cal
from apps.recurring import generator, reschedule
from apps.recurring.models import RecurringSchedule, ScheduleOccurrence
from apps.sla.models import TaskSla
from apps.tasks.models import Task, TaskStatus

pytestmark = pytest.mark.django_db


@pytest.fixture
def hr(make_user):
    return make_user(roles.HR, email="hr@example.com")


def _monthly(resp, own, ops, *, day=7, policy="NEXT_WORKING_DAY", code="MAIL_CHECKING"):
    responsibility = resp(code)
    own(responsibility, ops["rahul_emp"])
    return RecurringSchedule.objects.create(
        responsibility=responsibility,
        title="Monthly check",
        frequency="MONTHLY",
        run_time="10:00",
        day_of_month=day,
        non_working_day_policy=policy,
        effective_from=date(2026, 10, 1),
    )


def _run(ist, *at):
    with time_machine.travel(ist(*at), tick=False):
        return generator.generate_due_occurrences()


def _occ(schedule, day):
    return ScheduleOccurrence.objects.get(schedule=schedule, occurrence_date=day)


def _change(ist, at, fn):
    with time_machine.travel(ist(*at), tick=False):
        return fn()


# --- future dates need no rewriting: the generator resolves them with the live calendar ---------


def test_a_future_holiday_moves_a_monthly_occurrence_to_the_next_working_day(
    resp, own, ops, ist, hr
):
    s = _monthly(resp, own, ops, day=20, policy="NEXT_WORKING_DAY")
    cal.add_day(actor=hr, day=date(2026, 10, 20), kind="HOLIDAY", name="Festival")
    _run(ist, 2026, 10, 20, 10, 5)
    assert not ScheduleOccurrence.objects.filter(
        schedule=s, occurrence_date=date(2026, 10, 20)
    ).exists()
    _run(ist, 2026, 10, 21, 10, 5)
    assert _occ(s, date(2026, 10, 21)).task.title.endswith("21 Oct 2026")
    _run(ist, 2026, 10, 21, 10, 6)  # a second run: idempotent
    assert (
        ScheduleOccurrence.objects.filter(schedule=s).count() == 1
        and Task.objects.filter(schedule=s).count() == 1
    )


def test_previous_working_day_policy_and_skip_policy_on_a_future_holiday(resp, own, ops, ist, hr):
    prev = _monthly(resp, own, ops, day=22, policy="PREVIOUS_WORKING_DAY", code="MAIL_CHECKING")
    skip = RecurringSchedule.objects.create(
        responsibility=prev.responsibility,
        title="Skip one",
        frequency="MONTHLY",
        run_time="10:00",
        day_of_month=22,
        non_working_day_policy="SKIP",
        effective_from=date(2026, 10, 1),
    )
    cal.add_day(actor=hr, day=date(2026, 10, 22), kind="HOLIDAY", name="Holiday")
    _run(ist, 2026, 10, 21, 10, 5)
    assert _occ(prev, date(2026, 10, 21))  # moved back to Wednesday
    _run(ist, 2026, 10, 22, 10, 5)
    _run(ist, 2026, 10, 23, 10, 5)
    assert not ScheduleOccurrence.objects.filter(
        schedule=skip
    ).exists()  # SKIP: nothing on a holiday


def test_a_special_working_day_generates_daily_work_on_a_sunday(owners_daily, ist, hr):
    cal.add_day(actor=hr, day=date(2026, 10, 11), kind="SPECIAL_WORKING_DAY", name="Closing")
    assert _run(ist, 2026, 10, 11, 10, 0)["generated"] >= 1
    assert Task.objects.filter(occurrence_date=date(2026, 10, 11)).exists()


@pytest.fixture
def owners_daily(resp, own, ops):
    own(resp("FEED_UPLOAD"), ops["rahul_emp"])


# --- existing unstarted occurrences ---------------------------------------------------------------


def test_a_holiday_declared_after_generation_moves_an_unstarted_task_keeping_its_identity(
    resp, own, ops, ist, hr
):
    s = _monthly(resp, own, ops, day=7, policy="NEXT_WORKING_DAY")
    _run(ist, 2026, 10, 7, 10, 0)
    occ = _occ(s, date(2026, 10, 7))
    task_id, occ_id = occ.task_id, occ.pk
    old_clock = TaskSla.objects.filter(task_id=task_id, is_current=True).first()
    out = _change(
        ist,
        (2026, 10, 7, 15, 0),
        lambda: cal.add_day(actor=hr, day=date(2026, 10, 7), kind="HOLIDAY", name="Local holiday"),
    )
    assert out.reschedule["moved"] == 1
    occ.refresh_from_db()
    assert occ.pk == occ_id and occ.task_id == task_id  # same ledger row, same task
    assert occ.occurrence_date == date(2026, 10, 8) and occ.original_date == date(2026, 10, 7)
    task = Task.objects.get(pk=task_id)
    assert task.occurrence_date == date(2026, 10, 8) and task.title.endswith("08 Oct 2026")
    new_clock = TaskSla.objects.get(task_id=task_id, kind=old_clock.kind, is_current=True)
    assert new_clock.pk != old_clock.pk and new_clock.start_at == ist(2026, 10, 8, 10, 0)
    old_clock.refresh_from_db()
    assert old_clock.is_current is False and old_clock.stop_reason == "RESCHEDULED"  # history kept
    assert (
        Task.objects.filter(schedule=s).count() == 1
        and ScheduleOccurrence.objects.filter(schedule=s).count() == 1
    )
    # the generator on the new date does not create a second task
    _run(ist, 2026, 10, 8, 10, 5)
    assert Task.objects.filter(schedule=s).count() == 1
    actions = set(
        AuditLog.objects.filter(
            action__in=["recurring.occurrence_rescheduled", "task.rescheduled"]
        ).values_list("action", flat=True)
    )
    assert actions == {"recurring.occurrence_rescheduled", "task.rescheduled"}
    row = AuditLog.objects.get(action="recurring.occurrence_rescheduled")
    assert (
        row.actor_user_id == hr.pk
        and row.context["old_date"] == "2026-10-07"
        and row.context["new_date"] == "2026-10-08"
    )


def test_removing_the_holiday_returns_the_task_to_its_original_date(resp, own, ops, ist, hr):
    s = _monthly(resp, own, ops, day=7)
    _run(ist, 2026, 10, 7, 10, 0)
    entry = _change(
        ist,
        (2026, 10, 7, 15, 0),
        lambda: cal.add_day(actor=hr, day=date(2026, 10, 7), kind="HOLIDAY", name="H"),
    )
    assert _occ(s, date(2026, 10, 8))
    out = _change(ist, (2026, 10, 7, 16, 0), lambda: cal.remove_day(actor=hr, entry=entry))
    assert out["moved"] == 1
    occ = _occ(s, date(2026, 10, 7))
    assert occ.original_date is None and occ.task.occurrence_date == date(2026, 10, 7)


def test_a_started_acknowledged_or_completed_task_is_never_moved(resp, own, ops, ist, hr):
    s = _monthly(resp, own, ops, day=7)
    _run(ist, 2026, 10, 7, 10, 0)
    Task.objects.filter(schedule=s).update(
        status=TaskStatus.IN_PROGRESS, started_at=ist(2026, 10, 7, 11, 0)
    )
    out = _change(
        ist,
        (2026, 10, 7, 15, 0),
        lambda: cal.add_day(actor=hr, day=date(2026, 10, 7), kind="HOLIDAY", name="H"),
    )
    assert out.reschedule["moved"] == 0 and out.reschedule["kept"] == 1
    assert _occ(s, date(2026, 10, 7)).task.occurrence_date == date(2026, 10, 7)


def test_skip_and_daily_suppress_without_deleting_history(resp, own, ops, ist, hr):
    s = _monthly(resp, own, ops, day=7, policy="SKIP")
    _run(ist, 2026, 10, 7, 10, 0)
    out = _change(
        ist,
        (2026, 10, 7, 15, 0),
        lambda: cal.add_day(actor=hr, day=date(2026, 10, 7), kind="HOLIDAY", name="H"),
    )
    assert out.reschedule["suppressed"] >= 1
    occ = _occ(s, date(2026, 10, 7))
    assert occ.status == "SKIPPED" and occ.task.status == TaskStatus.CANCELLED  # row and task kept
    assert not ScheduleOccurrence.objects.filter(
        schedule=s, occurrence_date=date(2026, 10, 8)
    ).exists()


def test_two_occurrences_that_meet_on_one_date_keep_one_task(resp, own, ops, ist, hr):
    s = _monthly(resp, own, ops, day=7)
    _run(ist, 2026, 10, 7, 10, 0)
    other = Task.objects.get(schedule=s)  # occurrence on the 7th
    # an occurrence of the SAME schedule already sits on the 8th (e.g. an earlier correction)
    ScheduleOccurrence.objects.create(
        schedule=s, occurrence_date=date(2026, 10, 8), status="SKIPPED", detail="x"
    )
    out = _change(
        ist,
        (2026, 10, 7, 15, 0),
        lambda: cal.add_day(actor=hr, day=date(2026, 10, 7), kind="HOLIDAY", name="H"),
    )
    # (the seeded daily schedules of the same day are suppressed too, so count only this schedule)
    mine = [d for d in out.reschedule["details"] if d["schedule"] == s.pk]
    assert mine == [
        {"schedule": s.pk, "date": "2026-10-07", "suppressed": True, "merged_into": "2026-10-08"}
    ]
    assert out.reschedule["moved"] == 0
    assert (
        Task.objects.filter(schedule=s).count() == 1
        and Task.objects.get(pk=other.pk).status == TaskStatus.CANCELLED
    )


def test_past_dates_are_never_touched_and_the_service_is_idempotent(resp, own, ops, ist, hr):
    s = _monthly(resp, own, ops, day=7)
    _run(ist, 2026, 10, 7, 10, 0)
    with time_machine.travel(ist(2026, 10, 9, 9, 0), tick=False):
        assert reschedule.apply_calendar_change(actor=hr, dates=[date(2026, 10, 7)])["moved"] == 0
    assert _occ(s, date(2026, 10, 7)).original_date is None
    _change(
        ist,
        (2026, 10, 7, 15, 0),
        lambda: cal.add_day(actor=hr, day=date(2026, 10, 7), kind="HOLIDAY", name="H"),
    )
    with time_machine.travel(ist(2026, 10, 7, 15, 1), tick=False):
        again = reschedule.apply_calendar_change(actor=hr, dates=[date(2026, 10, 7)])
    assert again["moved"] == 0 and Task.objects.filter(schedule=s).count() == 1


def test_a_date_in_a_finalized_month_cannot_be_changed(hr, ops):
    from apps.calendars.services import CalendarPeriodFinalized
    from apps.performance.models import MonthlyPerformance

    MonthlyPerformance.objects.create(
        employee=ops["amit_emp"],
        year=2026,
        month=9,
        period_start=date(2026, 9, 1),
        period_end=date(2026, 9, 30),
        status="FINALIZED",
    )
    with pytest.raises(CalendarPeriodFinalized):
        cal.add_day(actor=hr, day=date(2026, 9, 14), kind="HOLIDAY", name="Late")
    assert (
        not cal.CalendarDay.objects.filter(date=date(2026, 9, 14)).exists()
        if hasattr(cal, "CalendarDay")
        else True
    )


def test_a_move_across_a_month_boundary_does_not_suppress_the_next_month(resp, own, ops, ist, hr):
    s = _monthly(resp, own, ops, day=28, policy="NEXT_WORKING_DAY")
    RecurringSchedule.objects.filter(pk=s.pk).update(effective_from=date(2026, 12, 1))
    _run(ist, 2026, 12, 28, 10, 0)
    occ = _occ(s, date(2026, 12, 28))

    def holidays():
        for d in (
            date(2026, 12, 28),
            date(2026, 12, 29),
            date(2026, 12, 30),
            date(2026, 12, 31),
            date(2027, 1, 1),
        ):
            cal.add_day(actor=hr, day=d, kind="HOLIDAY", name="Break")

    _change(ist, (2026, 12, 28, 15, 0), holidays)
    occ.refresh_from_db()
    assert occ.occurrence_date == date(2027, 1, 2) and occ.original_date == date(2026, 12, 28)
    _run(ist, 2027, 1, 28, 10, 5)  # January's own occurrence is still generated
    assert ScheduleOccurrence.objects.filter(schedule=s, occurrence_date=date(2027, 1, 28)).exists()
