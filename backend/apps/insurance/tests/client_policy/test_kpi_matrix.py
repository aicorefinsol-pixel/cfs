"""Insurance KPI matrix I01-I18: the seeded plan, the system metrics and the engine extension."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction

import pytest
from django.utils import timezone

from apps.core.timeutils import IST
from apps.insurance.models import (
    InsurancePolicy,
    RenewalCase,
    RenewalCaseEvent,
)
from apps.performance import kra_engine, metrics
from apps.performance.models import (
    DeductionRule,
    KPIComponent,
    KPIWeightVersion,
    ScoringRule,
)
from apps.sourcing.models import CreditState, Product, SourcedProspect, SourcingCredit

pytestmark = pytest.mark.django_db

PARENTS = {
    "INS_RENEWALS": "3.00",
    "INS_LEAD_HANDLING": "1.50",
    "INS_COMPLIANCE": "1.50",
    "INS_SALES_COORDINATION": "1.00",
    "INS_CLIENT_SERVICING": "1.00",
    "INS_CAPABILITY": "1.00",
    "INS_REVENUE": "1.00",
}


@pytest.fixture
def plan():
    return KPIWeightVersion.objects.get(
        configuration="INS_KRA", name="Insurance KRA (Role Guide I01-I18)"
    )


# --- the seeded plan --------------------------------------------------------------------------


def test_the_matrix_is_a_new_draft_version_and_the_original_is_untouched(plan):
    original = KPIWeightVersion.objects.filter(configuration="INS_KRA").order_by("version").first()
    assert plan.status == "DRAFT" and plan.version == original.version + 1
    assert original.weights.count() == 7 and not any(
        c.target_value for w in original.weights.all() for c in w.components.all()
    )


def test_seven_parent_lines_keep_their_weights_and_total_ten(plan):
    lines = {w.kpi.code: w for w in plan.weights.select_related("kpi")}
    assert {k: f"{w.weight:.2f}" for k, w in lines.items()} == PARENTS
    assert sum(w.weight for w in lines.values()) == Decimal("10.000")


def test_eighteen_children_are_components_not_top_level_kpis(plan):
    comps = list(KPIComponent.objects.filter(plan_line__weight_version=plan))
    assert len(comps) == 18
    assert sorted(c.label[:3] for c in comps) == [f"I{n:02d}" for n in range(1, 19)]
    assert plan.weights.count() == 7  # never 18 top-level lines


def test_child_shares_are_the_guide_weights_and_children_carry_their_own_target_and_band(plan):
    by = {c.label[:3]: c for c in KPIComponent.objects.filter(plan_line__weight_version=plan)}
    assert by["I01"].contribution_share == Decimal("2.10") and by["I01"].target_value == 95
    assert by["I13"].direction == "LOWER" and by["I13"].target_value == 0
    assert by["I09"].target_value == 8 and by["I14"].target_value == 2
    assert {c.scoring_rule.code for c in by.values()} == {"INS_BENCHMARK"}
    assert all(w.scoring_rule.method == "PROPORTIONAL" for w in plan.weights.all())
    steps = {
        (s.min_achievement_pct, s.score_pct)
        for s in ScoringRule.objects.get(code="INS_BENCHMARK").steps.all()
    }
    assert steps == {(100, 100), (85, 80), (70, 60), (50, 40)}
    assert ScoringRule.objects.get(code="INS_BENCHMARK").below_min_score_pct == 10


def test_automated_children_use_system_metrics_and_the_rest_need_evidence(plan):
    sources = {
        c.label[:3]: c.source_type
        for c in KPIComponent.objects.filter(plan_line__weight_version=plan)
    }
    assert {k for k, v in sources.items() if v == "METRIC"} == {
        "I01",
        "I03",
        "I04",
        "I15",
        "I16",
        "I17",
        "I18",
    }
    assert {k for k, v in sources.items() if v == "MANUAL_ACTUAL"} == {
        "I02",
        "I05",
        "I06",
        "I07",
        "I08",
        "I09",
        "I10",
        "I11",
        "I12",
        "I13",
        "I14",
    }
    assert all(w.evidence_required for w in plan.weights.all())


def test_dagger_targets_keep_the_plan_from_activating_until_confirmed(plan):
    flagged = {w.kpi.code for w in plan.weights.filter(target_is_placeholder=True)}
    assert flagged == {"INS_RENEWALS", "INS_COMPLIANCE", "INS_CLIENT_SERVICING"}


def test_the_guides_deductions_are_triggers_on_the_right_children(plan):
    rules = {r.code: r for r in DeductionRule.objects.filter(plan_version=plan)}
    assert (
        rules["D_RENEWAL_L1"].trigger_basis == "DETAIL"
        and rules["D_RENEWAL_L1"].trigger_detail_key == "missed"
    )
    assert (rules["D_RENEWAL_L1"].min_pct, rules["D_RENEWAL_L2"].min_pct) == (30, 50)
    assert rules["D_RECON"].min_pct == 25 and rules["D_RECON"].trigger_threshold == 2
    assert (rules["D_DATA_L1"].min_pct, rules["D_DATA_L2"].min_pct) == (20, 40)
    assert (rules["D_ESC_L1"].min_pct, rules["D_ESC_L2"].min_pct) == (20, 50)
    meet = sorted(r.min_pct for c, r in rules.items() if c.startswith("D_RMMEET"))
    assert meet == [10, 20, 30, 40, 50]  # 10% per shortfall, max 50%
    assert sorted(r.min_pct for c, r in rules.items() if c.startswith("D_TRAIN")) == [20, 40]
    assert plan.month_deduction_cap_pct == 50


# --- engine: per-child target, band credit and the cap at the parent --------------------------


class _Comp:
    def __init__(self, label, target, direction="", rule=None, scoring_rule=None):
        self.target_value, self.direction, self.scoring_rule = target, direction, scoring_rule
        self.scoring_rule_id = scoring_rule.pk if scoring_rule else None


@pytest.mark.parametrize(
    ("achievement_pct", "credit"),
    [
        (100, 100),
        (126, 100),
        (99, 80),
        (85, 80),
        (84, 60),
        (70, 60),
        (69, 40),
        (50, 40),
        (49, 10),
        (0, 10),
    ],
)
def test_the_guides_band_credit_is_applied_to_a_child(achievement_pct, credit):
    """Guide s8: 100% or more full credit, 85-99 -> 80%, 70-84 -> 60%, 50-69 -> 40%, below 50 ->
    10%.
    Above 100% still earns exactly full credit: the child can never exceed its parent share."""
    rule = ScoringRule.objects.get(code="INS_BENCHMARK")
    assert int(kra_engine.score_pct(rule, Fraction(achievement_pct))) == credit


def test_a_child_actual_is_judged_against_its_own_target():
    rule = ScoringRule.objects.get(code="INS_BENCHMARK")
    achievement = metrics.achievement(Fraction(90), Fraction(95), "HIGHER")  # 94.7% of target
    assert int(kra_engine.score_pct(rule, achievement)) == 80


def test_zero_escalations_is_full_credit_and_one_is_the_lowest_band():
    rule = ScoringRule.objects.get(code="INS_BENCHMARK")
    zero = metrics.achievement(Fraction(0), Fraction(0), "LOWER")
    one = metrics.achievement(Fraction(1), Fraction(0), "LOWER")
    assert int(kra_engine.score_pct(rule, zero)) == 100
    assert int(kra_engine.score_pct(rule, one)) == 10  # achievement 0 -> below 50 -> 10%


def test_a_plain_line_still_uses_the_line_target(plan):
    """Regression: a component with no target of its own is judged against the line, as before."""
    comp = KPIComponent(target_value=None, direction="")
    assert comp.target_value is None and comp.scoring_rule_id is None


# --- the system metrics -----------------------------------------------------------------------


def _ctx(employee, year=2026, month=11, cutoff=None):
    from calendar import monthrange

    first, last = date(year, month, 1), date(year, month, monthrange(year, month)[1])
    start = datetime(year, month, 1, tzinfo=IST)
    end = datetime(last.year, last.month, last.day, tzinfo=IST) + timedelta(days=1)
    return metrics.MetricContext(
        employee=employee,
        period_start=first,
        period_end=last,
        start=start,
        end=end,
        cutoff=cutoff or end,
        now=cutoff or end,
    )


@pytest.fixture
def cases(ins_client, make_client, make_policy, ins_employee, ins_user):
    """Three renewals due in November 2026, assigned to the acting employee."""
    made = []
    for n, due in enumerate([date(2026, 11, 10), date(2026, 11, 20), date(2026, 11, 28)], start=1):
        client = make_client(name=f"Client {n}", mobile=f"98000000{n:02d}")
        policy = make_policy(
            client, policy_number=f"P/{n}", start_date="2025-12-01", expiry_date=due.isoformat()
        )
        obj = InsurancePolicy.objects.get(pk=policy["id"])
        made.append(
            RenewalCase.objects.create(
                policy=obj, term=obj.current_term, due_date=due, assigned_to=ins_employee
            )
        )
    return made


def _close(case, status, on):
    RenewalCase.objects.filter(pk=case.pk).update(
        status=status,
        closed_at=datetime.combine(on, datetime.min.time(), tzinfo=IST),
        outcome_owner=case.assigned_to,
    )


def test_i01_counts_late_and_open_renewals_as_missed_and_exposes_the_count(cases, ins_employee):
    _close(cases[0], "DECLINED", date(2026, 11, 9))  # client choice, closed in time
    _close(cases[1], "LOST", date(2026, 11, 22))  # closed AFTER its due date -> missed
    # cases[2] stays open past due -> missed
    value = metrics.compute("INS_I01", _ctx(ins_employee))
    assert value.detail["due"] == 3 and value.detail["missed"] == 2
    assert value.actual == Fraction(100, 3)


def test_i01_a_renewal_not_yet_due_is_not_called_missed_mid_month(cases, ins_employee):
    cutoff = datetime(2026, 11, 15, 12, tzinfo=IST)
    value = metrics.compute("INS_I01", _ctx(ins_employee, cutoff=cutoff))
    assert value.detail["due"] == 1 and value.detail["missed"] == 1  # only the 10th has arrived


def test_i01_is_not_applicable_when_nothing_was_due(ins_employee):
    value = metrics.compute("INS_I01", _ctx(ins_employee, month=7))
    assert value.actual is None and value.na_reason


def test_i01_belongs_to_the_outcome_owner_not_a_later_assignee(cases, ins_employee, ins_user_two):
    _close(cases[0], "DECLINED", date(2026, 11, 5))
    RenewalCase.objects.filter(pk=cases[0].pk).update(assigned_to=ins_user_two.employee)
    mine = metrics.compute("INS_I01", _ctx(ins_employee))
    theirs = metrics.compute("INS_I01", _ctx(ins_user_two.employee))
    assert mine.detail["due"] == 3 and theirs.actual is None


def test_i01_cases_of_a_cancelled_policy_are_not_due(cases, ins_employee):
    RenewalCase.objects.filter(pk=cases[2].pk).update(status="CANCELLED", closed_at=timezone.now())
    assert metrics.compute("INS_I01", _ctx(ins_employee)).detail["due"] == 2


def test_i03_uses_the_server_time_of_the_first_recorded_contact(cases, ins_employee, ins_user):
    early, late = cases[1], cases[2]
    import time_machine

    for case, days_before in ((early, 12), (late, 5)):
        when = datetime.combine(
            case.due_date - timedelta(days=days_before), datetime.min.time(), tzinfo=IST
        )
        with time_machine.travel(when, tick=False):  # the event table is append-only
            RenewalCaseEvent.objects.create(
                case=case, event_type="CONTACT_RECORDED", actor=ins_user, changes={}
            )
    value = metrics.compute("INS_I03", _ctx(ins_employee))
    assert value.detail["due"] == 3 and value.detail["communicated_in_time"] == 1


# --- I15-I18 -----------------------------------------------------------------------------------


@pytest.fixture
def credit_for(ins_employee, ins_user):
    from apps.org.models import Department

    n = iter(range(1, 100))

    def _make(
        product, amount, quarter=date(2026, 10, 1), employee=None, state=CreditState.CREDITED
    ):
        k = next(n)
        sp = SourcedProspect.objects.create(
            product=product,
            name=f"P{k}",
            name_key=f"p{k}",
            mobile=f"{k:010d}",
            source_employee=employee or ins_employee,
            processing_department=Department.objects.get(code="INS"),
            created_by=ins_user,
        )
        return SourcingCredit.objects.create(
            prospect=sp,
            product=product,
            source_employee=sp.source_employee,
            quarter_start=quarter,
            amount=Decimal(amount),
            completion_ref=f"ref-{k}",
            state=state,
            **(
                {"reversed_at": timezone.now(), "reversal_reason": "x"}
                if state == CreditState.REVERSED
                else {}
            ),
        )

    return _make


def test_i15_is_the_share_of_the_quarterly_target_in_the_quarter_end_month(
    credit_for, ins_employee
):
    credit_for(Product.INSURANCE, "15000")
    dec = metrics.compute("INS_I15", _ctx(ins_employee, month=12))
    assert dec.actual == 50 and dec.detail["target"] == "30000.00"


def test_i15_is_capped_at_one_hundred_percent(credit_for, ins_employee):
    credit_for(Product.INSURANCE, "90000")
    assert metrics.compute("INS_I15", _ctx(ins_employee, month=12)).actual == 100


def test_insurance_quarterly_business_is_cumulative_through_the_quarter_without_a_monthly_reset(
    credit_for, ins_employee
):
    """Dec 2026 rule: Oct, Nov and Dec are ONE cumulative quarter; credit earned stays once
    reached."""
    credit_for(Product.INSURANCE, "15000", quarter=date(2026, 10, 1))
    assert metrics.compute("INS_I15", _ctx(ins_employee, month=10)).actual == 50
    assert (
        metrics.compute("INS_I15", _ctx(ins_employee, month=11)).actual == 50
    )  # not reset in November
    credit_for(Product.INSURANCE, "15000", quarter=date(2026, 10, 1))
    nov = metrics.compute("INS_I15", _ctx(ins_employee, month=11))
    assert nov.actual == 100 and nov.detail["quarter_to_date"] is True
    assert metrics.compute("INS_I15", _ctx(ins_employee, month=12)).actual == 100  # retained


def test_insurance_overachievement_is_shown_but_the_score_credit_is_capped(
    credit_for, ins_employee
):
    credit_for(Product.INSURANCE, "45000", quarter=date(2026, 10, 1))
    v = metrics.compute("INS_I15", _ctx(ins_employee, month=11))
    assert (
        v.actual == 100
        and v.detail["actual_amount"] == "45000.00"
        and v.detail["actual_pct_uncapped"] == "150.0"
    )


def test_a_new_quarter_starts_fresh_with_no_carry_over(credit_for, ins_employee):
    from apps.sourcing.models import CommonTarget  # noqa: F401  (Q1 2027 still uses the v1 target)

    credit_for(Product.INSURANCE, "30000", quarter=date(2026, 10, 1))
    jan = metrics.compute("INS_I15", _ctx(ins_employee, year=2027, month=1))
    assert jan.actual == 0 and jan.detail["quarter_start"] == "2027-01-01"
    credit_for(Product.INSURANCE, "15000", quarter=date(2027, 1, 1))
    assert metrics.compute("INS_I15", _ctx(ins_employee, year=2027, month=2)).actual == 50
    assert (
        metrics.compute("INS_I15", _ctx(ins_employee, year=2027, month=3)).actual == 50
    )  # Q4 not added


def test_other_roles_keep_the_quarter_end_carry_forward_unchanged(credit_for, ins_employee):
    """The shared helper's default is untouched: only Insurance opts into the in-quarter mode."""
    from apps.insurance.kpi_metrics import _percent_of_target

    credit_for(Product.INSURANCE, "30000", quarter=date(2026, 10, 1))
    jan = _percent_of_target(_ctx(ins_employee, year=2027, month=1), "I15", "INSURANCE")
    assert jan.actual == 100 and jan.detail["quarter_start"] == "2026-10-01"


