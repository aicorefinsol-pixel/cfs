"""Round 2 (19 Oct): label-only correction of the R08 evidence source to the policy text
"Dialer / CRM call log" (RM policy v3, KPI table). Changes ONE field of the seeded KPI RM_R08,
and only while it still holds the original seed text, so an owner edit is never overwritten.
New databases already get the corrected text from 0008; there this migration changes nothing.
No score, target, weight or month is touched."""

from django.db import migrations

OLD, NEW = "CRM call log", "Dialer / CRM call log"


def forward(apps, schema_editor):
    KPI = apps.get_model("performance", "KPI")
    KPI.objects.filter(code="RM_R08", evidence_source=OLD).update(evidence_source=NEW)


def reverse(apps, schema_editor):
    KPI = apps.get_model("performance", "KPI")
    KPI.objects.filter(code="RM_R08", evidence_source=NEW).update(evidence_source=OLD)


class Migration(migrations.Migration):
    dependencies = [("performance", "0008_policy_plans_seed")]
    operations = [migrations.RunPython(forward, reverse)]
