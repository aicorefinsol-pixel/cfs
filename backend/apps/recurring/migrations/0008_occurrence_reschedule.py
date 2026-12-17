"""Dec 2026: an occurrence that a calendar change moved keeps the date it was generated for.
Two nullable columns on the ledger, no data change, fully reversible."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("recurring", "0007_responsibility_soft_delete")]

    operations = [
        migrations.AddField(
            model_name="scheduleoccurrence",
            name="original_date",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="scheduleoccurrence",
            name="rescheduled_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
