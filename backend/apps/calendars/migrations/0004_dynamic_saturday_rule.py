"""Dynamic Saturday rule (Dec 2026): upgrade of the old calendar configuration.

The company rule now follows the month's own Saturday count (4 Saturdays: 1st and 3rd work; 5
Saturdays: 1st, 2nd and 4th work). It is computed in code (calendars.services.saturday_is_working),
so the stored list `saturday_working_occurrences` no longer decides anything. This migration clears
that list on the COMPANY calendar so the screen and API cannot show a rule that is not in force.
Holidays and special working days (CalendarDay rows) are not touched. Reverse restores [1, 3]."""

from django.db import migrations


def forward(apps, schema_editor):
    apps.get_model("calendars", "BusinessCalendar").objects.filter(code="COMPANY").update(
        saturday_working_occurrences=[]
    )


def backward(apps, schema_editor):
    apps.get_model("calendars", "BusinessCalendar").objects.filter(code="COMPANY").update(
        saturday_working_occurrences=[1, 3]
    )


class Migration(migrations.Migration):
    dependencies = [("calendars", "0003_working_hours")]
    operations = [migrations.RunPython(forward, backward)]
