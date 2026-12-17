"""Package 0 (A1): register the dedicated business-decision permission.

State only (no SQL): Django creates the permission row from the migration state on post_migrate.
It adds `performance.record_kpi_business_decision` to the eight existing KPIWeightVersion
permissions. No role or user is granted it here (that is a separate, deliberate step).
Reversing restores the previous eight-permission options; Django does not delete the row.
"""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("performance", "0014_plan_params_digest_columns"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="kpiweightversion",
            options={
                "default_permissions": (),
                "ordering": ["configuration", "version"],
                "permissions": [
                    (
                        "configure_kpis",
                        "Prepare KPI plan drafts, plan defaults and employee overrides",
                    ),
                    ("approve_kpi_config", "Activate and retire KPI configuration"),
                    (
                        "manage_performance",
                        "Calculate, adjust and review monthly performance",
                    ),
                    ("finalize_performance", "Finalize monthly performance"),
                    ("reopen_performance", "Reopen finalized monthly performance"),
                    (
                        "configure_hr_kpis",
                        "Configure and activate the HR department's KPI plans (Boss)",
                    ),
                    (
                        "review_hr_performance",
                        "Review and finalize HR employees' months (Boss)",
                    ),
                    (
                        "enter_kpi_actuals",
                        "Enter evidence-backed KPI actuals (MIS / Operations)",
                    ),
                    (
                        "record_kpi_business_decision",
                        "Record a final KPI business decision on a plan line "
                        "(named approver account only)",
                    ),
                ],
            },
        ),
    ]
