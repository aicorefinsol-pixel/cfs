"""CRM insurance business -> persistent Insurance work, and the verified identity relationship
(Dec 2026). Additive: three new tables and their guards. No existing row, table, constraint or
index is changed. In particular
ins_receipt_source_txn_uniq is unchanged: a replacement relationship after a revocation uses a
new receipt without source_transaction, tied to the CRM transaction by insurance_crm_link.

Work items for business that already exists are inserted by 0015, in a separate transaction.

WHAT THE DATABASE ENFORCES
1. Work items are never deleted and never change what they are about.
2. A link is never deleted. The only change allowed is ACTIVE -> REVOKED (revocation columns).
3. A link matches its work item (transaction and CRM client) and its receipt's Insurance record.
4. An Insurance record has ACTIVE links to one CRM client only (serialized by an advisory lock).
5. At most one ACTIVE link per CRM transaction and per work item (partial unique indexes).
6. The verifier of a link is neither the CRM submitter nor the credited RM's login.
7. Work events are append-only (insurance_block_mutation() from 0003).
TRUNCATE is not guarded, as for the other Insurance tables.

The database cannot know who has Digital Marketing access or who created a candidate record at
decision time; the application enforces both.

Reverse: refused once any link exists; otherwise drops the three tables (pending work items can
be generated again)."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

GUARDS = """
CREATE FUNCTION insurance_work_item_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'insurance work items are never deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.kind IS DISTINCT FROM OLD.kind
       OR NEW.business_transaction_id IS DISTINCT FROM OLD.business_transaction_id
       OR NEW.cfs_client_id IS DISTINCT FROM OLD.cfs_client_id
       OR NEW.rm_id IS DISTINCT FROM OLD.rm_id
       OR NEW.submitted_by_id IS DISTINCT FROM OLD.submitted_by_id
       OR NEW.source_receipt_id IS DISTINCT FROM OLD.source_receipt_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'what an insurance work item is about never changes'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER insurance_work_item_guard BEFORE UPDATE OR DELETE ON insurance_work_item
    FOR EACH ROW EXECUTE FUNCTION insurance_work_item_guard();

CREATE FUNCTION insurance_crm_link_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'insurance CRM links are never deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF OLD.status <> 'ACTIVE' OR NEW.status <> 'REVOKED'
           OR NEW.work_item_id IS DISTINCT FROM OLD.work_item_id
           OR NEW.business_transaction_id IS DISTINCT FROM OLD.business_transaction_id
           OR NEW.cfs_client_id IS DISTINCT FROM OLD.cfs_client_id
           OR NEW.insurance_client_id IS DISTINCT FROM OLD.insurance_client_id
           OR NEW.receipt_id IS DISTINCT FROM OLD.receipt_id
           OR NEW.method IS DISTINCT FROM OLD.method
           OR NEW.same_person_confirmed IS DISTINCT FROM OLD.same_person_confirmed
           OR NEW.evidence_ref IS DISTINCT FROM OLD.evidence_ref
           OR NEW.note IS DISTINCT FROM OLD.note
           OR NEW.verified_by_id IS DISTINCT FROM OLD.verified_by_id
           OR NEW.verified_at IS DISTINCT FROM OLD.verified_at
           OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'the only change to an insurance CRM link is its revocation'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM insurance_work_item w
                   WHERE w.id = NEW.work_item_id
                     AND w.business_transaction_id = NEW.business_transaction_id
                     AND w.cfs_client_id = NEW.cfs_client_id) THEN
        RAISE EXCEPTION 'a link matches its work item'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM insurance_business_receipt r
                   WHERE r.id = NEW.receipt_id AND r.client_id = NEW.insurance_client_id) THEN
        RAISE EXCEPTION 'a link matches the Insurance record of its receipt'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.status = 'ACTIVE' THEN
        PERFORM pg_advisory_xact_lock(7204, mod(NEW.insurance_client_id, 2147483647)::int);
        IF EXISTS (SELECT 1 FROM insurance_crm_link l
                   WHERE l.insurance_client_id = NEW.insurance_client_id
                     AND l.status = 'ACTIVE' AND l.cfs_client_id <> NEW.cfs_client_id) THEN
            RAISE EXCEPTION 'an Insurance record is linked to one CRM client only'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF EXISTS (SELECT 1 FROM crm_business_transaction t
                   JOIN org_employee e ON e.id = t.rm_id
                   WHERE t.id = NEW.business_transaction_id
                     AND (t.submitted_by_id = NEW.verified_by_id
                          OR e.user_id = NEW.verified_by_id)) THEN
            RAISE EXCEPTION 'the CRM submitter and credited RM never verify the link'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER insurance_crm_link_guard BEFORE INSERT OR UPDATE OR DELETE ON insurance_crm_link
    FOR EACH ROW EXECUTE FUNCTION insurance_crm_link_guard();

