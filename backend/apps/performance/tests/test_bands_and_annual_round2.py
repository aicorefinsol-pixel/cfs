"""P-19 / P-20 (18 Oct, round 2): direct tests for the seeded band values and the annual band.

P-19: HR_BANDS (D-33, HR's 100-point scorecard / 10) and KRA_BANDS (RM policy v3 s8) carry
exactly the approved names and lower bounds, stay DRAFT, and are the plans' band schemes.
P-20: the annual band (D-16, policy s10) classifies the AVERAGE of the counted (finalized KRA)
months with the latest counted month's ANNUAL band scheme; boundaries are inclusive lower
bounds; no counted month means no band.
"""

from calendar import monthrange
from datetime import date
from decimal import Decimal as D

import pytest

from apps.accounts import roles
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.performance.annual import annual_summary
from apps.performance.models import BandScheme, KPIWeightVersion, MonthlyPerformance

pytestmark = pytest.mark.django_db


def _bands(code):
    scheme = BandScheme.objects.get(code=code, version=1)
    return scheme, [(b.name, b.min_points, b.position) for b in scheme.bands.order_by("position")]


def test_hr_band_values_are_the_approved_ones_and_stay_draft():
    scheme, bands = _bands("HR_BANDS")
    assert scheme.status == "DRAFT"
    assert bands == [
        ("Top Performer", D("9.00"), 1),
        ("Strong", D("7.50"), 2),
        ("Average", D("6.00"), 3),
        ("Underperformer", D("0.00"), 4),
    ]
    hr_plan = KPIWeightVersion.objects.get(configuration="HR_KRA", version=1)
    assert hr_plan.band_scheme_id == scheme.pk and hr_plan.annual_band_scheme_id == scheme.pk


def test_rm_policy_band_values_match_section_8_and_stay_draft():
    scheme, bands = _bands("KRA_BANDS")
    assert scheme.status == "DRAFT"  # activation is a separate, explicit step (M-15)
    assert bands == [
        ("High Performer", D("9.00"), 1),
        ("Consistent Performer", D("7.50"), 2),
        ("Needs Improvement", D("6.00"), 3),
        ("Performance Concern", D("0.00"), 4),
    ]
    rm_plan = KPIWeightVersion.objects.get(configuration="RM_KRA", version=1)
    assert rm_plan.band_scheme_id == scheme.pk and rm_plan.annual_band_scheme_id == scheme.pk


@pytest.fixture
def employee(make_user):
    return EmployeeFactory(
        user=make_user(roles.EMPLOYEE, email="annual@example.com"),
        department=Department.objects.get(code="RM"),
    )


def _month(
    employee, month, final_total, configuration="RM_KRA", status="FINALIZED", applicable=D("10.00")
):
    version = KPIWeightVersion.objects.get(configuration=configuration, version=1)
    return MonthlyPerformance.objects.create(
        employee=employee,
        year=2026,
        month=month,
        period_start=date(2026, month, 1),
        period_end=date(2026, month, monthrange(2026, month)[1]),
        weight_version=version,
        status=status,
        calculation_model="KRA_POINTS",
        band_scheme=version.band_scheme,
        final_total=final_total,
        max_points_applicable=applicable,
    )


@pytest.mark.parametrize(
    "totals, band",
    [
        ((D("9.5"), D("8.5"), D("9.2")), "High Performer"),  # average 9.066667
        ((D("9.0"),), "High Performer"),  # boundary: >= 9.0
        ((D("8.99"),), "Consistent Performer"),
        ((D("7.5"), D("7.5")), "Consistent Performer"),  # boundary: >= 7.5
        ((D("7.49"),), "Needs Improvement"),
        ((D("6.0"),), "Needs Improvement"),
        ((D("5.99"), D("2.0")), "Performance Concern"),
    ],
)
def test_the_annual_average_is_classified_with_the_policy_bands(employee, totals, band):
    for month, total in enumerate(totals, start=1):
        _month(employee, month, total)
    summary = annual_summary(employee, 2026)
    assert summary["applicable_months"] == len(totals)
    assert summary["annual_band"] == band


def test_only_finalized_months_count_for_the_annual_band(employee):
    _month(employee, 1, D("9.5"))
    _month(employee, 2, D("1.0"), status="CALCULATED")  # not finalized: never counted, never 0
    summary = annual_summary(employee, 2026)
    assert (summary["applicable_months"], summary["annual_band"]) == (1, "High Performer")


def test_the_annual_band_uses_the_latest_months_annual_scheme(employee):
    """An HR employee's year is classified with HR_BANDS, not with the RM / KRA names."""
    _month(employee, 1, D("9.1"), configuration="HR_KRA")
    assert annual_summary(employee, 2026)["annual_band"] == "Top Performer"


def test_no_counted_month_means_no_annual_band(employee):
    _month(employee, 1, D("8.0"), status="UNDER_REVIEW")
    summary = annual_summary(employee, 2026)
    assert summary["applicable_months"] == 0
    assert summary["annual_average"] is None and summary["annual_band"] == ""


def test_the_employees_own_annual_view_returns_the_band(employee, client_for):
    _month(employee, 1, D("7.6"))
    response = client_for(employee.user).get("/api/v1/performance/my/annual/", {"year": 2026})
    assert response.status_code == 200, response.content
    assert response.json()["annual_band"] == "Consistent Performer"


def test_r08_evidence_source_is_the_policy_label():
    """Label-only correction (round 2): the policy names "Dialer / CRM call log" for R08."""
    from apps.performance.models import KPI

    assert KPI.objects.get(code="RM_R08").evidence_source == "Dialer / CRM call log"
