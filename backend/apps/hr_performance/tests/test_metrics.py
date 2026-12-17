from datetime import UTC, timedelta
from fractions import Fraction

import pytest

from apps.hr_performance import services
from apps.hr_performance.metrics import HR_METRIC_CODES
from apps.performance import metrics as registry
from apps.performance.metrics import MetricContext

pytestmark = pytest.mark.django_db


def ctx(employee, year, month):
    from datetime import date, datetime

    start = date(year, month, 1)
    end = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    moment = datetime(year, month, 1, tzinfo=UTC)
    return MetricContext(
        employee=employee,
        period_start=start,
        period_end=end,
        start=moment,
        end=moment + timedelta(days=31),
        cutoff=moment,
    )


def run(code, hr, period):
    return registry.compute(code, ctx(hr.employee, period[0], period[1]))


def test_registered_and_unit():
    for code in HR_METRIC_CODES:
        assert registry.known(code)
    assert registry.unit_of("HR_H05") == "COUNT" and registry.unit_of("HR_H07") == "PERCENT"


def test_gated_off_by_default(hr, approved, period):
    for code in HR_METRIC_CODES:
        value = run(code, hr, period)
        assert value.actual is None and value.na_reason == "HR_RULES_NOT_CONFIRMED"
        assert value.detail["pending"] == 1


def test_only_approved_baseline_counts(
    settings, hr, period, entry_data, upload, private_media, verifier
):
    settings.HR_PERFORMANCE_SCORING_ENABLED = True
    assert run("HR_H05", hr, period).na_reason == "NO_APPROVED_SUBMISSION"
    draft = services.open_draft(hr, period[0], period[1])
    services.add_entry(hr, draft.pk, entry_data)
    assert run("HR_H05", hr, period).na_reason == "NO_APPROVED_SUBMISSION"  # draft never counts
    services.add_evidence(hr, draft.pk, upload())
    services.submit(hr, draft.pk)
    pending = run("HR_H05", hr, period)
    assert pending.actual is None and pending.detail["pending"] == 1  # submitted never counts
    services.decide(verifier, draft.pk, "APPROVE")
    h05, h06, h07 = (run(c, hr, period) for c in HR_METRIC_CODES)
    assert h05.actual == Fraction(1) and h05.detail["pending"] == 0
    assert h06.actual == Fraction(30)
    assert h07.actual == Fraction(300, 8)  # 3 / 8 x 100 = 37.5


def test_pending_correction_keeps_baseline_values(settings, hr, approved, period, upload):
    settings.HR_PERFORMANCE_SCORING_ENABLED = True
    correction = services.open_draft(hr, period[0], period[1])
    services.update_entry(hr, correction.entries.first().pk, {"attendees": 90})
    services.add_evidence(hr, correction.pk, upload("c.pdf"))
    services.submit(hr, correction.pk)
    value = run("HR_H06", hr, period)
    assert value.actual == Fraction(30)  # baseline, not the pending 90
    assert value.detail["pending"] == 1  # but the month cannot finalize meanwhile


def test_zero_cases_are_na_not_zero(settings, hr, period, upload, private_media, verifier):
    settings.HR_PERFORMANCE_SCORING_ENABLED = True
    draft = services.open_draft(hr, period[0], period[1])
    services.update_notes(hr, draft.pk, "No IAP could be held: office closed for audit.")
    services.submit(hr, draft.pk)
    services.decide(verifier, draft.pk, "APPROVE")
    assert run("HR_H05", hr, period).actual == Fraction(0)
    assert run("HR_H06", hr, period).na_reason == "NO_IAP_HELD"
    assert run("HR_H07", hr, period).na_reason == "NO_QUALIFIED_LEADS"


def test_other_employees_never_mixed(settings, hr, hr_two, approved, period):
    settings.HR_PERFORMANCE_SCORING_ENABLED = True
    assert run("HR_H05", hr_two, period).na_reason == "NO_APPROVED_SUBMISSION"


def test_approval_refreshes_calculated_month_only_when_plan_uses_hr_metric(hr, approved):
    """No KRA plan exists for this employee in the test data: nothing is recalculated."""
    assert (
        services._refresh_stale_calculation(None, approved.month, approved)["state"]
        == "NO_CALCULATION"
    )
