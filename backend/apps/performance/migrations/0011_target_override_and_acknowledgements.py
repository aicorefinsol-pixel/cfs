"""Coordinated KRA / RM metrics implementation (approved 23 Oct 2026).

- performance_target_override (item G): one employee's own target for one KPI over a period.
  Never deleted; the only allowed change is ENDING it (effective_to moved earlier, with
  ended_by / ended_at), enforced by a database trigger, so the history is auditable.
- performance_month_acknowledgement (item M): the employee's acknowledgement of ONE
  finalization round of a KRA month (round = reopen_count). Append-only (trigger). Existing
  acknowledgements stay in performance_monthly.employee_acknowledged_at, untouched.

Additive only: no existing row is changed. Reverse: drops the two tables, triggers and functions.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

TARGET_OVERRIDE_GUARD = """
CREATE FUNCTION performance_target_override_guard() RETURNS trigger LANGUAGE plpgsql AS $$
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
CREATE TRIGGER performance_target_override_guard BEFORE UPDATE OR DELETE
    ON performance_target_override FOR EACH ROW
    EXECUTE FUNCTION performance_target_override_guard();
"""
TARGET_OVERRIDE_GUARD_REVERSE = """
DROP TRIGGER performance_target_override_guard ON performance_target_override;
DROP FUNCTION performance_target_override_guard();
"""
ACK_APPEND_ONLY = """
CREATE FUNCTION performance_month_ack_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'performance_month_acknowledgement rows are append-only'
        USING ERRCODE = 'integrity_constraint_violation';
END $$;
CREATE TRIGGER performance_month_ack_append_only BEFORE UPDATE OR DELETE
    ON performance_month_acknowledgement FOR EACH ROW
    EXECUTE FUNCTION performance_month_ack_append_only();
"""
ACK_APPEND_ONLY_REVERSE = """
DROP TRIGGER performance_month_ack_append_only ON performance_month_acknowledgement;
DROP FUNCTION performance_month_ack_append_only();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("org", "0006_employee_date_of_leaving"),
        ("performance", "0010_integrity_guards"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="EmployeeTargetOverride",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False,
                                           verbose_name="ID")),
                ("target_value", models.DecimalField(decimal_places=4, max_digits=18)),
                ("effective_from", models.DateField()),
                ("effective_to", models.DateField(blank=True, null=True)),
                ("reason", models.TextField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("ended_at", models.DateTimeField(blank=True, null=True)),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                 related_name="+", to=settings.AUTH_USER_MODEL)),
                ("employee", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                               related_name="target_overrides",
                                               to="org.employee")),
                ("ended_by", models.ForeignKey(blank=True, null=True,
                                               on_delete=django.db.models.deletion.PROTECT,
                                               related_name="+", to=settings.AUTH_USER_MODEL)),
                ("kpi", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                          related_name="+", to="performance.kpi")),
            ],
            options={
                "db_table": "performance_target_override",
                "ordering": ["employee_id", "kpi_id", "effective_from", "id"],
                "default_permissions": (),
                "constraints": [
                    models.UniqueConstraint(condition=models.Q(("effective_to__isnull", True)),
                                            fields=("employee", "kpi"),
                                            name="performance_one_open_target_override"),
                    models.CheckConstraint(
                        condition=models.Q(("effective_to__isnull", True),
                                           ("effective_to__gte", models.F("effective_from")),
                                           _connector="OR"),
                        name="performance_target_override_period_valid"),
                    models.CheckConstraint(condition=models.Q(("target_value__gte", 0)),
                                           name="performance_target_override_value_chk"),
                    models.CheckConstraint(condition=models.Q(("reason", ""), _negated=True),
                                           name="performance_target_override_reason_chk"),
                ],
            },
        ),
        migrations.CreateModel(
            name="MonthAcknowledgement",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False,
                                           verbose_name="ID")),
                ("finalization_round", models.PositiveIntegerField()),
                ("acknowledged_at", models.DateTimeField()),
                ("final_total", models.DecimalField(blank=True, decimal_places=6, max_digits=12,
                                                    null=True)),
                ("band_name", models.CharField(blank=True, default="", max_length=60)),
                ("acknowledged_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                      related_name="+",
                                                      to=settings.AUTH_USER_MODEL)),
                ("monthly_performance", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name="acknowledgements",
                    to="performance.monthlyperformance")),
            ],
            options={
                "db_table": "performance_month_acknowledgement",
                "ordering": ["monthly_performance_id", "finalization_round", "id"],
                "default_permissions": (),
                "constraints": [
                    models.UniqueConstraint(fields=("monthly_performance", "finalization_round"),
                                            name="performance_one_ack_per_round"),
                ],
            },
        ),
        migrations.RunSQL(TARGET_OVERRIDE_GUARD, TARGET_OVERRIDE_GUARD_REVERSE),
        migrations.RunSQL(ACK_APPEND_ONLY, ACK_APPEND_ONLY_REVERSE),
    ]
