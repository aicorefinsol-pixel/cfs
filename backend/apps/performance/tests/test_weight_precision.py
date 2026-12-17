"""Exact 0.125 weights (migration 0020): storage, validation, API form, engine arithmetic and
unchanged two-decimal values. The master HR scorecard has four 0.125 lines (H01-H04, 0.50 total)."""

from datetime import datetime
from decimal import Decimal

import pytest
import time_machine
from django.db import connection
from rest_framework.exceptions import ValidationError

from apps.accounts import roles
from apps.core.errors import FieldValidationError
from apps.core.timeutils import IST
from apps.performance import config_services as svc
from apps.performance import kra_engine
from apps.performance.api.fields import WeightField as ApiWeightField
from apps.performance.fields import WeightField, display_weight
from apps.performance.models import KPIWeight, KPIWeightVersion, scaled_points

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def frozen_today():
    with time_machine.travel(datetime(2026, 10, 8, 12, 0, tzinfo=IST), tick=False):
        yield


@pytest.fixture
def hr(make_user):
    return make_user(roles.HR)


def _plan() -> KPIWeightVersion:
    return KPIWeightVersion.objects.get(configuration="OPERATIONS_KRA", version=1)


def _scale(table: str) -> int:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT numeric_precision, numeric_scale FROM information_schema.columns "
            "WHERE table_name = %s AND column_name = 'weight'",
            [table],
        )
        return cursor.fetchone()


def test_both_weight_columns_are_numeric_6_3():
    assert _scale("performance_kpi_weight") == (6, 3)
    assert _scale("performance_monthly_kpi_score") == (6, 3)


def test_a_line_stores_and_reads_back_exactly_0_125(hr):
    line = _plan().weights.order_by("position").first()
    svc.update_plan_line(actor=hr, line=line, weight=Decimal("0.125"))
    stored = KPIWeight.objects.get(pk=line.pk).weight
    assert stored == Decimal("0.125")
    assert str(stored) == "0.125"  # never 0.13 or 0.12


def test_four_lines_of_0_125_total_exactly_0_50(hr):
    lines = list(_plan().weights.order_by("position")[:4])
    for line in lines:
        svc.update_plan_line(actor=hr, line=line, weight=Decimal("0.125"))
    total = sum((KPIWeight.objects.get(pk=line.pk).weight for line in lines), Decimal("0"))
    assert total == Decimal("0.500")


def test_a_fourth_decimal_is_still_refused(hr):
    line = _plan().weights.order_by("position").first()
    with pytest.raises(FieldValidationError) as excinfo:
        svc.update_plan_line(actor=hr, line=line, weight=Decimal("0.1254"))
    assert "at most 3 decimal places" in str(excinfo.value.fields["weight"])


def test_existing_two_decimal_weights_read_back_with_two_decimals():
    for line in _plan().weights.all():
        assert line.weight == line.weight.quantize(Decimal("0.01"))
        assert line.weight.as_tuple().exponent == -2, line.weight


def test_api_field_shows_two_decimals_unless_a_third_is_needed():
    field = ApiWeightField()
    assert field.to_representation(Decimal("3.000")) == "3.00"
    assert field.to_representation(Decimal("0.500")) == "0.50"
    assert field.to_representation(Decimal("0.125")) == "0.125"
    assert field.to_representation(None) is None


def test_api_field_accepts_three_decimals_and_refuses_four():
    field = ApiWeightField()
    assert field.run_validation("0.125") == Decimal("0.125")
    with pytest.raises(ValidationError):
        field.run_validation("0.1254")


def test_display_weight_never_rounds():
    assert display_weight(Decimal("0.125")) == Decimal("0.125")
    assert display_weight(Decimal("1.500")) == Decimal("1.50")
    assert display_weight(Decimal("0.130")) == Decimal("0.13")
    assert WeightField().decimal_places == 3


def test_engine_points_and_scaling_use_the_exact_weight():
    assert kra_engine.kpi_points(Decimal("0.125"), Decimal("100")) == Decimal("0.125000")
    assert kra_engine.kpi_points(Decimal("0.125"), Decimal("80")) == Decimal("0.100000")
    # 0.50 of 0.50 earned on a 0.50 applicable maximum is the full 10 points.
    assert scaled_points(Decimal("0.5"), Decimal("0.500")) == Decimal("10.000000")


def test_the_activation_total_counts_three_decimals(hr):
    plan = _plan()
    lines = list(plan.weights.order_by("position"))
    # Move 0.375 from the last line to three lines in 0.125 steps: the plan total stays exact.
    last = lines[-1]
    svc.update_plan_line(actor=hr, line=last, weight=last.weight - Decimal("0.375"))
    for line in lines[:3]:
        svc.update_plan_line(actor=hr, line=line, weight=line.weight + Decimal("0.125"))
    total = sum((KPIWeight.objects.get(pk=x.pk).weight for x in lines), Decimal("0"))
    assert total == Decimal("10.00")
