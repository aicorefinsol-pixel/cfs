"""Round 3 (WS-A, MIG-0008): performance 0008 never silently reuses an object the owner may have
created, and its reverse never deletes an edited seed.

The functions of the migration are called with the live app registry inside the test's own
transaction (rolled back afterwards). The full forward / reverse is also rehearsed on disposable
databases (rehearsal logs)."""

import importlib
from decimal import Decimal

import pytest
from django.apps import apps

from apps.performance.models import KPI, DeductionRule, KPIWeightVersion

pytestmark = pytest.mark.django_db
seed = importlib.import_module("apps.performance.migrations.0008_policy_plans_seed")


@pytest.fixture(autouse=True)
def _reverse_later_seeds_first(db):
    """Migrations reverse newest-first: insurance 0016 (a later draft version of INS_KRA) is always
    reversed before performance 0008. These tests call 0008's reverse directly, so put the database
    in the state a real reverse would see. Rolled back with the test's transaction."""
    later = importlib.import_module("apps.insurance.migrations.0016_seed_kpi_matrix_plan")
    later.backwards(apps, None)


class _Editor:  # the reverse only reads the connection alias from the schema editor
    class connection:  # noqa: N801
        alias = "default"


def _rm_line(code):
    return KPIWeightVersion.objects.get(configuration="RM_KRA", version=1).weights.get(
        kpi__code=f"RM_{code}"
    )


def test_the_untouched_seed_shows_no_drift():
    assert seed._seed_drift(apps) == []


def test_the_r08_label_of_either_round_counts_as_untouched():
    KPI.objects.filter(code="RM_R08").update(evidence_source="CRM call log")  # 0009 reversed
    assert seed._seed_drift(apps) == []


@pytest.mark.parametrize("edit", ["target", "placeholder", "rule", "kpi", "family", "extra_line"])
def test_any_edit_is_drift_and_the_reverse_refuses(edit):
    plan = KPIWeightVersion.objects.get(configuration="RM_KRA", version=1)
    if edit == "target":
        type(_rm_line("R05")).objects.filter(pk=_rm_line("R05").pk).update(
            target_value=Decimal("30")
        )
    elif edit == "placeholder":
        type(_rm_line("R08")).objects.filter(pk=_rm_line("R08").pk).update(
            target_is_placeholder=False
        )
    elif edit == "rule":
        DeductionRule.objects.filter(plan_version=plan, code="CRM_NOT_UPDATED").update(
            cap_points=Decimal("7.00")
        )
    elif edit == "kpi":
        KPI.objects.filter(code="DM_CONTENT").update(description="Edited by HR")
    elif edit == "family":
        apps.get_model("performance", "KPIPlanFamily").objects.filter(code="DM_KRA").update(
            name="Digital Marketing (renamed)"
        )
    else:
        line = _rm_line("R16")
        type(line).objects.create(
            weight_version=plan,
            kpi=KPI.objects.get(code="DM_CONTENT"),
            weight=Decimal("0"),
            position=17,
        )
    drift = seed._seed_drift(apps)
    assert drift, edit
    plans_before = KPIWeightVersion.objects.count()
    with pytest.raises(RuntimeError, match="changed after seeding"):
        seed.unseed(apps, _Editor())
    assert KPIWeightVersion.objects.count() == plans_before  # nothing deleted


def test_the_reverse_still_removes_an_untouched_seed():
    seed.unseed(apps, _Editor())
    assert not KPIWeightVersion.objects.filter(configuration__in=seed.SEEDED_FAMILIES).exists()
    assert not KPI.objects.filter(code__startswith="RM_R").exists()
    assert KPIWeightVersion.objects.filter(configuration="OPERATIONS_KRA").exists()  # 0004's


def test_the_forward_refuses_every_collision_and_writes_nothing():
    # The test database already holds the seed, i.e. every seeded code "collides".
    with pytest.raises(RuntimeError) as exc:
        seed.seed(apps, None)
    message = str(exc.value)
    for expected in (
        "KPI codes already exist: DM_BUSINESS_CONTRIBUTION",
        "plan versions already exist: DM_KRA v1",
        "RM_BENCHMARK",
        "HR_BANDS",
        "plan families already exist",
        "Nothing was written",
    ):
        assert expected in message


def test_a_single_owner_kpi_with_a_seeded_code_is_reported(db):
    seed.unseed(apps, _Editor())  # back to the pre-0008 state
    KPI.objects.create(code="RM_R06", name="Owner's own stale-pipeline KPI", score_source="MANAGER")
    with pytest.raises(RuntimeError, match="KPI codes already exist: RM_R06"):
        seed.seed(apps, None)
    assert not KPIWeightVersion.objects.filter(configuration="RM_KRA").exists()