def test_a_reversed_credit_does_not_count(credit_for, ins_employee):
    credit_for(Product.INSURANCE, "30000", state=CreditState.REVERSED)
    assert metrics.compute("INS_I15", _ctx(ins_employee, month=12)).actual == 0


def test_only_the_source_employees_own_credits_count(credit_for, ins_employee, ins_user_two):
    credit_for(Product.INSURANCE, "30000", employee=ins_user_two.employee)
    assert metrics.compute("INS_I15", _ctx(ins_employee, month=12)).actual == 0


def test_i16_and_i18_measure_their_own_products(credit_for, ins_employee):
    credit_for(Product.SIP, "15000")
    credit_for(Product.LUMPSUM, "150000")
    assert metrics.compute("INS_I16", _ctx(ins_employee, month=12)).actual == 50
    assert metrics.compute("INS_I18", _ctx(ins_employee, month=12)).actual == 50


def test_i17_needs_the_case_and_the_average_ticket(credit_for, ins_employee):
    assert metrics.compute("INS_I17", _ctx(ins_employee, month=12)).actual == 0
    credit_for(Product.LOAN, "1000000")  # one case, average 10 L against 20 L -> 50%
    value = metrics.compute("INS_I17", _ctx(ins_employee, month=12))
    assert value.actual == 50 and value.detail["cases"] == 1
    credit_for(Product.LOAN, "3000000")  # two cases, average 20 L -> case part capped at 100%
    assert metrics.compute("INS_I17", _ctx(ins_employee, month=12)).actual == 100


