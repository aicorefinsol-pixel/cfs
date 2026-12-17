"""Repair Daily Progress tables missing despite migration 0019 being recorded applied.

This is a forward-only schema repair. It uses the historical model state from migration 0019
to create only missing tables, then restores the append-only PostgreSQL guards. Existing
performance tables and rows are not renamed, dropped, or rewritten.
"""

from django.db import migrations


GUARD_FUNCTION = """
CREATE OR REPLACE FUNCTION performance_daily_progress_record_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    prior record;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'daily progress snapshots are append-only (no update, no delete)'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.supersedes_id IS NOT NULL THEN
        SELECT employee_id, business_date, revision INTO prior
          FROM performance_daily_progress_record WHERE id = NEW.supersedes_id;
        IF NOT FOUND OR prior.employee_id <> NEW.employee_id
           OR prior.business_date <> NEW.business_date OR prior.revision <> NEW.revision - 1 THEN
            RAISE EXCEPTION 'a correction must supersede the previous revision of the same day'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$
"""

NO_TRUNCATE_FUNCTION = """
CREATE OR REPLACE FUNCTION performance_daily_progress_record_no_truncate() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'performance_daily_progress_record is never truncated'
        USING ERRCODE = 'integrity_constraint_violation';
END $$
"""


def restore_daily_progress_schema(apps, schema_editor):
    connection = schema_editor.connection
    with connection.cursor() as cursor:
        existing = set(connection.introspection.table_names(cursor))

    # These are the historical models introduced by 0019. create_model builds their
    # columns, FK constraints, unique/check constraints, and FK indexes from migration state.
    for model_name in ("DailyProgressRecord", "DailyProgressRemark"):
        model = apps.get_model("performance", model_name)
        table = model._meta.db_table
        if table not in existing:
            schema_editor.create_model(model)
            existing.add(table)
        else:
            # Do not silently accept a partially-created or incompatible table.
            with connection.cursor() as cursor:
                actual = {
                    column.name
                    for column in connection.introspection.get_table_description(cursor, table)
                }
            expected = {field.column for field in model._meta.local_fields}
            missing = expected - actual
            if missing:
                raise RuntimeError(
                    f"{table} already exists but is missing expected columns: "
                    + ", ".join(sorted(missing))
                    + "; refusing to modify it automatically."
                )

    # Restore both database-enforced guards. DROP IF EXISTS makes this safe if a
    # previous interrupted/manual attempt left either trigger behind.
    with connection.cursor() as cursor:
        cursor.execute(GUARD_FUNCTION)
        cursor.execute(
            "DROP TRIGGER IF EXISTS performance_daily_progress_record_guard "
            "ON performance_daily_progress_record"
        )
        cursor.execute(
            "CREATE TRIGGER performance_daily_progress_record_guard "
            "BEFORE INSERT OR UPDATE OR DELETE ON performance_daily_progress_record "
            "FOR EACH ROW EXECUTE FUNCTION performance_daily_progress_record_guard()"
        )
        cursor.execute(NO_TRUNCATE_FUNCTION)
        cursor.execute(
            "DROP TRIGGER IF EXISTS performance_daily_progress_record_no_truncate "
            "ON performance_daily_progress_record"
        )
        cursor.execute(
            "CREATE TRIGGER performance_daily_progress_record_no_truncate "
            "BEFORE TRUNCATE ON performance_daily_progress_record "
            "FOR EACH STATEMENT "
            "EXECUTE FUNCTION performance_daily_progress_record_no_truncate()"
        )


class Migration(migrations.Migration):
    # Keep the repair atomic on PostgreSQL: either the missing schema and guards are
    # restored together, or the transaction rolls back.
    atomic = True

    dependencies = [
        ("performance", "0021_component_targets_and_component_triggers"),
    ]

    operations = [
        migrations.RunPython(
            restore_daily_progress_schema,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
