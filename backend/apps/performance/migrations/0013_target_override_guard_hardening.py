"""30 Oct 2026 (Release A): database-level governance of employee target overrides.

0011 guarded UPDATE / DELETE and 0012 added the approval step, but a direct SQL statement could
still INSERT an APPROVED or REJECTED row, approve without a note, let the proposer (or the
employee) decide their own override, end a PROPOSED / REJECTED row, end a row twice, or TRUNCATE
the table. This migration closes those paths in the database itself:

1. Pre-check (forward, read-only): refuses - and changes nothing - when an existing row already
   breaks the rules below (only possible through direct SQL), or when an APPROVED row WITHOUT
   decision metadata was created after 0012 was applied (a forged "legacy" approval). Such rows
   need a human decision; they are never rewritten here.
2. Constraints: PROPOSED carries no decision metadata; REJECTED carries decider, time and note;
   APPROVED carries decider and time, or nothing at all (LEGACY: in effect before 0012 - no
   approver or time is ever invented); ended_by / ended_at come as a pair; only an APPROVED row
   can be ended.
3. One guard function on BEFORE INSERT OR UPDATE OR DELETE (replacing the 0011/0012 trigger)
   plus a BEFORE TRUNCATE trigger:
   - INSERT: only a PROPOSED row with no decision or ending metadata;
   - UPDATE: exactly (a) the one decision of a proposal - status APPROVED / REJECTED with decider,
     time and a non-blank note, the decider never the proposer nor the employee's own login,
     nothing else changed - or (b) the one ending of a not-yet-ended APPROVED row - an earlier
     (or first) last day, ended_by and ended_at, nothing else changed;
   - everything else, DELETE and TRUNCATE are refused.
No existing row is changed. Reverse: restores the 0012 guard (UPDATE / DELETE trigger) and the
0012 constraints; no data is lost by reversing.
"""

import importlib

from django.db import migrations, models

_0012 = importlib.import_module("apps.performance.migrations.0012_target_override_approval")

TABLE = "performance_target_override"

GUARD = """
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
    -- (b) the one ending of an approved, not yet ended override
    IF OLD.status = 'APPROVED' AND NEW.status = 'APPROVED' AND OLD.ended_at IS NULL
       AND NEW.ended_at IS NOT NULL AND NEW.ended_by_id IS NOT NULL
       AND NEW.effective_to IS NOT NULL
       AND (OLD.effective_to IS NULL OR NEW.effective_to < OLD.effective_to)
       AND (to_jsonb(NEW) - 'effective_to' - 'ended_by_id' - 'ended_at')
           = (to_jsonb(OLD) - 'effective_to' - 'ended_by_id' - 'ended_at') THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'a target override is decided once (proposal) or ended once (approved)'
        USING ERRCODE = 'integrity_constraint_violation';
END $$;
"""

FORWARD = f"""
DROP TRIGGER performance_target_override_guard ON {TABLE};
{GUARD}
CREATE TRIGGER performance_target_override_guard BEFORE INSERT OR UPDATE OR DELETE
    ON {TABLE} FOR EACH ROW EXECUTE FUNCTION performance_target_override_guard();
CREATE FUNCTION performance_target_override_no_truncate() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '{TABLE} is never truncated' USING ERRCODE = 'integrity_constraint_violation';
END $$;
CREATE TRIGGER performance_target_override_no_truncate BEFORE TRUNCATE ON {TABLE}
    FOR EACH STATEMENT EXECUTE FUNCTION performance_target_override_no_truncate();
"""

REVERSE = f"""
DROP TRIGGER performance_target_override_no_truncate ON {TABLE};
DROP FUNCTION performance_target_override_no_truncate();
DROP TRIGGER performance_target_override_guard ON {TABLE};
{_0012.GUARD}
CREATE TRIGGER performance_target_override_guard BEFORE UPDATE OR DELETE
    ON {TABLE} FOR EACH ROW EXECUTE FUNCTION performance_target_override_guard();
"""


