"""Leave Phase 3: the append-only balance ledger (table, constraints and database guards).

One new table, leave_ledger_entry. There is NO balance column and no writable cache: the balance of
an employee, leave type and leave-year bucket is the sum of its entries. This migration adds
nothing to any Phase 1 or Phase 2 table, rewrites no history, imports nothing from the legacy
performance.ApprovedLeave records and reads or changes no employee data. It also registers two
permissions (view_leave_balance, correct_consumed_leave) through the model Meta; they are granted
to NO role or user here.

Database guards (trigger leave_ledger_guard, PostgreSQL), taken inside the ledger-bucket advisory
lock so concurrent postings on one bucket are serialised:
- an entry is never updated or deleted, and the table is never truncated;
- only the six Phase 3 entry types (expiry and carry-forward are Phase 6 and cannot be posted);
- only a balance-generating leave type: leave without pay never has a ledger;
- the bucket is one real leave year of an active or retired leave-year configuration;
- CREDIT comes from the CURRENT verified annual or manual entitlement of the same bucket, with the
  entitlement's own days, effective date, policy version and digest (monthly entitlements are not
  credited until Phase 6);
- CREDIT_REVERSAL reverses one credit in full, once;
- RELEASE and CONSUME refer to a reservation of the same bucket and together never exceed it;
- CONSUME_REVERSAL refers to a consumption of the same bucket and never exceeds it (its reason,
  evidence and an independent verifier are CHECK constraints);
- after every entry reserved, consumed and available are all >= 0 (no borrowing).
Reverse: refused while any ledger entry exists (restore the backup instead); otherwise it drops
exactly these objects.
"""

import django.db.models.deletion
import django.db.models.functions.math
import django.db.models.lookups
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models


ERR = "USING ERRCODE = 'integrity_constraint_violation'"

GUARD = f"""
CREATE FUNCTION leave_ledger_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    credited numeric; reserved numeric; consumed numeric; used numeric;
    parent leave_ledger_entry%ROWTYPE;
    ent leave_entitlement%ROWTYPE;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'leave ledger entries are never updated or deleted' {ERR};
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('leave_ledger:' || NEW.employee_id::text || ':'
        || NEW.leave_type_id::text || ':' || to_char(NEW.year_start, 'YYYY-MM-DD'), 0));
    IF NOT EXISTS (SELECT 1 FROM leave_type lt
                   WHERE lt.id = NEW.leave_type_id AND lt.generates_balance) THEN
        RAISE EXCEPTION 'leave without pay never has a leave ledger' {ERR};
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM leave_year_config y
        WHERE y.id = NEW.leave_year_id AND y.status IN ('ACTIVE', 'RETIRED')
          AND y.year_start_month = EXTRACT(MONTH FROM NEW.year_start)
          AND y.year_start_day = EXTRACT(DAY FROM NEW.year_start)
          AND y.effective_from <= NEW.year_start
          AND (y.effective_to IS NULL OR NEW.year_end <= y.effective_to))
       OR NEW.year_end <> ((NEW.year_start + INTERVAL '1 year')::date - 1) THEN
        RAISE EXCEPTION 'a ledger entry lies in one real leave year of its leave-year configuration' {ERR};
    END IF;
    IF NEW.entry_type = 'CREDIT' THEN
        SELECT * INTO ent FROM leave_entitlement WHERE id = NEW.entitlement_id;
        IF NOT FOUND OR ent.status <> 'VERIFIED' OR ent.kind = 'REVOCATION'
           OR ent.method = 'MONTHLY_ACCRUAL'
           OR ent.employee_id <> NEW.employee_id OR ent.leave_type_id <> NEW.leave_type_id
           OR ent.year_start <> NEW.year_start OR ent.year_end <> NEW.year_end
           OR ent.days <> NEW.days OR ent.effective_from <> NEW.effective_date
           OR ent.policy_version_id IS DISTINCT FROM NEW.policy_version_id
           OR ent.policy_digest <> NEW.policy_digest THEN
            RAISE EXCEPTION 'a credit comes from a verified annual or manual entitlement and states its policy version' {ERR};
        END IF;
        IF EXISTS (SELECT 1 FROM leave_entitlement s
                   WHERE s.supersedes_id = ent.id AND s.status = 'VERIFIED') THEN
            RAISE EXCEPTION 'only the current verified entitlement is credited' {ERR};
        END IF;
    ELSIF NEW.entry_type <> 'RESERVE' THEN
        SELECT * INTO parent FROM leave_ledger_entry WHERE id = NEW.reference_entry_id;
        IF NOT FOUND
           OR parent.entry_type <> (CASE NEW.entry_type WHEN 'CREDIT_REVERSAL' THEN 'CREDIT'
                                    WHEN 'CONSUME_REVERSAL' THEN 'CONSUME' ELSE 'RESERVE' END)
           OR parent.employee_id <> NEW.employee_id OR parent.leave_type_id <> NEW.leave_type_id
           OR parent.year_start <> NEW.year_start THEN
            RAISE EXCEPTION 'an entry refers to its own credit, reservation or consumption in the same bucket' {ERR};
        END IF;
        IF NEW.entry_type = 'CREDIT_REVERSAL' THEN
            IF NEW.days <> parent.days THEN
                RAISE EXCEPTION 'a credit is reversed in full' {ERR};
            END IF;
            IF EXISTS (SELECT 1 FROM leave_ledger_entry c
                       WHERE c.reference_entry_id = parent.id AND c.entry_type = 'CREDIT_REVERSAL') THEN
                RAISE EXCEPTION 'a credit is reversed at most once' {ERR};
            END IF;
        ELSE
            SELECT COALESCE(SUM(c.days), 0) INTO used FROM leave_ledger_entry c
            WHERE c.reference_entry_id = parent.id
              AND c.entry_type IN (CASE NEW.entry_type WHEN 'CONSUME_REVERSAL' THEN 'CONSUME_REVERSAL'
                                   ELSE 'RELEASE' END,
                                   CASE NEW.entry_type WHEN 'CONSUME_REVERSAL' THEN 'CONSUME_REVERSAL'
                                   ELSE 'CONSUME' END);
            IF used + NEW.days > parent.days THEN
                RAISE EXCEPTION 'more than the original reservation or consumption still allows' {ERR};
            END IF;
        END IF;
    END IF;
    SELECT COALESCE(SUM(CASE e.entry_type WHEN 'CREDIT' THEN e.days
                                          WHEN 'CREDIT_REVERSAL' THEN -e.days ELSE 0 END), 0),
           COALESCE(SUM(CASE e.entry_type WHEN 'RESERVE' THEN e.days WHEN 'RELEASE' THEN -e.days
                                          WHEN 'CONSUME' THEN -e.days ELSE 0 END), 0),
           COALESCE(SUM(CASE e.entry_type WHEN 'CONSUME' THEN e.days
                                          WHEN 'CONSUME_REVERSAL' THEN -e.days ELSE 0 END), 0)
      INTO credited, reserved, consumed
      FROM leave_ledger_entry e
     WHERE e.employee_id = NEW.employee_id AND e.leave_type_id = NEW.leave_type_id
       AND e.year_start = NEW.year_start;
    IF NEW.entry_type = 'CREDIT' THEN credited := credited + NEW.days;
    ELSIF NEW.entry_type = 'CREDIT_REVERSAL' THEN credited := credited - NEW.days;
    ELSIF NEW.entry_type = 'RESERVE' THEN reserved := reserved + NEW.days;
    ELSIF NEW.entry_type = 'RELEASE' THEN reserved := reserved - NEW.days;
    ELSIF NEW.entry_type = 'CONSUME' THEN reserved := reserved - NEW.days; consumed := consumed + NEW.days;
    ELSIF NEW.entry_type = 'CONSUME_REVERSAL' THEN consumed := consumed - NEW.days;
    END IF;
    IF reserved < 0 OR consumed < 0 OR credited - reserved - consumed < 0 THEN
        RAISE EXCEPTION 'a leave balance never goes below zero' {ERR};
    END IF;
    RETURN NEW;
END $$;
"""

