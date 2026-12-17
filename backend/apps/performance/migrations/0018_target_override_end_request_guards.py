"""Release A: database guards for target-override end requests and overlapping periods.

What this adds (PostgreSQL triggers; nothing is rewritten and no extension is needed):

1. End-request lifecycle guard (performance_target_override_end_request, BEFORE INSERT / UPDATE /
   DELETE):
   - INSERT: only a clean PROPOSED request with a non-blank reason, for an APPROVED, not yet ended
     override, with a last day on or after the override's start;
   - UPDATE: a PROPOSED request moves exactly once -
       (a) to APPROVED / REJECTED with decider, time and a non-blank note, the decider never the
           requester and never the affected employee's own login (APPROVED also needs the
           override to be APPROVED and not yet ended); nothing else may change; or
       (b) to WITHDRAWN by the ORIGINAL requester, with a time and a non-blank reason; nothing
           else may change;
   - everything else, DELETE and TRUNCATE are refused.
2. The override guard (performance_target_override_guard, replaced in place): the ending of an
   APPROVED override (0013, case b) now also needs a matching APPROVED end request - same
   override, last day = the new effective_to, decider = ended_by, decision time = ended_at. A
   direct SQL ending without that request is refused. Every other branch is exactly the 0013 text.
   Previously ended overrides are not touched (the guard only judges new updates).
3. Overlap guard (performance_target_override, BEFORE INSERT / UPDATE): a PROPOSED or APPROVED
   override may not overlap another PROPOSED or APPROVED override of the same employee and KPI
   (inclusive dates, an open end counts as infinity - the same meaning as the service's
   `_overlaps`). A transaction-scoped advisory lock on the (employee, KPI) key serialises
   concurrent writers; both keys are taken lowest-first if a row's key ever changes.
   Race safety assumes PostgreSQL's default READ COMMITTED isolation (each statement sees the
   other writer's commit once the lock is released); the project sets no other isolation level.

A read-only precheck refuses the forward migration, changing nothing, when existing PROPOSED /
APPROVED overrides already overlap (a human decides which one stands).

Triggers cannot know the Django permissions or the authenticated application user; those checks
stay in the services and the API, which remain authoritative.

Reverse: drops exactly the objects created here and restores the 0013 override guard text.
"""

import importlib

from django.db import migrations

_0013 = importlib.import_module("apps.performance.migrations.0013_target_override_guard_hardening")

OVERRIDE = "performance_target_override"
REQUEST = "performance_target_override_end_request"

OVERRIDE_GUARD = f"""
CREATE OR REPLACE FUNCTION performance_target_override_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'target overrides are never deleted; end them instead'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'PROPOSED' OR NEW.decided_by_id IS NOT NULL
           OR NEW.decided_at IS NOT NULL OR NEW.decision_note <> ''
           OR NEW.ended_by_id IS NOT NULL OR NEW.ended_at IS NOT NULL THEN
            RAISE EXCEPTION 'a target override is created as a proposal only (PROPOSED, undecided)'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NEW;
    END IF;
    -- (a) the one decision of a proposal
    IF OLD.status = 'PROPOSED' AND NEW.status IN ('APPROVED', 'REJECTED') THEN
        IF NEW.decided_by_id IS NULL OR NEW.decided_at IS NULL
           OR btrim(NEW.decision_note) = '' THEN
            RAISE EXCEPTION 'a target override decision needs the decider, the time and a note'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF NEW.decided_by_id = NEW.created_by_id THEN
            RAISE EXCEPTION 'the proposer cannot decide their own target override'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF EXISTS (SELECT 1 FROM org_employee e
                   WHERE e.id = NEW.employee_id AND e.user_id = NEW.decided_by_id) THEN
            RAISE EXCEPTION 'an employee cannot decide their own target override'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF (to_jsonb(NEW) - 'status' - 'decided_by_id' - 'decided_at' - 'decision_note')
           = (to_jsonb(OLD) - 'status' - 'decided_by_id' - 'decided_at' - 'decision_note') THEN
            RETURN NEW;
        END IF;
    END IF;
    -- (b) the one ending of an approved, not yet ended override - only through an APPROVED end
    --     request that names this override, this last day, this approver and this time
    IF OLD.status = 'APPROVED' AND NEW.status = 'APPROVED' AND OLD.ended_at IS NULL
       AND NEW.ended_at IS NOT NULL AND NEW.ended_by_id IS NOT NULL
       AND NEW.effective_to IS NOT NULL
       AND (OLD.effective_to IS NULL OR NEW.effective_to < OLD.effective_to)
       AND (to_jsonb(NEW) - 'effective_to' - 'ended_by_id' - 'ended_at')
           = (to_jsonb(OLD) - 'effective_to' - 'ended_by_id' - 'ended_at')
       AND EXISTS (SELECT 1 FROM {REQUEST} r
                   WHERE r.override_id = NEW.id AND r.status = 'APPROVED'
                     AND r.last_day = NEW.effective_to AND r.decided_by_id = NEW.ended_by_id
                     AND r.decided_at = NEW.ended_at) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'a target override is decided once (proposal) or ended once through an '
                    'approved end request (approved)'
        USING ERRCODE = 'integrity_constraint_violation';
END $$
"""

