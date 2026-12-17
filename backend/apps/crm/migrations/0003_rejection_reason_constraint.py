"""N3 (27 Oct 2026): a REJECTED business transaction must keep its rejection note (D-26; the
service has always required it). Database-enforced from here on.

Preflight: the migration first counts existing REJECTED rows with an empty note. If any exist it
STOPS with that count and changes nothing - rows are never rewritten to make the constraint
pass. Review those rows (read-only):
    SELECT id FROM crm_business_transaction WHERE status = 'REJECTED' AND decision_note = '';
Reverse: drops the constraint only.
"""

from django.db import migrations, models


def preflight(apps, schema_editor):
    Txn = apps.get_model("crm", "BusinessTransaction")
    bad = Txn.objects.filter(status="REJECTED", decision_note="").count()
    if bad:
        raise RuntimeError(
            f"crm 0003: {bad} rejected transaction(s) have no rejection note. Nothing was "
            "changed. Record the reasons with the business owner before migrating."
        )


class Migration(migrations.Migration):
    dependencies = [("crm", "0002_seed_options")]

    operations = [
        migrations.RunPython(preflight, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="businesstransaction",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("status", "REJECTED"), _negated=True),
                    models.Q(("decision_note", ""), _negated=True),
                    _connector="OR",
                ),
                name="crm_txn_rejected_note_chk",
            ),
        ),
    ]
