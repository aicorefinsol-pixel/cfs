"""RM Add Client: the confidential intake / idempotency record, transaction proof, and the
database rules that make an internal-entry lead exist only as a complete, same-transaction
intake.

WHAT THE DATABASE ENFORCES
1. clients_intake and clients_intake_proof are append-only (no UPDATE, DELETE or TRUNCATE).
2. clients_intake.txid and clients_intake_proof.txid are set to txid_current() by the database,
   never by the application.
3. clients_intake_proof accepts rows only from inside another trigger (pg_trigger_depth() >= 2),
   so ordinary SQL cannot forge a proof. Capture triggers record: EVERY new lead (LEAD); a new
   internal-entry original source (SOURCE); a new assignment (ASSIGNMENT) and a new conversion
   (CONVERSION) of an internal-entry lead.
4. DEFERRED (commit-time) constraint triggers on the original source, the assignment, the
   conversion and the intake run clients_intake_check(): an RM_INTERNAL_ENTRY lead commits only
   when its intake is from this transaction, all four proofs are from this transaction, the lead
   is CONVERTED, it has exactly one (open) assignment, that assignment, the intake, the
   conversion, the lead and the client name the same RM, the assigner, intake actor, converter,
   lead creator and client creator are the same user, and that user is that RM's own login.
5. The assignment of an internal-entry lead can never be updated or deleted.

The database cannot know the web session; "authenticated actor" is enforced as "one user on
every row, who is the RM's own login", and the application takes that user from the session.
A database owner who disables triggers is outside what any trigger can enforce.

No existing row is changed and nothing is back-filled: leads created before this migration have
no LEAD proof and so can never become internal-entry leads.

Reverse: refused once any intake or internal-entry lead exists; otherwise drops everything."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

# The two new tables: server-set transaction id, append-only, no truncate.
TABLE_GUARDS = """
CREATE FUNCTION clients_intake_record_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'client intake records are append-only'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    NEW.txid := txid_current();
    RETURN NEW;
END $$;
CREATE TRIGGER clients_intake_record_guard BEFORE INSERT OR UPDATE OR DELETE ON clients_intake
    FOR EACH ROW EXECUTE FUNCTION clients_intake_record_guard();

CREATE FUNCTION clients_intake_proof_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'client intake proofs are append-only'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF pg_trigger_depth() < 2 THEN
        RAISE EXCEPTION 'client intake proofs are written only by the database'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    NEW.txid := txid_current();
    RETURN NEW;
END $$;
CREATE TRIGGER clients_intake_proof_guard BEFORE INSERT OR UPDATE OR DELETE ON clients_intake_proof
    FOR EACH ROW EXECUTE FUNCTION clients_intake_proof_guard();

CREATE FUNCTION clients_intake_no_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'client intake tables cannot be truncated'
        USING ERRCODE = 'integrity_constraint_violation';
END $$;
CREATE TRIGGER clients_intake_no_truncate BEFORE TRUNCATE ON clients_intake
    FOR EACH STATEMENT EXECUTE FUNCTION clients_intake_no_truncate();
CREATE TRIGGER clients_intake_proof_no_truncate BEFORE TRUNCATE ON clients_intake_proof
    FOR EACH STATEMENT EXECUTE FUNCTION clients_intake_no_truncate();
"""
TABLE_GUARDS_REVERSE = """
DROP TRIGGER clients_intake_proof_no_truncate ON clients_intake_proof;
DROP TRIGGER clients_intake_no_truncate ON clients_intake;
DROP TRIGGER clients_intake_proof_guard ON clients_intake_proof;
DROP TRIGGER clients_intake_record_guard ON clients_intake;
DROP FUNCTION clients_intake_no_truncate();
DROP FUNCTION clients_intake_proof_guard();
DROP FUNCTION clients_intake_record_guard();
"""

# Proof capture on the existing tables (adds triggers only; no column of theirs changes).
CAPTURE = """
CREATE FUNCTION clients_intake_capture_lead() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO clients_intake_proof (lead_id, step, row_id, txid)
        VALUES (NEW.id, 'LEAD', NEW.id, txid_current());
    RETURN NULL;
