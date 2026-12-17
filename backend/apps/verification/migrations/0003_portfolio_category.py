"""Portfolio redesign (Nov 2026): the PORTFOLIO verification category.

ADDITIVE. Adds the category to the choice lists of verification_rule.category and
verification_assignment.category (Django choices are not database constraints, so there is no DDL;
"PORTFOLIO" is 9 characters in a 12-character column) and seeds ONE rule row, PORTFOLIO in
DEPARTMENT mode (every eligible member of the protected department, Operations). The seven
existing rules, their modes, versions and assignments are not touched.
Reverse: removes only the seeded PORTFOLIO rule, and refuses (changing nothing) once that rule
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
    ("PORTFOLIO", "Portfolio Change Verification"),
]


def seed_rule(apps, schema_editor):
    Rule = apps.get_model("verification", "VerificationRule")
    Rule.objects.get_or_create(category="PORTFOLIO", defaults={"mode": "DEPARTMENT"})


def remove_unconfigured_rule(apps, schema_editor):
    Rule = apps.get_model("verification", "VerificationRule")
    Assignment = apps.get_model("verification", "VerifierAssignment")
    configured = (
        Assignment.objects.filter(category="PORTFOLIO").exists()
        or Rule.objects.filter(category="PORTFOLIO").exclude(mode="DEPARTMENT", version=1).exists()
    )
    if configured:
        raise RuntimeError(
            "verification 0003 cannot be reversed: the PORTFOLIO verification rule was "
            "configured. Nothing was changed."
        )
    Rule.objects.filter(category="PORTFOLIO").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("verification", "0002_redemption_category"),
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
