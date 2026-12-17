"""Item D (approved 23 Oct 2026): Employee.date_of_leaving (optional; existing employees get
NULL = still employed), used only to pro-rate per-working-day KRA targets of a leaver. The check
constraint holds for every existing row (date_of_leaving is NULL). Reversible."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("org", "0005_seed_digital_marketing_department")]

    operations = [
        migrations.AddField(
            model_name="employee",
            name="date_of_leaving",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="employee",
            constraint=models.CheckConstraint(
                condition=models.Q(("date_of_leaving__isnull", True),
                                   ("date_of_joining__isnull", True),
                                   ("date_of_leaving__gte", models.F("date_of_joining")),
                                   _connector="OR"),
                name="org_employee_leaving_after_joining_chk",
            ),
        ),
    ]
