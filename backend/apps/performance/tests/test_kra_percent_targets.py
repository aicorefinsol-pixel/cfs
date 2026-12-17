# ruff: noqa: F401, F811  (the shared `people` fixture is imported, then requested by name)
"""PERCENT KPI targets are entered in percentage points (30 Oct 2026).

90 means 90 % and 0.9 means 0.9 %; nothing is rescaled. The bounds depend on the direction:
- higher is better (R09, R10, R13, R15, R16): greater than 0 and at most 100;
- lower is better (R06): 0 or more (0 is the ideal) and at most 100;
- R05 (closures / meetings) may exceed 100, so it has no upper cap, but is still greater than 0.
The rule holds for a plan line (create / update), an employee target override, and plan
activation (which re-validates stored lines). Amount and count targets are not limited to 100.
No calculation, weight, band, deduction rule or stored result is touched by the rule."""

from decimal import Decimal
from fractions import Fraction

import pytest

from apps.core.errors import FieldValidationError
from apps.performance import config_services as svc
from apps.performance import metrics
from apps.performance.models import EmployeeTargetOverride, KPIWeight
from apps.performance.tests.test_kra_target_governance import _line, _plan, _propose
from apps.performance.tests.test_rm_plan_end_to_end import people

pytestmark = pytest.mark.django_db
D = Decimal

HIGHER_BOUNDS = "greater than 0 and at most 100"
LOWER_BOUNDS = "0 or more and at most 100"
R05_BOUNDS = "greater than 0 (it may exceed 100)"

HIGHER = "RM_R09"  # higher is better, capped at 100
LOWER = "RM_R06"  # lower is better, 0 is the ideal
R05 = "RM_R05"  # may exceed 100

# Negative values are refused earlier, by the generic minimum check of the service's decimal
# parsing ("Must be at least 0."), before the percentage-specific bounds run: they are tested
# separately below and only need to be refused with the stored target unchanged. The lists here
# hold the values that reach the percentage-specific message.
NEGATIVES = ["-1", "-0.5"]
HIGHER_REFUSED = ["0", "100.01", "900", "9000"]
HIGHER_ACCEPTED = ["100", "85.5", "1", "0.9", "0.0001"]
LOWER_REFUSED = ["100.01", "900", "9000"]
LOWER_ACCEPTED = ["0", "0.9", "10", "100", "0.0001"]
R05_REFUSED = ["0"]
R05_ACCEPTED = ["25", "0.9", "100", "100.01", "150", "250"]


def _message(exc):
    return " ".join(exc.value.fields["target_value"])


def _update(people, code, value):
    return svc.update_plan_line(actor=people["hr"], line=_line(code), target_value=D(value))


# --- negative targets: refused everywhere, nothing saved ------------------------------------------


@pytest.mark.parametrize("bad", NEGATIVES)
@pytest.mark.parametrize("code", [HIGHER, LOWER, R05])
def test_a_negative_percentage_target_is_refused_on_a_plan_line_update(people, code, bad):
    before = _line(code).target_value
    with pytest.raises(FieldValidationError) as exc:
        _update(people, code, bad)
    assert exc.value.fields["target_value"]  # refused by whichever check sees it first
    assert _line(code).target_value == before  # the stored target is unchanged


@pytest.mark.parametrize("bad", NEGATIVES)
@pytest.mark.parametrize("code", [HIGHER, LOWER, R05])
def test_a_negative_percentage_target_is_refused_on_plan_line_creation(people, code, bad):
    kpi = _free_kpi(code)
    with pytest.raises(FieldValidationError) as exc:
        _create(people, kpi, bad)
    assert exc.value.fields["target_value"]
    assert not _plan().weights.filter(kpi=kpi).exists()  # no line was created


@pytest.mark.parametrize("bad", NEGATIVES)
@pytest.mark.parametrize("code", [HIGHER, LOWER, R05])
def test_a_negative_percentage_target_is_refused_on_an_employee_override(people, code, bad):
    with pytest.raises(FieldValidationError) as exc:
        _propose(people, value=bad, kpi=code)
    assert exc.value.fields["target_value"]
    assert not EmployeeTargetOverride.objects.filter(kpi__code=code).exists()


# --- plan line: update ------------------------------------------------------------------------