END $$;
CREATE TRIGGER clients_intake_capture_lead AFTER INSERT ON leads_lead
    FOR EACH ROW EXECUTE FUNCTION clients_intake_capture_lead();

CREATE FUNCTION clients_intake_capture_source() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.source_code = 'RM_INTERNAL_ENTRY' THEN
        INSERT INTO clients_intake_proof (lead_id, step, row_id, txid)
            VALUES (NEW.lead_id, 'SOURCE', NEW.id, txid_current());
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER clients_intake_capture_source AFTER INSERT ON leads_original_source
    FOR EACH ROW EXECUTE FUNCTION clients_intake_capture_source();

CREATE FUNCTION clients_intake_capture_assignment() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM leads_original_source
               WHERE lead_id = NEW.lead_id AND source_code = 'RM_INTERNAL_ENTRY') THEN
        INSERT INTO clients_intake_proof (lead_id, step, row_id, txid)
            VALUES (NEW.lead_id, 'ASSIGNMENT', NEW.id, txid_current());
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER clients_intake_capture_assignment AFTER INSERT ON leads_assignment
    FOR EACH ROW EXECUTE FUNCTION clients_intake_capture_assignment();

CREATE FUNCTION clients_intake_capture_conversion() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM leads_original_source
               WHERE lead_id = NEW.lead_id AND source_code = 'RM_INTERNAL_ENTRY') THEN
        INSERT INTO clients_intake_proof (lead_id, step, row_id, txid)
            VALUES (NEW.lead_id, 'CONVERSION', NEW.id, txid_current());
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER clients_intake_capture_conversion AFTER INSERT ON clients_conversion
    FOR EACH ROW EXECUTE FUNCTION clients_intake_capture_conversion();
"""
CAPTURE_REVERSE = """
DROP TRIGGER clients_intake_capture_conversion ON clients_conversion;
DROP TRIGGER clients_intake_capture_assignment ON leads_assignment;
DROP TRIGGER clients_intake_capture_source ON leads_original_source;
DROP TRIGGER clients_intake_capture_lead ON leads_lead;
DROP FUNCTION clients_intake_capture_conversion();
DROP FUNCTION clients_intake_capture_assignment();
DROP FUNCTION clients_intake_capture_source();
DROP FUNCTION clients_intake_capture_lead();
"""

# The commit-time rule. Every table it is attached to has a lead_id column.
CHECK = """
CREATE FUNCTION clients_intake_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    i clients_intake%ROWTYPE;
    a leads_assignment%ROWTYPE;
    v clients_conversion%ROWTYPE;
    l leads_lead%ROWTYPE;
    c clients_client%ROWTYPE;
    source_id bigint;
    n integer;
