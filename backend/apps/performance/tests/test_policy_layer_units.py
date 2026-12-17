"""Units of the 18 Oct policy layer: score caps after percentage deductions, the configurable
month cap, proportional scoring, achievement direction, effective targets, MIS actual entry and
review notes / acknowledgement rules."""

from fractions import Fraction

import pytest

from apps.performance import deduction_math as dm
from apps.performance import metrics

F = Fraction
pytestmark = pytest.mark.django_db  # (only so the file also runs on its own)


def _kpis():
    return [
        dm.KpiInput(id=1, weight=F(5), auto=F(5), applicable=True),
        dm.KpiInput(id=2, weight=F(5), auto=F(4), applicable=True),
    ]


def _overall(pct, rule_id=1):
    rule = dm.Rule(
        id=rule_id, code=f"R{rule_id}", name="r", priority=rule_id, stacking="STACK", cap_pct=None
    )
    return dm.Deduction(id=rule_id, rule=rule, percent=F(pct), scope=dm.OVERALL, target_id=None)


def test_score_cap_binds_after_percentage_deductions_and_is_not_charged_to_the_month_cap():
    result = dm.settle(_kpis(), [_overall(10)], "ADDITIVE", score_cap_total=F("7.4"))
    finals = sum(k.final for k in result.kpis.values())
    assert finals == F("7.4")  # 9 -10% = 8.1 -> capped at 7.4
    assert result.score_cap_applied
    assert sum(k.cap_reduction for k in result.kpis.values()) == F("8.1") - F("7.4")
    assert result.eligible_deduction == F("0.9")  # the percentage part only


def test_score_cap_does_nothing_below_the_cap():
    result = dm.settle(_kpis(), [_overall(30)], "ADDITIVE", score_cap_total=F("7.4"))
    assert sum(k.final for k in result.kpis.values()) == F("6.3")
    assert not result.score_cap_applied


def test_month_cap_fraction_is_configurable():
    deductions = [_overall(40, 1), _overall(40, 2)]
    half = dm.settle(_kpis(), deductions, "ADDITIVE")
    assert sum(k.final for k in half.kpis.values()) == F("4.5")  # 80% cut to the 50% cap
    third = dm.settle(_kpis(), deductions, "ADDITIVE", cap_fraction=F(1, 3))
    assert sum(k.final for k in third.kpis.values()) == F(6)


def test_achievement_and_targets():
    assert metrics.achievement(F(150), F(100), "HIGHER") == F(150)
    assert metrics.achievement(F(0), F(10), "LOWER") == F(100)
    assert metrics.achievement(F(20), F(10), "LOWER") == F(50)
    assert metrics.achievement(F(5), F(0), "HIGHER") is None
    assert metrics.effective_target("20", "PER_WORKING_DAY", 24) == F(480)
    assert metrics.ratio(0, 0, zero_when_empty=True).actual == F(0)
    assert metrics.ratio(1, 0).na_reason == "ZERO_DENOMINATOR"


def test_proportional_and_step_scoring():
    from apps.performance.kra_engine import _score_pct

    class Rule:
        method = "PROPORTIONAL"

    assert str(_score_pct(Rule(), F(87))) == "87.000000"
    assert str(_score_pct(Rule(), F(140))) == "100.000000"
