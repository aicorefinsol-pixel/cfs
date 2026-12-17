"""Batch 2 (12 Oct 2026), S-06 and S-07: one occurrence per period.

A monthly schedule holds at most one occurrence per calendar month and a weekly schedule one per
selected weekday in a week. A day/weekday change or a holiday declared after the fact therefore
never adds a second (back-dated) task to a period that already has one, while a period with no
occurrence at all - a genuine scheduler outage - is still caught up. Approved: a mid-month change
of the day applies from the next month. In a week that already has an occurrence, a weekday added
later is not back-generated for dates that were due before it was added. A period with NO
occurrence keeps the existing rule: it is generated, late if need be.

Company calendar (seeded): Sundays off, 2nd and 4th Saturdays off. Feed Upload: fixed time 10:00.
"""

from datetime import date

import pytest

from apps.calendars import services as calendar_services
from apps.recurring import generator
from apps.recurring import services as recurring_services
from apps.recurring.models import RecurringSchedule, ScheduleOccurrence
from apps.tasks.models import Task, TaskTemplate

from .scheduled_helpers import at, duty, only, run

pytestmark = pytest.mark.django_db


def _feed():
    return TaskTemplate.objects.get(code="FEED_UPLOAD")


def _monthly(admin_user, ops, day, start=date(2026, 1, 1), policy="NEXT_WORKING_DAY"):
    return only(
        duty(
            ops["rahul_emp"],
            admin_user,
            template=_feed(),
            frequency="MONTHLY",
            day_of_month=day,
            start=start,
            policy=policy,
        )
    )


def _weekly(admin_user, ops, weekdays, start=date(2026, 10, 5), policy="NEXT_WORKING_DAY"):
    return only(
        duty(
            ops["rahul_emp"],
            admin_user,
            template=_feed(),
            frequency="WEEKLY",
            weekdays=weekdays,
            start=start,
            policy=policy,
        )
    )


def _change(admin_user, schedule, *parts, **changes):
    with at(*parts):
        schedule.refresh_from_db()
        recurring_services.update_schedule(
            actor=admin_user, schedule=schedule, version=schedule.version, **changes
        )


def _dates(schedule):
    return [
        str(d)
        for d in Task.objects.filter(schedule=schedule)
        .order_by("occurrence_date")
        .values_list("occurrence_date", flat=True)
    ]


def _ledger(schedule):
    return sorted(
        (str(d), s)
        for d, s in ScheduleOccurrence.objects.filter(schedule=schedule).values_list(
            "occurrence_date", "status"
        )
    )


# --- S-06: monthly day change ------------------------------------------------------------------


def test_a_monthly_day_change_never_back_generates_the_months_already_done(admin_user, ops):
    """The audit probe: nine months generated on the 20th, then the day changed to the 22nd."""
    schedule = _monthly(admin_user, ops, 20)
    for month, day in (
        (1, 20),
        (2, 20),
        (3, 20),
        (4, 20),
        (5, 20),
        (6, 20),
        (7, 20),
        (8, 20),
        (9, 21),
    ):  # 20 Sep 2026 is a Sunday: moved to Monday 21 Sep
        run(2026, month, day, 10, 0)
    assert len(_dates(schedule)) == 9
    _change(admin_user, schedule, 2026, 10, 12, 9, 0, day_of_month=22)
    for minute in (1, 2):  # repeated runs as well
        run(2026, 10, 12, 9, minute)
    assert len(_dates(schedule)) == 9  # previously: 9 extra back-dated, overdue tasks
    run(2026, 10, 22, 10, 0)  # October had no occurrence yet: generated on the new day
    assert _dates(schedule)[-1] == "2026-10-22" and len(_dates(schedule)) == 10


def test_a_mid_month_day_change_applies_from_the_next_month(admin_user, ops):
    schedule = _monthly(admin_user, ops, 5, start=date(2026, 10, 1))
    run(2026, 10, 5, 10, 0)
    _change(admin_user, schedule, 2026, 10, 12, 9, 0, day_of_month=22)
    run(2026, 10, 22, 10, 0)
    assert _dates(schedule) == ["2026-10-05"]  # October already had its occurrence
    run(2026, 11, 23, 10, 0)  # 22 Nov 2026 is a Sunday: moved to Monday 23 Nov
    assert _dates(schedule) == ["2026-10-05", "2026-11-23"]


