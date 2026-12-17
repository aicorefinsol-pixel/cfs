"""Requirement 3 (3 Nov 2026). PROPOSED; review before applying. Data only, no schema change.

Adds the three predefined insurance types; "Other" (code OTHER, requires details) already exists
from 0002. Codes are fixed so the values are stable everywhere:
    LIFE  -> "Life Insurance"     MOTOR -> "Motor Insurance"     FIRE -> "Fire Insurance"
An existing row with the same code is left exactly as it is (never relabelled or reactivated).

This migration deliberately does NOT deactivate any other insurance type that may already exist
in a database (for example types added earlier with manage_insurance_options): existing
prospects and policies keep pointing at them, and deactivating them is a separate, reviewable
step with the existing command (dry run first):
    manage.py manage_insurance_options --list
    manage.py manage_insurance_options --kind type --deactivate <CODE>            (preview)
    manage.py manage_insurance_options --kind type --deactivate <CODE> --apply    (apply)

Reverse is a deliberate no-op: the migration cannot reliably tell rows it created from rows that
already existed (or were edited since), so it never deletes or changes any option. Rows left
after a rollback are harmless and are reused by get_or_create if 0010 is applied again."""

from django.db import migrations

TYPES = [
    ("LIFE", "Life Insurance", 10),
    ("MOTOR", "Motor Insurance", 20),
    ("FIRE", "Fire Insurance", 30),
]


def seed(apps, schema_editor):
    InsuranceOption = apps.get_model("insurance", "InsuranceOption")
    for code, label, order in TYPES:
        InsuranceOption.objects.get_or_create(
            kind="INSURANCE_TYPE",
            code=code,
            defaults={"label": label, "requires_details": False, "sort_order": order},
        )


class Migration(migrations.Migration):
    dependencies = [("insurance", "0009_business_receipt_and_type_details")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
