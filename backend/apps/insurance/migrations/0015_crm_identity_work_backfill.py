"""Work items for CRM insurance business that existed before insurance 0014. It only INSERTS:
nothing is linked, approved, assigned, changed or deleted.
- every existing receipt with a CRM record gets a LEGACY_REVIEW work item;
- every VERIFIED Insurance-category CRM transaction without a receipt gets a NEW_BUSINESS item.
Both start PENDING; the application assigns them (apps.insurance.work.sweep). Idempotent: one
item per CRM transaction. A separate migration so the new tables and their constraints are
complete before any row is written.

Reverse does nothing: the items stay, because work and its history are never deleted."""

from django.db import migrations


def create_pending_work(apps, schema_editor):
    """Inserts PENDING work items only. Idempotent: one item per CRM transaction."""
    Receipt = apps.get_model("insurance", "InsuranceBusinessReceipt")
    Item = apps.get_model("insurance", "InsuranceWorkItem")
    Event = apps.get_model("insurance", "InsuranceWorkEvent")
    Txn = apps.get_model("crm", "BusinessTransaction")

    def add(txn, kind, receipt_id=None):
        item, made = Item.objects.get_or_create(
            business_transaction_id=txn.pk,
            defaults={
                "kind": kind,
                "cfs_client_id": txn.client_id,
                "rm_id": txn.rm_id,
                "submitted_by_id": txn.submitted_by_id,
                "source_receipt_id": receipt_id,
            },
        )
        if made:
            Event.objects.create(
                work_item=item, event_type="CREATED", changes={"source": "migration_0014"}
            )

    receipts = Receipt.objects.filter(source_transaction__isnull=False)
    for receipt in receipts.select_related("source_transaction").order_by("id").iterator():
        add(receipt.source_transaction, "LEGACY_REVIEW", receipt.pk)
    unlinked = Txn.objects.filter(
        status="VERIFIED", product_category__kpi_bucket="INSURANCE"
    ).exclude(pk__in=receipts.values("source_transaction_id"))
    for txn in unlinked.order_by("id").iterator():
        add(txn, "NEW_BUSINESS")


class Migration(migrations.Migration):

    dependencies = [
        ("insurance", "0014_crm_identity_work"),
        ("crm", "0005_rm_schedule"),
    ]

    operations = [
        migrations.RunPython(create_pending_work, migrations.RunPython.noop),
    ]
