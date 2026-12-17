"""Package 4: quarterly Portfolio Review Completion (report only).

Creates the quarter-start assignment snapshot, its clients and the append-only completion result,
then the database rules that make them immutable:

  prkra_snapshot_guard / prkra_snapshot_client_guard / prkra_result_guard
      INSERT only. A snapshot is written once, for a calendar quarter from Q4 2026, never for a
      quarter that has not started; only quarters from Q1 2027 are official; its clients are
      inserted in the SAME transaction (txid) and at COMMIT their count and sha256 digest must equal
      the snapshot's (prkra_snapshot_complete, a deferred constraint trigger). A result belongs to a
      CLOSED quarter, repeats its snapshot's RM / quarter / denominator, counts only snapshot clients
      (each once), and a correction supersedes the previous result of the same snapshot with a reason.
  prkra_no_truncate: none of the three tables is ever truncated.

Forward creates tables, functions and triggers only (no data is read or changed). Reverse is refused
while ANY snapshot, snapshot client or result exists (restore a backup instead)."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

ERR = "USING ERRCODE = 'integrity_constraint_violation'"

SNAPSHOT_GUARD = f"""
CREATE FUNCTION prkra_snapshot_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'quarter assignment snapshots are immutable' {ERR};
    END IF;
    IF EXTRACT(day FROM NEW.quarter_start) <> 1
       OR EXTRACT(month FROM NEW.quarter_start) NOT IN (1, 4, 7, 10) THEN
        RAISE EXCEPTION 'a snapshot belongs to a calendar quarter' {ERR};
    END IF;
    IF NEW.quarter_start < DATE '2026-10-01' THEN
        RAISE EXCEPTION 'no snapshot is built for a quarter before Q4 2026 (history is never invented)' {ERR};
    END IF;
    IF NEW.is_official <> (NEW.quarter_start >= DATE '2027-01-01') THEN
        RAISE EXCEPTION 'only quarters from Q1 2027 are official' {ERR};
    END IF;
    IF NEW.taken_at < (NEW.quarter_start::timestamp AT TIME ZONE 'Asia/Kolkata') THEN
        RAISE EXCEPTION 'a snapshot is never taken before its quarter starts' {ERR};
    END IF;
    IF jsonb_typeof(NEW.unresolved) IS DISTINCT FROM 'array'
       OR (NEW.assignment_data_status = 'COMPLETE') <> (jsonb_array_length(NEW.unresolved) = 0) THEN
        RAISE EXCEPTION 'a snapshot is UNRESOLVED exactly when it lists unproven clients' {ERR};
    END IF;
    NEW.txid := txid_current();
    RETURN NEW;
END $$;
"""

SNAPSHOT_COMPLETE = f"""
CREATE FUNCTION prkra_snapshot_complete() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    n integer;
    d text;
BEGIN
    SELECT count(*),
           encode(sha256(convert_to(coalesce(string_agg(client_id::text, ',' ORDER BY client_id), ''), 'UTF8')), 'hex')
      INTO n, d
      FROM prkra_snapshot_client WHERE snapshot_id = NEW.id;
    IF n <> NEW.client_count OR d <> NEW.digest THEN
        RAISE EXCEPTION 'a snapshot holds exactly the clients its count and digest describe' {ERR};
    END IF;
    RETURN NULL;
END $$;
"""

CLIENT_GUARD = f"""
CREATE FUNCTION prkra_snapshot_client_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    s prkra_snapshot%ROWTYPE;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'quarter snapshot clients are immutable' {ERR};
    END IF;
    SELECT * INTO s FROM prkra_snapshot WHERE id = NEW.snapshot_id;
    IF s.id IS NULL OR s.txid <> txid_current() THEN
        RAISE EXCEPTION 'snapshot clients are recorded with their snapshot, in the same transaction' {ERR};
    END IF;
    IF NEW.quarter_start <> s.quarter_start THEN
        RAISE EXCEPTION 'a snapshot client carries its snapshot quarter' {ERR};
    END IF;
    RETURN NEW;
