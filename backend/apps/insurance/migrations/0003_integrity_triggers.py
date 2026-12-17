"""Database-level protection (same technique as leads 0002):
- insurance_prospect: never deleted; id (the serial number), created_at and created_by never
  change.
- insurance_prospect_event: append-only (UPDATE and DELETE refused).
TRUNCATE is not guarded, so the test suite's flush needs no special handling (as for leads)."""

from django.db import migrations

FORWARD = """
CREATE FUNCTION insurance_block_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% on % is not allowed: this table is append-only', TG_OP, TG_TABLE_NAME
        USING ERRCODE = 'integrity_constraint_violation';
END $$;

CREATE FUNCTION insurance_protect_prospect() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'insurance prospects cannot be deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.id <> OLD.id OR NEW.created_at <> OLD.created_at
       OR NEW.created_by_id <> OLD.created_by_id THEN
        RAISE EXCEPTION 'prospect serial number, creation time and creator are immutable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER insurance_prospect_event_append_only
    BEFORE UPDATE OR DELETE ON insurance_prospect_event
    FOR EACH ROW EXECUTE FUNCTION insurance_block_mutation();
CREATE TRIGGER insurance_prospect_protect
    BEFORE UPDATE OR DELETE ON insurance_prospect
    FOR EACH ROW EXECUTE FUNCTION insurance_protect_prospect();
"""

REVERSE = """
DROP TRIGGER insurance_prospect_protect ON insurance_prospect;
DROP TRIGGER insurance_prospect_event_append_only ON insurance_prospect_event;
DROP FUNCTION insurance_protect_prospect();
DROP FUNCTION insurance_block_mutation();
"""


class Migration(migrations.Migration):
    dependencies = [("insurance", "0002_seed_other_options")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