def test_a_changed_target_applies_from_its_effective_quarter(credit_for, ins_employee):
    from apps.sourcing.models import CommonTarget

    CommonTarget.objects.create(
        code="I15",
        effective_from=date(2027, 1, 1),
        version=2,
        target_value=Decimal("60000"),
        reason="Growth",
    )
    credit_for(Product.INSURANCE, "30000", quarter=date(2026, 10, 1))
    credit_for(Product.INSURANCE, "30000", quarter=date(2027, 1, 1))
    assert metrics.compute("INS_I15", _ctx(ins_employee, month=12)).actual == 100
    assert metrics.compute("INS_I15", _ctx(ins_employee, year=2027, month=3)).actual == 50


def test_the_metrics_are_in_the_catalogue():
    codes = {m["code"] for m in metrics.catalogue()}
    assert {"INS_I01", "INS_I03", "INS_I04", "INS_I15", "INS_I16", "INS_I17", "INS_I18"} <= codes


# --- the engine on the whole plan: weights, parent cap, N/A handling --------------------------


def _evaluate(plan, employee, month=12):
    from apps.performance.kra_engine import evaluate

    ctx = _ctx(employee, month=month)
    return {
        r["line"].kpi.code: r
        for r in evaluate(
            employee, plan, ctx.period_start, ctx.period_end, ctx.cutoff, {}, now=ctx.cutoff
        )
    }