END $$;
"""

RESULT_GUARD = f"""
CREATE FUNCTION prkra_result_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    s prkra_snapshot%ROWTYPE;
    prev prkra_result%ROWTYPE;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'quarterly completion results are append-only' {ERR};
    END IF;
    SELECT * INTO s FROM prkra_snapshot WHERE id = NEW.snapshot_id;
    IF s.id IS NULL THEN
        RAISE EXCEPTION 'a result belongs to a snapshot' {ERR};
    END IF;
    IF NEW.quarter_start <> s.quarter_start OR NEW.rm_id <> s.rm_id
       OR NEW.assignment_data_status <> s.assignment_data_status
       OR NEW.is_official <> (s.is_official AND s.assignment_data_status = 'COMPLETE') THEN
        RAISE EXCEPTION 'a result repeats the quarter, RM and status of its snapshot' {ERR};
    END IF;
    IF NEW.denominator <> s.client_count THEN
        RAISE EXCEPTION 'the denominator is the frozen snapshot client count' {ERR};
    END IF;
    IF NEW.computed_at < (((s.quarter_start + INTERVAL '3 months')::timestamp) AT TIME ZONE 'Asia/Kolkata') THEN
        RAISE EXCEPTION 'a result is stored only for a closed quarter' {ERR};
    END IF;
    IF jsonb_typeof(NEW.counted_client_ids) IS DISTINCT FROM 'array'
       OR jsonb_array_length(NEW.counted_client_ids) <> NEW.numerator
       OR (SELECT count(DISTINCT e) FROM jsonb_array_elements_text(NEW.counted_client_ids) e) <> NEW.numerator
       OR EXISTS (SELECT 1 FROM jsonb_array_elements_text(NEW.counted_client_ids) e
                   WHERE NOT EXISTS (SELECT 1 FROM prkra_snapshot_client c
                                      WHERE c.snapshot_id = NEW.snapshot_id AND c.client_id = e::bigint)) THEN
        RAISE EXCEPTION 'a result counts each client of its snapshot at most once' {ERR};
    END IF;
    IF NEW.sequence > 1 THEN
        SELECT * INTO prev FROM prkra_result WHERE id = NEW.supersedes_id;
        IF prev.id IS NULL OR prev.snapshot_id <> NEW.snapshot_id OR prev.sequence <> NEW.sequence - 1 THEN
            RAISE EXCEPTION 'a correction supersedes the previous result of the same snapshot' {ERR};
        END IF;
    END IF;
    RETURN NEW;
