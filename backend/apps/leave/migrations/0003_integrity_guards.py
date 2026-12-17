"""Leave Phase 1: database guards (PostgreSQL), added after the tables exist and are empty.

- leave_policy_version_guard / leave_year_config_guard: a version is created as a DRAFT; only a
  DRAFT is edited or deleted; DRAFT -> ACTIVE changes only the activation columns; an ACTIVE
  version changes only to be end-dated ONCE (effective_to, ended_by, ended_at) or retired; a
  RETIRED version never changes. MAKER-CHECKER (policy versions): the activator must not be the
  creator nor any user recorded in editor_ids, so direct SQL cannot activate a draft as the user
  who prepared or edited it. The editor history itself is protected too: a policy version is
  created with its creator recorded in editor_ids, and while it is a DRAFT editor_ids can only
  grow (every earlier entry and the creator stay). What the database CANNOT do: it has no
  trustworthy identity of the application user behind a connection, so a direct-SQL edit of a
  DRAFT that does not append the editor is not attributed to anyone, and extra ids can be
  appended; the services record every editor. A database superuser can also disable triggers.
- leave_policy_overlap_guard / leave_year_overlap_guard: two ACTIVE versions of the same leave type
  (or two ACTIVE leave-year configurations) never overlap in date; a transaction advisory lock
  makes the check race-free under READ COMMITTED (no extension needed).
- leave_append_only: calendar snapshots are never updated or deleted;
  leave_working_day_snapshot_guard does the same for working-day snapshots and also checks that a
  correction supersedes a snapshot of the SAME employee, period and metric.
- leave_no_truncate: the four tables are never truncated.
Forward: only creates functions and triggers (no data is read or changed). Reverse: drops exactly
these triggers and functions.
"""

from django.db import migrations

ERR = "USING ERRCODE = 'integrity_constraint_violation'"

# the columns an activation / end-date / retirement may change (updated_at always changes)
ACTIVATION = ("'status' - 'activated_by_id' - 'activated_at' - 'activation_reason' - "
              "'params_digest' - 'updated_at'")
ENDING = "'effective_to' - 'ended_by_id' - 'ended_at' - 'updated_at'"
RETIRING = "'status' - 'retired_by_id' - 'retired_at' - 'retirement_reason' - 'updated_at'"


EDITOR_HISTORY_ON_INSERT = f"""
        IF jsonb_typeof(NEW.editor_ids) IS DISTINCT FROM 'array'
           OR NOT (NEW.editor_ids @> to_jsonb(NEW.created_by_id)) THEN
            RAISE EXCEPTION 'a leave policy version is created with its creator recorded as an editor' {ERR};
        END IF;"""

EDITOR_HISTORY_ON_EDIT = f"""
            IF jsonb_typeof(NEW.editor_ids) IS DISTINCT FROM 'array'
               OR NOT (NEW.editor_ids @> OLD.editor_ids)
               OR NOT (NEW.editor_ids @> to_jsonb(NEW.created_by_id)) THEN
                RAISE EXCEPTION 'the editor history of a leave policy version only grows; the creator stays recorded' {ERR};
            END IF;"""

MAKER_CHECKER = f"""
            IF NEW.activated_by_id IS NULL OR NEW.activated_by_id = NEW.created_by_id
               OR COALESCE(NEW.editor_ids, '[]'::jsonb) @> to_jsonb(NEW.activated_by_id) THEN
                RAISE EXCEPTION 'a leave policy version is activated by a different user than the one who prepared or edited it' {ERR};
            END IF;"""


