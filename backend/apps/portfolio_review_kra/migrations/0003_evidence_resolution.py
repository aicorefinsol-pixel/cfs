"""Package 4 final hardening: an Admin's append-only resolution of an unresolved client.

One unresolved client blocks the official status of EVERY snapshot of its quarter (the unresolved list is
quarter-wide, because no RM may be blamed for it). The frozen snapshots never change, so the way out is a
separate append-only finding: `prkra_resolution` records that, after checking the records, the client was
NOT an eligible client of any RM at the quarter start (so it is rightly in nobody's denominator). When
every unresolved client of a quarter has one, the quarter's evidence is complete and a correction result
(`completion.supersede_result`) may carry `is_official`.

  prkra_resolution_guard   INSERT only; only a client listed as unresolved for that quarter; not before the
                           quarter starts; the table is never truncated (prkra_no_truncate).
  prkra_result_guard       replaced: a result's `is_official` must equal (snapshot official AND the
                           snapshot is COMPLETE or every unresolved client of its quarter is resolved).

Reverse is refused while ANY snapshot, snapshot client, result or resolution exists (restore a backup)."""

import importlib

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

ERR = "USING ERRCODE = 'integrity_constraint_violation'"

RESOLUTION_GUARD = f"""
CREATE FUNCTION prkra_resolution_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'evidence resolutions are append-only' {ERR};
    END IF;
    IF btrim(NEW.reason) = '' THEN
        RAISE EXCEPTION 'a resolution needs its reason' {ERR};
    END IF;
    IF NEW.resolved_at < (NEW.quarter_start::timestamp AT TIME ZONE 'Asia/Kolkata') THEN
        RAISE EXCEPTION 'a resolution is never recorded before its quarter starts' {ERR};
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM prkra_snapshot s, jsonb_array_elements(s.unresolved) u
         WHERE s.quarter_start = NEW.quarter_start AND (u->>'client_id')::bigint = NEW.client_id
    ) THEN
        RAISE EXCEPTION 'only a client listed as unresolved for that quarter can be resolved' {ERR};
    END IF;
    RETURN NEW;
END $$;
"""

RESULT_GUARD = f"""
CREATE OR REPLACE FUNCTION prkra_result_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    s prkra_snapshot%ROWTYPE;
    prev prkra_result%ROWTYPE;
    v_evidence_ok boolean;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'quarterly completion results are append-only' {ERR};
    END IF;
    SELECT * INTO s FROM prkra_snapshot WHERE id = NEW.snapshot_id;
    IF s.id IS NULL THEN
        RAISE EXCEPTION 'a result belongs to a snapshot' {ERR};
    END IF;
    v_evidence_ok := s.assignment_data_status = 'COMPLETE' OR NOT EXISTS (
        SELECT 1 FROM jsonb_array_elements(s.unresolved) u
         WHERE NOT EXISTS (SELECT 1 FROM prkra_resolution r
                            WHERE r.quarter_start = s.quarter_start
                              AND r.client_id = (u->>'client_id')::bigint)
    );
    IF NEW.quarter_start <> s.quarter_start OR NEW.rm_id <> s.rm_id
       OR NEW.assignment_data_status <> s.assignment_data_status
       OR NEW.is_official <> (s.is_official AND v_evidence_ok) THEN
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

STATEMENTS = [
    RESOLUTION_GUARD,
    RESULT_GUARD,
    "CREATE TRIGGER prkra_resolution_guard BEFORE INSERT OR UPDATE OR DELETE ON prkra_resolution "
    "FOR EACH ROW EXECUTE FUNCTION prkra_resolution_guard()",
    "CREATE TRIGGER prkra_resolution_no_truncate BEFORE TRUNCATE ON prkra_resolution "
    "FOR EACH STATEMENT EXECUTE FUNCTION prkra_no_truncate()",
]
FORWARD = "\n\n".join(STATEMENTS)


def reverse_statements():
    """Reverse: the 0001 result guard is put back (the reversal is refused while any data exists)."""
    first = importlib.import_module("apps.portfolio_review_kra.migrations.0001_quarterly_review_completion")
    return [
        "DROP TRIGGER prkra_resolution_no_truncate ON prkra_resolution",
        "DROP TRIGGER prkra_resolution_guard ON prkra_resolution",
        first.RESULT_GUARD.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1),
        "DROP FUNCTION prkra_resolution_guard()",
    ]


def refuse_reverse_with_data(apps, schema_editor):
    count = sum(
        apps.get_model("portfolio_review_kra", name).objects.order_by().count()
        for name in (
            "QuarterAssignmentSnapshot",
            "QuarterAssignmentSnapshotClient",
            "QuarterCompletionResult",
            "QuarterEvidenceResolution",
        )
    )
    if count:
        raise RuntimeError(
            f"portfolio_review_kra 0003 cannot be reversed: {count} snapshot / result / resolution row(s) "
            "exist. Nothing was changed. Restore a backup instead."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("clients", "0008_one_terminal_decision_per_review"),
        ("portfolio_review_kra", "0002_result_percentage_integrity"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="QuarterEvidenceResolution",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("quarter_start", models.DateField()),
                (
                    "resolution",
                    models.CharField(
                        choices=[
                            (
                                "NOT_ELIGIBLE_AT_QUARTER_START",
                                "Verified: not an eligible client of any RM at the quarter start",
                            )
                        ],
                        max_length=30,
                    ),
                ),
                ("reason", models.TextField()),
                ("resolved_at", models.DateTimeField()),
                (
                    "client",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="clients.client",
                    ),
                ),
                (
                    "resolved_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "db_table": "prkra_resolution",
                "ordering": ["-quarter_start", "client_id"],
                "default_permissions": (),
            },
        ),
        migrations.AddConstraint(
            model_name="quarterevidenceresolution",
            constraint=models.UniqueConstraint(
                fields=("quarter_start", "client"), name="prkra_resolution_one_per_client"
            ),
        ),
        migrations.AddConstraint(
            model_name="quarterevidenceresolution",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("resolution", "NOT_ELIGIBLE_AT_QUARTER_START"),
                    models.Q(("reason", ""), _negated=True),
                ),
                name="prkra_resolution_shape_chk",
            ),
        ),
        migrations.RunSQL(STATEMENTS, reverse_statements()),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