FORWARD_STATEMENTS = [
    GUARD,
    "CREATE TRIGGER leave_ledger_guard BEFORE INSERT OR UPDATE OR DELETE ON leave_ledger_entry "
    "FOR EACH ROW EXECUTE FUNCTION leave_ledger_guard()",
    "CREATE TRIGGER leave_ledger_entry_no_truncate BEFORE TRUNCATE ON leave_ledger_entry "
    "FOR EACH STATEMENT EXECUTE FUNCTION leave_no_truncate()",
]
REVERSE_STATEMENTS = [
    "DROP TRIGGER leave_ledger_entry_no_truncate ON leave_ledger_entry",
    "DROP TRIGGER leave_ledger_guard ON leave_ledger_entry",
    "DROP FUNCTION leave_ledger_guard()",
]


def nothing(apps, schema_editor):
    """Forward: nothing to do."""


def refuse_reverse_while_entries_exist(apps, schema_editor):
    if apps.get_model("leave", "LeaveLedgerEntry").objects.exists():
        raise RuntimeError(
            "Refusing to reverse leave 0006: ledger entries exist and would be lost. "
            "Restore the backup instead."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("leave", "0005_employee_entitlements"),
        ("org", "0006_employee_date_of_leaving"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="LeaveLedgerEntry",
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
                (
                    "entry_type",
                    models.CharField(
                        choices=[
                            ("CREDIT", "Credit"),
                            ("CREDIT_REVERSAL", "Credit reversal"),
                            ("RESERVE", "Reservation"),
                            ("RELEASE", "Release of a reservation"),
                            ("CONSUME", "Leave taken"),
                            ("CONSUME_REVERSAL", "Correction of leave taken"),
                        ],
                        max_length=16,
                    ),
                ),
                ("days", models.DecimalField(decimal_places=2, max_digits=6)),
                ("effective_date", models.DateField()),
                (
                    "source_type",
                    models.CharField(
                        choices=[
                            ("ENTITLEMENT", "Verified entitlement"),
                            ("LEAVE_REQUEST", "Leave request"),
                            ("ADMIN_CORRECTION", "Admin correction"),
                        ],
                        max_length=16,
                    ),
                ),
                ("source_id", models.PositiveBigIntegerField()),
                ("idempotency_key", models.CharField(max_length=120)),
                (
                    "policy_digest",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                ("reason", models.TextField(blank=True, default="")),
                ("evidence", models.CharField(blank=True, default="", max_length=300)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("entry_digest", models.CharField(max_length=64)),
                (
                    "created_by",
                    models.ForeignKey(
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
                    "entitlement",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="leave.leaveentitlement",
                    ),
                ),
                (
                    "leave_type",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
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
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="leave.leavepolicyversion",
                    ),
                ),
                (
                    "reference_entry",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="children",
                        to="leave.leaveledgerentry",
                    ),
                ),
                (
                    "verified_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "db_table": "leave_ledger_entry",
                "ordering": ["id"],
                "permissions": [
                    (
                        "view_leave_balance",
                        "See employee leave balances and the ledger",
                    ),
                    (
                        "correct_consumed_leave",
                        "Make or verify a correction of consumed leave",
                    ),
                ],
                "default_permissions": (),
                "indexes": [
                    models.Index(
                        fields=["employee", "leave_type", "year_start", "id"],
                        name="leave_led_bucket_idx",
                    )
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(
                            (
                                "entry_type__in",
                                [
                                    "CREDIT",
                                    "CREDIT_REVERSAL",
                                    "RESERVE",
                                    "RELEASE",
                                    "CONSUME",
                                    "CONSUME_REVERSAL",
                                ],
                            )
                        ),
                        name="leave_led_type_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("days__gt", 0),
                            django.db.models.lookups.Exact(
                                django.db.models.functions.math.Mod(
                                    models.F("days"), models.Value(Decimal("0.5"))
                                ),
                                models.Value(Decimal("0")),
                            ),
                        ),
                        name="leave_led_days_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("year_end__gt", models.F("year_start"))),
                        name="leave_led_year_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("effective_date__gte", models.F("year_start")),
                            ("effective_date__lte", models.F("year_end")),
                        ),
                        name="leave_led_effective_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("entry_type__in", ["CREDIT", "RESERVE"]),
                                ("reference_entry__isnull", True),
                            ),
                            models.Q(
                                (
                                    "entry_type__in",
                                    [
                                        "CREDIT_REVERSAL",
                                        "RELEASE",
                                        "CONSUME",
                                        "CONSUME_REVERSAL",
                                    ],
                                ),
                                ("reference_entry__isnull", False),
                            ),
                            _connector="OR",
                        ),
                        name="leave_led_ref_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("entitlement__isnull", False),
                                ("entry_type", "CREDIT"),
                                ("policy_version__isnull", False),
                                models.Q(("policy_digest", ""), _negated=True),
                            ),
                            models.Q(
                                models.Q(("entry_type", "CREDIT"), _negated=True),
                                ("policy_digest", ""),
                                ("policy_version__isnull", True),
                            ),
                            _connector="OR",
                        ),
                        name="leave_led_credit_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("entry_type__in", ["CREDIT", "CREDIT_REVERSAL"]),
                                ("source_type", "ENTITLEMENT"),
                            ),
                            models.Q(
                                ("entry_type__in", ["RESERVE", "RELEASE", "CONSUME"]),
                                ("source_type", "LEAVE_REQUEST"),
                            ),
                            models.Q(
                                ("entry_type", "CONSUME_REVERSAL"),
                                ("source_type", "ADMIN_CORRECTION"),
                            ),
                            _connector="OR",
                        ),
                        name="leave_led_source_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("entry_type", "CONSUME_REVERSAL"),
                                ("verified_by__isnull", False),
                                models.Q(
                                    ("verified_by", models.F("created_by")),
                                    _negated=True,
                                ),
                                models.Q(("reason", ""), _negated=True),
                                models.Q(("evidence", ""), _negated=True),
                            ),
                            models.Q(
                                models.Q(
                                    ("entry_type", "CONSUME_REVERSAL"), _negated=True
                                ),
                                ("verified_by__isnull", True),
                            ),
                            _connector="OR",
                        ),
                        name="leave_led_correction_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("idempotency_key", ""), _negated=True),
                            models.Q(("entry_digest", ""), _negated=True),
                            ("source_id__gt", 0),
                        ),
                        name="leave_led_identity_chk",
                    ),
                    models.UniqueConstraint(
                        fields=("idempotency_key",), name="leave_led_idem_uniq"
                    ),
                    models.UniqueConstraint(
                        condition=models.Q(("entry_type", "CREDIT")),
                        fields=("entitlement",),
                        name="leave_led_one_credit",
                    ),
                    models.UniqueConstraint(
                        condition=models.Q(("entry_type", "CREDIT_REVERSAL")),
                        fields=("reference_entry",),
                        name="leave_led_one_reversal",
                    ),
                ],
            },
        ),
        migrations.RunSQL(FORWARD_STATEMENTS, REVERSE_STATEMENTS),
        # last forward operation = first to run on a reverse: nothing is dropped while data exists
        migrations.RunPython(nothing, refuse_reverse_while_entries_exist),
    ]