CREATE TRIGGER insurance_work_event_append_only BEFORE UPDATE OR DELETE ON insurance_work_event
    FOR EACH ROW EXECUTE FUNCTION insurance_block_mutation();
"""
GUARDS_REVERSE = """
DROP TRIGGER insurance_work_event_append_only ON insurance_work_event;
DROP TRIGGER insurance_crm_link_guard ON insurance_crm_link;
DROP TRIGGER insurance_work_item_guard ON insurance_work_item;
DROP FUNCTION insurance_crm_link_guard();
DROP FUNCTION insurance_work_item_guard();
"""


def refuse_losing_links(apps, schema_editor):
    count = apps.get_model("insurance", "InsuranceCrmLink").objects.count()
    if count:
        raise RuntimeError(
            f"insurance 0014 reverse: {count} CRM identity link record(s) exist; reversing "
            "would delete their history. Nothing was changed. Restore a database backup."
        )


def _pk():
    return models.BigAutoField(
        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
    )


def _user(**extra):
    return models.ForeignKey(
        on_delete=django.db.models.deletion.PROTECT,
        related_name="+",
        to=settings.AUTH_USER_MODEL,
        **extra,
    )


class Migration(migrations.Migration):

    dependencies = [
        ("insurance", "0013_insurance_client_call"),
        ("crm", "0005_rm_schedule"),
        ("clients", "0008_one_terminal_decision_per_review"),
        ("org", "0006_employee_date_of_leaving"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="InsuranceWorkItem",
            fields=[
                ("id", _pk()),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("NEW_BUSINESS", "New CRM insurance business"),
                            ("LEGACY_REVIEW", "Review of an earlier link"),
                        ],
                        max_length=16,
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("PENDING", "Pending"),
                            ("ASSIGNED", "Assigned"),
                            ("PROCESSING", "Processing"),
                            ("VERIFIED", "Verified"),
                            ("RETURNED", "Returned"),
                            ("CORRECTION_REQUIRED", "Correction required"),
                            ("CANCELLED", "Cancelled (CRM business reversed)"),
                        ],
                        default="PENDING",
                        max_length=24,
                    ),
                ),
                ("assigned_at", models.DateTimeField(blank=True, null=True)),
                (
                    "attention",
                    models.CharField(
                        blank=True,
                        choices=[
                            ("NO_REVIEWER", "No eligible reviewer"),
                            ("OVERDUE", "Waiting too long with its reviewer"),
                        ],
                        default="",
                        max_length=16,
                    ),
                ),
                ("escalated_at", models.DateTimeField(blank=True, null=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("version", models.PositiveIntegerField(default=1)),
                (
                    "assignee",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="org.employee",
                    ),
                ),
                (
                    "business_transaction",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="insurance_work",
                        to="crm.businesstransaction",
                    ),
                ),
                (
                    "cfs_client",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="clients.client",
                    ),
                ),
                (
                    "rm",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="org.employee",
                    ),
                ),
                (
                    "source_receipt",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="insurance.insurancebusinessreceipt",
                    ),
                ),
                ("submitted_by", _user()),
            ],
            options={
                "db_table": "insurance_work_item",
                "ordering": ["created_at", "id"],
                "default_permissions": (),
                "indexes": [
                    models.Index(fields=["assignee", "status"], name="ins_work_assignee_idx"),
                    models.Index(fields=["status", "created_at"], name="ins_work_status_idx"),
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(
                            status__in=[
                                "PENDING",
                                "ASSIGNED",
                                "PROCESSING",
                                "VERIFIED",
                                "RETURNED",
                                "CORRECTION_REQUIRED",
                                "CANCELLED",
                            ]
                        ),
                        name="ins_work_status_chk",
                    ),
                    models.CheckConstraint(
                        condition=~models.Q(status__in=["ASSIGNED", "PROCESSING"])
                        | models.Q(assignee__isnull=False),
                        name="ins_work_assigned_chk",
                    ),
                    models.CheckConstraint(
                        condition=~models.Q(status__in=["PENDING", "RETURNED", "CANCELLED"])
                        | models.Q(assignee__isnull=True),
                        name="ins_work_unassigned_chk",
                    ),
                    models.CheckConstraint(
                        condition=~models.Q(status="VERIFIED")
                        | models.Q(completed_at__isnull=False),
                        name="ins_work_completed_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(kind="NEW_BUSINESS", source_receipt__isnull=True)
                        | models.Q(kind="LEGACY_REVIEW", source_receipt__isnull=False),
                        name="ins_work_kind_chk",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="InsuranceCrmLink",
            fields=[
                ("id", _pk()),
                (
                    "method",
                    models.CharField(
                        choices=[
                            ("NEW_RECORD", "New Insurance record created from the CRM business"),
                            ("EXISTING_RECORD", "Existing Insurance record, identity verified"),
                            ("LEGACY_CONFIRMED", "Earlier link, identity verified"),
                            ("LEGACY_REJECTED", "Earlier link, rejected"),
                        ],
                        max_length=20,
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[("ACTIVE", "Active"), ("REVOKED", "Revoked")], max_length=8
                    ),
                ),
                ("same_person_confirmed", models.BooleanField(default=False)),
                ("evidence_ref", models.CharField(blank=True, default="", max_length=300)),
                ("note", models.TextField(blank=True, default="")),
                ("verified_at", models.DateTimeField(blank=True, null=True)),
                ("revoked_at", models.DateTimeField(blank=True, null=True)),
                ("revoke_reason", models.TextField(blank=True, default="")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "business_transaction",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="insurance_links",
                        to="crm.businesstransaction",
                    ),
                ),
                (
                    "cfs_client",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="clients.client",
                    ),
                ),
                (
                    "insurance_client",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="crm_links",
                        to="insurance.insuranceclient",
                    ),
                ),
                (
                    "receipt",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="crm_link",
                        to="insurance.insurancebusinessreceipt",
                    ),
                ),
                ("revoked_by", _user(blank=True, null=True)),
                ("verified_by", _user(blank=True, null=True)),
                (
                    "work_item",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="links",
                        to="insurance.insuranceworkitem",
                    ),
                ),
            ],
            options={
                "db_table": "insurance_crm_link",
                "ordering": ["created_at", "id"],
                "default_permissions": (),
                "constraints": [
                    models.UniqueConstraint(
                        fields=("business_transaction",),
                        condition=models.Q(status="ACTIVE"),
                        name="ins_crmlink_one_active_txn",
                    ),
                    models.UniqueConstraint(
                        fields=("work_item",),
                        condition=models.Q(status="ACTIVE"),
                        name="ins_crmlink_one_active_work",
                    ),
                    models.CheckConstraint(
                        condition=(
                            models.Q(
                                status="ACTIVE",
                                verified_by__isnull=False,
                                verified_at__isnull=False,
                                revoked_by__isnull=True,
                                revoked_at__isnull=True,
                                revoke_reason="",
                            )
                            | (
                                models.Q(
                                    status="REVOKED",
                                    revoked_by__isnull=False,
                                    revoked_at__isnull=False,
                                )
                                & ~models.Q(revoke_reason="")
                            )
                        ),
                        name="ins_crmlink_state_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(method__in=["NEW_RECORD", "LEGACY_REJECTED"])
                        | (models.Q(same_person_confirmed=True) & ~models.Q(evidence_ref="")),
                        name="ins_crmlink_identity_chk",
                    ),
                    models.CheckConstraint(
                        condition=~models.Q(method="LEGACY_REJECTED")
                        | models.Q(status="REVOKED", verified_by__isnull=True),
                        name="ins_crmlink_rejected_chk",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="InsuranceWorkEvent",
            fields=[
                ("id", _pk()),
                ("event_type", models.CharField(max_length=32)),
                ("changes", models.JSONField(default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", _user(blank=True, null=True)),
                (
                    "work_item",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="events",
                        to="insurance.insuranceworkitem",
                    ),
                ),
            ],
            options={
                "db_table": "insurance_work_event",
                "ordering": ["id"],
                "default_permissions": (),
                "indexes": [
                    models.Index(fields=["work_item", "id"], name="ins_work_event_idx"),
                ],
            },
        ),
        migrations.RunSQL(GUARDS, GUARDS_REVERSE),
        # Last, so a reverse runs this check before anything is dropped.
        migrations.RunPython(migrations.RunPython.noop, refuse_losing_links),
    ]
