"""Insurance Manager role-grant maker-checker requests (Nov 2026): one new table, no data, no
change to any group or permission.

Reversible: the reverse drops accounts_role_grant_request, which DELETES the workflow history
(requests, decisions and their snapshots). The audit_log rows written by the workflow stay.
"""

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0023_insurance_and_loan_roles"),
        ("org", "0006_employee_date_of_leaving"),
    ]

    operations = [
        migrations.CreateModel(
            name="RoleGrantRequest",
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
                (
                    "requested_role",
                    models.CharField(default="Insurance Manager", max_length=64),
                ),
                ("reason", models.TextField()),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("PENDING", "Pending"),
                            ("APPROVED", "Approved"),
                            ("REJECTED", "Rejected"),
                            ("EXECUTED", "Executed"),
                        ],
                        default="PENDING",
                        max_length=10,
                    ),
                ),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("decided_at", models.DateTimeField(blank=True, null=True)),
                ("decision_note", models.TextField(blank=True, default="")),
                ("approved_snapshot", models.JSONField(blank=True, null=True)),
                ("executed_at", models.DateTimeField(blank=True, null=True)),
                ("version", models.PositiveIntegerField(default=1)),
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
                    "executed_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "requested_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "target_employee",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="role_grant_requests",
                        to="org.employee",
                    ),
                ),
                (
                    "target_user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="role_grant_requests",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "db_table": "accounts_role_grant_request",
                "ordering": ["-created_at", "-id"],
                "default_permissions": (),
                "indexes": [
                    models.Index(fields=["status", "created_at"], name="acc_rgr_status_idx")
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("requested_role", "Insurance Manager")),
                        name="acc_rgr_role_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            (
                                "status__in",
                                ["PENDING", "APPROVED", "REJECTED", "EXECUTED"],
                            )
                        ),
                        name="acc_rgr_status_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("reason__regex", "\\S")),
                        name="acc_rgr_reason_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("approved_snapshot__isnull", True),
                                ("decided_at__isnull", True),
                                ("decided_by__isnull", True),
                                ("executed_at__isnull", True),
                                ("executed_by__isnull", True),
                                ("status", "PENDING"),
                            ),
                            models.Q(
                                ("approved_snapshot__isnull", False),
                                ("decided_at__isnull", False),
                                ("decided_by__isnull", False),
                                ("executed_at__isnull", True),
                                ("executed_by__isnull", True),
                                ("status", "APPROVED"),
                            ),
                            models.Q(
                                ("approved_snapshot__isnull", True),
                                ("decided_at__isnull", False),
                                ("decided_by__isnull", False),
                                ("decision_note__regex", "\\S"),
                                ("executed_at__isnull", True),
                                ("executed_by__isnull", True),
                                ("status", "REJECTED"),
                            ),
                            models.Q(
                                ("approved_snapshot__isnull", False),
                                ("decided_at__isnull", False),
                                ("decided_by__isnull", False),
                                ("executed_at__isnull", False),
                                ("executed_by__isnull", False),
                                ("status", "EXECUTED"),
                            ),
                            _connector="OR",
                        ),
                        name="acc_rgr_lifecycle_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("requested_by", models.F("decided_by")), _negated=True),
                        name="acc_rgr_maker_checker_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("decided_by", models.F("target_user")), _negated=True),
                        name="acc_rgr_approver_not_target_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("requested_by", models.F("target_user")), _negated=True
                        ),
                        name="acc_rgr_requester_not_target_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("executed_by", models.F("target_user")), _negated=True),
                        name="acc_rgr_executor_not_target_chk",
                    ),
                    models.UniqueConstraint(
                        condition=models.Q(("status__in", ["PENDING", "APPROVED"])),
                        fields=("target_user", "requested_role"),
                        name="acc_rgr_one_open_per_target_role",
                    ),
                ],
            },
        ),
    ]
