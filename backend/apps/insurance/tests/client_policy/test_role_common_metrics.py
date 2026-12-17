"""The role guides give every role the same four common business targets under different KPI codes
(DM M01-M04, HR H01-H04, Loan L14/L15/L16/L20, Operations O15-O18). Each must measure the SAME
credits against the
SAME Admin-set common target as INS_I15-I18, and L09 / L13 must follow the Loan Manager guide."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.core.timeutils import IST
from apps.performance import metrics
from apps.sourcing.models import CreditState, Product, SourcedProspect, SourcingCredit
from apps.sourcing.role_kpi_metrics import ROLE_COMMON

pytestmark = pytest.mark.django_db


def _ctx(employee, year=2026, month=12, cutoff=None):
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
def credit_for(ins_employee, ins_user):
    from apps.org.models import Department

    n = iter(range(1, 100))

    def _make(product, amount, employee=None, state=CreditState.CREDITED):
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
            quarter_start=date(2026, 10, 1),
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


UNDER = {"I16": "INS_I16", "I15": "INS_I15", "I18": "INS_I18", "I17": "INS_I17"}


def test_there_are_sixteen_role_codes_and_each_underlying_line_appears_once_per_role():
    assert len(ROLE_COMMON) == 16
    for prefix in ("DM_", "HR_", "LOAN_", "OPS_"):
        mine = [v for k, v in ROLE_COMMON.items() if k.startswith(prefix)]
        assert sorted(u for u, _ in mine) == ["I15", "I16", "I17", "I18"]


def test_the_guide_code_mapping_is_exact():
    assert {ROLE_COMMON[k] for k in ("DM_M01", "HR_H01", "LOAN_L14", "OPS_O15")} == {("I16", "SIP")}
    assert {ROLE_COMMON[k] for k in ("DM_M02", "HR_H02", "LOAN_L15", "OPS_O16")} == {
        ("I15", "INSURANCE")
    }
    assert {ROLE_COMMON[k] for k in ("DM_M03", "HR_H03", "LOAN_L20", "OPS_O17")} == {
        ("I18", "LUMPSUM")
    }
    assert {ROLE_COMMON[k] for k in ("DM_M04", "HR_H04", "LOAN_L16", "OPS_O18")} == {
        ("I17", "LOAN")
    }


@pytest.mark.parametrize("code", sorted(ROLE_COMMON))
def test_every_role_code_equals_the_insurance_line_on_the_same_credits(
    code, credit_for, ins_employee
):
    under, product = ROLE_COMMON[code]
    credit_for(getattr(Product, product), "20000" if product != "LOAN" else "2500000")
    mine = metrics.compute(code, _ctx(ins_employee))
    ref = metrics.compute(UNDER[under], _ctx(ins_employee))
    assert mine.actual == ref.actual and mine.actual is not None
    assert mine.detail["common_target_code"] == under


def test_a_credit_is_counted_for_its_source_only_and_a_reversed_credit_does_not_count(
    credit_for, ins_employee, ins_user_two
):
    credit_for(Product.SIP, "30000", employee=ins_user_two.employee)
    credit_for(Product.SIP, "30000", state=CreditState.REVERSED)
    for code in ("DM_M01", "HR_H01", "LOAN_L14", "OPS_O15"):
        assert metrics.compute(code, _ctx(ins_employee)).actual == 0


def test_a_role_without_a_configured_target_is_not_applicable_never_invented(ins_employee):
    v = metrics.compute(
        "DM_M01", _ctx(ins_employee, year=2026, month=9)
    )  # before the first configured quarter
    assert v.actual is None


# --- L09 and L13 -------------------------------------------------------------------------------


@pytest.fixture
def loan_step(ins_employee, ins_user):
    from apps.org.models import Department
    from apps.sourcing.models import LeadStageSla

    n = iter(range(1, 50))

    def _make(stage, started, due_h, done_h=None, employee=None):
        k = next(n)
        sp = SourcedProspect.objects.create(
            product=Product.LOAN,
            name=f"L{k}",
            name_key=f"l{k}",
            mobile=f"9{k:09d}",
            source_employee=ins_employee,
            processing_department=Department.objects.get(code="INS"),
            created_by=ins_user,
        )
        s = datetime(2026, 12, started, 10, 0, tzinfo=IST)
        return LeadStageSla.objects.create(
            prospect=sp,
            stage=stage,
            cycle=1,
            started_at=s,
            due_at=s + timedelta(hours=due_h),
            seconds=due_h * 3600,
            clock="WORKING",
            employee=employee or ins_employee,
            completed_at=None if done_h is None else s + timedelta(hours=done_h),
            met=None if done_h is None else done_h <= due_h,
        )

    return _make


def test_l09_is_steps_within_standard_over_steps_tracked(loan_step, ins_employee):
    loan_step("LOAN_P4_2", 2, 2, 1)  # in time
    loan_step("LOAN_P4_2", 3, 2, 5)  # late
    loan_step("LOAN_P4_3", 4, 48, 20)  # in time
    loan_step("LOAN_P4_6", 5, 8, None)  # never completed, window long past: late
    v = metrics.compute("LOAN_L09", _ctx(ins_employee))
    assert v.actual == 50 and v.detail["tracked"] == 4 and v.detail["within_standard"] == 2


def test_l09_never_counts_the_rm_step_or_someone_elses_steps(loan_step, ins_employee, ins_user_two):
    loan_step("LOAN_P4_5", 2, 48, None)  # P4.5 belongs to the referring RM
    loan_step("LOAN_P4_2", 2, 2, 5, employee=ins_user_two.employee)
    assert (
        metrics.compute("LOAN_L09", _ctx(ins_employee)).actual is None
    )  # nothing tracked: not applicable


def test_l13_counts_only_recorded_reviews_never_a_reminder(ins_employee, ins_user):
    from apps.sourcing.models import LoanReview

    assert metrics.compute("LOAN_L13", _ctx(ins_employee)).actual == 0
    for d in (2, 3):
        LoanReview.objects.create(
            scheduled_for=date(2026, 12, 2),
            held_at=datetime(2026, 12, d, 11, 30, tzinfo=IST),
            held_by=ins_user,
        )
    LoanReview.objects.create(
        scheduled_for=date(2026, 11, 25),
        held_at=datetime(2026, 11, 25, 11, 30, tzinfo=IST),
        held_by=ins_user,
    )
    assert metrics.compute("LOAN_L13", _ctx(ins_employee)).actual == 2
