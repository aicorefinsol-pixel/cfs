"""Insurance work corrections (Dec 2026), additive to 0014; no existing row is changed.

- insurance_crm_link.source_link: a link that APPLIES an earlier identity decision for the same
  CRM client and Insurance record names that decision (method PRIOR_VERIFICATION), so the
  customer's next business needs no second identity verification.
- the identity check allows that method (it carries no new evidence of its own) and a new check
  requires its source; the link guard function is replaced to enforce it.
- work item attention gains ACCESS_REQUIRED (choices only).

Reverse: refused once a PRIOR_VERIFICATION link exists; otherwise restores 0014 exactly."""

import django.db.models.deletion
from django.db import migrations, models

GUARD = """
CREATE OR REPLACE FUNCTION insurance_crm_link_guard() RETURNS trigger LANGUAGE plpgsql AS $$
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
           OR NEW.source_link_id IS DISTINCT FROM OLD.source_link_id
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
    IF NEW.method = 'PRIOR_VERIFICATION' AND NOT EXISTS (
            SELECT 1 FROM insurance_crm_link s
            WHERE s.id = NEW.source_link_id
              AND s.status = 'ACTIVE'
              AND s.method IN ('NEW_RECORD', 'EXISTING_RECORD', 'LEGACY_CONFIRMED')
              AND s.cfs_client_id = NEW.cfs_client_id
              AND s.insurance_client_id = NEW.insurance_client_id) THEN
        RAISE EXCEPTION 'a reused relationship names an active identity decision of the same pair'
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
"""
GUARD_REVERSE = """
CREATE OR REPLACE FUNCTION insurance_crm_link_guard() RETURNS trigger LANGUAGE plpgsql AS $$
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
"""


def refuse_losing_reuse(apps, schema_editor):
    links = apps.get_model("insurance", "InsuranceCrmLink").objects
    count = links.filter(method="PRIOR_VERIFICATION").count()
    if count:
        raise RuntimeError(
            f"insurance 0016 reverse: {count} link(s) apply an earlier verification; "
            "reversing would lose their provenance. Nothing was changed. Restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("insurance", "0015_crm_identity_work_backfill"),
    ]

    operations = [
        migrations.AlterField(
            model_name="insuranceworkitem",
            name="attention",
            field=models.CharField(
                blank=True,
                choices=[
                    ("NO_REVIEWER", "No eligible reviewer"),
                    ("ACCESS_REQUIRED", "A reviewer needs access to a record"),
                    ("OVERDUE", "Waiting too long with its reviewer"),
                ],
                default="",
                max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name="insurancecrmlink",
            name="method",
            field=models.CharField(
                choices=[
                    ("NEW_RECORD", "New Insurance record created from the CRM business"),
                    ("EXISTING_RECORD", "Existing Insurance record, identity verified"),
                    ("LEGACY_CONFIRMED", "Earlier link, identity verified"),
                    ("LEGACY_REJECTED", "Earlier link, rejected"),
                    ("PRIOR_VERIFICATION", "Earlier identity verification applied"),
                ],
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="insurancecrmlink",
            name="source_link",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="reuses",
                to="insurance.insurancecrmlink",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="insurancecrmlink", name="ins_crmlink_identity_chk"
        ),
        migrations.AddConstraint(
            model_name="insurancecrmlink",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    method__in=["NEW_RECORD", "LEGACY_REJECTED", "PRIOR_VERIFICATION"]
                )
                | (models.Q(same_person_confirmed=True) & ~models.Q(evidence_ref="")),
                name="ins_crmlink_identity_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="insurancecrmlink",
            constraint=models.CheckConstraint(
                condition=models.Q(method="PRIOR_VERIFICATION", source_link__isnull=False)
                | (~models.Q(method="PRIOR_VERIFICATION") & models.Q(source_link__isnull=True)),
                name="ins_crmlink_source_chk",
            ),
        ),
        migrations.RunSQL(GUARD, GUARD_REVERSE),
        # Last, so a reverse runs this check before anything is changed back.
        migrations.RunPython(migrations.RunPython.noop, refuse_losing_reuse),
    ]
