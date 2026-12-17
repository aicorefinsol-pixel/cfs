"""29 Oct 2026: employee target overrides need approval before they take effect.

- New columns on performance_target_override: status (PROPOSED / APPROVED / REJECTED), decided_by,
  decided_at, decision_note. Rows that exist now were already in effect, so they become APPROVED
  (added with that column default - no row is updated); new rows default to PROPOSED.
- The "one open override per employee and KPI" rule now covers PROPOSED and APPROVED rows
  (a rejected proposal never blocks a new one).
- Database guard (replaces the 0011 function, same trigger): rows are still never deleted; the only
  changes allowed are (a) ENDING an override, exactly as before, and (b) one decision on a PROPOSED
  row: status -> APPROVED or REJECTED with decided_by / decided_at (and a note), nothing else.

No existing value is changed. Reverse: restores the 0011 guard and constraint and drops the new
columns, refused while any PROPOSED or REJECTED row exists (their decisions would be lost).
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

GUARD = """
CREATE OR REPLACE FUNCTION performance_target_override_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'target overrides are never deleted; end them instead'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.ended_at IS NOT NULL AND NEW.ended_by_id IS NOT NULL
       AND NEW.effective_to IS NOT NULL
       AND (OLD.effective_to IS NULL OR NEW.effective_to < OLD.effective_to)
       AND (to_jsonb(NEW) - 'effective_to' - 'ended_by_id' - 'ended_at')
           = (to_jsonb(OLD) - 'effective_to' - 'ended_by_id' - 'ended_at') THEN
        RETURN NEW;  -- ending (or ending earlier), recorded with who and when
    END IF;
    IF OLD.status = 'PROPOSED' AND NEW.status IN ('APPROVED', 'REJECTED')
       AND NEW.decided_by_id IS NOT NULL AND NEW.decided_at IS NOT NULL
       AND (to_jsonb(NEW) - 'status' - 'decided_by_id' - 'decided_at' - 'decision_note')
           = (to_jsonb(OLD) - 'status' - 'decided_by_id' - 'decided_at' - 'decision_note') THEN
        RETURN NEW;  -- the one decision on a proposal, recorded with who and when
    END IF;
    RAISE EXCEPTION 'a target override can only be ended, or a proposal decided once'
        USING ERRCODE = 'integrity_constraint_violation';
END $$;
"""
GUARD_0011 = """
CREATE OR REPLACE FUNCTION performance_target_override_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'target overrides are never deleted; end them instead'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.ended_at IS NOT NULL AND NEW.ended_by_id IS NOT NULL
       AND NEW.effective_to IS NOT NULL
       AND (OLD.effective_to IS NULL OR NEW.effective_to < OLD.effective_to)
       AND (to_jsonb(NEW) - 'effective_to' - 'ended_by_id' - 'ended_at')
           = (to_jsonb(OLD) - 'effective_to' - 'ended_by_id' - 'ended_at') THEN
        RETURN NEW;  -- ending (or ending earlier), recorded with who and when
    END IF;
    RAISE EXCEPTION 'a target override can only be ended (effective_to earlier, ended_by, ended_at)'
        USING ERRCODE = 'integrity_constraint_violation';
END $$;
"""


def refuse_losing_decisions(apps, schema_editor):
    """Reverse safety. 30 Oct 2026 (Release A): also refuses when an APPROVED row carries decision
    metadata (decided_by / decided_at / decision_note) - reversing would silently drop who decided
    and when. Legacy APPROVED rows (no metadata, i.e. in effect before 0012) never block it."""
    from django.db.models import Q

    Override = apps.get_model("performance", "EmployeeTargetOverride")
    pending = Override.objects.exclude(status="APPROVED").count()
    decided = Override.objects.filter(status="APPROVED").filter(
        Q(decided_by__isnull=False) | Q(decided_at__isnull=False) | ~Q(decision_note="")).count()
    if pending or decided:
        raise RuntimeError(
            f"performance 0012 reverse: {pending} proposed or rejected and {decided} approved "
            "target override(s) with a recorded decision exist; reversing would lose those "
            "decisions. Nothing was changed."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("org", "0006_employee_date_of_leaving"),
        ("performance", "0011_target_override_and_acknowledgements"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="employeetargetoverride",
            name="performance_one_open_target_override",
        ),
        migrations.AddField(
            model_name="employeetargetoverride",
            name="decided_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="employeetargetoverride",
            name="decided_by",
            field=models.ForeignKey(blank=True, null=True,
                                    on_delete=django.db.models.deletion.PROTECT,
                                    related_name="+", to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name="employeetargetoverride",
            name="decision_note",
            field=models.TextField(blank=True, default=""),
        ),
        # Existing rows were already in effect: the column is added with APPROVED for them ...
        migrations.AddField(
            model_name="employeetargetoverride",
            name="status",
            field=models.CharField(
                choices=[("PROPOSED", "Proposed (awaiting approval)"), ("APPROVED", "Approved"),
                         ("REJECTED", "Rejected")],
                default="APPROVED", max_length=10),
        ),
        # ... and new rows default to PROPOSED from here on.
        migrations.AlterField(
            model_name="employeetargetoverride",
            name="status",
            field=models.CharField(
                choices=[("PROPOSED", "Proposed (awaiting approval)"), ("APPROVED", "Approved"),
                         ("REJECTED", "Rejected")],
                default="PROPOSED", max_length=10),
        ),
        migrations.AddConstraint(
            model_name="employeetargetoverride",
            constraint=models.UniqueConstraint(
                condition=models.Q(("effective_to__isnull", True),
                                   ("status__in", ["PROPOSED", "APPROVED"])),
                fields=("employee", "kpi"), name="performance_one_open_target_override_v2"),
        ),
        migrations.AddConstraint(
            model_name="employeetargetoverride",
            constraint=models.CheckConstraint(
                condition=models.Q(models.Q(("status", "PROPOSED"), _negated=True),
                                   models.Q(("decided_at__isnull", True),
                                            ("decided_by__isnull", True)), _connector="OR"),
                name="performance_target_override_proposed_undecided"),
        ),
        migrations.AddConstraint(
            model_name="employeetargetoverride",
            constraint=models.CheckConstraint(
                condition=models.Q(models.Q(("status", "REJECTED"), _negated=True),
                                   models.Q(("decided_at__isnull", False),
                                            models.Q(("decision_note", ""), _negated=True)),
                                   _connector="OR"),
                name="performance_target_override_rejection_chk"),
        ),
        migrations.RunSQL(GUARD, GUARD_0011),
        # Last, so that on reverse it runs FIRST and refuses before anything is changed.
        migrations.RunPython(migrations.RunPython.noop, refuse_losing_decisions),
    ]
