"""Round 3 (WS-C, C3): RM policy v3 s7 deduction tiers and score caps at their exact boundaries,
the lowest-cap selection, the per-working-day target basis and the R09 stop days.

The trigger tests run the real evaluator (settlement.evaluate_triggers) against the real seeded
RM_KRA v1 rules, with the measured values supplied directly so each boundary can be hit exactly
(D-09: thresholds are compared on exact fractions, never on rounded values). Test-only."""

from datetime import date
from fractions import Fraction as F
from types import SimpleNamespace

import pytest

from apps.calendars.services import is_working_day
from apps.clients import conversion
from apps.leads import services as leads
from apps.performance import deduction_math as dm
from apps.performance import services, settlement
from apps.performance.metrics import rm as rm_metrics
from apps.performance.models import KPI, KPIWeightVersion, MonthlyPerformance

from .test_rm_metrics import _call, _lead, _measure
from .test_rm_metrics import at as nov_at
from .test_rm_metrics import people as metric_people  # noqa: F401
from .test_rm_plan_end_to_end import _activate_rm_plan, ist, people  # noqa: F401

pytestmark = pytest.mark.django_db
TINY = F(1, 10**6)


def _evaluate(values, *, not_applicable=(), targets=None):
    """values: {"R06": Fraction actual, ...}. Returns {rule code: (matched, applied)}."""
    plan = KPIWeightVersion.objects.get(configuration="RM_KRA", version=1)
    kpis = {k.code: k for k in KPI.objects.filter(code__startswith="RM_R")}
    scores, by_score = [], {}
    for n, (code, actual) in enumerate(values.items(), start=1):
        kpi = kpis[f"RM_{code}"]
        scores.append(
            SimpleNamespace(
                pk=n,
                kpi_id=kpi.pk,
                not_applicable=code in not_applicable,
                actual_value=None,
                direction_snapshot=kpi.direction,
            )
        )
        target = (targets or {}).get(code)
        by_score[n] = [
            SimpleNamespace(
                metric_detail={"actual_fraction": str(actual)},
                actual_value=None,
                target_value=None if target is None else str(target),
            )
        ]
    rows = settlement.evaluate_triggers(SimpleNamespace(weight_version=plan), scores, by_score)
    return {row["rule"].code: (row["matched"], row["applied"]) for row in rows}


def _fired(result, *codes):
    return {code: result[code] for code in codes}


@pytest.mark.parametrize(
    "value, l1, l2",
    [
        (F(25), (False, False), (False, False)),  # "more than 25%": 25 is not
        (F(25) + TINY, (True, True), (False, False)),
        (F(40), (True, True), (False, False)),  # L2 needs more than 40
        (F(40) + TINY, (True, False), (True, True)),  # both match; only the more severe L2 applies
    ],
)
def test_stale_pipeline_tiers(value, l1, l2):
    result = _evaluate({"R06": value})
    assert _fired(result, "STALE_PIPELINE_L1", "STALE_PIPELINE_L2") == {
        "STALE_PIPELINE_L1": l1,
        "STALE_PIPELINE_L2": l2,
    }


@pytest.mark.parametrize(
    "prefix, upper, lower, kpi",
    [
        ("DIGITAL_LEADS", F(80), F(60), "R09"),
        ("CLIENT_DATA", F(90), F(80), "R16"),
    ],
)
def test_below_threshold_tiers(prefix, upper, lower, kpi):
    cases = [
        (upper, (False, False), (False, False)),  # "below 80": exactly 80 is not
        (upper - TINY, (True, True), (False, False)),
        (lower, (True, True), (False, False)),
        (lower - TINY, (True, False), (True, True)),  # L2 only, never L1 as well
    ]
    for value, l1, l2 in cases:
        result = _evaluate({kpi: value})
        assert _fired(result, f"{prefix}_L1", f"{prefix}_L2") == {
            f"{prefix}_L1": l1,
            f"{prefix}_L2": l2,
        }, (prefix, value)


def test_meetings_below_70_percent_of_target_uses_exact_achievement():
    target = F(2 * 24)  # 2 meetings per working day x 24 working days
    exactly = _evaluate({"R11": target * F(70, 100)}, targets={"R11": target})
    assert exactly["MEETINGS_BELOW_70"] == (False, False)
    below = _evaluate({"R11": target * F(70, 100) - TINY}, targets={"R11": target})
    assert below["MEETINGS_BELOW_70"] == (True, True)
    # no usable target: the achievement is unknown and the rule never fires
    assert _evaluate({"R11": F(0)})["MEETINGS_BELOW_70"] == (False, False)


def test_both_score_caps_match_and_a_na_kpi_never_triggers():
    result = _evaluate({"R15": F(79), "R13": F(89)})
    assert result["CRM_NOT_UPDATED"] == (True, True)
    assert result["PORTFOLIO_REVIEWS_MISSED"] == (True, True)  # no group: both stand
    edge = _evaluate({"R15": F(80), "R13": F(90)})
    assert edge["CRM_NOT_UPDATED"] == (False, False)
    assert edge["PORTFOLIO_REVIEWS_MISSED"] == (False, False)
    na = _evaluate({"R15": F(0), "R06": F(99)}, not_applicable=("R15", "R06"))
    assert na["CRM_NOT_UPDATED"] == (False, False)
    assert na["STALE_PIPELINE_L2"] == (False, False)


