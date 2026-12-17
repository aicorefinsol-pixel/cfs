"""Seeds the RM policy v3 s9 incentive as a DRAFT (inactive) plan. Values come from the policy;
those marked with a dagger (slab rates, flat-rate-on-total) are placeholders, so the plan stays
DRAFT until Boss activates it (incentives.configure_incentives). The proposed compliance hold
is a manual Hold action, not an automatic rule. get_or_create only; reverse is a no-op."""

from datetime import date
from decimal import Decimal

from django.db import migrations

MINIMUMS = [("SIP", "AMOUNT", "100000"), ("LUMPSUM", "AMOUNT", "2500000"),
            ("INSURANCE", "COUNT", "2"), ("LOAN", "AMOUNT", "3000000")]
SLABS = [("50000", "100000", "10"), ("100000", "200000", "15"), ("200000", None, "20")]


def seed(apps, schema_editor):
    Plan = apps.get_model("incentives", "IncentivePlan")
    Minimum = apps.get_model("incentives", "IncentiveMinimum")
    Slab = apps.get_model("incentives", "IncentiveSlab")
    if Plan.objects.filter(code="RM_INCENTIVE").exists():
        return
    plan = Plan.objects.create(
        code="RM_INCENTIVE", version=1, name="RM incentive (policy v3 s9)", status="DRAFT",
        effective_from=date(2026, 12, 1), activation_bonus=Decimal("5000"),
        requires_finalized_kra=True, has_placeholder_values=True,
        notes="Policy v3 s9. Slabs apply to net commission credited in the month, flat rate on "
              "the total (placeholder). Below Rs 50,000: nil. Compliance hold (proposed): use "
              "the Hold action.")
    for bucket, measure, threshold in MINIMUMS:
        Minimum.objects.create(plan=plan, kpi_bucket=bucket, measure=measure,
                               threshold=Decimal(threshold))
    for low, high, rate in SLABS:
        Slab.objects.create(plan=plan, kpi_bucket="ALL", basis="COMMISSION",
                            min_amount=Decimal(low), max_amount=Decimal(high) if high else None,
                            rate_pct=Decimal(rate))


class Migration(migrations.Migration):
    dependencies = [("incentives", "0001_initial")]

    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