END $$;
"""

NO_TRUNCATE = f"""
CREATE FUNCTION prkra_no_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'quarterly portfolio review tables are never truncated' {ERR};
END $$;
"""

STATEMENTS = [
    SNAPSHOT_GUARD,
    SNAPSHOT_COMPLETE,
    CLIENT_GUARD,
    RESULT_GUARD,
    NO_TRUNCATE,
    "CREATE TRIGGER prkra_snapshot_guard BEFORE INSERT OR UPDATE OR DELETE ON prkra_snapshot "
    "FOR EACH ROW EXECUTE FUNCTION prkra_snapshot_guard()",
    "CREATE CONSTRAINT TRIGGER prkra_snapshot_complete AFTER INSERT ON prkra_snapshot "
    "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION prkra_snapshot_complete()",
    "CREATE TRIGGER prkra_snapshot_client_guard BEFORE INSERT OR UPDATE OR DELETE ON prkra_snapshot_client "
    "FOR EACH ROW EXECUTE FUNCTION prkra_snapshot_client_guard()",
    "CREATE TRIGGER prkra_result_guard BEFORE INSERT OR UPDATE OR DELETE ON prkra_result "
    "FOR EACH ROW EXECUTE FUNCTION prkra_result_guard()",
    "CREATE TRIGGER prkra_snapshot_no_truncate BEFORE TRUNCATE ON prkra_snapshot "
    "FOR EACH STATEMENT EXECUTE FUNCTION prkra_no_truncate()",
    "CREATE TRIGGER prkra_snapshot_client_no_truncate BEFORE TRUNCATE ON prkra_snapshot_client "
    "FOR EACH STATEMENT EXECUTE FUNCTION prkra_no_truncate()",
    "CREATE TRIGGER prkra_result_no_truncate BEFORE TRUNCATE ON prkra_result "
    "FOR EACH STATEMENT EXECUTE FUNCTION prkra_no_truncate()",
]
FORWARD = "\n\n".join(STATEMENTS)
REVERSE_STATEMENTS = [
    "DROP TRIGGER prkra_result_no_truncate ON prkra_result",
    "DROP TRIGGER prkra_snapshot_client_no_truncate ON prkra_snapshot_client",
    "DROP TRIGGER prkra_snapshot_no_truncate ON prkra_snapshot",
    "DROP TRIGGER prkra_result_guard ON prkra_result",
    "DROP TRIGGER prkra_snapshot_client_guard ON prkra_snapshot_client",
    "DROP TRIGGER prkra_snapshot_complete ON prkra_snapshot",
    "DROP TRIGGER prkra_snapshot_guard ON prkra_snapshot",
    "DROP FUNCTION prkra_no_truncate()",
    "DROP FUNCTION prkra_result_guard()",
    "DROP FUNCTION prkra_snapshot_client_guard()",
    "DROP FUNCTION prkra_snapshot_complete()",
    "DROP FUNCTION prkra_snapshot_guard()",
]


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while any snapshot, snapshot client or result exists."""
    count = sum(
        apps.get_model("portfolio_review_kra", name).objects.order_by().count()
        for name in ("QuarterAssignmentSnapshot", "QuarterAssignmentSnapshotClient", "QuarterCompletionResult")
    )
    if count:
        raise RuntimeError(
            f"portfolio_review_kra 0001 cannot be reversed: {count} snapshot / result row(s) exist. "
            "Nothing was changed. Restore a backup instead."
        )


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ("clients", "0008_one_terminal_decision_per_review"),
        ("org", "0006_employee_date_of_leaving"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="QuarterAssignmentSnapshot",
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
                ("quarter_start", models.DateField()),
                (
                    "source",
                    models.CharField(
                        choices=[
                            (
                                "SCHEDULED",
                                "Taken by the scheduled job at the start of the quarter",
                            ),
                            (
                                "RECONSTRUCTED",
                                "Reconstructed later from the recorded history",
                            ),
                        ],
                        max_length=14,
                    ),
                ),
                (
                    "assignment_data_status",
                    models.CharField(
                        choices=[
                            ("COMPLETE", "Complete"),
                            (
                                "UNRESOLVED",
                                "Historical assignment evidence is incomplete",
                            ),
                        ],
                        default="COMPLETE",
                        max_length=10,
                    ),
                ),
                ("is_official", models.BooleanField()),
                ("taken_at", models.DateTimeField()),
                ("client_count", models.PositiveIntegerField()),
                ("digest", models.CharField(max_length=64)),
                ("unresolved", models.JSONField(default=list)),
                ("evidence", models.JSONField(default=dict)),
                ("txid", models.BigIntegerField(default=0, editable=False)),
                (
                    "rm",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="org.employee",
                    ),
                ),
            ],
            options={
                "db_table": "prkra_snapshot",
                "ordering": ["-quarter_start", "rm_id"],
                "default_permissions": (),
            },
        ),
        migrations.CreateModel(
            name="QuarterAssignmentSnapshotClient",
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
                ("quarter_start", models.DateField()),
                (
                    "active_basis",
                    models.CharField(
                        choices=[
                            (
                                "LAST_EVENT_BEFORE",
                                "Latest (de)activation event before the quarter start",
                            ),
                            (
                                "FIRST_EVENT_AFTER",
                                "First (de)activation event after the quarter start",
                            ),
                            (
                                "NEVER_DEACTIVATED",
                                "No (de)activation event ever; active today",
                            ),
                        ],
                        max_length=20,
                    ),
                ),
                ("active_event_id", models.BigIntegerField(blank=True, null=True)),
                (
                    "assignment",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="clients.clientassignment",
                    ),
                ),
                (
                    "client",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="clients.client",
                    ),
                ),
                (
                    "snapshot",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="clients",
                        to="portfolio_review_kra.quarterassignmentsnapshot",
                    ),
                ),
            ],
            options={
                "db_table": "prkra_snapshot_client",
                "ordering": ["snapshot_id", "client_id"],
                "default_permissions": (),
            },
        ),
        migrations.CreateModel(
            name="QuarterCompletionResult",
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
                ("quarter_start", models.DateField()),
                ("sequence", models.PositiveIntegerField(default=1)),
                (
                    "basis",
                    models.CharField(
                        choices=[
                            ("CLOSE", "Stored when the quarter closed"),
                            (
                                "CORRECTION",
                                "A correction that supersedes an earlier result",
                            ),
                        ],
                        max_length=10,
                    ),
                ),
                ("reason", models.TextField(blank=True, default="")),
                ("numerator", models.PositiveIntegerField()),
                ("denominator", models.PositiveIntegerField()),
                (
                    "percentage",
                    models.DecimalField(
                        blank=True, decimal_places=4, max_digits=7, null=True
                    ),
                ),
                ("na_reason", models.CharField(blank=True, default="", max_length=40)),
                ("counted_client_ids", models.JSONField(default=list)),
                ("evidence", models.JSONField(default=dict)),
                ("is_official", models.BooleanField()),
                (
                    "assignment_data_status",
                    models.CharField(
                        choices=[
                            ("COMPLETE", "Complete"),
                            (
                                "UNRESOLVED",
                                "Historical assignment evidence is incomplete",
                            ),
                        ],
                        max_length=10,
                    ),
                ),
                ("computed_at", models.DateTimeField()),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "rm",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="org.employee",
                    ),
                ),
                (
                    "snapshot",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="results",
                        to="portfolio_review_kra.quarterassignmentsnapshot",
                    ),
                ),
                (
                    "supersedes",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="superseded_by",
                        to="portfolio_review_kra.quartercompletionresult",
                    ),
                ),
            ],
            options={
                "db_table": "prkra_result",
                "ordering": ["-quarter_start", "rm_id", "-sequence"],
                "default_permissions": (),
            },
        ),
        migrations.AddConstraint(
            model_name="quarterassignmentsnapshot",
            constraint=models.UniqueConstraint(
                fields=("quarter_start", "rm"), name="prkra_snapshot_one_per_rm"
            ),
        ),
        migrations.AddConstraint(
            model_name="quarterassignmentsnapshot",
            constraint=models.CheckConstraint(
                condition=models.Q(("source__in", ["SCHEDULED", "RECONSTRUCTED"])),
                name="prkra_snapshot_source_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="quarterassignmentsnapshot",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("assignment_data_status__in", ["COMPLETE", "UNRESOLVED"])
                ),
                name="prkra_snapshot_status_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="quarterassignmentsnapshotclient",
            constraint=models.UniqueConstraint(
                fields=("quarter_start", "client"),
                name="prkra_client_one_rm_per_quarter",
            ),
        ),
        migrations.AddConstraint(
            model_name="quartercompletionresult",
            constraint=models.UniqueConstraint(
                fields=("snapshot", "sequence"), name="prkra_result_sequence_uniq"
            ),
        ),
        migrations.AddConstraint(
            model_name="quartercompletionresult",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("denominator", 0),
                        ("na_reason", "NO_ELIGIBLE_CLIENTS"),
                        ("numerator", 0),
                        ("percentage__isnull", True),
                    ),
                    models.Q(
                        ("denominator__gt", 0),
                        ("na_reason", ""),
                        ("numerator__lte", models.F("denominator")),
                        ("percentage__isnull", False),
                    ),
                    _connector="OR",
                ),
                name="prkra_result_shape_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="quartercompletionresult",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("basis", "CLOSE"),
                        ("reason", ""),
                        ("sequence", 1),
                        ("supersedes__isnull", True),
                    ),
                    models.Q(
                        ("basis", "CORRECTION"),
                        ("sequence__gt", 1),
                        ("supersedes__isnull", False),
                        models.Q(("reason", ""), _negated=True),
                    ),
                    _connector="OR",
                ),
                name="prkra_result_correction_chk",
            ),
        ),
        migrations.RunSQL(STATEMENTS, REVERSE_STATEMENTS),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