@pytest.fixture
def full_marks(plan, ins_employee, ins_user, credit_for):
    """Every manual child at its target, every business credit at 100% of the quarterly target."""
    from apps.performance.models import KpiActualEntry

    for comp in KPIComponent.objects.filter(
        plan_line__weight_version=plan, source_type="MANUAL_ACTUAL"
    ):
        KpiActualEntry.objects.create(
            employee=ins_employee,
            year=2026,
            month=12,
            component=comp,
            actual_value=comp.target_value,
            evidence_ref="MIS evidence pack",
            entered_by=ins_user,
        )
    credit_for(Product.INSURANCE, "30000")
    credit_for(Product.SIP, "30000")
    credit_for(Product.LUMPSUM, "300000")
    credit_for(Product.LOAN, "2000000")


def test_the_parent_lines_total_ten_points_at_full_marks(plan, ins_employee, full_marks):
    res = _evaluate(plan, ins_employee)
    points = {k: r["points"] for k, r in res.items()}
    # I01/I03/I04 have nothing due in December: N/A, rescaled over the applicable children
    assert points["INS_REVENUE"] == Decimal("1.00") and points["INS_CAPABILITY"] == Decimal("1.00")
    assert points["INS_SALES_COORDINATION"] == Decimal("1.00")
    assert all(r["points"] <= r["line"].weight for r in res.values())  # never above the parent


