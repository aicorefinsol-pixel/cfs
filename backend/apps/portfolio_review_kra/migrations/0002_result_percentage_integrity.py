"""Package 4 hardening: a stored result can never hold an inconsistent figure.

prkra_result_percentage_chk (database level, on every insert; rows are append-only anyway):
  * denominator 0  -> numerator 0, percentage NULL and na_reason NO_ELIGIBLE_CLIENTS;
  * denominator > 0 -> 0 <= numerator <= denominator, na_reason empty and percentage EXACTLY
    round(numerator * 100 / denominator, 4) (PostgreSQL numeric: half away from zero = half up here).
The percentage is therefore a pure function of the two immutable counts.

Forward only adds the CHECK (it validates the existing rows, of which a correct system has none that
break it). Reverse is refused while ANY snapshot, snapshot client or result exists: the constraint
protects stored results, so it is never dropped under them (restore a backup instead)."""

from django.db import migrations

ADD = """
ALTER TABLE prkra_result ADD CONSTRAINT prkra_result_percentage_chk CHECK (
    (denominator = 0 AND numerator = 0 AND percentage IS NULL AND na_reason = 'NO_ELIGIBLE_CLIENTS')
    OR (denominator > 0 AND numerator >= 0 AND numerator <= denominator AND na_reason = ''
        AND percentage = round(numerator::numeric * 100 / denominator, 4))
)
"""
DROP = "ALTER TABLE prkra_result DROP CONSTRAINT prkra_result_percentage_chk"


def refuse_reverse_with_data(apps, schema_editor):
    count = sum(
        apps.get_model("portfolio_review_kra", name).objects.order_by().count()
        for name in ("QuarterAssignmentSnapshot", "QuarterAssignmentSnapshotClient", "QuarterCompletionResult")
    )
    if count:
        raise RuntimeError(
            f"portfolio_review_kra 0002 cannot be reversed: {count} snapshot / result row(s) exist. "
            "Nothing was changed. Restore a backup instead."
        )


class Migration(migrations.Migration):

    dependencies = [("portfolio_review_kra", "0001_quarterly_review_completion")]

    operations = [
        migrations.RunSQL(ADD, DROP),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