def lifecycle_function(name: str, label: str, identity_changed: str,
                       activation_check: str = "", insert_check: str = "",
                       draft_edit_check: str = "") -> str:
    return f"""
CREATE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'DRAFT' THEN
            RAISE EXCEPTION '{label} is created as a DRAFT' {ERR};
        END IF;{insert_check}
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF OLD.status <> 'DRAFT' THEN
            RAISE EXCEPTION 'only a DRAFT {label} can be deleted' {ERR};
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.status = 'DRAFT' THEN
        IF NEW.status = 'DRAFT' THEN
            IF {identity_changed} THEN
                RAISE EXCEPTION 'the identity of a {label} never changes' {ERR};
            END IF;{draft_edit_check}
            RETURN NEW;
        END IF;
        IF NEW.status = 'ACTIVE'
           AND (to_jsonb(NEW) - {ACTIVATION}) = (to_jsonb(OLD) - {ACTIVATION}) THEN{activation_check}
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'a DRAFT {label} is edited, or activated with only the activation columns changed' {ERR};
    END IF;
    IF OLD.status = 'ACTIVE' THEN
        IF NEW.status = 'ACTIVE' AND OLD.effective_to IS NULL AND OLD.ended_at IS NULL
           AND NEW.effective_to IS NOT NULL AND NEW.ended_by_id IS NOT NULL
           AND NEW.ended_at IS NOT NULL
           AND (to_jsonb(NEW) - {ENDING}) = (to_jsonb(OLD) - {ENDING}) THEN
            RETURN NEW;
        END IF;
        IF NEW.status = 'RETIRED'
           AND (to_jsonb(NEW) - {RETIRING}) = (to_jsonb(OLD) - {RETIRING}) THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'an ACTIVE {label} is only end-dated once or retired' {ERR};
    END IF;
    RAISE EXCEPTION 'a RETIRED {label} never changes' {ERR};
END $$;
"""


POLICY_GUARD = lifecycle_function(
    "leave_policy_version_guard", "leave policy version",
    "NEW.leave_type_id <> OLD.leave_type_id OR NEW.version <> OLD.version "
    "OR NEW.created_by_id <> OLD.created_by_id OR NEW.created_at <> OLD.created_at",
    activation_check=MAKER_CHECKER, insert_check=EDITOR_HISTORY_ON_INSERT,
    draft_edit_check=EDITOR_HISTORY_ON_EDIT)
YEAR_GUARD = lifecycle_function(
    "leave_year_config_guard", "leave-year configuration",
    "NEW.version <> OLD.version OR NEW.created_by_id <> OLD.created_by_id "
    "OR NEW.created_at <> OLD.created_at")

POLICY_OVERLAP = f"""
CREATE FUNCTION leave_policy_overlap_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status <> 'ACTIVE' THEN
        RETURN NEW;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('leave_policy:' || NEW.leave_type_id::text, 0));
    IF EXISTS (
        SELECT 1 FROM leave_policy_version o
        WHERE o.leave_type_id = NEW.leave_type_id AND o.status = 'ACTIVE' AND o.id <> NEW.id
          AND o.effective_from <= COALESCE(NEW.effective_to, 'infinity'::date)
          AND NEW.effective_from <= COALESCE(o.effective_to, 'infinity'::date)) THEN
        RAISE EXCEPTION 'two ACTIVE versions of one leave type never overlap in date' {ERR};
    END IF;
    RETURN NEW;
END $$;
"""

YEAR_OVERLAP = f"""
CREATE FUNCTION leave_year_overlap_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status <> 'ACTIVE' THEN
        RETURN NEW;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('leave_year', 0));
    IF EXISTS (
        SELECT 1 FROM leave_year_config o
        WHERE o.status = 'ACTIVE' AND o.id <> NEW.id
          AND o.effective_from <= COALESCE(NEW.effective_to, 'infinity'::date)
          AND NEW.effective_from <= COALESCE(o.effective_to, 'infinity'::date)) THEN
        RAISE EXCEPTION 'two ACTIVE leave-year configurations never overlap in date' {ERR};
    END IF;
    RETURN NEW;
END $$;
"""

APPEND_ONLY = f"""
CREATE FUNCTION leave_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% rows are never updated or deleted', TG_TABLE_NAME {ERR};
END $$;
"""