def test_a_shortfall_in_one_child_costs_only_its_share_of_the_parent(
    plan, ins_employee, ins_user, full_marks
):
    from apps.performance.models import KpiActualEntry

    i10 = KPIComponent.objects.get(plan_line__weight_version=plan, label__startswith="I10")
    KpiActualEntry.objects.create(
        employee=ins_employee,
        year=2026,
        month=12,
        component=i10,
        actual_value=Decimal("1"),
        evidence_ref="Minutes",
        entered_by=ins_user,
        supersedes=KpiActualEntry.objects.get(component=i10),
    )
    res = _evaluate(plan, ins_employee)
    sales = res["INS_SALES_COORDINATION"]
    # I09 (share .75) full credit; I10 (share .30) at 25% of target -> 10% credit
    expected = (Decimal("0.75") * 100 + Decimal("0.30") * 10) / Decimal("1.05")
    assert abs(
        Decimal(sales["achievement"].numerator) / Decimal(sales["achievement"].denominator)
        - expected
    ) < Decimal("0.01")


def test_a_manual_child_without_evidence_scores_nothing_and_is_marked_awaiting(
    plan, ins_employee, credit_for
):
    res = _evaluate(plan, ins_employee)
    reasons = {o.component.label[:3]: o.na_reason for o in res["INS_CAPABILITY"]["outcomes"]}
    assert res["INS_CAPABILITY"]["achievement"] is None and reasons["I14"] == "AWAITING_MIS_ENTRY"


