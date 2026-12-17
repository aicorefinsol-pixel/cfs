"""Item I (approved 23 Oct 2026): auditable duplicate-call correction.

Adds leads_call_correction: one append-only row voids one logged call as a duplicate of an
earlier call (who, when, why). leads_call itself is untouched and stays append-only, so the
original record and the fact that it was voided are both kept. Reversible: the reverse drops the
new table and its trigger only (no existing row is changed in either direction)."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("leads", "0005_source_campaign_closure_evidence"),
    ]

    operations = [
        migrations.CreateModel(
            name="LeadCallCorrection",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False,
                                           verbose_name="ID")),
                ("reason", models.TextField()),
                ("corrected_at", models.DateTimeField(auto_now_add=True)),
                ("call", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,
                                              related_name="correction", to="leads.leadcall")),
                ("corrected_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                   related_name="+",
                                                   to=settings.AUTH_USER_MODEL)),
                ("duplicate_of", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                   related_name="+", to="leads.leadcall")),
            ],
            options={
                "db_table": "leads_call_correction",
                "ordering": ["id"],
                "default_permissions": (),
                "constraints": [
                    models.CheckConstraint(condition=models.Q(("call", models.F("duplicate_of")),
                                                              _negated=True),
                                           name="leads_call_correction_not_self_chk"),
                    models.CheckConstraint(condition=models.Q(("reason", ""), _negated=True),
                                           name="leads_call_correction_reason_chk"),
                ],
            },
        ),
        migrations.RunSQL(
            "CREATE TRIGGER leads_call_correction_append_only BEFORE UPDATE OR DELETE "
            "ON leads_call_correction FOR EACH ROW EXECUTE FUNCTION leads_block_mutation();",
            "DROP TRIGGER leads_call_correction_append_only ON leads_call_correction;"),
    ]
