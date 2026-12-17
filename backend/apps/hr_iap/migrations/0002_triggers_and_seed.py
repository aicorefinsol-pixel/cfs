"""Append-only guards, the immutable participant-lead link, the frozen evidence guard, and the
additive configuration rows (settings, rotation cursor, pamphlet task type)."""

from django.db import migrations

FORWARD = """
CREATE OR REPLACE FUNCTION hr_iap_block_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER hr_iap_call_append_only BEFORE UPDATE OR DELETE ON hr_iap_call
    FOR EACH ROW EXECUTE FUNCTION hr_iap_block_mutation();
CREATE TRIGGER hr_iap_followup_change_append_only BEFORE UPDATE OR DELETE ON hr_iap_followup_change
    FOR EACH ROW EXECUTE FUNCTION hr_iap_block_mutation();
CREATE TRIGGER hr_iap_event_transition_append_only BEFORE UPDATE OR DELETE ON hr_iap_event_transition
    FOR EACH ROW EXECUTE FUNCTION hr_iap_block_mutation();
CREATE TRIGGER hr_iap_schedule_change_append_only BEFORE UPDATE OR DELETE ON hr_iap_schedule_change
    FOR EACH ROW EXECUTE FUNCTION hr_iap_block_mutation();

CREATE OR REPLACE FUNCTION hr_iap_participant_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'participants cannot be deleted';
    END IF;
    IF OLD.lead_id IS NOT NULL AND NEW.lead_id IS DISTINCT FROM OLD.lead_id THEN
        RAISE EXCEPTION 'the lead linked to a participant is immutable';
    END IF;
    IF NEW.event_id IS DISTINCT FROM OLD.event_id OR NEW.row_no IS DISTINCT FROM OLD.row_no
       OR NEW.icp_fit IS DISTINCT FROM OLD.icp_fit OR NEW.consent IS DISTINCT FROM OLD.consent
       OR NEW.phone_normalized IS DISTINCT FROM OLD.phone_normalized THEN
        RAISE EXCEPTION 'the participant register is immutable once filed';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER hr_iap_participant_guard BEFORE UPDATE OR DELETE ON hr_iap_participant
    FOR EACH ROW EXECUTE FUNCTION hr_iap_participant_guard();

CREATE OR REPLACE FUNCTION hr_iap_evidence_guard() RETURNS trigger AS $$
DECLARE handed timestamptz;
BEGIN
    SELECT handed_over_at INTO handed FROM hr_iap_event WHERE id = OLD.event_id;
    IF handed IS NOT NULL THEN
        RAISE EXCEPTION 'evidence cannot change after the event was handed over';
    END IF;
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER hr_iap_evidence_guard BEFORE UPDATE OR DELETE ON hr_iap_evidence
    FOR EACH ROW EXECUTE FUNCTION hr_iap_evidence_guard();
"""

REVERSE = """
DROP TRIGGER IF EXISTS hr_iap_evidence_guard ON hr_iap_evidence;
DROP FUNCTION IF EXISTS hr_iap_evidence_guard();
DROP TRIGGER IF EXISTS hr_iap_participant_guard ON hr_iap_participant;
DROP FUNCTION IF EXISTS hr_iap_participant_guard();
DROP TRIGGER IF EXISTS hr_iap_schedule_change_append_only ON hr_iap_schedule_change;
DROP TRIGGER IF EXISTS hr_iap_event_transition_append_only ON hr_iap_event_transition;
DROP TRIGGER IF EXISTS hr_iap_followup_change_append_only ON hr_iap_followup_change;
DROP TRIGGER IF EXISTS hr_iap_call_append_only ON hr_iap_call;
DROP FUNCTION IF EXISTS hr_iap_block_mutation();
"""

TEMPLATE = "HR_IAP_PAMPHLET"
CATEGORY = "HR_IAP"


def seed(apps, schema_editor):
    Settings = apps.get_model("hr_iap", "HrIapSettings")
    Cursor = apps.get_model("hr_iap", "RotationCursor")
    Settings.objects.get_or_create(pk=1)
    Cursor.objects.get_or_create(pk=1)
    Department = apps.get_model("org", "Department")
    Category = apps.get_model("tasks", "TaskCategory")
    Template = apps.get_model("tasks", "TaskTemplate")
    dm = Department.objects.filter(code="DM").first()
    Category.objects.get_or_create(code=CATEGORY, defaults={"name": "HR IAP"})
    if dm is not None:
        # ASSIGNMENT trigger on purpose: the task is created now and a future event time is never
        # written to Task.trigger_at. The deadline comes from the existing SLA configuration
        # (a priority mapping or this task type's rule); none is invented here.
        Template.objects.get_or_create(
            code=TEMPLATE,
            defaults={
                "name": "Prepare IAP Pamphlet",
                "department": dm,
                "resolution_rule_code": "",
                "trigger": "ASSIGNMENT",
                "acknowledgment_required": False,
                "verification_required": False,
            },
        )


def unseed(apps, schema_editor):
    Template = apps.get_model("tasks", "TaskTemplate")
    Category = apps.get_model("tasks", "TaskCategory")
    Template.objects.filter(code=TEMPLATE, tasks__isnull=True).delete()
    Category.objects.filter(code=CATEGORY, tasks__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [("hr_iap", "0001_initial")]
    operations = [
        migrations.RunSQL(FORWARD, REVERSE),
        migrations.RunPython(seed, unseed),
    ]
