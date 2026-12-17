"""50% month deduction cap and N/A rescaling on STORED values (approved 16 Oct 2026), through the
review services, the annual figures, the employee view and the exports.

The month fixture (test_kra_review): Accuracy 3.0 + manual KPIs 2.0 + 1.2 + 0.6 + 1.0 = 7.8
points of 8.5 applicable (Financial Accuracy marked N/A by HR).
"""

import csv
import io
from datetime import date
from decimal import Decimal

import pytest

from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.performance import kra_reports
from apps.performance import review_services as review
from apps.performance.annual import annual_summary

from .guard_bypass import KPI_SCORE, MONTHLY, guards_off
from .test_kra_calculation import CLOSE
from .test_kra_review import (  # noqa: F401
    _calc,
    _component,
    _deduct,
    _fresh,
    _kpi_id,
    _submitted,
    hr,
    month,
)

pytestmark = pytest.mark.django_db
D = Decimal


def _stored_within_cap(record):
    record = _fresh(record)
    base = record.auto_total + record.adjustment_total
    assert record.deduction_total * 2 <= base  # the cap, on the stored values
    scores = list(record.kpi_scores.all())
    assert record.final_total == sum(s.final_points for s in scores)  # E4 still holds
    assert record.deduction_total == sum(s.deduction_points for s in scores if not s.not_applicable)
    for score in scores:  # a component never shows more than its KPI (same rounding direction)
        components = sum(c.deduction_points for c in score.component_results.all())
        assert components <= score.deduction_points
    return record


def test_deductions_above_50_percent_are_cut_pro_rata_and_stored_within_the_cap(  # noqa: F811
    month,
    hr,
):
    plan, _, record = month
    record = _submitted(record, hr)
    accuracy = _component(record, "ACCURACY")
    record = _deduct(
        record, hr, plan, "MISSED_RECONCILIATION", D("50"), component_id=accuracy.component_id
    )
    record = _deduct(
        record, hr, plan, "DELAYED_SYSTEM_UPDATE", D("30"), kpi_id=_kpi_id(record, "ACCURACY")
    )
    record = _deduct(record, hr, plan, "DATA_INCONSISTENCY", D("40"))
    # Eligible: component 1.5, KPI 30% of 1.5 = 0.45, overall 40% of 5.85 = 2.34 -> 4.29 of 7.8
    # (55%) -> limit 3.9 -> factor 3.9 / 4.29 = 10/11 for every deduction.
    record = _stored_within_cap(record)
    detail = review.month_detail(record)
    cap = detail["deduction_cap"]
    assert (cap["applied"], cap["base_points"], cap["limit_points"], cap["eligible_points"]) == (
        True,
        D("7.8"),
        D("3.9"),
        D("4.29"),
    )
    assert record.final_total >= D("3.9") and record.deduction_total <= D("3.9")
    assert abs(record.deduction_total - D("3.9")) <= D("0.000006")
    lines = [line for line in detail["deduction_lines"] if line["rate_pct"] is not None]
    assert sum(line["eligible_points"] for line in lines) == D("4.29")
    assert abs(sum(line["points"] for line in lines) - record.deduction_total) <= D("0.000003")
    assert {line["application_ids"][0] for line in lines} == {
        a.pk for a in record.deduction_applications.all()
    }  # HR's records are all still there
    # Reversing the overall deduction: 1.95 of 7.8 = 25% -> below the cap, nothing cut
    overall = record.deduction_applications.get(rule__code="DATA_INCONSISTENCY")
    record = review.reverse_deduction(
        actor=hr,
        performance=record,
        version=record.version,
        application_id=overall.pk,
        reason="Wrong month",
    )
    record = _stored_within_cap(record)
    assert (record.deduction_total, record.final_total) == (D("1.95"), D("5.85"))
    assert review.month_detail(record)["deduction_cap"]["applied"] is False


