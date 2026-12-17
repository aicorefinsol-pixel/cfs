"""Seeds the Digital Marketing department (approved C-3, O-10): code DM, not live. Safe to run more
than once. Skipped when a department with that code or name already exists (Admin may have
created it on screen). Reversing removes it only if it has no employees."""

from django.db import migrations

CODE = "DM"
NAME = "Digital Marketing"


def seed(apps, schema_editor):
    Department = apps.get_model("org", "Department")
    if Department.objects.filter(code=CODE).exists():
        return
    if Department.objects.filter(name__iexact=NAME).exists():
        return
    Department.objects.create(code=CODE, name=NAME, is_live=False)


def unseed(apps, schema_editor):
    Department = apps.get_model("org", "Department")
    Department.objects.filter(code=CODE, employees__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [("org", "0004_employee_date_of_joining")]

    operations = [migrations.RunPython(seed, unseed)]
