"""Leave Phase 2: employee entitlements (table, constraints and database guards).

One new table, leave_entitlement. HR enters an entitlement as a DRAFT and a DIFFERENT authorised
Admin verifies or rejects it; only a VERIFIED record gives paid days. This migration adds nothing
to any Phase 1 table, touches no performance table (ApprovedLeave, KRA) and reads or changes no
employee data. It also registers three permissions (view / enter / verify employee entitlement)
through the model Meta; they are granted to NO role or user here.

Database guards (trigger leave_entitlement_guard, PostgreSQL):
- a record is created as a DRAFT with its creator recorded as an editor; the creator is never the
  employee concerned (nobody enters their own entitlement);
- only a balance-generating leave type: leave without pay never gets a paid entitlement;
- the leave policy version, its digest and its method must be the version in force on the
  effective date; annual and monthly days equal the policy's own values (no override);
- the leave year lies inside one leave-year configuration; the joining date is the official one;
- a correction or revocation supersedes a VERIFIED record of the same employee, type and year;
- a DRAFT may change only days, reason, evidence, effective date, the policy columns and the
  digest, and its editor history only grows;
- DRAFT -> VERIFIED / REJECTED changes only the decision columns, and the decider is neither the
  creator, nor any recorded editor, nor the employee concerned (maker-checker);
- a VERIFIED or REJECTED record never changes and is never deleted; only a DRAFT may be deleted;
- the table is never truncated.
What the database cannot do: it has no trustworthy identity of the application user behind a
connection, so a direct-SQL edit of a DRAFT that does not append the editor is not attributed to
anyone (the services record every editor); a superuser can disable triggers.
Reverse: refused while any entitlement exists (restore the backup instead); otherwise it drops
exactly these objects.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


ERR = "USING ERRCODE = 'integrity_constraint_violation'"
DRAFT_EDITABLE = (
    "'days' - 'reason' - 'evidence' - 'effective_from' - 'policy_version_id' - 'policy_digest' - "
    "'method' - 'facts_digest' - 'editor_ids' - 'updated_at'"
)
DECISION = "'status' - 'decided_by_id' - 'decided_at' - 'decision_note' - 'updated_at'"

ROW_CHECKS = f"""
        IF NOT EXISTS (SELECT 1 FROM leave_type lt
                       WHERE lt.id = NEW.leave_type_id AND lt.generates_balance) THEN
            RAISE EXCEPTION 'leave without pay never generates a paid entitlement' {ERR};
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM leave_policy_version p
            WHERE p.id = NEW.policy_version_id AND p.leave_type_id = NEW.leave_type_id
              AND p.status IN ('ACTIVE', 'RETIRED') AND p.params_digest = NEW.policy_digest
              AND p.entitlement_method = NEW.method
              AND p.effective_from <= NEW.effective_from
              AND (p.effective_to IS NULL OR NEW.effective_from <= p.effective_to)) THEN
            RAISE EXCEPTION 'a leave entitlement keeps the policy version in force on its effective date' {ERR};
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM leave_year_config y
            WHERE y.id = NEW.leave_year_id AND y.status IN ('ACTIVE', 'RETIRED')
              AND y.effective_from <= NEW.year_start
              AND (y.effective_to IS NULL OR NEW.year_end <= y.effective_to)) THEN
            RAISE EXCEPTION 'a leave entitlement lies inside one leave-year configuration' {ERR};
        END IF;
        IF NEW.kind <> 'REVOCATION' AND NEW.method <> 'MANUAL_VERIFIED'
           AND NEW.days IS DISTINCT FROM (
               SELECT CASE NEW.method WHEN 'ANNUAL_UPFRONT' THEN p.annual_credit_days
                                      ELSE p.monthly_accrual_days END
               FROM leave_policy_version p WHERE p.id = NEW.policy_version_id) THEN
            RAISE EXCEPTION 'annual and monthly entitlements are the values of the leave policy' {ERR};
        END IF;"""

INSERT_CHECKS = f"""
        IF NEW.joining_date IS DISTINCT FROM
           (SELECT e.date_of_joining FROM org_employee e WHERE e.id = NEW.employee_id) THEN
            RAISE EXCEPTION 'a leave entitlement uses the official date of joining' {ERR};
        END IF;
        IF jsonb_typeof(NEW.editor_ids) IS DISTINCT FROM 'array'
           OR NOT (NEW.editor_ids @> to_jsonb(NEW.created_by_id)) THEN
            RAISE EXCEPTION 'a leave entitlement is created with its creator recorded as an editor' {ERR};
        END IF;
        IF employee_user IS NOT NULL AND NEW.created_by_id = employee_user THEN
            RAISE EXCEPTION 'nobody enters their own leave entitlement' {ERR};
        END IF;
        IF NEW.supersedes_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM leave_entitlement s
            WHERE s.id = NEW.supersedes_id AND s.status = 'VERIFIED'
              AND s.employee_id = NEW.employee_id AND s.leave_type_id = NEW.leave_type_id
              AND s.year_start = NEW.year_start AND s.year_end = NEW.year_end) THEN
            RAISE EXCEPTION 'a correction or revocation supersedes a VERIFIED entitlement of the same employee, leave type and leave year' {ERR};
        END IF;"""

DRAFT_EDIT_CHECKS = f"""
        IF jsonb_typeof(NEW.editor_ids) IS DISTINCT FROM 'array'
           OR NOT (NEW.editor_ids @> OLD.editor_ids)
           OR NOT (NEW.editor_ids @> to_jsonb(NEW.created_by_id))
           OR (employee_user IS NOT NULL AND NEW.editor_ids @> to_jsonb(employee_user)) THEN
            RAISE EXCEPTION 'the editor history of a leave entitlement only grows, and the employee concerned never edits it' {ERR};
        END IF;"""

DECISION_CHECK = f"""
        IF NEW.decided_by_id IS NULL OR NEW.decided_by_id = NEW.created_by_id
           OR COALESCE(NEW.editor_ids, '[]'::jsonb) @> to_jsonb(NEW.decided_by_id)
           OR (employee_user IS NOT NULL AND NEW.decided_by_id = employee_user) THEN
            RAISE EXCEPTION 'an entitlement is verified or rejected by a different user than the one who prepared or edited it, and never by the employee concerned' {ERR};
        END IF;"""

GUARD = f"""
CREATE FUNCTION leave_entitlement_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE employee_user bigint;
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.status <> 'DRAFT' THEN
            RAISE EXCEPTION 'only a DRAFT leave entitlement can be deleted' {ERR};
        END IF;
        RETURN OLD;
    END IF;
    SELECT e.user_id INTO employee_user FROM org_employee e WHERE e.id = NEW.employee_id;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'DRAFT' THEN
            RAISE EXCEPTION 'a leave entitlement is created as a DRAFT' {ERR};
        END IF;{ROW_CHECKS}{INSERT_CHECKS}
        RETURN NEW;
    END IF;
    IF OLD.status <> 'DRAFT' THEN
        RAISE EXCEPTION 'a verified or rejected leave entitlement never changes' {ERR};
    END IF;
    IF NEW.status = 'DRAFT' THEN
        IF (to_jsonb(NEW) - {DRAFT_EDITABLE}) <> (to_jsonb(OLD) - {DRAFT_EDITABLE}) THEN
            RAISE EXCEPTION 'the identity of a leave entitlement never changes' {ERR};
        END IF;{DRAFT_EDIT_CHECKS}{ROW_CHECKS}
        RETURN NEW;
    END IF;
    IF NEW.status IN ('VERIFIED', 'REJECTED')
       AND (to_jsonb(NEW) - {DECISION}) = (to_jsonb(OLD) - {DECISION}) THEN{DECISION_CHECK}
        IF NEW.status = 'VERIFIED' THEN{ROW_CHECKS}
        END IF;
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'a DRAFT leave entitlement is edited, or decided with only the decision columns changed' {ERR};
END $$;
"""

FORWARD_STATEMENTS = [
    GUARD,
    "CREATE TRIGGER leave_entitlement_guard BEFORE INSERT OR UPDATE OR DELETE "
    "ON leave_entitlement FOR EACH ROW EXECUTE FUNCTION leave_entitlement_guard()",
    "CREATE TRIGGER leave_entitlement_no_truncate BEFORE TRUNCATE ON leave_entitlement "
    "FOR EACH STATEMENT EXECUTE FUNCTION leave_no_truncate()",
]
REVERSE_STATEMENTS = [
    "DROP TRIGGER leave_entitlement_no_truncate ON leave_entitlement",
    "DROP TRIGGER leave_entitlement_guard ON leave_entitlement",
    "DROP FUNCTION leave_entitlement_guard()",
]


def nothing(apps, schema_editor):
    """Forward: nothing to do."""


def refuse_reverse_while_entitlements_exist(apps, schema_editor):
    if apps.get_model("leave", "LeaveEntitlement").objects.exists():
        raise RuntimeError(
            "Refusing to reverse leave 0005: employee entitlements exist and would be lost. "
            "Restore the backup instead."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("leave", "0004_lwp_carry_forward_guard"),
        ("org", "0006_employee_date_of_leaving"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="LeaveEntitlement",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("year_start", models.DateField()),
                ("year_end", models.DateField()),
                ("effective_from", models.DateField()),
                ("joining_date", models.DateField()),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("ENTRY", "Entitlement"),
                            ("CORRECTION", "Correction"),
                            ("REVOCATION", "Revocation"),
                        ],
                        max_length=12,
                    ),
                ),
                ("policy_digest", models.CharField(max_length=64)),
                (
                    "method",
                    models.CharField(
                        choices=[
                            ("ANNUAL_UPFRONT", "Annual upfront credit"),
                            ("MONTHLY_ACCRUAL", "Monthly accrual"),
                            (
                                "MANUAL_VERIFIED",
                                "HR-entered, independently Admin-verified",
                            ),
                        ],
                        max_length=16,
                    ),
                ),
                ("days", models.DecimalField(decimal_places=2, max_digits=6)),
                ("reason", models.TextField(blank=True, default="")),
                ("evidence", models.CharField(blank=True, default="", max_length=300)),
                ("facts_digest", models.CharField(max_length=64)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("DRAFT", "Awaiting verification"),
                            ("VERIFIED", "Verified"),
                            ("REJECTED", "Rejected"),
                        ],
                        default="DRAFT",
                        max_length=8,
                    ),
                ),
                ("editor_ids", models.JSONField(blank=True, default=list)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("decided_at", models.DateTimeField(blank=True, null=True)),
                ("decision_note", models.TextField(blank=True, default="")),
                (
                    "created_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "decided_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "employee",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="org.employee",
                    ),
                ),
                (
                    "leave_type",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="entitlements",
                        to="leave.leavetype",
                    ),
                ),
                (
                    "leave_year",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="leave.leaveyearconfig",
                    ),
                ),
                (
                    "policy_version",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="leave.leavepolicyversion",
                    ),
                ),
                (
                    "supersedes",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="successors",
                        to="leave.leaveentitlement",
                    ),
                ),
            ],
            options={
                "db_table": "leave_entitlement",
                "ordering": ["-id"],
                "permissions": [
                    ("view_employee_entitlement", "See employee leave entitlements"),
                    (
                        "enter_employee_entitlement",
                        "Enter and edit DRAFT employee leave entitlements",
                    ),
                    (
                        "verify_employee_entitlement",
                        "Verify or reject employee leave entitlements",
                    ),
                ],
                "default_permissions": (),
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("year_end__gt", models.F("year_start"))),
                        name="leave_ent_year_valid",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("effective_from__gte", models.F("year_start")),
                            ("effective_from__lte", models.F("year_end")),
                            ("effective_from__gte", models.F("joining_date")),
                        ),
                        name="leave_ent_effective_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("kind", "ENTRY"), ("supersedes__isnull", True)),
                            models.Q(
                                ("kind__in", ["CORRECTION", "REVOCATION"]),
                                ("supersedes__isnull", False),
                            ),
                            _connector="OR",
                        ),
                        name="leave_ent_chain_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("days", 0), ("kind", "REVOCATION")),
                            models.Q(
                                models.Q(("kind", "REVOCATION"), _negated=True),
                                ("days__gt", 0),
                            ),
                            _connector="OR",
                        ),
                        name="leave_ent_days_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("kind", "ENTRY"),
                                ("method__in", ["ANNUAL_UPFRONT", "MONTHLY_ACCRUAL"]),
                            ),
                            models.Q(
                                models.Q(("reason", ""), _negated=True),
                                models.Q(("evidence", ""), _negated=True),
                            ),
                            _connector="OR",
                        ),
                        name="leave_ent_evidence_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("facts_digest", ""), _negated=True),
                            models.Q(("policy_digest", ""), _negated=True),
                        ),
                        name="leave_ent_digests_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("decided_at__isnull", True),
                                ("decided_by__isnull", True),
                                ("status", "DRAFT"),
                            ),
                            models.Q(
                                ("decided_at__isnull", False),
                                ("decided_by__isnull", False),
                                ("status", "VERIFIED"),
                            ),
                            models.Q(
                                ("decided_at__isnull", False),
                                ("decided_by__isnull", False),
                                ("status", "REJECTED"),
                                models.Q(("decision_note", ""), _negated=True),
                            ),
                            _connector="OR",
                        ),
                        name="leave_ent_decision_chk",
                    ),
                    models.UniqueConstraint(
                        condition=models.Q(("status", "DRAFT")),
                        fields=("employee", "leave_type", "year_start"),
                        name="leave_ent_one_draft",
                    ),
                    models.UniqueConstraint(
                        condition=models.Q(("kind", "ENTRY"), ("status", "VERIFIED")),
                        fields=("employee", "leave_type", "year_start"),
                        name="leave_ent_one_verified_entry",
                    ),
                    models.UniqueConstraint(
                        condition=models.Q(
                            ("status", "VERIFIED"), ("supersedes__isnull", False)
                        ),
                        fields=("supersedes",),
                        name="leave_ent_successor_once",
                    ),
                ],
            },
        ),
        migrations.RunSQL(FORWARD_STATEMENTS, REVERSE_STATEMENTS),
        # last forward operation = first to run on a reverse: nothing is dropped while data exists
        migrations.RunPython(nothing, refuse_reverse_while_entitlements_exist),
    ]