REQUEST_GUARD = f"""
CREATE FUNCTION performance_target_override_end_request_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    ov record;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'target override end requests are never deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'PROPOSED' OR NEW.decided_by_id IS NOT NULL
           OR NEW.decided_at IS NOT NULL OR NEW.decision_note <> ''
           OR NEW.withdrawn_by_id IS NOT NULL OR NEW.withdrawn_at IS NOT NULL
           OR NEW.withdrawal_reason <> '' THEN
            RAISE EXCEPTION 'an end request is created as PROPOSED, undecided and not withdrawn'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF btrim(NEW.reason) = '' THEN
            RAISE EXCEPTION 'an end request needs a reason'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        SELECT o.status, o.ended_at, o.effective_from INTO ov
          FROM {OVERRIDE} o WHERE o.id = NEW.override_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'an end request needs an existing target override'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF ov.status <> 'APPROVED' OR ov.ended_at IS NOT NULL
           OR NEW.last_day < ov.effective_from THEN
            RAISE EXCEPTION 'an end request needs an approved, not yet ended override and a last '
                            'day on or after its start'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'PROPOSED' THEN
        RAISE EXCEPTION 'a decided or withdrawn end request never changes'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.status IN ('APPROVED', 'REJECTED') THEN
        IF NEW.decided_by_id IS NULL OR NEW.decided_at IS NULL
           OR btrim(NEW.decision_note) = '' THEN
            RAISE EXCEPTION 'an end-request decision needs the decider, the time and a note'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF NEW.decided_by_id = OLD.requested_by_id THEN
            RAISE EXCEPTION 'the requester cannot decide their own end request'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF EXISTS (SELECT 1 FROM org_employee e JOIN {OVERRIDE} o ON o.employee_id = e.id
                   WHERE o.id = NEW.override_id AND e.user_id = NEW.decided_by_id) THEN
            RAISE EXCEPTION 'an employee cannot decide the ending of their own target override'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF NEW.status = 'APPROVED' AND NOT EXISTS (
               SELECT 1 FROM {OVERRIDE} o WHERE o.id = NEW.override_id
                  AND o.status = 'APPROVED' AND o.ended_at IS NULL) THEN
            RAISE EXCEPTION 'only an approved, not yet ended override can be ended'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF (to_jsonb(NEW) - 'status' - 'decided_by_id' - 'decided_at' - 'decision_note')
           = (to_jsonb(OLD) - 'status' - 'decided_by_id' - 'decided_at' - 'decision_note') THEN
            RETURN NEW;
        END IF;
    ELSIF NEW.status = 'WITHDRAWN' THEN
        IF NEW.withdrawn_by_id IS DISTINCT FROM OLD.requested_by_id THEN
            RAISE EXCEPTION 'only the original requester can withdraw an end request'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF NEW.withdrawn_at IS NULL OR btrim(NEW.withdrawal_reason) = '' THEN
            RAISE EXCEPTION 'a withdrawal needs the time and a reason'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF (to_jsonb(NEW) - 'status' - 'withdrawn_by_id' - 'withdrawn_at' - 'withdrawal_reason')
           = (to_jsonb(OLD) - 'status' - 'withdrawn_by_id' - 'withdrawn_at'
                            - 'withdrawal_reason') THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'a pending end request is approved, rejected or withdrawn exactly once'
        USING ERRCODE = 'integrity_constraint_violation';
END $$
"""

REQUEST_NO_TRUNCATE = """
CREATE FUNCTION performance_target_override_end_request_no_truncate() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'performance_target_override_end_request is never truncated'
        USING ERRCODE = 'integrity_constraint_violation';
END $$
"""