SNAPSHOT_GUARD = f"""
CREATE FUNCTION leave_working_day_snapshot_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'working-day snapshots are never updated or deleted; add a correction'
            {ERR};
    END IF;
    IF NEW.supersedes_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM leave_working_day_snapshot p
        WHERE p.id = NEW.supersedes_id AND p.employee_id = NEW.employee_id
          AND p.period_start = NEW.period_start AND p.period_end = NEW.period_end
          AND p.metric_code = NEW.metric_code AND p.digest <> NEW.digest) THEN
        RAISE EXCEPTION 'a correction supersedes a snapshot of the same employee, period and metric and must change it'
            {ERR};
    END IF;
    RETURN NEW;
END $$;
"""

NO_TRUNCATE = f"""
CREATE FUNCTION leave_no_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is never truncated', TG_TABLE_NAME {ERR};
END $$;
"""

TRUNCATE_TABLES = ("leave_policy_version", "leave_year_config", "leave_calendar_snapshot",
                   "leave_working_day_snapshot")

FORWARD_STATEMENTS = [
    POLICY_GUARD, YEAR_GUARD, POLICY_OVERLAP, YEAR_OVERLAP, APPEND_ONLY, SNAPSHOT_GUARD,
    NO_TRUNCATE,
    "CREATE TRIGGER leave_policy_version_guard BEFORE INSERT OR UPDATE OR DELETE "
    "ON leave_policy_version FOR EACH ROW EXECUTE FUNCTION leave_policy_version_guard()",
    "CREATE TRIGGER leave_policy_overlap_guard BEFORE INSERT OR UPDATE "
    "ON leave_policy_version FOR EACH ROW EXECUTE FUNCTION leave_policy_overlap_guard()",
    "CREATE TRIGGER leave_year_config_guard BEFORE INSERT OR UPDATE OR DELETE "
    "ON leave_year_config FOR EACH ROW EXECUTE FUNCTION leave_year_config_guard()",
    "CREATE TRIGGER leave_year_overlap_guard BEFORE INSERT OR UPDATE "
    "ON leave_year_config FOR EACH ROW EXECUTE FUNCTION leave_year_overlap_guard()",
    "CREATE TRIGGER leave_calendar_snapshot_append_only BEFORE UPDATE OR DELETE "
    "ON leave_calendar_snapshot FOR EACH ROW EXECUTE FUNCTION leave_append_only()",
    "CREATE TRIGGER leave_working_day_snapshot_guard BEFORE INSERT OR UPDATE OR DELETE "
    "ON leave_working_day_snapshot FOR EACH ROW "
    "EXECUTE FUNCTION leave_working_day_snapshot_guard()",
    *[f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
      f"FOR EACH STATEMENT EXECUTE FUNCTION leave_no_truncate()" for table in TRUNCATE_TABLES],
]

REVERSE_STATEMENTS = [
    *[f"DROP TRIGGER {table}_no_truncate ON {table}" for table in TRUNCATE_TABLES],
    "DROP TRIGGER leave_working_day_snapshot_guard ON leave_working_day_snapshot",
    "DROP TRIGGER leave_calendar_snapshot_append_only ON leave_calendar_snapshot",
    "DROP TRIGGER leave_year_overlap_guard ON leave_year_config",
    "DROP TRIGGER leave_year_config_guard ON leave_year_config",
    "DROP TRIGGER leave_policy_overlap_guard ON leave_policy_version",
    "DROP TRIGGER leave_policy_version_guard ON leave_policy_version",
    "DROP FUNCTION leave_no_truncate()",
    "DROP FUNCTION leave_working_day_snapshot_guard()",
    "DROP FUNCTION leave_append_only()",
    "DROP FUNCTION leave_year_overlap_guard()",
    "DROP FUNCTION leave_policy_overlap_guard()",
    "DROP FUNCTION leave_year_config_guard()",
    "DROP FUNCTION leave_policy_version_guard()",
]


class Migration(migrations.Migration):

    dependencies = [("leave", "0002_seed_leave_types")]

    operations = [migrations.RunSQL(FORWARD_STATEMENTS, REVERSE_STATEMENTS)]