def test_repeated_applications_still_respect_rule_caps_then_the_month_cap(  # noqa: F811
    month,
    hr,
):
    plan, _, record = month
    record = _submitted(record, hr)
    for _ in range(3):  # 3 x 40% = 120% of the uncapped overall rule -> 100% (E11)
        record = _deduct(record, hr, plan, "DATA_INCONSISTENCY", D("40"))
    record = _stored_within_cap(record)
    assert (record.deduction_total, record.final_total) == (D("3.9"), D("3.9"))  # 50% kept
    assert record.scaled_total == D("4.588235")  # 3.9 of 8.5 applicable = 4.588235 of 10
    assert record.band_name == "Performance Concern"


def test_n_a_rescaling_band_annual_employee_view_and_exports(  # noqa: F811
    month,
    hr,
    ist,
):
    _, emp, record = month
    record = _submitted(record, hr)
    record = review.finalize(actor=hr, performance=record, version=record.version)
    assert (record.final_total, record.max_points_applicable, record.scaled_total) == (
        D("7.8"),
        D("8.50"),
        D("9.176471"),
    )
    assert record.band_name == "High Performer"  # read from 9.176471, not from 7.8
    annual = annual_summary(emp, 2026)
    assert (annual["applicable_months"], annual["annual_total"], annual["annual_average"]) == (
        1,
        D("9.176471"),
        D("9.176471"),
    )
    assert annual["months"][0]["scaled_total"] == D("9.176471")
    assert review.employee_view(record)["scaled_total"] == D("9.176471")

    records = kra_reports.with_export_details(
        kra_reports.kra_report_queryset(hr, kra_reports.parse_kra_filters({}))
    )
    rows = list(csv.reader(io.StringIO(kra_reports.write_csv(records).decode("utf-8-sig"))))
    header, data = rows[0], rows[1:]
    scaled = header.index("Scaled Total (10-point)")
    reason = header.index("N/A Reason")
    assert {row[scaled] for row in data} == {"9.176471"}
    by_kpi = {row[header.index("KPI Code")]: row[reason] for row in data}
    assert by_kpi["FINANCIAL_ACCURACY"] == "HR_MARKED_NA" and by_kpi["ACCURACY"] == ""


def test_a_month_with_nothing_applicable_has_no_score_and_no_band(  # noqa: F811
    month,
    hr,
    ist,
):
    _, emp, record = month
    record = _fresh(record)
    for code in ("TIMELINESS", "CLIENT_SERVICING", "DATA_SYSTEM", "COMPLIANCE"):
        record = review.mark_manual_na(
            actor=hr,
            performance=record,
            version=_fresh(record).version,
            component_id=_component(record, code).component_id,
            reason="Not part of this month's duties",
        )
    # Approved leave for the whole month makes Accuracy's tasks N/A at the next calculation, so
    # nothing at all is applicable (zero applicable weight).
    review.record_leave(
        actor=hr,
        employee=emp,
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 30),
        reason="Approved long leave",
    )
    record = _calc(emp, ist, *CLOSE)
    assert (record.max_points_applicable, record.final_total) == (D("0"), D("0"))
    assert record.scaled_total is None and record.band_id is None and record.band_name == ""
    record = _submitted(record, hr)
    record = review.finalize(actor=hr, performance=record, version=record.version)
    annual = annual_summary(emp, 2026)
    assert annual["applicable_months"] == 0 and annual["annual_average"] is None
    assert [e["reason"] for e in annual["excluded"] if e["month"] == 11] == ["NOTHING_APPLICABLE"]


def test_marking_n_a_needs_a_real_reason_and_shows_it(month, hr):  # noqa: F811
    _, _, record = month
    record = _fresh(record)
    comp = _component(record, "COMPLIANCE").component_id
    version = record.version
    with pytest.raises(FieldValidationError) as short:
        review.mark_manual_na(
            actor=hr, performance=record, version=version, component_id=comp, reason="n/a"
        )
    assert "reason" in short.value.fields
    assert _fresh(record).version == version  # nothing written
    record = review.mark_manual_na(
        actor=hr,
        performance=record,
        version=version,
        component_id=comp,
        reason="Compliance audit moved to Q1",
    )
    kpi = next(k for k in review.month_detail(record)["kpis"] if k["code"] == "COMPLIANCE")
    assert kpi["hr_marked_na"] is True
    assert kpi["components"][0]["hr_reason"] == "Compliance audit moved to Q1"


