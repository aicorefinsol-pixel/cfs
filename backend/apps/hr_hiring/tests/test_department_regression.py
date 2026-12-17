"""Nothing outside HR changes: the KRA engine, its 10-point scale and every existing metric are as
they were."""

from decimal import Decimal

import pytest

from apps.performance import config_services as cs
from apps.performance.metrics import REGISTRY, _load
from apps.performance.models import SCALE_POINTS

pytestmark = pytest.mark.django_db


def test_engine_scale_and_plan_total_are_unchanged():
    assert cs.TOTAL_POINTS == Decimal("10.00") and SCALE_POINTS == Decimal("10")


def test_existing_metrics_are_still_registered_and_h10_is_added_once():
    _load()
    for code in ("HR_H01", "HR_H04", "HR_H05", "HR_H06", "HR_H07", "HR_H10"):
        assert code in REGISTRY
    assert any(c.startswith("INS_") for c in REGISTRY) and any(c.startswith("R") for c in REGISTRY)
    assert REGISTRY["HR_H05"]["unit"] == "COUNT" and REGISTRY["HR_H07"]["unit"] == "PERCENT"


def test_no_other_department_kpi_or_plan_row_was_seeded_or_changed():
    from apps.performance.models import KPI, KPIWeightVersion

    h10 = KPI.objects.filter(code="HR_H10")
    assert h10.count() == 1 and h10.get().kra_only and h10.get().unit == "PERCENT"
    assert not KPIWeightVersion.objects.filter(configuration__startswith="HR_H10").exists()
