"""P3/P4 (27 Oct 2026): RM self-service scheduling.

- crm_appointment: an RM's own future meetings with their clients / leads (My Schedule);
- crm_iap_scheduled_session: planned IAP sessions, linked once to the IapSession filed when the
  session has taken place (the filed rows stay append-only and are never edited).
Additive: two new tables, no existing row touched. Bookings never count for any KPI.
Reverse refuses while any booking exists, so planned work is never dropped silently.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def refuse_reverse_with_bookings(apps, schema_editor):
    if (apps.get_model("crm", "RmAppointment").objects.exists()
            or apps.get_model("crm", "IapScheduledSession").objects.exists()):
        raise RuntimeError("crm 0005 cannot be reversed: appointments or scheduled IAPs exist.")


class Migration(migrations.Migration):

    dependencies = [
        ("clients", "0004_rejection_reason_constraint"),
        ("crm", "0004_iap_session_decisions"),
        ("leads", "0005_source_campaign_closure_evidence"),
        ("org", "0005_seed_digital_marketing_department"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="IapScheduledSession",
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
                ("starts_at", models.DateTimeField()),
                ("ends_at", models.DateTimeField()),
                ("topic", models.CharField(blank=True, default="", max_length=300)),
                ("venue", models.CharField(blank=True, default="", max_length=200)),
                (
                    "mode",
                    models.CharField(
                        choices=[
                            ("IN_PERSON", "In person"),
                            ("VIDEO", "Video"),
                            (
                                "TELEPHONIC",
                                "Telephonic (not counted as a meeting, R11)",
                            ),
                        ],
                        default="IN_PERSON",
                        max_length=12,
                    ),
                ),
                (
                    "expected_attendees",
                    models.PositiveIntegerField(blank=True, null=True),
                ),
                ("notes", models.TextField(blank=True, default="")),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("SCHEDULED", "Scheduled"),
                            ("CANCELLED", "Cancelled"),
                            ("FILED", "Held and filed"),
                        ],
                        default="SCHEDULED",
                        max_length=10,
                    ),
                ),
                ("cancel_reason", models.TextField(blank=True, default="")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("version", models.PositiveIntegerField(default=1)),
                (
                    "created_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "engagement",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="scheduled_sessions",
                        to="crm.iapengagement",
                    ),
                ),
                (
                    "filed_session",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="scheduled_as",
                        to="crm.iapsession",
                    ),
                ),
            ],
            options={
                "db_table": "crm_iap_scheduled_session",
                "ordering": ["starts_at", "id"],
                "default_permissions": (),
                "indexes": [
                    models.Index(
                        fields=["engagement", "starts_at"],
                        name="crm_iap_sched_eng_time_idx",
                    )
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("ends_at__gt", models.F("starts_at"))),
                        name="crm_iap_sched_time_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("filed_session__isnull", False), ("status", "FILED")
                            ),
                            models.Q(
                                models.Q(("status", "FILED"), _negated=True),
                                ("filed_session__isnull", True),
                            ),
                            _connector="OR",
                        ),
                        name="crm_iap_sched_filed_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("status", "CANCELLED"), _negated=True),
                            models.Q(("cancel_reason", ""), _negated=True),
                            _connector="OR",
                        ),
                        name="crm_iap_sched_cancel_reason_chk",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="RmAppointment",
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
                ("starts_at", models.DateTimeField()),
                ("ends_at", models.DateTimeField()),
                ("purpose", models.CharField(max_length=300)),
                (
                    "mode",
                    models.CharField(
                        choices=[
                            ("IN_PERSON", "In person"),
                            ("VIDEO", "Video"),
                            (
                                "TELEPHONIC",
                                "Telephonic (not counted as a meeting, R11)",
                            ),
                        ],
                        max_length=12,
                    ),
                ),
                ("location", models.CharField(blank=True, default="", max_length=200)),
                ("notes", models.TextField(blank=True, default="")),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("SCHEDULED", "Scheduled"),
                            ("COMPLETED", "Completed"),
                            ("CANCELLED", "Cancelled"),
                        ],
                        default="SCHEDULED",
                        max_length=10,
                    ),
                ),
                ("cancel_reason", models.TextField(blank=True, default="")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("version", models.PositiveIntegerField(default=1)),
                (
                    "client",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="appointments",
                        to="clients.client",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "lead",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="appointments",
                        to="leads.lead",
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
            ],
            options={
                "db_table": "crm_appointment",
                "ordering": ["starts_at", "id"],
                "default_permissions": (),
                "indexes": [
                    models.Index(
                        fields=["rm", "starts_at"], name="crm_appointment_rm_time_idx"
                    )
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(
                            ("client__isnull", False),
                            ("lead__isnull", False),
                            _connector="OR",
                        ),
                        name="crm_appointment_party_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("ends_at__gt", models.F("starts_at"))),
                        name="crm_appointment_time_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("status", "CANCELLED"), _negated=True),
                            models.Q(("cancel_reason", ""), _negated=True),
                            _connector="OR",
                        ),
                        name="crm_appointment_cancel_reason_chk",
                    ),
                ],
            },
        ),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_bookings),
    ]