def test_a_month_finalized_before_the_cap_rule_is_shown_as_stored(  # noqa: F811
    month,
    hr,
):
    """Review finding: a month finalized BEFORE the 50% rule (stored deductions above 50%) keeps
    its stored figures, and its per-rule lines are not cut, so they still add up to the stored
    deduction total; the cap is reported as not in force for that month."""
    plan, emp, record = month
    record = _submitted(record, hr)
    record = _deduct(record, hr, plan, "DATA_INCONSISTENCY", D("40"))
    record = _deduct(record, hr, plan, "DATA_INCONSISTENCY", D("40"))  # 80% eligible -> capped
    record = review.finalize(actor=hr, performance=_fresh(record), version=_fresh(record).version)
    # Simulate the pre-rule stored values (80% of 7.8 = 6.24 deducted, final 1.56). Round 3:
    # the database refuses edits of a finalized month, so the simulation switches that guard off.
    with guards_off(MONTHLY):
        type(record).objects.filter(pk=record.pk).update(
            deduction_total=D("6.24"), final_total=D("1.56")
        )
    record = _fresh(record)
    detail = review.month_detail(record)
    cap = detail["deduction_cap"]
    assert (cap["in_force"], cap["applied"], cap["eligible_points"]) == (False, False, D("6.24"))
    lines = [line for line in detail["deduction_lines"] if line["rate_pct"] is not None]
    assert sum(line["points"] for line in lines) == D("6.24")  # matches the stored total
    view = review.employee_view(record)
    assert sum(row["points"] for row in view["deductions"]) == D("6.24")


def test_reopening_a_month_finalized_before_the_cap_applies_the_cap_at_once(  # noqa: F811
    month,
    hr,
    admin_user,
):
    """Review finding: while such a month is under review again, its stored figures and the
    review screen must agree, so reopening re-settles it under the cap (and audits that)."""
    plan, emp, record = month
    record = _submitted(record, hr)
    for _ in range(2):
        record = _deduct(record, hr, plan, "DATA_INCONSISTENCY", D("40"))
    record = review.finalize(actor=hr, performance=_fresh(record), version=_fresh(record).version)
    # Simulate the pre-rule stored values on the record AND its KPI rows (80% deducted).
    record = _fresh(record)
    MonthlyKPIScore = type(record.kpi_scores.first())
    with guards_off(MONTHLY, KPI_SCORE):  # Round 3: simulation of pre-rule stored values only
        for score in record.kpi_scores.filter(not_applicable=False):
            points = score.auto_points + score.adjustment_points
            MonthlyKPIScore.objects.filter(pk=score.pk).update(
                deduction_points=(points * D("0.8")).quantize(D("0.000001")),
                final_points=points - (points * D("0.8")).quantize(D("0.000001")),
            )
        type(record).objects.filter(pk=record.pk).update(
            deduction_total=D("6.24"), final_total=D("1.56")
        )
    record = _fresh(record)
    assert review.month_detail(record)["deduction_cap"]["in_force"] is False
    reopened = review.reopen(
        actor=admin_user,
        performance=record,
        version=record.version,
        reason="Appeal: apply the new cap",
    )
    reopened = _stored_within_cap(reopened)
    assert (reopened.status, reopened.deduction_total) == ("UNDER_REVIEW", D("3.9"))
    cap = review.month_detail(reopened)["deduction_cap"]
    assert (cap["in_force"], cap["applied"]) == (True, True)
    audit = AuditLog.objects.filter(action="performance.kra_reopened").latest("id")
    assert audit.new_value["cap_applied_on_reopen"] is True
    assert audit.old_value["deduction_total"] == "6.240000"  # the finalized figures are kept
