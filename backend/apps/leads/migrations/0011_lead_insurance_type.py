# Add the optional managed Insurance type to Marketing leads. Historical leads remain NULL.
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("insurance", "0019_insurance_type_set_health_general_life_other"),
        ("leads", "0010_organization_name"),
    ]

    operations = [
        migrations.AddField(
            model_name="lead",
            name="insurance_type",
            field=models.ForeignKey(
                to="insurance.insuranceoption",
                null=True,
                blank=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
            ),
        ),
        migrations.AddField(
            model_name="lead",
            name="insurance_type_details",
            field=models.CharField(max_length=200, blank=True, default=""),
        ),
    ]
}
