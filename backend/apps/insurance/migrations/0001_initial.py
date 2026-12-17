# Insurance Prospects, Batch 1: option lists, prospects and their append-only history.
# Written by hand to match apps/insurance/models.py; `manage.py makemigrations --check` must
# report no changes (tests/test_schema_and_migrations.py::test_m1_no_missing_migrations).

import django.db.models.deletion
import django.db.models.functions.text
from django.conf import settings
from django.db import migrations, models

STATUS_CHOICES = [
    ("NEW", "New"),
    ("CONTACTED", "Contacted"),
    ("INTERESTED", "Interested"),
    ("QUOTED", "Quoted"),
    ("CONVERTED", "Converted"),
    ("NOT_INTERESTED", "Not Interested"),
    ("ON_HOLD", "On Hold"),
]
STATUS_VALUES = [value for value, _ in STATUS_CHOICES]


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ("org", "0005_seed_digital_marketing_department"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="InsuranceOption",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("INSURANCE_TYPE", "Insurance type"),
                            ("SOURCE_CATEGORY", "Sourced-by category"),
                        ],
                        max_length=16,
                    ),
                ),
                ("code", models.CharField(max_length=32)),
                ("label", models.CharField(max_length=100)),
                ("requires_details", models.BooleanField(default=False)),
                ("is_active", models.BooleanField(default=True)),
                ("sort_order", models.PositiveIntegerField(default=100)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "db_table": "insurance_option",
                "ordering": ["kind", "sort_order", "label", "id"],
                "default_permissions": (),
                "constraints": [
                    models.UniqueConstraint(
                        fields=("kind", "code"), name="insurance_option_kind_code_uniq"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("code", django.db.models.functions.text.Upper("code")),
                            models.Q(("code", ""), _negated=True),
                        ),
                        name="insurance_option_code_upper_chk",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="Prospect",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("name", models.CharField(max_length=150)),
                ("name_key", models.CharField(max_length=150)),
                (
                    "insurance_type_details",
                    models.CharField(blank=True, default="", max_length=200),
                ),
                ("source_details", models.CharField(blank=True, default="", max_length=200)),
                (
                    "estimated_premium",
                    models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True),
                ),
                (
                    "estimated_premium_input",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                ("initial_remarks", models.TextField(blank=True, default="")),
                (
                    "status",
                    models.CharField(choices=STATUS_CHOICES, default="NEW", max_length=16),
                ),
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
                    "insurance_type",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="insurance.insuranceoption",
                    ),
                ),
                (
                    "responsible_employee",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="org.employee",
                    ),
                ),
                (
                    "source_category",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="insurance.insuranceoption",
                    ),
                ),
                (
                    "updated_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "db_table": "insurance_prospect",
                "ordering": ["-id"],
                "default_permissions": (),
                "permissions": [
                    (
                        "access_prospects",
                        "Work Insurance prospects (only with an active login, an active employee "
                        "record and department INS)",
                    )
                ],
                "indexes": [
                    models.Index(fields=["status", "id"], name="ins_prospect_status_idx"),
                    models.Index(
                        fields=["name_key", "insurance_type"], name="ins_prospect_dup_idx"
                    ),
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("status__in", STATUS_VALUES)),
                        name="ins_prospect_status_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("estimated_premium__isnull", True),
                            ("estimated_premium__gte", 0),
                            _connector="OR",
                        ),
                        name="ins_prospect_premium_nonneg_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("name", ""), _negated=True),
                            models.Q(("name_key", ""), _negated=True),
                        ),
                        name="ins_prospect_name_chk",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="ProspectEvent",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("CREATED", "Created"),
                            ("DETAILS_UPDATED", "Details updated"),
                            ("STATUS_CHANGED", "Status changed"),
                        ],
                        max_length=16,
                    ),
                ),
                (
                    "old_status",
                    models.CharField(
                        blank=True, choices=STATUS_CHOICES, default="", max_length=16
                    ),
                ),
                (
                    "new_status",
                    models.CharField(
                        blank=True, choices=STATUS_CHOICES, default="", max_length=16
                    ),
                ),
                ("changes", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "actor",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "prospect",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="events",
                        to="insurance.prospect",
                    ),
                ),
            ],
            options={
                "db_table": "insurance_prospect_event",
                "ordering": ["id"],
                "default_permissions": (),
                "indexes": [
                    models.Index(fields=["prospect", "id"], name="ins_prospect_event_idx")
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("kind", "CREATED"),
                                ("old_status", ""),
                                models.Q(("new_status", ""), _negated=True),
                            ),
                            models.Q(
                                ("kind", "STATUS_CHANGED"),
                                models.Q(("old_status", ""), _negated=True),
                                models.Q(("new_status", ""), _negated=True),
                                models.Q(
                                    ("old_status", models.F("new_status")), _negated=True
                                ),
                            ),
                            models.Q(
                                ("kind", "DETAILS_UPDATED"),
                                ("old_status", ""),
                                ("new_status", ""),
                            ),
                            _connector="OR",
                        ),
                        name="ins_prospect_event_status_chk",
                    ),
                ],
            },
        ),
    ]
