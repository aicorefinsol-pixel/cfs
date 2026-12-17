"""Seeds ONLY the "Other" insurance type and the "Other" sourced-by category (each requires
details). No company list of insurance types or sources has been approved, so none is invented;
add the real values with `manage.py manage_insurance_options`. Safe to run more than once.
Reversing removes the two rows only while no prospect uses them."""

from django.db import migrations

SEED = [
    ("INSURANCE_TYPE", "OTHER", "Other"),
    ("SOURCE_CATEGORY", "OTHER", "Other"),
]


def seed(apps, schema_editor):
    InsuranceOption = apps.get_model("insurance", "InsuranceOption")
    for kind, code, label in SEED:
        InsuranceOption.objects.get_or_create(
            kind=kind, code=code,
            defaults={"label": label, "requires_details": True, "sort_order": 1000},
        )


def unseed(apps, schema_editor):
    InsuranceOption = apps.get_model("insurance", "InsuranceOption")
    Prospect = apps.get_model("insurance", "Prospect")
    for kind, code, _ in SEED:
        option = InsuranceOption.objects.filter(kind=kind, code=code).first()
        if option is None:
            continue
        used = Prospect.objects.filter(insurance_type=option).exists() or Prospect.objects.filter(
            source_category=option
        ).exists()
        if not used:
            option.delete()


class Migration(migrations.Migration):
    dependencies = [("insurance", "0001_initial")]
    operations = [migrations.RunPython(seed, unseed)]
