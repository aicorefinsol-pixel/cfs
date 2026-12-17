"""Insurance work: when each item was last looked at by the 5-minute job (Dec 2026). Additive:
one nullable column and its index on insurance_work_item; no row is changed.

The job handles a limited number of items per run. Taking the least recently looked-at first
(never looked at before anything else) makes sure every open item is reached, even after missed
runs, a changing backlog or an item that keeps failing. The 0014 work item guard allows this
column to change.

Reverse drops the index and the column; they hold no business data. It is refused while any
CRM identity link exists, so that a reverse past 0014 stops before anything changes."""

from django.db import migrations, models


def refuse_losing_links(apps, schema_editor):
    """Reversing runs the LAST operation of the NEWEST migration first. 0014 refuses to drop
    identity links, but only after 0017 and 0016 would already be reversed and committed; this
    refuses before anything changes."""
    count = apps.get_model("insurance", "InsuranceCrmLink").objects.count()
    if count:
        raise RuntimeError(
            f"insurance 0017 reverse: {count} CRM identity link record(s) exist; reversing the "
            "CRM identity migrations would delete or break their history. Nothing was changed. "
            "Restore a database backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("insurance", "0016_crm_link_reuse_and_access"),
    ]

    operations = [
        migrations.AddField(
            model_name="insuranceworkitem",
            name="last_swept_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddIndex(
            model_name="insuranceworkitem",
            index=models.Index(
                fields=["status", "last_swept_at"], name="ins_work_sweep_idx"
            ),
        ),
        # Last, so that a reverse runs this check first (no forward effect).
        migrations.RunPython(migrations.RunPython.noop, refuse_losing_links),
    ]