@pytest.mark.parametrize("bad", HIGHER_REFUSED)
def test_a_higher_is_better_percentage_target_must_be_above_0_and_at_most_100(people, bad):
    before = _line(HIGHER).target_value
    with pytest.raises(FieldValidationError) as exc:
        _update(people, HIGHER, bad)
    assert HIGHER_BOUNDS in _message(exc)
    assert _line(HIGHER).target_value == before  # nothing was saved


@pytest.mark.parametrize("ok", HIGHER_ACCEPTED)
def test_a_higher_is_better_percentage_target_within_the_bounds_is_accepted(people, ok):
    _update(people, HIGHER, ok)
    assert _line(HIGHER).target_value == D(ok)


@pytest.mark.parametrize("bad", LOWER_REFUSED)
def test_a_lower_is_better_percentage_target_cannot_be_above_100(people, bad):
    before = _line(LOWER).target_value
    with pytest.raises(FieldValidationError) as exc:
        _update(people, LOWER, bad)
    assert LOWER_BOUNDS in _message(exc)
    assert _line(LOWER).target_value == before


@pytest.mark.parametrize("ok", LOWER_ACCEPTED)
def test_a_lower_is_better_percentage_target_may_be_zero_the_ideal(people, ok):
    _update(people, LOWER, ok)
    assert _line(LOWER).target_value == D(ok)


@pytest.mark.parametrize("bad", R05_REFUSED)
def test_the_r05_target_must_still_be_above_0(people, bad):
    before = _line(R05).target_value
    with pytest.raises(FieldValidationError) as exc:
        _update(people, R05, bad)
    assert R05_BOUNDS in _message(exc)
    assert _line(R05).target_value == before


@pytest.mark.parametrize("ok", R05_ACCEPTED)
def test_the_r05_target_has_no_upper_cap_so_stretch_targets_are_possible(people, ok):
    _update(people, R05, ok)
    assert _line(R05).target_value == D(ok)


def test_the_r05_baseline_of_25_is_unchanged_and_still_a_placeholder(people):
    line = _line(R05)
    assert line.target_value == D("25") and line.target_is_placeholder
    assert not [
        p for p in svc.plan_activation_problems(_plan()) if "R05" in p and "percentage" in p
    ]


def test_100_is_accepted_and_just_above_it_is_not_for_a_capped_percentage(people):
    _update(people, "RM_R13", "100")
    assert _line("RM_R13").target_value == D("100")
    with pytest.raises(FieldValidationError):
        _update(people, "RM_R13", "100.0001")


def test_0_9_is_stored_and_read_as_0_9_percent_points_never_rescaled(people):
    """0.9 is 0.9 % in the plan line and in the achievement maths (an actual of 0.9 points against
    a 0.9 target is 100 %); it is not guessed to be 90."""
    _update(people, HIGHER, "0.9")
    stored = _line(HIGHER).target_value
    assert stored == D("0.9")
    assert metrics.achievement(Fraction(9, 10), Fraction(stored), "HIGHER") == Fraction(100)
    assert metrics.ratio(9, 1000).actual == Fraction(9, 10)  # 9 of 1000 = 0.9 points
    assert metrics.achievement(Fraction(9, 10), Fraction(90), "HIGHER") == Fraction(1)


def test_amount_and_count_targets_are_not_limited_to_100(people):
    _update(people, "RM_R01", "250000")
    _update(people, "RM_R07", "150")
    assert _line("RM_R01").target_value == D("250000")
    assert _line("RM_R07").target_value == D("150")


# --- plan line: create ------------------------------------------------------------------------


def _free_kpi(code):
    """The KPI of a seeded line, with that line removed from the plan (test setup)."""
    line = _line(code)
    kpi = line.kpi
    line.components.all().delete()
    line.delete()
    return kpi


def _create(people, kpi, value):
    return svc.create_plan_line(
        actor=people["hr"], version=_plan(), kpi=kpi, weight=D("0.30"), target_value=D(value)
    )


@pytest.mark.parametrize("bad", ["0", "100.01", "9000"])
def test_creating_a_higher_is_better_percentage_line_with_an_invalid_target_is_refused(people, bad):
    kpi = _free_kpi("RM_R16")
    with pytest.raises(FieldValidationError) as exc:
        _create(people, kpi, bad)
    assert HIGHER_BOUNDS in _message(exc)
    assert not _plan().weights.filter(kpi=kpi).exists()


