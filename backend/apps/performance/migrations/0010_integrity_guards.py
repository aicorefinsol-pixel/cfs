"""Round 3 (19 Oct 2026, WS-B): database-level protection of KRA history (findings F2, G-21).

The application already refuses these changes in the ORM; the database now refuses them too, so
raw SQL, ``QuerySet.update()`` or a shell session cannot bypass them:
- performance_score_adjustment and performance_deduction_application: append-only (no UPDATE,
  no DELETE). A reversal is a NEW row pointing at the one it reverses, as before.
- performance_monthly: a FINALIZED row is never deleted and changes only by
  (a) the audited reopen of a KRA month to UNDER_REVIEW, touching only the reopen fields
      (status, reopen_count, version, updated_at, finalized_by_id, finalized_at), or
  (b) the employee's one-time acknowledgement (employee_acknowledged_at NULL -> value).
- performance_monthly_kpi_score, performance_monthly_component, performance_monthly_task_credit:
  no INSERT, UPDATE or DELETE while their month is FINALIZED (finalization settles the month
  BEFORE the status becomes FINALIZED; the reopen changes the status first).

No row is changed by this migration (triggers only), and every existing FINALIZED month stays
exactly as stored. Reverse: drops the triggers and functions; nothing else changes.
"""

from django.db import migrations

REOPEN_COLUMNS = "ARRAY['status', 'reopen_count', 'version', 'updated_at', " \
                 "'finalized_by_id', 'finalized_at']"


def _append_only(table):
    fn = f"{table}_r3_append_only"
    return f"""
CREATE FUNCTION {fn}() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '{table} rows are append-only' USING ERRCODE = 'integrity_constraint_violation';
END $$;
CREATE TRIGGER {fn} BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION {fn}();
""", f"""
DROP TRIGGER {fn} ON {table};
DROP FUNCTION {fn}();
"""


MONTHLY = f"""
CREATE FUNCTION performance_monthly_finalized_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.status = 'FINALIZED' THEN
            RAISE EXCEPTION 'a finalized performance month cannot be deleted'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.status <> 'FINALIZED' THEN
        RETURN NEW;
    END IF;
    IF NEW.status = 'UNDER_REVIEW' AND OLD.calculation_model = 'KRA_POINTS'
       AND (to_jsonb(NEW) - {REOPEN_COLUMNS}) = (to_jsonb(OLD) - {REOPEN_COLUMNS}) THEN
        RETURN NEW;  -- the audited reopen
    END IF;
    IF NEW.status = 'FINALIZED' AND OLD.employee_acknowledged_at IS NULL
       AND NEW.employee_acknowledged_at IS NOT NULL
       AND (to_jsonb(NEW) - 'employee_acknowledged_at')
           = (to_jsonb(OLD) - 'employee_acknowledged_at') THEN
        RETURN NEW;  -- the employee's one-time acknowledgement
    END IF;
    IF to_jsonb(NEW) = to_jsonb(OLD) THEN
        RETURN NEW;  -- nothing changes
    END IF;
    RAISE EXCEPTION 'a finalized performance month can only be reopened (audited) or acknowledged'
        USING ERRCODE = 'integrity_constraint_violation';
END $$;
CREATE TRIGGER performance_monthly_finalized_guard BEFORE UPDATE OR DELETE ON performance_monthly
    FOR EACH ROW EXECUTE FUNCTION performance_monthly_finalized_guard();
"""
MONTHLY_REVERSE = """
DROP TRIGGER performance_monthly_finalized_guard ON performance_monthly;
DROP FUNCTION performance_monthly_finalized_guard();
"""

# child table: (SQL that finds the month status of record r)
CHILDREN = {
    "performance_monthly_kpi_score":
        "SELECT m.status FROM performance_monthly m WHERE m.id = r.monthly_performance_id",
    "performance_monthly_component":
        "SELECT m.status FROM performance_monthly_kpi_score s "
        "JOIN performance_monthly m ON m.id = s.monthly_performance_id WHERE s.id = r.kpi_score_id",
    "performance_monthly_task_credit":
        "SELECT m.status FROM performance_monthly_component c "
        "JOIN performance_monthly_kpi_score s ON s.id = c.kpi_score_id "
        "JOIN performance_monthly m ON m.id = s.monthly_performance_id "
        "WHERE c.id = r.component_result_id",
}


def _child(table, lookup):
    fn = f"{table}_finalized_guard"
    return f"""
CREATE FUNCTION {fn}() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    r record;
    month_status text;
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        r := OLD;
        {lookup} INTO month_status;
        IF month_status = 'FINALIZED' THEN
            RAISE EXCEPTION '{table}: the month is finalized'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        r := NEW;
        {lookup} INTO month_status;
        IF month_status = 'FINALIZED' THEN
            RAISE EXCEPTION '{table}: the month is finalized'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NEW;
    END IF;
    RETURN OLD;
END $$;
CREATE TRIGGER {fn} BEFORE INSERT OR UPDATE OR DELETE ON {table}
    FOR EACH ROW EXECUTE FUNCTION {fn}();
""", f"""
DROP TRIGGER {fn} ON {table};
DROP FUNCTION {fn}();
"""


class Migration(migrations.Migration):
    dependencies = [("performance", "0009_r08_evidence_label")]

    operations = [
        migrations.RunSQL(*_append_only("performance_score_adjustment")),
        migrations.RunSQL(*_append_only("performance_deduction_application")),
        migrations.RunSQL(MONTHLY, MONTHLY_REVERSE),
        *[migrations.RunSQL(*_child(table, lookup)) for table, lookup in CHILDREN.items()],
    ]