def test_inactive_proposed_rules_never_fire():
    result = _evaluate({"R15": F(0), "R13": F(0), "R06": F(100), "R09": F(0), "R16": F(0)})
    for code in ("DENIED_NO_EVIDENCE_L1", "DENIED_NO_EVIDENCE_L2", "NON_COMPLIANT_CONTENT"):
        assert result.get(code, (False, False)) == (False, False)


def _kpi(n, points):
    return dm.KpiInput(id=n, weight=F(points), auto=F(points), applicable=True)


def test_a_binding_8_9_cap_scales_every_kpi_and_is_not_charged_to_the_month_cap():
    result = dm.settle([_kpi(1, 6), _kpi(2, F(35, 10))], [], dm.ADDITIVE, score_cap_total=F(89, 10))
    assert result.score_cap_applied and result.final_total == F(89, 10)
    assert result.kpis[1].final / result.kpis[2].final == F(6) / F(35, 10)  # same factor
    assert result.eligible_deduction == 0 and not result.cap_applied
    loose = dm.settle([_kpi(1, 6), _kpi(2, 2)], [], dm.ADDITIVE, score_cap_total=F(89, 10))
    assert not loose.score_cap_applied and loose.final_total == F(8)  # 8 <= 8.9: no cut


def test_the_lowest_matching_cap_is_the_one_settled(people, monkeypatch):  # noqa: F811
    _activate_rm_plan(people)
    record = services.calculate_month(
        actor=None, employee=people["rm"], year=2026, month=12, now=ist(2027, 1, 2, 10, 0)
    )
    record = MonthlyPerformance.objects.get(pk=record.pk)
    plan = record.weight_version
    caps = [
        plan.deduction_rules.get(code="PORTFOLIO_REVIEWS_MISSED"),
        plan.deduction_rules.get(code="CRM_NOT_UPDATED"),
    ]
    monkeypatch.setattr(
        settlement,
        "evaluate_triggers",
        lambda *a: [
            {"rule": rule, "score": None, "value": F(0), "matched": True, "applied": True}
            for rule in caps
        ],
    )
    seen = {}
    real = dm.settle

    def spy(*args, **kwargs):
        seen["limit"] = kwargs["score_cap_total"]
        return real(*args, **kwargs)

    monkeypatch.setattr(settlement.dm, "settle", spy)
    settlement.compute(record)
    applicable_max = sum(
        (F(s.weight) for s in record.kpi_scores.all() if not s.not_applicable), F(0)
    )
    assert seen["limit"] == F(74, 10) * applicable_max / 10  # 7.4 beats 8.9


def test_per_working_day_targets_scale_with_the_month(people):  # noqa: F811
    _activate_rm_plan(people)
    record = services.calculate_month(
        actor=None, employee=people["rm"], year=2026, month=12, now=ist(2027, 1, 2, 10, 0)
    )
    days = sum(is_working_day(date(2026, 12, d)) for d in range(1, 32))
    targets = {}
    for score in record.kpi_scores.select_related("kpi"):
        for result in score.component_results.all():
            if result.target_value is not None:
                targets[score.kpi.code] = F(result.target_value)
    assert targets["RM_R08"] == 20 * days  # 20 calls per working day
    assert targets["RM_R11"] == 2 * days  # 2 meetings per working day
    assert targets["RM_R07"] == 5  # PER_MONTH is never multiplied


def test_r09_stops_counting_on_conversion_and_on_closure_approval(metric_people):  # noqa: F811
    ppl = metric_people
    converted = _lead(ppl, "9100000101")  # assigned Mon 2 Nov 09:00 (digital source)
    closed = _lead(ppl, "9100000102")
    _call(ppl, converted, (2026, 11, 3, 10, 0))
    _call(ppl, closed, (2026, 11, 3, 10, 5))
    with nov_at(2026, 11, 4, 11, 0):  # Wed: converted -> not due from Wed
        converted.refresh_from_db()
        conversion.convert(
            actor=ppl["rm"].user,
            lead_id=converted.pk,
            version=converted.version,
            data={"name": "C", "mobile": "9100000101"},
        )
    with nov_at(2026, 11, 4, 12, 0):  # Wed: denial with evidence -> paused from Wed (D-12)
        leads.request_closure(
            actor=ppl["rm"].user,
            lead_id=closed.pk,
            reason="Not interested",
            evidence_kind="CALL_RECORDING",
            evidence_ref="REC-101",
        )
    with nov_at(2026, 11, 6, 10, 0):  # Fri: approved -> terminal from Fri, never due again
        closed.refresh_from_db()
        leads.decide_closure(
            actor=ppl["dm"], lead_id=closed.pk, decision="APPROVE", version=closed.version
        )
    value = _measure(ppl, "RM_R09")
    due_converted = [d for d in (date(2026, 11, 3),) if is_working_day(d)]
    due_closed = [d for d in (date(2026, 11, 3),) if is_working_day(d)]
    assert value.detail["lead_days_due"] == len(due_converted) + len(due_closed)
    assert value.actual == F(100)  # both due days were covered by a call
    # the stop days themselves: the conversion day and the closure-approval day
    assert rm_metrics._terminal_days({converted.pk, closed.pk}) == {
        converted.pk: date(2026, 11, 4),
        closed.pk: date(2026, 11, 6),
    }