def test_a_genuine_monthly_outage_is_still_caught_up_once(admin_user, ops):
    schedule = _monthly(admin_user, ops, 20)
    for month in (1, 2, 3, 4, 5, 6):
        run(2026, month, 20, 10, 0)
    # The scheduler was down from July to September.
    run(2026, 10, 12, 9, 0)
    run(2026, 10, 12, 9, 1)
    assert _dates(schedule)[-3:] == ["2026-07-20", "2026-08-20", "2026-09-21"]
    assert len(_dates(schedule)) == 9


def test_an_outage_after_a_day_change_is_caught_up_on_the_new_day(admin_user, ops):
    schedule = _monthly(admin_user, ops, 20)
    for month in (1, 2, 3, 4, 5, 6):
        run(2026, month, 20, 10, 0)
    _change(admin_user, schedule, 2026, 6, 22, 9, 0, day_of_month=24)
    run(2026, 10, 12, 9, 0)  # outage July-September
    assert _dates(schedule)[5:] == ["2026-06-20", "2026-07-24", "2026-08-24", "2026-09-24"]


def test_a_date_moved_across_a_month_boundary_keeps_both_months(admin_user, ops):
    """28 Feb 2026 (4th Saturday, off) moves to Monday 2 Mar; March still gets its own task."""
    schedule = _monthly(admin_user, ops, 28, start=date(2026, 2, 1))
    run(2026, 3, 2, 10, 0)
    run(2026, 3, 30, 10, 0)  # 28 Mar (4th Saturday) -> 30 Mar (29 Mar is a Sunday)
    assert _dates(schedule) == ["2026-03-02", "2026-03-30"]


def test_a_day_change_after_a_cross_month_move_neither_duplicates_nor_loses_a_month(
    admin_user, ops
):
    """February's task moved to 2 Mar (28 Feb is an off Saturday); on 3 Mar the day becomes the
    10th. February must not get a second (10 Feb) task and March must still get 10 Mar."""
    schedule = _monthly(admin_user, ops, 28, start=date(2026, 2, 1))
    run(2026, 3, 2, 10, 0)
    _change(admin_user, schedule, 2026, 3, 3, 9, 0, day_of_month=10)
    run(2026, 3, 3, 10, 0)
    assert _dates(schedule) == ["2026-03-02"]
    run(2026, 3, 10, 10, 0)
    assert _dates(schedule) == ["2026-03-02", "2026-03-10"]


def test_a_month_without_an_occurrence_still_gets_one_after_a_change_to_a_past_day(admin_user, ops):
    """Existing rule kept (decision flagged in the Batch 2 report): on 10 Oct the day changes from
    the 28th to the 5th before October's task existed. October has no occurrence, so it gets one
    at once, for 5 Oct (late) - never none and never two; November follows the new day."""
    schedule = _monthly(admin_user, ops, 28, start=date(2026, 9, 1))
    run(2026, 9, 28, 10, 0)
    _change(admin_user, schedule, 2026, 10, 10, 9, 0, day_of_month=5)
    for day in (10, 28, 30):
        run(2026, 10, day, 10, 5)
    assert _dates(schedule) == ["2026-09-28", "2026-10-05"]
    run(2026, 11, 5, 10, 0)
    assert _dates(schedule) == ["2026-09-28", "2026-10-05", "2026-11-05"]


def test_a_day_changed_and_changed_back_adds_nothing(admin_user, ops):
    schedule = _monthly(admin_user, ops, 20, start=date(2026, 10, 1))
    run(2026, 10, 20, 10, 0)
    _change(admin_user, schedule, 2026, 10, 21, 9, 0, day_of_month=25)
    _change(admin_user, schedule, 2026, 10, 22, 9, 0, day_of_month=20)
    for day in (22, 26, 30):
        run(2026, 10, day, 10, 0)
    assert _dates(schedule) == ["2026-10-20"]
    run(2026, 11, 20, 10, 0)
    assert _dates(schedule) == ["2026-10-20", "2026-11-20"]


# --- S-06: weekly weekday change -----------------------------------------------------------------


