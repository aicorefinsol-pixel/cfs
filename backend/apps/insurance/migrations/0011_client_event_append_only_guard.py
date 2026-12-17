"""Append-only protection for insurance_client_event (3 Nov 2026). PROPOSED; review first.

0008_client_policy_guards already creates insurance_client_event_append_only (BEFORE UPDATE OR
DELETE, insurance_block_mutation() from 0003). This migration adds the same protection ONLY if
the table has no such trigger (for example if it was dropped by hand), so a database that has
0008's trigger gets no duplicate. 0003 and 0008 are not edited.
Reverse drops only the trigger this migration may have created; never 0008's trigger and never
the shared insurance_block_mutation() function."""

from django.db import migrations

GUARD = "insurance_client_event_append_only_guard"

FORWARD = f"""
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_trigger t
        JOIN pg_proc p ON p.oid = t.tgfoid
        WHERE t.tgrelid = 'insurance_client_event'::regclass
          AND NOT t.tgisinternal
          AND p.proname = 'insurance_block_mutation'
          AND (t.tgtype & 1) = 1    -- FOR EACH ROW
          AND (t.tgtype & 2) = 2    -- BEFORE
          AND (t.tgtype & 8) = 8    -- DELETE
          AND (t.tgtype & 16) = 16  -- UPDATE
    ) THEN
        CREATE TRIGGER {GUARD}
            BEFORE UPDATE OR DELETE ON insurance_client_event
            FOR EACH ROW EXECUTE FUNCTION insurance_block_mutation();
    END IF;
END $$;
"""

REVERSE = f"DROP TRIGGER IF EXISTS {GUARD} ON insurance_client_event;"


class Migration(migrations.Migration):
    dependencies = [("insurance", "0010_seed_life_motor_fire_types")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