BEGIN
    SELECT id INTO source_id FROM leads_original_source
        WHERE lead_id = NEW.lead_id AND source_code = 'RM_INTERNAL_ENTRY';
    IF source_id IS NULL THEN
        IF TG_TABLE_NAME = 'clients_intake' THEN
            RAISE EXCEPTION 'an intake record belongs to an internal-entry lead'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NULL;  -- an ordinary lead: nothing to check
    END IF;
    SELECT * INTO i FROM clients_intake WHERE lead_id = NEW.lead_id;
    IF i.id IS NULL OR i.txid <> txid_current() THEN
        RAISE EXCEPTION 'an internal-entry lead is written only with its intake, in one transaction'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT * INTO l FROM leads_lead WHERE id = NEW.lead_id;
    IF l.stage IS DISTINCT FROM 'CONVERTED' THEN
        RAISE EXCEPTION 'an internal-entry lead commits only as converted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT count(*) INTO n FROM leads_assignment WHERE lead_id = NEW.lead_id;
    SELECT * INTO a FROM leads_assignment WHERE id = i.assignment_id AND lead_id = NEW.lead_id;
    IF n <> 1 OR a.id IS NULL OR a.ended_at IS NOT NULL THEN
        RAISE EXCEPTION 'an internal-entry lead has exactly its intake assignment'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT * INTO v FROM clients_conversion WHERE lead_id = NEW.lead_id;
    IF v.id IS NULL OR v.client_id <> i.client_id THEN
        RAISE EXCEPTION 'an internal-entry lead is converted to the intake client'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT * INTO c FROM clients_client WHERE id = i.client_id;
    IF c.id IS NULL OR c.source_lead_id IS DISTINCT FROM NEW.lead_id THEN
        RAISE EXCEPTION 'the intake client comes from the intake lead'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT count(*) INTO n FROM clients_intake_proof p
        WHERE p.lead_id = NEW.lead_id AND p.txid = txid_current()
          AND ((p.step = 'LEAD' AND p.row_id = NEW.lead_id)
            OR (p.step = 'SOURCE' AND p.row_id = source_id)
            OR (p.step = 'ASSIGNMENT' AND p.row_id = a.id)
            OR (p.step = 'CONVERSION' AND p.row_id = v.id));
    IF n <> 4 THEN
        RAISE EXCEPTION 'lead, source, assignment and conversion belong to the intake transaction'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF a.rm_id IS DISTINCT FROM i.rm_id
       OR v.assigned_rm_at_conversion_id IS DISTINCT FROM i.rm_id
       OR l.assigned_rm_id IS DISTINCT FROM i.rm_id
       OR c.assigned_rm_id IS DISTINCT FROM i.rm_id THEN
        RAISE EXCEPTION 'assignment, intake and conversion name one Relationship Manager'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF a.assigned_by_id IS DISTINCT FROM i.actor_id
       OR v.converted_by_id IS DISTINCT FROM i.actor_id
       OR l.created_by_id IS DISTINCT FROM i.actor_id
       OR c.created_by_id IS DISTINCT FROM i.actor_id
       OR NOT EXISTS (SELECT 1 FROM org_employee e
                      WHERE e.id = i.rm_id AND e.user_id = i.actor_id) THEN
        RAISE EXCEPTION 'one user, the RM own login, creates, assigns and converts'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER clients_intake_check_source AFTER INSERT ON leads_original_source
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION clients_intake_check();
CREATE CONSTRAINT TRIGGER clients_intake_check_assignment AFTER INSERT ON leads_assignment
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION clients_intake_check();
CREATE CONSTRAINT TRIGGER clients_intake_check_conversion AFTER INSERT ON clients_conversion
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION clients_intake_check();
CREATE CONSTRAINT TRIGGER clients_intake_check_record AFTER INSERT ON clients_intake
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION clients_intake_check();

CREATE FUNCTION clients_intake_assignment_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM leads_original_source
               WHERE lead_id = OLD.lead_id AND source_code = 'RM_INTERNAL_ENTRY') THEN
        RAISE EXCEPTION 'the assignment of an internal-entry lead never changes'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    IF NEW.lead_id <> OLD.lead_id AND EXISTS (
            SELECT 1 FROM leads_original_source
            WHERE lead_id = NEW.lead_id AND source_code = 'RM_INTERNAL_ENTRY') THEN
        RAISE EXCEPTION 'no assignment moves onto an internal-entry lead'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER clients_intake_assignment_guard BEFORE UPDATE OR DELETE ON leads_assignment
    FOR EACH ROW EXECUTE FUNCTION clients_intake_assignment_guard();
