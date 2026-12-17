"""Deferred-check intake for business transactions proposed by users with Digital Marketing
access (Dec 2026): one new table, crm_transaction_intake. Additive: no existing table, row,
constraint or index is touched. In particular crm_txn_external_ref_unique is unchanged, and the
new table has NO uniqueness on product category + reference.

WHAT THE DATABASE ENFORCES
1. A row is inserted only as PENDING, is never deleted, and the table cannot be truncated.
2. The proposal and its provenance never change.
3. A row is decided once: a decided row never changes again.
4. The reviewer is never the submitter (CHECK) nor the credited RM's login (trigger).
5. An ACCEPTED row points at a VERIFIED transaction that matches the proposal, was submitted by
   the same user and verified by the same reviewer.
6. A duplicate refusal always carries the evidence the reviewer recorded first (CHECK).

The database cannot know whether a user has Digital Marketing access; the application enforces
that on every request.

Reverse: refused while any intake exists; otherwise drops the table and its function."""

import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

GUARDS = """
CREATE FUNCTION crm_transaction_intake_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'transaction intake rows cannot be deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'PENDING' THEN
            RAISE EXCEPTION 'a transaction intake starts as PENDING'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'PENDING' THEN
        RAISE EXCEPTION 'a decided transaction intake never changes'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.client_id IS DISTINCT FROM OLD.client_id
       OR NEW.rm_id IS DISTINCT FROM OLD.rm_id
       OR NEW.product_category_id IS DISTINCT FROM OLD.product_category_id
       OR NEW.opportunity_id IS DISTINCT FROM OLD.opportunity_id
       OR NEW.transaction_date IS DISTINCT FROM OLD.transaction_date
       OR NEW.amount IS DISTINCT FROM OLD.amount
       OR NEW.frequency IS DISTINCT FROM OLD.frequency
       OR NEW.external_ref IS DISTINCT FROM OLD.external_ref
       OR NEW.description IS DISTINCT FROM OLD.description
       OR NEW.commission_estimate IS DISTINCT FROM OLD.commission_estimate
       OR NEW.submitted_by_id IS DISTINCT FROM OLD.submitted_by_id
       OR NEW.submitted_at IS DISTINCT FROM OLD.submitted_at
       OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
       OR NEW.request_digest IS DISTINCT FROM OLD.request_digest THEN
        RAISE EXCEPTION 'the proposal of a transaction intake is immutable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.decided_by_id IS NOT NULL AND EXISTS (
            SELECT 1 FROM org_employee e
            WHERE e.id = NEW.rm_id AND e.user_id = NEW.decided_by_id) THEN
        RAISE EXCEPTION 'the credited Relationship Manager never reviews the intake'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.status = 'ACCEPTED' AND NOT EXISTS (
            SELECT 1 FROM crm_business_transaction t
            WHERE t.id = NEW.business_transaction_id
              AND t.status = 'VERIFIED'
              AND t.client_id = NEW.client_id
              AND t.rm_id = NEW.rm_id
              AND t.product_category_id = NEW.product_category_id
              AND t.transaction_date = NEW.transaction_date
              AND t.amount = NEW.amount
              AND t.frequency = NEW.frequency
              AND t.external_ref = NEW.external_ref
              AND t.submitted_by_id = NEW.submitted_by_id
              AND t.verified_by_id = NEW.decided_by_id) THEN
        RAISE EXCEPTION 'an accepted intake matches the verified transaction it created'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER crm_transaction_intake_guard BEFORE INSERT OR UPDATE OR DELETE
    ON crm_transaction_intake
    FOR EACH ROW EXECUTE FUNCTION crm_transaction_intake_guard();

CREATE FUNCTION crm_transaction_intake_no_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'the transaction intake table cannot be truncated'
        USING ERRCODE = 'integrity_constraint_violation';
END $$;
CREATE TRIGGER crm_transaction_intake_no_truncate BEFORE TRUNCATE ON crm_transaction_intake
    FOR EACH STATEMENT EXECUTE FUNCTION crm_transaction_intake_no_truncate();
"""
GUARDS_REVERSE = """
DROP TRIGGER crm_transaction_intake_no_truncate ON crm_transaction_intake;
DROP TRIGGER crm_transaction_intake_guard ON crm_transaction_intake;
DROP FUNCTION crm_transaction_intake_no_truncate();
DROP FUNCTION crm_transaction_intake_guard();
"""


