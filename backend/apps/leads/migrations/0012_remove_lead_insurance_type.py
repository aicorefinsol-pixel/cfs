# Remove the temporary Insurance type fields from Marketing Leads.
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("leads", "0011_lead_insurance_type"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="lead",
            name="insurance_type",
        ),
        migrations.RemoveField(
            model_name="lead",
            name="insurance_type_details",
        ),
    ]
