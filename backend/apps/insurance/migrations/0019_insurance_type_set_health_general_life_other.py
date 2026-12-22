"""Dec 2026. Data only, no schema change.

The selectable insurance types are Health, General, Life and Other:
- "Work" (code WORK, or a label that reads "Work") is DEACTIVATED, never deleted: records that
  already carry it keep pointing at it and stay visible; it just cannot be chosen again (every
  dropdown and the backend validation use only active options).
- Health, General, Life and Other are NOT created or re-activated here: Life and Other are seeded
  by 0010 / 0002, Health and General are Admin-managed options that already exist in a live
  database, and an Admin may have deactivated one on purpose (a duplicate or a silent
  re-activation would be worse than none). A missing one is added with
  manage.py manage_insurance_options.
- Motor and Fire (0010) are NOT touched: removing them was not requested.

Reverse is a deliberate no-op (it cannot tell which rows it changed); to bring "Work" back use
manage.py manage_insurance_options --kind type --reactivate WORK --apply."""

from django.db import migrations

KIND = "INSURANCE_TYPE"


def _find(model, codes, prefix):
    rows = model.objects.filter(kind=KIND)
    for row in rows.order_by("id"):
        if row.code.upper() in codes or row.label.strip().lower().startswith(prefix):
            return row
    return None


def apply(apps, schema_editor):
    model = apps.get_model("insurance", "InsuranceOption")
    for row in model.objects.filter(kind=KIND, is_active=True):
        if row.code.upper() == "WORK" or row.label.strip().lower() == "work":
            row.is_active = False
            row.save(update_fields=["is_active", "updated_at"])

class Migration(migrations.Migration):
    dependencies = [("insurance", "0018_merge_20261215_0851")]
    operations = [migrations.RunPython(apply, migrations.RunPython.noop)]
