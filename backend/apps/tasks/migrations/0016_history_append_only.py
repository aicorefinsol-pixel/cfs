"""Round 3 (19 Oct 2026, WS-B): database-level protection of task history (schema finding F2).

tasks_assignment, tasks_comment and tasks_verification were append-only by convention only.
These triggers make the database refuse what the application never does:
- tasks_assignment: no UPDATE at all.
- tasks_comment: no UPDATE, except the one the completion flow makes on a WORK_RESPONSE comment
  it has just created (``created_at`` aligned with the completion instant; tasks/services.py and
  tasks/completion_reviews.py). Nothing else of a comment can change.
- tasks_verification: no UPDATE, except recording the rework time once (``rework_seconds``
  NULL -> value; tasks/services._close_open_rework).
- DELETE of any of the three only inside ``tasks.services.delete_task`` (the approved HR/Admin
  deletion of a task that holds no work evidence, D-27), which sets the transaction-local flag
  ``cfs.task_delete`` for its own child deletes and clears it again.

No existing row is changed by this migration (it only adds triggers), so it is safe on existing
data. TRUNCATE is not guarded (as for the other app-level guards except audit_log / leads).
Reverse: drops the triggers and functions; nothing else changes.
"""

from django.db import migrations

DELETE_ALLOWED = "current_setting('cfs.task_delete', true) = 'on'"

FORWARD = f"""
CREATE FUNCTION tasks_assignment_history_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF {DELETE_ALLOWED} THEN RETURN OLD; END IF;
        RAISE EXCEPTION 'tasks_assignment rows are history and cannot be deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RAISE EXCEPTION 'tasks_assignment rows are history and cannot be changed'
        USING ERRCODE = 'integrity_constraint_violation';
END $$;
CREATE TRIGGER tasks_assignment_history_guard BEFORE UPDATE OR DELETE ON tasks_assignment
    FOR EACH ROW EXECUTE FUNCTION tasks_assignment_history_guard();

CREATE FUNCTION tasks_comment_history_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF {DELETE_ALLOWED} THEN RETURN OLD; END IF;
        RAISE EXCEPTION 'tasks_comment rows are history and cannot be deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.kind = 'WORK_RESPONSE'
       AND (to_jsonb(NEW) - 'created_at') = (to_jsonb(OLD) - 'created_at') THEN
        RETURN NEW;  -- the completion-instant alignment of a work response
    END IF;
    RAISE EXCEPTION 'tasks_comment rows are history and cannot be changed'
        USING ERRCODE = 'integrity_constraint_violation';
END $$;
CREATE TRIGGER tasks_comment_history_guard BEFORE UPDATE OR DELETE ON tasks_comment
    FOR EACH ROW EXECUTE FUNCTION tasks_comment_history_guard();

CREATE FUNCTION tasks_verification_history_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF {DELETE_ALLOWED} THEN RETURN OLD; END IF;
        RAISE EXCEPTION 'tasks_verification rows are history and cannot be deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.rework_seconds IS NULL AND NEW.rework_seconds IS NOT NULL
       AND (to_jsonb(NEW) - 'rework_seconds') = (to_jsonb(OLD) - 'rework_seconds') THEN
        RETURN NEW;  -- the rework time is recorded once
    END IF;
    RAISE EXCEPTION 'tasks_verification rows are history and cannot be changed'
        USING ERRCODE = 'integrity_constraint_violation';
END $$;
CREATE TRIGGER tasks_verification_history_guard BEFORE UPDATE OR DELETE ON tasks_verification
    FOR EACH ROW EXECUTE FUNCTION tasks_verification_history_guard();
"""

REVERSE = """
DROP TRIGGER tasks_verification_history_guard ON tasks_verification;
DROP FUNCTION tasks_verification_history_guard();
DROP TRIGGER tasks_comment_history_guard ON tasks_comment;
DROP FUNCTION tasks_comment_history_guard();
DROP TRIGGER tasks_assignment_history_guard ON tasks_assignment;
DROP FUNCTION tasks_assignment_history_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("tasks", "0015_work_report_completion_review")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
