"""The owner-approved Daily Progress formula, as pure functions (no database, no float).

For an ADDITIVE numeric monthly KPI target (a count or an amount that accumulates over the month):

- monthly target                 = the approved monthly KRA plan target (never changed here);
- weight(date) of one employee   = 1 for an ordinary eligible working day, 0.5 for an approved
  half-day leave, 0 for an approved full-day leave, a weekend or a company holiday (any date the
  company calendar does not count) and a date the employee is not employed; pending, rejected and
  every other unapproved leave reduce nothing;
- total_eligible_units           = the sum of the weights over the month;
- daily_unit_target              = monthly target / total_eligible_units;
- daily_target(date)             = daily_unit_target x weight(date);
- month_to_date_expected(date)   = daily_unit_target x the units from the month start to `date`.

Everything is decimal.Decimal. The products are formed BEFORE the one division
(monthly x weight / units), which is the same number as daily_unit_target x weight but exact at the
month end (for example 30 over 22 units: 22 days add up to exactly 30, not 29.999...). Nothing is
rounded here; callers round for display only (`text`). With no eligible units the result is the
explicit status NO_ELIGIBLE_UNITS and there is no division.
"""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Context, Decimal

FORMULA_VERSION = "daily-progress/1"

ZERO = Decimal("0")
ONE = Decimal("1")
HALF = Decimal("0.5")
HUNDRED = Decimal("100")
EXACT = Context(prec=50)

# DayWeight.kind
WORKING_DAY = "WORKING_DAY"
HALF_DAY_LEAVE = "HALF_DAY_LEAVE"
FULL_DAY_LEAVE = "FULL_DAY_LEAVE"
NON_WORKING_DAY = "NON_WORKING_DAY"  # weekly off, non-working Saturday or company holiday
NOT_EMPLOYED = "NOT_EMPLOYED"  # before the joining date or after the leaving date

# KpiDay.status
OK = "OK"
NO_ELIGIBLE_UNITS = "NO_ELIGIBLE_UNITS"


@dataclass(frozen=True)
class DayWeight:
    day: date
    weight: Decimal
    kind: str
    calendar_class: str = ""  # the company calendar's own word for the date


@dataclass(frozen=True)
class KpiDay:
    status: str
    monthly_target: Decimal
    total_eligible_units: Decimal
    weight: Decimal
    cumulative_units: Decimal
    daily_unit_target: Decimal | None
    daily_target: Decimal | None
    month_to_date_expected: Decimal | None
    daily_actual: Decimal | None
    month_to_date_actual: Decimal | None
    daily_achievement_pct: Decimal | None
    month_to_date_achievement_pct: Decimal | None
    daily_variance: Decimal | None  # actual - target (positive = ahead)
    month_to_date_variance: Decimal | None


def weight_for(
    *, employed: bool, calendar_working: bool, leave_reduction: Decimal
) -> tuple[Decimal, str]:
    """(weight, kind) of one date. `leave_reduction` is the APPROVED leave of that date, 0 to 1
    (0.5 per approved half day); it only matters on an employed, calendar-working date."""
    if not employed:
        return ZERO, NOT_EMPLOYED
    if not calendar_working:
        return ZERO, NON_WORKING_DAY
    reduction = min(ONE, max(ZERO, leave_reduction))
    weight = ONE - reduction
    if reduction == ZERO:
        return weight, WORKING_DAY
    if weight == ZERO:
        return weight, FULL_DAY_LEAVE
    return weight, HALF_DAY_LEAVE


def total_units(weights) -> Decimal:
    return sum((w.weight for w in weights), ZERO)


def units_through(weights, day: date) -> Decimal:
    """The eligible units from the first date of `weights` up to and including `day`."""
    return sum((w.weight for w in weights if w.day <= day), ZERO)


def weight_on(weights, day: date) -> Decimal:
    return next((w.weight for w in weights if w.day == day), ZERO)


def _divide(numerator: Decimal, denominator: Decimal) -> Decimal:
    return EXACT.divide(numerator, denominator)


def achievement_pct(actual: Decimal | None, target: Decimal | None) -> Decimal | None:
    """actual / target x 100, or None when either is missing or the target is zero."""
    if actual is None or target is None or target <= ZERO:
        return None
    return _divide(actual * HUNDRED, target)


def compute_kpi_day(
    monthly_target: Decimal,
    weights,
    day: date,
    daily_actual: Decimal | None,
    month_to_date_actual: Decimal | None,
) -> KpiDay:
    """The formula for one additive KPI on one date (see the module docstring)."""
    weights = list(weights)
    units = total_units(weights)
    weight = weight_on(weights, day)
    cumulative = units_through(weights, day)
    if units <= ZERO:
        return KpiDay(
            NO_ELIGIBLE_UNITS,
            monthly_target,
            units,
            weight,
            cumulative,
            None,
            None,
            None,
            daily_actual,
            month_to_date_actual,
            None,
            None,
            None,
            None,
        )
    unit_target = _divide(monthly_target, units)
    daily_target = _divide(monthly_target * weight, units)
    expected = _divide(monthly_target * cumulative, units)
    return KpiDay(
        OK,
        monthly_target,
        units,
        weight,
        cumulative,
        unit_target,
        daily_target,
        expected,
        daily_actual,
        month_to_date_actual,
        achievement_pct(daily_actual, daily_target),
        achievement_pct(month_to_date_actual, expected),
        None if daily_actual is None else daily_actual - daily_target,
        None if month_to_date_actual is None else month_to_date_actual - expected,
    )


def text(value: Decimal | None, places: int = 4) -> str | None:
    """The display form: rounded half up to `places` decimals (the only place rounding happens)."""
    if value is None:
        return None
    return format(value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP), "f")