def refuse_losing_intakes(apps, schema_editor):
    count = apps.get_model("crm", "TransactionIntake").objects.count()
    if count:
        raise RuntimeError(
            f"crm 0006 reverse: {count} transaction intake record(s) exist; reversing would "
            "delete them. Nothing was changed. Restore a database backup instead."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("crm", "0005_rm_schedule"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="TransactionIntake",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("transaction_date", models.DateField()),
                ("amount", models.DecimalField(decimal_places=2, max_digits=18)),
                (
                    "frequency",
                    models.CharField(
                        choices=[
                            ("ONE_TIME", "One time"),
                            ("MONTHLY", "Monthly"),
                            ("QUARTERLY", "Quarterly"),
                            ("HALF_YEARLY", "Half-yearly"),
                            ("ANNUAL", "Annual"),
                        ],
                        max_length=12,
                    ),
                ),
                ("external_ref", models.CharField(max_length=80)),
                ("description", models.CharField(blank=True, default="", max_length=300)),
                (
                    "commission_estimate",
                    models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True),
                ),
                ("submitted_at", models.DateTimeField(auto_now_add=True)),
                ("idempotency_key", models.UUIDField()),
                ("request_digest", models.CharField(max_length=64)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("PENDING", "Received for verification"),
                            ("ACCEPTED", "Accepted"),
                            ("NOT_ACCEPTED", "Not accepted"),
                        ],
                        default="PENDING",
                        max_length=12,
                    ),
                ),
                ("decided_at", models.DateTimeField(blank=True, null=True)),
                ("evidence_ref", models.CharField(blank=True, default="", max_length=300)),
                ("reviewer_note", models.TextField(blank=True, default="")),
                (
                    "refusal_code",
                    models.CharField(
                        blank=True,
                        choices=[
                            ("REVIEWER_REFUSED", "Refused by the reviewer"),
                            ("DUPLICATE_REFERENCE", "The reference is already recorded"),
                        ],
                        default="",
                        max_length=24,
                    ),
                ),
                ("version", models.PositiveIntegerField(default=1)),
                (
                    "business_transaction",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="intake",
                        to="crm.businesstransaction",
                    ),
                ),
                (
                    "client",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="transaction_intakes",
                        to="clients.client",
                    ),
                ),
                (
                    "decided_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "opportunity",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="crm.opportunity",
                    ),
                ),
                (
                    "product_category",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="crm.productcategory",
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
                    "submitted_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "db_table": "crm_transaction_intake",
                "ordering": ["submitted_at", "id"],
                "default_permissions": (),
                "indexes": [
                    models.Index(
                        fields=["status", "submitted_at"], name="crm_intake_status_idx"
                    ),
                    models.Index(
                        fields=["submitted_by", "submitted_at"], name="crm_intake_submitter_idx"
                    ),
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("submitted_by", "idempotency_key"),
                        name="crm_intake_actor_key_uniq",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(amount__gt=0) & ~models.Q(external_ref=""),
                        name="crm_intake_values_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(commission_estimate__isnull=True)
                        | models.Q(commission_estimate__gte=0),
                        name="crm_intake_commission_chk",
                    ),
                    models.CheckConstraint(
                        condition=(
                            models.Q(
                                status="PENDING",
                                decided_by__isnull=True,
                                decided_at__isnull=True,
                                business_transaction__isnull=True,
                                evidence_ref="",
                                reviewer_note="",
                                refusal_code="",
                            )
                            | (
                                models.Q(
                                    status="ACCEPTED",
                                    decided_by__isnull=False,
                                    decided_at__isnull=False,
                                    business_transaction__isnull=False,
                                    refusal_code="",
                                )
                                & ~models.Q(evidence_ref="")
                            )
                            | models.Q(
                                status="NOT_ACCEPTED",
                                decided_by__isnull=False,
                                decided_at__isnull=False,
                                business_transaction__isnull=True,
                                refusal_code__in=["REVIEWER_REFUSED", "DUPLICATE_REFERENCE"],
                            )
                        ),
                        name="crm_intake_state_chk",
                    ),
                    models.CheckConstraint(
                        condition=~models.Q(refusal_code="DUPLICATE_REFERENCE")
                        | ~models.Q(evidence_ref=""),
                        name="crm_intake_evidence_first_chk",
                    ),
                    models.CheckConstraint(
                        condition=~models.Q(refusal_code="REVIEWER_REFUSED")
                        | ~models.Q(reviewer_note=""),
                        name="crm_intake_refusal_note_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(decided_by__isnull=True)
                        | ~models.Q(decided_by=models.F("submitted_by")),
                        name="crm_intake_independent_chk",
                    ),
                ],
            },
        ),
        migrations.RunSQL(GUARDS, GUARDS_REVERSE),
        # Last, so a reverse runs this check before anything is dropped.
        migrations.RunPython(migrations.RunPython.noop, refuse_losing_intakes),
    ]
