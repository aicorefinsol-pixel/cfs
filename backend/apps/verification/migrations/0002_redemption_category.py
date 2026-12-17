"""Redemption (2 Nov 2026): the REDEMPTION verification category.

ADDITIVE. Adds the category to the choice lists of verification_rule.category and
verification_assignment.category (Django choices are not database constraints, so there is no DDL)
and seeds ONE rule row, REDEMPTION in DEPARTMENT mode (every eligible member of the protected
department, Operations). The six existing rules, their modes, versions and assignments are not
touched.
Reverse: removes only the seeded REDEMPTION rule, and refuses (changing nothing) once that rule
was configured or has any assignment, so an Admin's configuration is never dropped silently.
"""

from django.db import migrations, models

CATEGORIES = [
    ("SIP", "SIP transactions"),
    ("LUMPSUM", "Lumpsum transactions"),
    ("NONE", "Other transactions (no KPI bucket)"),
    ("INSURANCE", "Insurance policies and premium"),
    ("LOAN", "Loan disbursements"),
    ("KYC", "Client onboarding / KYC"),
    ("REDEMPTION", "Redemption approval and execution verification"),
]


def seed_rule(apps, schema_editor):
    Rule = apps.get_model("verification", "VerificationRule")
    Rule.objects.get_or_create(category="REDEMPTION", defaults={"mode": "DEPARTMENT"})


def remove_unconfigured_rule(apps, schema_editor):
    Rule = apps.get_model("verification", "VerificationRule")
    Assignment = apps.get_model("verification", "VerifierAssignment")
    configured = (
        Assignment.objects.filter(category="REDEMPTION").exists()
        or Rule.objects.filter(category="REDEMPTION").exclude(mode="DEPARTMENT", version=1).exists()
    )
    if configured:
        raise RuntimeError(
            "verification 0002 cannot be reversed: the REDEMPTION verification rule was "
            "configured. Nothing was changed."
        )
    Rule.objects.filter(category="REDEMPTION").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("verification", "0001_initial"),
    ]

    operations = [
        migrations.AlterField(
            model_name="verificationrule",
            name="category",
            field=models.CharField(choices=CATEGORIES, max_length=12, unique=True),
        ),
        migrations.AlterField(
            model_name="verifierassignment",
            name="category",
            field=models.CharField(choices=CATEGORIES, max_length=12),
        ),
        migrations.RunPython(seed_rule, remove_unconfigured_rule),
    ]