def problems(Override, applied_0012_at) -> list[str]:
    """Rows that would break the new rules (read-only; also used by the tests)."""
    from django.db.models import F, Q

    found = []

    def check(label, qs):
        ids = list(qs.order_by("pk").values_list("pk", flat=True)[:20])
        if ids:
            found.append(f"{label}: ids {ids}")

    check("PROPOSED rows carrying decision metadata",
          Override.objects.filter(status="PROPOSED").filter(
              Q(decided_by__isnull=False) | Q(decided_at__isnull=False) | ~Q(decision_note="")))
    check("REJECTED rows missing decider, time or note",
          Override.objects.filter(status="REJECTED").filter(
              Q(decided_by__isnull=True) | Q(decided_at__isnull=True) | Q(decision_note="")))
    check("APPROVED rows with partial decision metadata",
          Override.objects.filter(status="APPROVED").filter(
              (Q(decided_by__isnull=True) & Q(decided_at__isnull=False))
              | (Q(decided_by__isnull=False) & Q(decided_at__isnull=True))
              | (Q(decided_by__isnull=True) & Q(decided_at__isnull=True) & ~Q(decision_note=""))))
    check("rows with only one of ended_by / ended_at",
          Override.objects.filter(Q(ended_by__isnull=True, ended_at__isnull=False)
                                  | Q(ended_by__isnull=False, ended_at__isnull=True)))
    check("ended rows that are not APPROVED",
          Override.objects.filter(ended_at__isnull=False).exclude(status="APPROVED"))
    check("decisions taken by the proposer",
          Override.objects.filter(decided_by_id=F("created_by_id")))
    check("decisions taken by the employee's own login",
          Override.objects.filter(decided_by__isnull=False,
                                  decided_by_id=F("employee__user_id")))
    if applied_0012_at is not None:
        check("APPROVED rows without a recorded decision created after 0012 was applied",
              Override.objects.filter(status="APPROVED", decided_by__isnull=True,
                                      created_at__gt=applied_0012_at))
    return found


def precheck(apps, schema_editor):
    Override = apps.get_model("performance", "EmployeeTargetOverride")
    from django.db.migrations.recorder import MigrationRecorder

    recorder = MigrationRecorder(schema_editor.connection)
    row = recorder.migration_qs.filter(app="performance",
                                       name="0012_target_override_approval").first()
    found = problems(Override, row.applied if row else None)
    if found:
        raise RuntimeError(
            "performance 0013: existing target overrides break the governance rules and need a "
            "human decision first (nothing was changed): " + "; ".join(found))


class Migration(migrations.Migration):

    dependencies = [
        ("org", "0006_employee_date_of_leaving"),
        ("performance", "0012_target_override_approval"),
    ]

    operations = [
        migrations.RunPython(precheck, migrations.RunPython.noop),
        migrations.RemoveConstraint(
            model_name="employeetargetoverride",
            name="performance_target_override_proposed_undecided",
        ),
        migrations.RemoveConstraint(
            model_name="employeetargetoverride",
            name="performance_target_override_rejection_chk",
        ),
        migrations.AddConstraint(
            model_name="employeetargetoverride",
            constraint=models.CheckConstraint(
                condition=models.Q(models.Q(("status", "PROPOSED"), _negated=True),
                                   models.Q(("decided_at__isnull", True),
                                            ("decided_by__isnull", True), ("decision_note", "")),
                                   _connector="OR"),
                name="performance_target_override_proposed_undecided_v2"),
        ),
        migrations.AddConstraint(
            model_name="employeetargetoverride",
            constraint=models.CheckConstraint(
                condition=models.Q(models.Q(("status", "REJECTED"), _negated=True),
                                   models.Q(("decided_at__isnull", False),
                                            ("decided_by__isnull", False),
                                            models.Q(("decision_note", ""), _negated=True)),
                                   _connector="OR"),
                name="performance_target_override_rejection_chk_v2"),
        ),
        migrations.AddConstraint(
            model_name="employeetargetoverride",
            constraint=models.CheckConstraint(
                condition=models.Q(models.Q(("status", "APPROVED"), _negated=True),
                                   models.Q(("decided_at__isnull", True),
                                            ("decided_by__isnull", True), ("decision_note", "")),
                                   models.Q(("decided_at__isnull", False),
                                            ("decided_by__isnull", False)),
                                   _connector="OR"),
                name="performance_target_override_approval_chk"),
        ),
        migrations.AddConstraint(
            model_name="employeetargetoverride",
            constraint=models.CheckConstraint(
                condition=models.Q(models.Q(("ended_at__isnull", True),
                                            ("ended_by__isnull", True)),
                                   models.Q(("ended_at__isnull", False),
                                            ("ended_by__isnull", False)),
                                   _connector="OR"),
                name="performance_target_override_ended_pair_chk"),
        ),
        migrations.AddConstraint(
            model_name="employeetargetoverride",
            constraint=models.CheckConstraint(
                condition=models.Q(("ended_at__isnull", True), ("status", "APPROVED"),
                                   _connector="OR"),
                name="performance_target_override_ended_approved_chk"),
        ),
        migrations.RunSQL(FORWARD, REVERSE),
    ]
