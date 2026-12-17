"""Append-only guards, no-delete guards, and the additive rows H10 needs: matrix v1 (0.25 / 0.25 / 0.25,
effective from the earliest date so every requirement has a version) and the HR_H10 KPI master row.
Nothing existing is modified."""

from datetime import date
from decimal import Decimal

from django.db import migrations

APPEND_ONLY = ("hr_hiring_stage", "hr_hiring_evidence", "hr_hiring_closure", "hr_hiring_event",
               "hr_hiring_overdue_reason", "hr_hiring_overdue_review_log", "hr_hiring_matrix_version")
NO_DELETE = ("hr_hiring_requirement", "hr_hiring_hold", "hr_hiring_overdue_review")

FORWARD = """
CREATE OR REPLACE FUNCTION hr_hiring_block_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;
CREATE OR REPLACE FUNCTION hr_hiring_block_delete() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% rows cannot be deleted', TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;
""" + "".join(
    f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} FOR EACH ROW EXECUTE FUNCTION hr_hiring_block_mutation();\n"
    for t in APPEND_ONLY
) + "".join(
    f"CREATE TRIGGER {t}_no_delete BEFORE DELETE ON {t} FOR EACH ROW EXECUTE FUNCTION hr_hiring_block_delete();\n"
    for t in NO_DELETE
)

REVERSE = "".join(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t};\n" for t in APPEND_ONLY) + "".join(
    f"DROP TRIGGER IF EXISTS {t}_no_delete ON {t};\n" for t in NO_DELETE
) + "DROP FUNCTION IF EXISTS hr_hiring_block_mutation();\nDROP FUNCTION IF EXISTS hr_hiring_block_delete();\n"


def seed(apps, schema_editor):
    Matrix = apps.get_model("hr_hiring", "MatrixVersion")
    Matrix.objects.get_or_create(
        version=1,
        defaults=dict(jd_weight=Decimal("0.250"), interview_weight=Decimal("0.250"), close_weight=Decimal("0.250"),
                      effective_from=date(2000, 1, 1), note="Initial H10 matrix (Prepare JD, Conduct Interview, Close Position)."),
    )
    KPI = apps.get_model("performance", "KPI")
    KPI.objects.get_or_create(
        code="HR_H10",
        defaults=dict(name="H10 Hiring & Recruitment", description="HR hiring requirements: stage credit earned with evidence (weight 0.75).",
                      score_source="SYSTEM", is_active=True, unit="PERCENT", direction="HIGHER", category="HR_KRA",
                      evidence_source="HR Hiring module", metric_code="HR_H10", kra_only=True),
    )


def unseed(apps, schema_editor):
    # Matrix rows are append-only by trigger (dropped first by the REVERSE SQL); only the KPI row
    # can be removed, and only when no plan line uses it.
    KPI = apps.get_model("performance", "KPI")
    kpi = KPI.objects.filter(code="HR_H10").first()
    if kpi is not None and not kpi.weights.exists():
        kpi.delete()


class Migration(migrations.Migration):
    dependencies = [("hr_hiring", "0001_initial"), ("performance", "0021_component_targets_and_component_triggers")]
    operations = [
        migrations.RunSQL(FORWARD, REVERSE),
        migrations.RunPython(seed, unseed),
    ]
