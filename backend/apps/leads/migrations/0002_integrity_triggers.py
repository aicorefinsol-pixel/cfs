from django.db import migrations

FORWARD = """
CREATE FUNCTION leads_block_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% on % is not allowed: this table is write-once/append-only', TG_OP, TG_TABLE_NAME
        USING ERRCODE = 'integrity_constraint_violation';
END $$;

CREATE FUNCTION leads_protect_lead() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'leads cannot be deleted' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.id <> OLD.id OR NEW.created_at <> OLD.created_at OR NEW.created_by_id <> OLD.created_by_id THEN
        RAISE EXCEPTION 'lead id, creation time and creator are immutable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.stage IN ('CONVERTED', 'CLOSED') AND NEW.stage <> OLD.stage THEN
        RAISE EXCEPTION 'a converted or closed lead is never reopened'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER leads_original_source_write_once BEFORE UPDATE OR DELETE ON leads_original_source
    FOR EACH ROW EXECUTE FUNCTION leads_block_mutation();
CREATE TRIGGER leads_event_append_only BEFORE UPDATE OR DELETE ON leads_event
    FOR EACH ROW EXECUTE FUNCTION leads_block_mutation();
CREATE TRIGGER leads_lead_protect BEFORE UPDATE OR DELETE ON leads_lead
    FOR EACH ROW EXECUTE FUNCTION leads_protect_lead();
"""

REVERSE = """
DROP TRIGGER leads_lead_protect ON leads_lead;
DROP TRIGGER leads_event_append_only ON leads_event;
DROP TRIGGER leads_original_source_write_once ON leads_original_source;
DROP FUNCTION leads_protect_lead();
DROP FUNCTION leads_block_mutation();
"""


class Migration(migrations.Migration):
    dependencies = [("leads", "0001_initial")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
