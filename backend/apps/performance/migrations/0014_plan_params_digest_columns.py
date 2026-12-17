"""Package 0: versioned metric parameters and their tamper-evidence digests.

Four additive, non-null columns with legacy-compatible empty defaults (no data migration: every
existing plan keeps "no parameters, no digest"):
- performance_kpi_weight.metric_params   JSON object of per-metric parameters (draft-only)
- performance_kpi_weight.params_digest   line digest, written at activation
- performance_weight_version.params_digest   plan digest, written at activation
- performance_weight_version.params_manifest KPI code -> line digest, written at activation
Reversing drops the four columns (any parameters or digests recorded since are lost).
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("performance", "0013_target_override_guard_hardening"),
    ]

    operations = [
        migrations.AddField(
            model_name="kpiweightversion",
            name="params_digest",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="kpiweightversion",
            name="params_manifest",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="kpiweight",
            name="metric_params",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="kpiweight",
            name="params_digest",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
    ]