"""
CHECK_REVERSE = """
DROP TRIGGER clients_intake_assignment_guard ON leads_assignment;
DROP TRIGGER clients_intake_check_record ON clients_intake;
DROP TRIGGER clients_intake_check_conversion ON clients_conversion;
DROP TRIGGER clients_intake_check_assignment ON leads_assignment;
DROP TRIGGER clients_intake_check_source ON leads_original_source;
DROP FUNCTION clients_intake_assignment_guard();
DROP FUNCTION clients_intake_check();
"""

PERMISSIONS = [
    ("work_own_clients", "See and work the clients assigned to me"),
    ("view_all_clients", "See every client"),
    ("manage_all_clients", "Edit any client, including mobile and PAN"),
    ("reassign_client", "Reassign a client to another Relationship Manager"),
    ("deactivate_client", "Deactivate and reactivate clients"),
    ("override_duplicate_mobile", "Approve a single-use duplicate-mobile conversion"),
    ("approve_portfolio_review", "Approve or reject a submitted portfolio review"),
    ("recommend_portfolio_review", "Recommend or return a submitted portfolio review (Admin)"),
    ("manage_client_options", "Manage the Client Type and Potential lists"),
    ("update_kyc", "Record a client's KYC status"),
    ("add_own_client", "Add a new client of my own (RM Add Client)"),
]


def refuse_losing_intakes(apps, schema_editor):
    intakes = apps.get_model("clients", "ClientIntake").objects.count()
    internal = (
        apps.get_model("leads", "LeadOriginalSource")
        .objects.filter(source_code="RM_INTERNAL_ENTRY")
        .count()
    )
    if intakes or internal:
        raise RuntimeError(
            f"clients 0009 reverse: {intakes} intake record(s) and {internal} internal-entry "
            "lead(s) exist; reversing would remove their records and protections. Nothing was "
            "changed. Restore a database backup instead."
        )


def _pk():
    return models.BigAutoField(
        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
    )


class Migration(migrations.Migration):
    dependencies = [
        ("clients", "0008_one_terminal_decision_per_review"),
        ("leads", "0007_internal_entry_source"),
        ("org", "0006_employee_date_of_leaving"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="client",
            options={"default_permissions": (), "ordering": ["-id"], "permissions": PERMISSIONS},
        ),
        migrations.CreateModel(
            name="ClientIntake",
            fields=[
                ("id", _pk()),
                ("acquisition_source", models.CharField(choices=[
                    ("SELF_GENERATED", "Self-generated"), ("REFERRAL", "Referral"),
                    ("OTHER", "Other")], max_length=16)),
                ("referral_name", models.CharField(blank=True, default="", max_length=150)),
                ("remarks", models.TextField(blank=True, default="")),
                ("idempotency_key", models.UUIDField()),
                ("request_digest", models.CharField(max_length=64)),
                ("txid", models.BigIntegerField(default=0, editable=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                            related_name="+", to=settings.AUTH_USER_MODEL)),
                ("assignment", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,
                                                    related_name="+",
                                                    to="leads.leadassignment")),
                ("client", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,
                                                related_name="intake", to="clients.client")),
                ("lead", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,
                                              related_name="+", to="leads.lead")),
                ("rm", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                         related_name="+", to="org.employee")),
            ],
            options={
                "db_table": "clients_intake",
                "ordering": ["id"],
                "default_permissions": (),
                "constraints": [
                    models.UniqueConstraint(fields=("actor", "idempotency_key"),
                                            name="clients_intake_actor_key_uniq"),
                    models.CheckConstraint(
                        condition=models.Q(("acquisition_source__in",
                                            ["SELF_GENERATED", "REFERRAL", "OTHER"])),
                        name="clients_intake_source_chk"),
                    models.CheckConstraint(
                        condition=models.Q(("acquisition_source", "REFERRAL"),
                                           ("referral_name", ""), _connector="OR"),
                        name="clients_intake_referral_chk"),
                ],
            },
        ),
        migrations.CreateModel(
            name="ClientIntakeProof",
            fields=[
                ("id", _pk()),
                ("lead_id", models.BigIntegerField()),
                ("step", models.CharField(max_length=12)),
                ("row_id", models.BigIntegerField()),
                ("txid", models.BigIntegerField()),
            ],
            options={
                "db_table": "clients_intake_proof",
                "ordering": ["id"],
                "default_permissions": (),
                "constraints": [
                    models.UniqueConstraint(fields=("lead_id", "step", "row_id"),
                                            name="clients_intake_proof_row_uniq"),
                    models.CheckConstraint(
                        condition=models.Q(("step__in",
                                            ["LEAD", "SOURCE", "ASSIGNMENT", "CONVERSION"])),
                        name="clients_intake_proof_step_chk"),
                ],
            },
        ),
        migrations.RunSQL(TABLE_GUARDS, TABLE_GUARDS_REVERSE),
        migrations.RunSQL(CAPTURE, CAPTURE_REVERSE),
        migrations.RunSQL(CHECK, CHECK_REVERSE),
        # Last, so a reverse runs this check before anything is dropped.
        migrations.RunPython(migrations.RunPython.noop, refuse_losing_intakes),
    ]
