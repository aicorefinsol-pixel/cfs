"""Daily Progress: the owner-approved formula as pure code (no database).

The weights are built by hand (a 30-date month with 22 working days) so every number below can
be checked by eye."""

import dataclasses
from datetime import date, timedelta
from decimal import Decimal

import pytest

from apps.performance import daily_formula as f

pytestmark = pytest.mark.django_db  # the suite's autouse fixtures need a database; no query is made
D = Decimal
FIRST = date(2027, 3, 1)  # a Monday


def _month(
    working: int = 22, *, leave: dict | None = None, off: tuple = (), days: int = 30
) -> list:
    """`days` consecutive dates from FIRST; the first `working` are ordinary working days (minus
    `off` positions), the rest non-working. `leave` maps a position to a leave reduction."""
    leave = leave or {}
    weights = []
    position = 0
    for i in range(days):
        day = FIRST + timedelta(days=i)
        is_working = position < working and i not in off
        if is_working:
            position += 1
        weight, kind = f.weight_for(
            employed=True, calendar_working=is_working, leave_reduction=leave.get(i, D(0))
        )
        weights.append(f.DayWeight(day, weight, kind))
    return weights


def test_thirty_over_twenty_two_units_is_exact_and_adds_up_to_the_month_target():
    weights = _month(22)
    assert f.total_units(weights) == D(22)
    first = f.compute_kpi_day(D(30), weights, FIRST, D(0), D(0))
    assert f.text(first.daily_unit_target, 6) == "1.363636"
    assert f.text(first.daily_target, 6) == "1.363636"
    last_working = FIRST + timedelta(days=21)
    last = f.compute_kpi_day(D(30), weights, last_working, D(0), D(0))
    assert last.cumulative_units == D(22)
    # the month-to-date goal at the last eligible day is the monthly target EXACTLY (no 29.999..)
    assert last.month_to_date_expected == D(30)
    summed = sum(
        (f.compute_kpi_day(D(30), weights, w.day, None, None).daily_target for w in weights),
        D(0),
    )
    assert abs(summed - D(30)) < D("1e-20")


def test_no_float_is_used_anywhere_in_a_result():
    out = f.compute_kpi_day(D("30"), _month(22), FIRST + timedelta(days=4), D("3"), D("6"))
    assert not [n for n, v in dataclasses.asdict(out).items() if isinstance(v, float)]
    for value in (
        out.daily_unit_target,
        out.daily_target,
        out.month_to_date_expected,
        out.daily_achievement_pct,
        out.month_to_date_achievement_pct,
        out.daily_variance,
        out.month_to_date_variance,
    ):
        assert isinstance(value, Decimal)


def test_a_full_day_approved_leave_has_weight_zero_and_raises_the_other_days_share():
    leave_day = 2  # the third date
    weights = _month(22, leave={leave_day: D(1)})
    assert f.total_units(weights) == D(21)
    on_leave = f.compute_kpi_day(D(30), weights, FIRST + timedelta(days=leave_day), D(0), D(0))
    assert on_leave.weight == D(0) and on_leave.daily_target == D(0)
    assert weights[leave_day].kind == f.FULL_DAY_LEAVE
    ordinary = f.compute_kpi_day(D(30), weights, FIRST, D(0), D(0))
    assert f.text(ordinary.daily_target, 6) == "1.428571"  # 30 / 21, not 30 / 22


def test_a_half_day_approved_leave_counts_half_a_unit():
    weights = _month(22, leave={0: D("0.5")})
    assert f.total_units(weights) == D("21.5")
    assert weights[0].weight == D("0.5") and weights[0].kind == f.HALF_DAY_LEAVE
    out = f.compute_kpi_day(D(43), weights, FIRST, D(0), D(0))
    assert out.daily_unit_target == D(2)  # 43 / 21.5
    assert out.daily_target == D(1)  # half of a unit
    assert out.month_to_date_expected == D(1)


def test_two_half_days_of_one_date_are_one_full_day_never_more():
    weight, kind = f.weight_for(
        employed=True, calendar_working=True, leave_reduction=D("0.5") + D("0.5")
    )
    assert (weight, kind) == (D(0), f.FULL_DAY_LEAVE)
    weight, kind = f.weight_for(employed=True, calendar_working=True, leave_reduction=D(3))
    assert weight == D(0)  # capped: never negative


def test_a_date_that_the_calendar_or_employment_excludes_has_weight_zero_whatever_the_leave():
    assert f.weight_for(employed=True, calendar_working=False, leave_reduction=D(0)) == (
        D(0),
        f.NON_WORKING_DAY,
    )
    assert f.weight_for(employed=False, calendar_working=True, leave_reduction=D(0)) == (
        D(0),
        f.NOT_EMPLOYED,
    )
    assert f.weight_for(employed=True, calendar_working=False, leave_reduction=D(1))[0] == D(0)


def test_no_leave_gives_every_working_day_the_same_share():
    weights = _month(20)
    shares = {
        f.compute_kpi_day(D(100), weights, w.day, None, None).daily_target
        for w in weights
        if w.weight == D(1)
    }
    assert shares == {D(5)}


def test_month_to_date_goal_accumulates_only_eligible_units():
    weights = _month(22, off=(1,))  # the second date is a holiday
    out = f.compute_kpi_day(D(22), weights, FIRST + timedelta(days=2), D(0), D(0))
    assert out.cumulative_units == D(2)  # day 1 + day 3 (the holiday adds nothing)
    assert out.month_to_date_expected == D(2)  # 22 over 22 units = 1 per unit


def test_achievement_is_actual_over_target_for_the_day_and_for_the_month_to_date():
    weights = _month(20)
    day = FIRST + timedelta(days=3)
    out = f.compute_kpi_day(D(100), weights, day, D(2), D(30))
    assert out.daily_target == D(5) and out.month_to_date_expected == D(20)
    assert out.daily_achievement_pct == D(40)  # 2 / 5
    assert out.month_to_date_achievement_pct == D(150)  # 30 / 20
    assert out.daily_variance == D(-3) and out.month_to_date_variance == D(10)


def test_zero_eligible_units_is_not_applicable_and_never_divides_by_zero():
    everything_off = [
        f.DayWeight(FIRST + timedelta(days=i), D(0), f.NON_WORKING_DAY) for i in range(30)
    ]
    out = f.compute_kpi_day(D(30), everything_off, FIRST, D(1), D(1))
    assert out.status == f.NO_ELIGIBLE_UNITS
    assert out.daily_unit_target is None and out.daily_target is None
    assert out.month_to_date_expected is None
    assert out.daily_achievement_pct is None and out.month_to_date_achievement_pct is None
    # an employee on leave for the whole month is the same case
    all_leave = _month(22, leave={i: D(1) for i in range(22)})
    assert f.compute_kpi_day(D(30), all_leave, FIRST, None, None).status == f.NO_ELIGIBLE_UNITS


def test_a_zero_target_gives_no_percentage_instead_of_an_error():
    out = f.compute_kpi_day(D(0), _month(22), FIRST, D(3), D(3))
    assert out.status == f.OK and out.daily_target == D(0)
    assert out.daily_achievement_pct is None and out.month_to_date_achievement_pct is None


@pytest.mark.parametrize(
    ("value", "places", "expected"),
    [(D("1.3636363636"), 4, "1.3636"), (D("2.00005"), 4, "2.0001"), (D(30), 6, "30.000000")],
)
def test_text_rounds_half_up_for_display_only(value, places, expected):
    assert f.text(value, places) == expected
    assert f.text(None) is None