def test_a_weekday_change_mid_week_adds_no_back_dated_task(admin_user, ops):
    schedule = _weekly(admin_user, ops, [0])  # Mondays
    run(2026, 10, 5, 10, 0)
    _change(admin_user, schedule, 2026, 10, 8, 9, 0, weekdays=[2])  # Thursday: Wednesdays now
    run(2026, 10, 8, 10, 0)
    assert _dates(schedule) == ["2026-10-05"]  # previously: Wednesday 7 Oct, late
    run(2026, 10, 14, 10, 0)
    assert _dates(schedule) == ["2026-10-05", "2026-10-14"]


def test_a_week_with_both_slots_filled_gets_no_extra_task_after_a_change(admin_user, ops):
    schedule = _weekly(admin_user, ops, [0, 3])  # Mondays and Thursdays
    run(2026, 10, 5, 10, 0)
    run(2026, 10, 8, 10, 0)
    _change(admin_user, schedule, 2026, 10, 9, 9, 0, weekdays=[0, 2])  # Mondays and Wednesdays
    run(2026, 10, 9, 10, 0)
    assert _dates(schedule) == ["2026-10-05", "2026-10-08"]
    run(2026, 10, 12, 10, 0)
    run(2026, 10, 14, 10, 0)
    assert _dates(schedule)[-2:] == ["2026-10-12", "2026-10-14"]


def test_adding_a_weekday_never_back_generates_this_or_earlier_weeks(admin_user, ops):
    schedule = _weekly(admin_user, ops, [0], start=date(2026, 9, 21))  # Mondays
    for day in (21, 28):
        run(2026, 9, day, 10, 0)
    run(2026, 10, 5, 10, 0)
    _change(admin_user, schedule, 2026, 10, 8, 9, 0, weekdays=[0, 2])  # Thursday: + Wednesdays
    run(2026, 10, 8, 10, 0)
    # Before the review fix: Wed 7 Oct (late), and Wed 23 / 30 Sep / ... recorded or generated.
    assert _dates(schedule) == ["2026-09-21", "2026-09-28", "2026-10-05"]
    assert len(_ledger(schedule)) == 3  # no MISSED rows either
    run(2026, 10, 12, 10, 0)
    run(2026, 10, 14, 10, 0)
    assert _dates(schedule)[-2:] == ["2026-10-12", "2026-10-14"]


def test_a_weekday_choice_changed_before_the_run_keeps_todays_slot(admin_user, ops):
    """Tuesdays; Tue 6 Oct generated; on Wed 7 Oct at 09:00 the choice becomes Mon + Wed.
    Wednesday 7 Oct (due after the change) is generated; Monday 5 Oct (already past) is not."""
    schedule = _weekly(admin_user, ops, [1], start=date(2026, 10, 5))
    run(2026, 10, 6, 10, 0)
    _change(admin_user, schedule, 2026, 10, 7, 9, 0, weekdays=[0, 2])
    run(2026, 10, 7, 10, 0)
    assert _dates(schedule) == ["2026-10-06", "2026-10-07"]


def test_a_slot_that_was_already_selected_is_still_caught_up_after_a_change(admin_user, ops):
    """Mon + Thu; the scheduler was down on Thursday 8 Oct; on Friday 9 Oct at 09:00 Friday is
    added. Thursday (selected when it was due) is caught up; Friday is generated on time."""
    schedule = _weekly(admin_user, ops, [0, 3])
    run(2026, 10, 5, 10, 0)
    _change(admin_user, schedule, 2026, 10, 9, 9, 0, weekdays=[0, 3, 4])
    run(2026, 10, 9, 10, 0)
    assert _dates(schedule) == ["2026-10-05", "2026-10-08", "2026-10-09"]


def test_a_week_without_an_occurrence_is_still_caught_up_after_a_change(admin_user, ops):
    """Existing rule kept: Fridays become Mondays on Wednesday 7 Oct, before that week had any
    occurrence. The week is not left empty: it gets its Monday 5 Oct occurrence (late), once.
    (A week with no occurrence is caught up per selected weekday, as before Batch 2.)"""
    schedule = _weekly(admin_user, ops, [4])
    _change(admin_user, schedule, 2026, 10, 7, 9, 0, weekdays=[0])
    run(2026, 10, 7, 10, 0)
    run(2026, 10, 9, 10, 0)
    assert _dates(schedule) == ["2026-10-05"]


def test_a_weekly_outage_still_fills_the_missing_slot(admin_user, ops):
    schedule = _weekly(admin_user, ops, [0, 3])
    run(2026, 10, 5, 10, 0)
    run(2026, 10, 9, 10, 0)  # the scheduler was down on Thursday 8 Oct
    assert _dates(schedule) == ["2026-10-05", "2026-10-08"]