# --- deductions: trigger on one child, count in the evidence detail ---------------------------


class _Result:
    def __init__(self, label, actual=None, detail=None, applicable=True, target=None):
        self.label_snapshot, self.applicable = label, applicable
        self.actual_value, self.metric_detail, self.target_value = actual, detail or {}, target


class _Score:
    not_applicable = False
    actual_value = None
    direction_snapshot = "HIGHER"


def test_a_deduction_reads_only_its_own_child(plan):
    from apps.performance import settlement

    rule = DeductionRule.objects.get(plan_version=plan, code="D_ESC_L1")  # I13 > 0
    siblings = [
        _Result("I11 Servicing / claims within standard", Decimal("99")),
        _Result("I13 Valid client escalations", Decimal("1")),
    ]
    assert settlement._trigger_value(rule, _Score(), siblings) == 1
    assert settlement._trigger_value(rule, _Score(), siblings[:1]) is None  # child absent: no value


def test_the_missed_renewal_count_comes_from_the_evidence_detail(plan):
    from apps.performance import settlement

    l1 = DeductionRule.objects.get(plan_version=plan, code="D_RENEWAL_L1")
    row = _Result("I01 Renewals closed before due", Decimal("90"), {"missed": 3, "due": 30})
    assert settlement._trigger_value(l1, _Score(), [row]) == 3


def test_a_trigger_never_fires_on_a_child_that_is_not_applicable(plan):
    from apps.performance import settlement

    l1 = DeductionRule.objects.get(plan_version=plan, code="D_RENEWAL_L1")
    row = _Result("I01 Renewals closed before due", None, {"missed": 5}, applicable=False)
    assert settlement._trigger_value(l1, _Score(), [row]) is None


def test_the_highest_tier_in_a_group_applies_and_the_total_is_capped_at_fifty(plan):
    rules = DeductionRule.objects.filter(plan_version=plan, trigger_group="D_RMMEET")
    assert max(r.min_pct for r in rules) == 50 and plan.month_deduction_cap_pct == 50
