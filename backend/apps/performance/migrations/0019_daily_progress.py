"""Daily Progress (Nov 2026): two NEW tables and one guard; nothing existing is changed.

- performance_daily_progress_remark: the employee's own remark on one KPI line of one business
  date, unique per (employee, date, KPI), audited on every save by the service.
- performance_daily_progress_record: the day-close snapshot per (employee, date, revision):
  calculation inputs, results and a digest. APPEND-ONLY, enforced by the database:
  a BEFORE UPDATE OR DELETE trigger refuses every change, and a BEFORE INSERT check requires a
  correction revision to supersede the previous revision of the same employee and date.
  A BEFORE TRUNCATE statement trigger refuses TRUNCATE as well, like the other
  append-only tables (the test conftest disables it for the session, as for them).

Reverse: drops the trigger and function, then both tables (their rows are lost; tasks, targets,
monthly KRA records and leave are untouched).
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

NO_TRUNCATE = """
CREATE FUNCTION performance_daily_progress_record_no_truncate() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'performance_daily_progress_record is never truncated'
        USING ERRCODE = 'integrity_constraint_violation';
END $$
"""

GUARD = """
CREATE FUNCTION performance_daily_progress_record_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    prior record;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'daily progress snapshots are append-only (no update, no delete)'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.supersedes_id IS NOT NULL THEN
        SELECT employee_id, business_date, revision INTO prior
          FROM performance_daily_progress_record WHERE id = NEW.supersedes_id;
        IF NOT FOUND OR prior.employee_id <> NEW.employee_id
           OR prior.business_date <> NEW.business_date OR prior.revision <> NEW.revision - 1 THEN
            RAISE EXCEPTION 'a correction must supersede the previous revision of the same day'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$
"""


class Migration(migrations.Migration):
    dependencies = [
        ("org", "0006_employee_date_of_leaving"),
        ("performance", "0018_target_override_end_request_guards"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="DailyProgressRecord",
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
                ("business_date", models.DateField()),
                ("revision", models.PositiveSmallIntegerField(default=1)),
                ("correction_reason", models.TextField(blank=True, default="")),
                ("formula_version", models.CharField(max_length=32)),
                ("inputs", models.JSONField(default=dict)),
                ("results", models.JSONField(default=dict)),
                ("digest", models.CharField(max_length=64)),
                ("captured_at", models.DateTimeField(auto_now_add=True)),
                (
                    "captured_by",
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
                    "plan_version",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="performance.kpiweightversion",
                    ),
                ),
                (
                    "supersedes",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="performance.dailyprogressrecord",
                    ),
                ),
            ],
            options={
                "db_table": "performance_daily_progress_record",
                "ordering": ["business_date", "employee_id", "revision"],
                "default_permissions": (),
                "constraints": [
                    models.UniqueConstraint(
                        fields=("employee", "business_date", "revision"),
                        name="performance_daily_record_one_revision",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("revision", 1), ("supersedes__isnull", True)),
                            models.Q(
                                ("revision__gt", 1),
                                ("supersedes__isnull", False),
                                models.Q(("correction_reason", ""), _negated=True),
                            ),
                            _connector="OR",
                        ),
                        name="performance_daily_record_revision_chain",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="DailyProgressRemark",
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
                ("business_date", models.DateField()),
                ("remark", models.TextField()),
                ("version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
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
                    "kpi",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="performance.kpi",
                    ),
                ),
            ],
            options={
                "db_table": "performance_daily_progress_remark",
                "ordering": ["business_date", "kpi_id", "id"],
                "default_permissions": (),
                "constraints": [
                    models.UniqueConstraint(
                        fields=("employee", "business_date", "kpi"),
                        name="performance_one_daily_remark_per_kpi",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("remark", ""), _negated=True),
                        name="performance_daily_remark_not_blank",
                    ),
                ],
            },
        ),
        migrations.RunSQL(
            sql=[
                GUARD,
                "CREATE TRIGGER performance_daily_progress_record_guard "
                "BEFORE INSERT OR UPDATE OR DELETE ON performance_daily_progress_record "
                "FOR EACH ROW EXECUTE FUNCTION performance_daily_progress_record_guard()",
                NO_TRUNCATE,
                "CREATE TRIGGER performance_daily_progress_record_no_truncate "
                "BEFORE TRUNCATE ON performance_daily_progress_record "
                "FOR EACH STATEMENT "
                "EXECUTE FUNCTION performance_daily_progress_record_no_truncate()",
            ],
            reverse_sql=[
                "DROP TRIGGER performance_daily_progress_record_no_truncate "
                "ON performance_daily_progress_record",
                "DROP FUNCTION performance_daily_progress_record_no_truncate()",
                "DROP TRIGGER performance_daily_progress_record_guard "
                "ON performance_daily_progress_record",
                "DROP FUNCTION performance_daily_progress_record_guard()",
            ],
        ),
    ]