# --- S-07: holiday declared after the occurrence was generated -----------------------------------


def test_a_retroactive_holiday_does_not_duplicate_the_monthly_task(admin_user, ops):
    """The audit probe: 20 Oct generated, then 20 Oct declared a holiday."""
    schedule = _monthly(admin_user, ops, 20, start=date(2026, 10, 1))
    run(2026, 10, 20, 10, 5)
    with at(2026, 10, 20, 15, 0):
        calendar_services.add_day(
            actor=admin_user, day=date(2026, 10, 20), kind="HOLIDAY", name="Declared holiday"
        )
    for day in (21, 22):
        run(2026, 10, day, 10, 5)
    # Dec 2026 (calendar rescheduling): the unstarted task MOVES to the next working day, as the
    # same
    # task and ledger row (no second task). Before, it stayed on the holiday.
    assert _dates(schedule) == ["2026-10-21"]
    assert _ledger(schedule) == [("2026-10-21", "GENERATED")]
    run(2026, 11, 20, 10, 0)
    assert _dates(schedule) == ["2026-10-21", "2026-11-20"]


def test_a_retroactive_holiday_with_previous_working_day_does_not_duplicate(admin_user, ops):
    schedule = _monthly(admin_user, ops, 20, start=date(2026, 10, 1), policy="PREVIOUS_WORKING_DAY")
    run(2026, 10, 20, 10, 5)
    with at(2026, 10, 20, 15, 0):
        calendar_services.add_day(
            actor=admin_user, day=date(2026, 10, 20), kind="HOLIDAY", name="Declared holiday"
        )
    run(2026, 10, 21, 10, 5)  # 20 Oct now resolves back to 19 Oct, which is in the past
    assert _dates(schedule) == ["2026-10-20"]


def test_a_retroactive_holiday_does_not_duplicate_the_weekly_task(admin_user, ops):
    schedule = _weekly(admin_user, ops, [1], start=date(2026, 10, 6))  # Tuesdays
    run(2026, 10, 6, 10, 5)
    with at(2026, 10, 6, 15, 0):
        calendar_services.add_day(
            actor=admin_user, day=date(2026, 10, 6), kind="HOLIDAY", name="Declared holiday"
        )
    run(2026, 10, 7, 10, 5)
    assert _dates(schedule) == ["2026-10-07"]  # Dec 2026: moved (same task) to the next working day
    run(2026, 10, 13, 10, 0)
    assert _dates(schedule) == ["2026-10-07", "2026-10-13"]


def test_a_holiday_declared_in_advance_still_moves_or_skips_the_occurrence(admin_user, ops):
    next_day = _monthly(admin_user, ops, 20, start=date(2026, 10, 1))
    previous = duty(
        ops["rahul_emp"],
        admin_user,
        template=_feed(),
        frequency="MONTHLY",
        day_of_month=20,
        start=date(2026, 10, 1),
        policy="PREVIOUS_WORKING_DAY",
    )
    skip = duty(
        ops["rahul_emp"],
        admin_user,
        template=_feed(),
        frequency="MONTHLY",
        day_of_month=20,
        start=date(2026, 10, 1),
        policy="SKIP",
    )
    RecurringSchedule.objects.filter(pk__in=[previous.pk, skip.pk]).update(is_active=True)
    with at(2026, 10, 1, 9, 0):
        calendar_services.add_day(
            actor=admin_user, day=date(2026, 10, 20), kind="HOLIDAY", name="Planned holiday"
        )
    for day in (19, 20, 21, 22):
        run(2026, 10, day, 10, 5)
    assert _dates(previous) == ["2026-10-19"]
    assert _dates(next_day) == ["2026-10-21"]
    assert _dates(skip) == []


def test_generate_today_follows_the_same_period_rule(admin_user, ops):
    schedule = _monthly(admin_user, ops, 5, start=date(2026, 10, 1))
    run(2026, 10, 5, 10, 0)
    _change(admin_user, schedule, 2026, 10, 12, 9, 0, day_of_month=12)
    with at(2026, 10, 12, 11, 0):
        result = generator.generate_today(schedule.responsibility)
    assert [r["result"] for r in result] == ["not_due"]
    assert _dates(schedule) == ["2026-10-05"]
