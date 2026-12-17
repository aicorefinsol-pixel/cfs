"""P2 (27 Oct 2026): Admin-configurable verification rules.

- verification_rule: one row per category (SIP, LUMPSUM, NONE, INSURANCE, LOAN, KYC), seeded in
  DEPARTMENT mode = exactly the N4 behaviour (every eligible member of the protected department);
- verification_assignment: named verifiers for ASSIGNED mode; never deleted (database trigger),
  removal is recorded with who, when and why;
- permission verification.manage_verification_rules (granted to Admin by accounts 0017).
Additive: no existing row is touched. Reverse refuses while any assignment exists or any rule
was changed from its seeded state, so an Admin's configuration is never dropped silently.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

CATEGORIES = ("SIP", "LUMPSUM", "NONE", "INSURANCE", "LOAN", "KYC")

NO_DELETE = """
CREATE FUNCTION verification_assignment_no_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'verification_assignment rows are history and cannot be deleted'
        USING ERRCODE = 'integrity_constraint_violation';
END $$;
CREATE TRIGGER verification_assignment_no_delete BEFORE DELETE
    ON verification_assignment FOR EACH ROW
    EXECUTE FUNCTION verification_assignment_no_delete();
CREATE TRIGGER verification_assignment_no_truncate BEFORE TRUNCATE
    ON verification_assignment FOR EACH STATEMENT
    EXECUTE FUNCTION verification_assignment_no_delete();
"""
NO_DELETE_REVERSE = """
DROP TRIGGER verification_assignment_no_truncate ON verification_assignment;
DROP TRIGGER verification_assignment_no_delete ON verification_assignment;
DROP FUNCTION verification_assignment_no_delete();
"""


def seed_rules(apps, schema_editor):
    Rule = apps.get_model("verification", "VerificationRule")
    for code in CATEGORIES:
        Rule.objects.get_or_create(category=code, defaults={"mode": "DEPARTMENT"})


def refuse_reverse_with_configuration(apps, schema_editor):
    Rule = apps.get_model("verification", "VerificationRule")
    Assignment = apps.get_model("verification", "VerifierAssignment")
    if Assignment.objects.exists() or Rule.objects.exclude(mode="DEPARTMENT", version=1).exists():
        raise RuntimeError(
            "verification 0001 cannot be reversed: verification rules were configured."
        )


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ("org", "0005_seed_digital_marketing_department"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="VerificationRule",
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
                    "category",
                    models.CharField(
                        choices=[
                            ("SIP", "SIP transactions"),
                            ("LUMPSUM", "Lumpsum transactions"),
                            ("NONE", "Other transactions (no KPI bucket)"),
                            ("INSURANCE", "Insurance policies and premium"),
                            ("LOAN", "Loan disbursements"),
                            ("KYC", "Client onboarding / KYC"),
                        ],
                        max_length=12,
                        unique=True,
                    ),
                ),
                (
                    "mode",
                    models.CharField(
                        choices=[
                            ("DEPARTMENT", "Every eligible member of the department"),
                            ("ASSIGNED", "Only the assigned members"),
                        ],
                        default="DEPARTMENT",
                        max_length=12,
                    ),
                ),
                ("version", models.PositiveIntegerField(default=1)),
                ("updated_at", models.DateTimeField(blank=True, null=True)),
                ("last_reason", models.TextField(blank=True, default="")),
                (
                    "updated_by",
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
                "db_table": "verification_rule",
                "ordering": ["id"],
                "permissions": [
                    (
                        "manage_verification_rules",
                        "Configure who verifies which business (Admin)",
                    )
                ],
                "default_permissions": (),
            },
        ),
        migrations.CreateModel(
            name="VerifierAssignment",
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
                    "category",
                    models.CharField(
                        choices=[
                            ("SIP", "SIP transactions"),
                            ("LUMPSUM", "Lumpsum transactions"),
                            ("NONE", "Other transactions (no KPI bucket)"),
                            ("INSURANCE", "Insurance policies and premium"),
                            ("LOAN", "Loan disbursements"),
                            ("KYC", "Client onboarding / KYC"),
                        ],
                        max_length=12,
                    ),
                ),
                ("is_active", models.BooleanField(default=True)),
                ("added_at", models.DateTimeField(auto_now_add=True)),
                ("added_reason", models.TextField()),
                ("removed_at", models.DateTimeField(blank=True, null=True)),
                ("removed_reason", models.TextField(blank=True, default="")),
                (
                    "added_by",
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
                    "removed_by",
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
                "db_table": "verification_assignment",
                "ordering": ["category", "id"],
                "default_permissions": (),
                "constraints": [
                    models.UniqueConstraint(
                        condition=models.Q(("is_active", True)),
                        fields=("category", "employee"),
                        name="verification_one_active_assignment",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("is_active", True), ("removed_at__isnull", True)),
                            models.Q(
                                ("is_active", False),
                                ("removed_at__isnull", False),
                                models.Q(("removed_reason", ""), _negated=True),
                            ),
                            _connector="OR",
                        ),
                        name="verification_assignment_removal_chk",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("added_reason", ""), _negated=True),
                        name="verification_assignment_reason_chk",
                    ),
                ],
            },
        ),
        migrations.RunPython(seed_rules, migrations.RunPython.noop),
        migrations.RunSQL(NO_DELETE, NO_DELETE_REVERSE),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_configuration),
    ]