@pytest.mark.parametrize("ok", ["100", "0.9", "95"])
def test_creating_a_higher_is_better_percentage_line_with_a_valid_target_is_accepted(people, ok):
    kpi = _free_kpi("RM_R16")
    assert _create(people, kpi, ok).target_value == D(ok)


def test_creating_a_lower_is_better_percentage_line_accepts_0_but_not_above_100(people):
    kpi = _free_kpi(LOWER)
    with pytest.raises(FieldValidationError) as exc:
        _create(people, kpi, "100.01")
    assert LOWER_BOUNDS in _message(exc)
    assert _create(people, kpi, "0").target_value == D("0")


def test_creating_the_r05_line_accepts_a_stretch_target_above_100(people):
    kpi = _free_kpi(R05)
    with pytest.raises(FieldValidationError):
        _create(people, kpi, "0")
    assert _create(people, kpi, "150").target_value == D("150")


# --- employee target override -----------------------------------------------------------------


@pytest.mark.parametrize("bad", HIGHER_REFUSED)
def test_an_employee_override_of_a_higher_is_better_percentage_follows_the_same_bounds(people, bad):
    with pytest.raises(FieldValidationError) as exc:
        _propose(people, value=bad, kpi=HIGHER)
    assert HIGHER_BOUNDS in _message(exc)


@pytest.mark.parametrize("ok", ["100", "0.9", "85"])
def test_an_employee_override_of_a_higher_is_better_percentage_is_proposed(people, ok):
    assert _propose(people, value=ok, kpi=HIGHER).target_value == D(ok)


def test_an_employee_override_of_a_lower_is_better_percentage_may_be_zero(people):
    with pytest.raises(FieldValidationError) as exc:
        _propose(people, value="100.01", kpi=LOWER)
    assert LOWER_BOUNDS in _message(exc)
    assert _propose(people, value="0", kpi=LOWER).target_value == D("0")


def test_an_employee_override_for_r05_has_no_upper_cap_but_must_be_above_0(people):
    with pytest.raises(FieldValidationError) as exc:
        _propose(people, value="0", kpi=R05)
    assert R05_BOUNDS in _message(exc)
    assert _propose(people, value="150", kpi=R05).target_value == D("150")


def test_an_employee_amount_or_count_override_is_not_limited_to_100(people):
    assert _propose(people, value="150", kpi="RM_R08").target_value == D("150")


# --- activation re-validates stored lines -------------------------------------------------------


def _stored(code, value):
    KPIWeight.objects.filter(pk=_line(code).pk).update(target_value=D(value))  # bypasses the API


def _percentage_problems(code):
    return [
        p
        for p in svc.plan_activation_problems(_plan())
        if code.removeprefix("RM_") in p and "percentage points" in p
    ]


@pytest.mark.parametrize("bad", ["0", "-5", "100.01", "9500"])
def test_activation_reports_a_stored_higher_is_better_percentage_outside_the_bounds(people, bad):
    _stored("RM_R15", bad)
    problems = _percentage_problems("RM_R15")
    assert problems and HIGHER_BOUNDS in problems[0]


def test_activation_accepts_a_stored_lower_is_better_zero_but_reports_above_100(people):
    _stored(LOWER, "0")
    assert not _percentage_problems(LOWER)
    _stored(LOWER, "100.01")
    assert LOWER_BOUNDS in _percentage_problems(LOWER)[0]
    _stored(LOWER, "-1")
    assert LOWER_BOUNDS in _percentage_problems(LOWER)[0]


def test_activation_accepts_a_stored_r05_stretch_target_but_reports_zero(people):
    _stored(R05, "150")
    assert not _percentage_problems(R05)
    _stored(R05, "0")
    assert R05_BOUNDS in _percentage_problems(R05)[0]


def test_activation_does_not_flag_the_seeded_baseline_or_0_9(people):
    assert not [p for p in svc.plan_activation_problems(_plan()) if "percentage points" in p]
    _stored(HIGHER, "0.9")
    assert not _percentage_problems(HIGHER)
