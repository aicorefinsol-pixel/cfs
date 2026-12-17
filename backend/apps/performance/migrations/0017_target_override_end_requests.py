"""Release A: target-override end requests and plan-version binding (schema only).

- New table performance_target_override_end_request: ending an APPROVED target override becomes a
  request that a separate approver decides (PROPOSED -> APPROVED / REJECTED, or WITHDRAWN by its
  requester). CHECK constraints tie each status to its decision / withdrawal metadata, the reason,
  decision note and withdrawal reason are never blank, and a partial unique index allows ONE
  pending request per override. The lifecycle itself is guarded by the triggers in 0018.
- performance_target_override gains plan_version (nullable FK) and bound_target_basis (default "")
  plus a CHECK that the two are set together. Every existing override stays unbound: nothing is
  backfilled and no row is changed.

No data migration, no trigger and no permission here. Reverse drops the new table, the two columns
and the new constraint only.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("org", "0006_employee_date_of_leaving"),
        ("performance", "0016_plan_config_trigger_guards"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="TargetOverrideEndRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False,
                                           verbose_name="ID")),
                ("last_day", models.DateField()),
                ("reason", models.TextField()),
                ("requested_at", models.DateTimeField(auto_now_add=True)),
                ("status", models.CharField(
                    choices=[("PROPOSED", "Proposed (awaiting a separate approver)"),
                             ("APPROVED", "Approved (the override has ended)"),
                             ("REJECTED", "Rejected (the override continues)"),
                             ("WITHDRAWN", "Withdrawn by the requester")],
                    default="PROPOSED", max_length=10)),
                ("decided_at", models.DateTimeField(blank=True, null=True)),
                ("decision_note", models.TextField(blank=True, default="")),
                ("withdrawn_at", models.DateTimeField(blank=True, null=True)),
                ("withdrawal_reason", models.TextField(blank=True, default="")),
            ],
            options={
                "db_table": "performance_target_override_end_request",
                "ordering": ["-id"],
                "default_permissions": (),
            },
        ),
        migrations.AddField(
            model_name="employeetargetoverride",
            name="bound_target_basis",
            field=models.CharField(blank=True, default="", max_length=16),
        ),
        migrations.AddField(
            model_name="employeetargetoverride",
            name="plan_version",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="+", to="performance.kpiweightversion"),
        ),
        migrations.AddConstraint(
            model_name="employeetargetoverride",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("bound_target_basis", ""), ("plan_version__isnull", True)),
                    models.Q(("plan_version__isnull", False),
                             models.Q(("bound_target_basis", ""), _negated=True)),
                    _connector="OR"),
                name="performance_target_override_binding_chk"),
        ),
        migrations.AddField(
            model_name="targetoverrideendrequest",
            name="decided_by",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="+", to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name="targetoverrideendrequest",
            name="override",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT, related_name="end_requests",
                to="performance.employeetargetoverride"),
        ),
        migrations.AddField(
            model_name="targetoverrideendrequest",
            name="requested_by",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT, related_name="+",
                to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name="targetoverrideendrequest",
            name="withdrawn_by",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="+", to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddConstraint(
            model_name="targetoverrideendrequest",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "PROPOSED")), fields=("override",),
                name="performance_override_end_one_pending"),
        ),
        migrations.AddConstraint(
            model_name="targetoverrideendrequest",
            constraint=models.CheckConstraint(
                condition=models.Q(("reason", ""), _negated=True),
                name="performance_override_end_reason_chk"),
        ),
        migrations.AddConstraint(
            model_name="targetoverrideendrequest",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("status", "PROPOSED"), _negated=True),
                    models.Q(("decided_at__isnull", True), ("decided_by__isnull", True),
                             ("decision_note", ""), ("withdrawal_reason", ""),
                             ("withdrawn_at__isnull", True), ("withdrawn_by__isnull", True)),
                    _connector="OR"),
                name="performance_override_end_proposed_chk"),
        ),
        migrations.AddConstraint(
            model_name="targetoverrideendrequest",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("status__in", ["APPROVED", "REJECTED"]), _negated=True),
                    models.Q(("decided_at__isnull", False), ("decided_by__isnull", False),
                             models.Q(("decision_note", ""), _negated=True),
                             ("withdrawal_reason", ""), ("withdrawn_at__isnull", True),
                             ("withdrawn_by__isnull", True)),
                    _connector="OR"),
                name="performance_override_end_decided_chk"),
        ),
        migrations.AddConstraint(
            model_name="targetoverrideendrequest",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("status", "WITHDRAWN"), _negated=True),
                    models.Q(("withdrawn_at__isnull", False), ("withdrawn_by__isnull", False),
                             models.Q(("withdrawal_reason", ""), _negated=True),
                             ("decided_at__isnull", True), ("decided_by__isnull", True),
                             ("decision_note", "")),
                    _connector="OR"),
                name="performance_override_end_withdrawn_chk"),
        ),
    ]
