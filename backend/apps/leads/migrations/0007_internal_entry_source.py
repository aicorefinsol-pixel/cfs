"""RM Add Client: widen the original-source code and add RM_INTERNAL_ENTRY.

source_code: varchar(16) -> varchar(32) ("RM_INTERNAL_ENTRY" is 17 characters) and one new
choice. No row is read for change or rewritten by this migration; the write-once trigger of
leads 0002 stays as it is (it blocks UPDATE / DELETE of rows, not a column type change).

Reverse: refused once any lead carries the internal source - narrowing the column could not
keep those rows and they must never be relabelled."""

from django.db import migrations, models

CHOICES = [
    ("META_ADS", "Meta Ads"),
    ("GOOGLE_ADS", "Google Ads"),
    ("WEBSITE", "Website"),
    ("REFERRAL", "Referral"),
    ("IAP", "IAP"),
    ("WALK_IN", "Walk-in"),
    ("OTHER", "Other"),
    ("RM_INTERNAL_ENTRY", "RM internal entry"),
]


def refuse_losing_internal_sources(apps, schema_editor):
    Source = apps.get_model("leads", "LeadOriginalSource")
    internal = Source.objects.filter(source_code="RM_INTERNAL_ENTRY").count()
    if internal:
        raise RuntimeError(
            f"leads 0007 reverse: {internal} lead(s) carry the RM internal-entry source. "
            "Nothing was changed. Restore a database backup instead."
        )


class Migration(migrations.Migration):
    dependencies = [("leads", "0006_lead_call_correction")]

    operations = [
        migrations.AlterField(
            model_name="leadoriginalsource",
            name="source_code",
            field=models.CharField(choices=CHOICES, max_length=32),
        ),
        # Last, so a reverse runs this check before the column is narrowed.
        migrations.RunPython(migrations.RunPython.noop, refuse_losing_internal_sources),
    ]