OVERLAP_GUARD = f"""
CREATE FUNCTION performance_target_override_overlap_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    new_key bigint;
    old_key bigint;
BEGIN
    IF NEW.status NOT IN ('PROPOSED', 'APPROVED') THEN
        RETURN NEW;
    END IF;
    new_key := hashtextextended('{OVERRIDE}:' || NEW.employee_id || ':' || NEW.kpi_id, 0);
    IF TG_OP = 'UPDATE' AND (OLD.employee_id <> NEW.employee_id OR OLD.kpi_id <> NEW.kpi_id) THEN
        old_key := hashtextextended('{OVERRIDE}:' || OLD.employee_id || ':' || OLD.kpi_id, 0);
        PERFORM pg_advisory_xact_lock(LEAST(new_key, old_key));
        PERFORM pg_advisory_xact_lock(GREATEST(new_key, old_key));
    ELSE
        PERFORM pg_advisory_xact_lock(new_key);
    END IF;
    IF EXISTS (SELECT 1 FROM {OVERRIDE} o
                WHERE o.employee_id = NEW.employee_id AND o.kpi_id = NEW.kpi_id
                  AND o.id <> NEW.id AND o.status IN ('PROPOSED', 'APPROVED')
                  AND o.effective_from <= COALESCE(NEW.effective_to, 'infinity'::date)
                  AND COALESCE(o.effective_to, 'infinity'::date) >= NEW.effective_from) THEN
        RAISE EXCEPTION 'a target override of this employee and KPI already covers part of this '
                        'period (proposed or approved)'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$
"""

FORWARD_STATEMENTS = [
    REQUEST_GUARD,
    REQUEST_NO_TRUNCATE,
    OVERLAP_GUARD,
    OVERRIDE_GUARD,  # CREATE OR REPLACE: the existing trigger keeps pointing at this function
    f"CREATE TRIGGER performance_target_override_end_request_guard BEFORE INSERT OR UPDATE "
    f"OR DELETE ON {REQUEST} FOR EACH ROW "
    "EXECUTE FUNCTION performance_target_override_end_request_guard()",
    f"CREATE TRIGGER performance_target_override_end_request_no_truncate BEFORE TRUNCATE "
    f"ON {REQUEST} FOR EACH STATEMENT "
    "EXECUTE FUNCTION performance_target_override_end_request_no_truncate()",
    f"CREATE TRIGGER performance_target_override_overlap_guard BEFORE INSERT OR UPDATE "
    f"ON {OVERRIDE} FOR EACH ROW EXECUTE FUNCTION performance_target_override_overlap_guard()",
]

REVERSE_STATEMENTS = [
    f"DROP TRIGGER performance_target_override_overlap_guard ON {OVERRIDE}",
    f"DROP TRIGGER performance_target_override_end_request_no_truncate ON {REQUEST}",
    f"DROP TRIGGER performance_target_override_end_request_guard ON {REQUEST}",
    "DROP FUNCTION performance_target_override_overlap_guard()",
    "DROP FUNCTION performance_target_override_end_request_no_truncate()",
    "DROP FUNCTION performance_target_override_end_request_guard()",
    _0013.GUARD,  # CREATE OR REPLACE FUNCTION: the exact 0013 text is back
]


def overlapping_overrides(Override) -> list[str]:
    """Read-only: PROPOSED / APPROVED overrides of one employee and KPI that already overlap
    (inclusive dates, an open end is infinity). Also used by the tests."""
    found = []
    rows = (Override.objects.filter(status__in=("PROPOSED", "APPROVED"))
            .order_by("employee_id", "kpi_id", "effective_from", "id")
            .values_list("id", "employee_id", "kpi_id", "effective_from", "effective_to"))
    group, reach = None, None  # reach: (id, end) of the row that reaches furthest in the group
    for pk, employee_id, kpi_id, start, end in rows:
        if (employee_id, kpi_id) != group:
            group, reach = (employee_id, kpi_id), (pk, end)
            continue
        reach_pk, reach_end = reach
        if reach_end is None or reach_end >= start:
            found.append(f"overrides {reach_pk} and {pk} (employee {employee_id}, KPI {kpi_id})")
        if reach_end is not None and (end is None or end > reach_end):
            reach = (pk, end)
    return found[:20]


def precheck(apps, schema_editor):
    found = overlapping_overrides(apps.get_model("performance", "EmployeeTargetOverride"))
    if found:
        raise RuntimeError(
            "performance 0018: existing target overrides already overlap and need a human "
            "decision first (nothing was changed): " + "; ".join(found))


class Migration(migrations.Migration):

    dependencies = [
        ("org", "0006_employee_date_of_leaving"),
        ("performance", "0017_target_override_end_requests"),
    ]

    operations = [
        migrations.RunPython(precheck, migrations.RunPython.noop),
        migrations.RunSQL(FORWARD_STATEMENTS, REVERSE_STATEMENTS),
    ]
