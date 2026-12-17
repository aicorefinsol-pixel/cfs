"""Exact 0.125 weights: widen the two weight columns from numeric(5,2) to numeric(6,3).

KPIWeight.weight (a plan line's maximum points) and MonthlyKPIScore.weight (the copy a month keeps)
could hold only two decimals, so the master HR scorecard's four 0.125 lines could not be stored
without rounding to 0.13 / 0.12 (totalling 0.52 / 0.48, not 0.50).

Safety:
- Every existing value is kept exactly (0.50 becomes 0.500 in the column; the model field reads it
  back as 0.50, so no screen, API field or export changes for existing data).
- No row is updated. ALTER COLUMN TYPE rewrites the table without firing row triggers, so the
  plan-configuration and finalized-month guards (migrations 0010 and 0016) are not involved. This
  has been read, not run: rehearse it on a disposable copy before production.
- The migration is additive in meaning: nothing is dropped and no data is changed.

Reverse: narrowing back to two decimals would round a 0.125. The reverse is therefore refused
(nothing changes) while any weight needs a third decimal.
"""

from django.db import migrations

import apps.performance.fields


def _noop(apps, schema_editor):
    return None


def _refuse_reverse_with_third_decimal(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        for table in ("performance_kpi_weight", "performance_monthly_kpi_score"):
            cursor.execute(f"SELECT count(*) FROM {table} WHERE weight <> round(weight, 2)")
            if cursor.fetchone()[0]:
                raise RuntimeError(
                    f"Refusing to reverse 0020: {table} holds a weight with a third decimal "
                    "(for example 0.125); narrowing the column would round it."
                )


class Migration(migrations.Migration):
    dependencies = [("performance", "0019_daily_progress")]

    operations = [
        migrations.AlterField(
            model_name="kpiweight",
            name="weight",
            field=apps.performance.fields.WeightField(decimal_places=3, max_digits=6),
        ),
        migrations.AlterField(
            model_name="monthlykpiscore",
            name="weight",
            field=apps.performance.fields.WeightField(decimal_places=3, max_digits=6),
        ),
        # Listed last so that, in reverse, the check runs BEFORE the columns are narrowed.
        migrations.RunPython(_noop, _refuse_reverse_with_third_decimal),
    ]
