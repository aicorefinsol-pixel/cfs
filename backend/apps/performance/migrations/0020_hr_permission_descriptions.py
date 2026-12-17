"""Role governance (owner decision, Nov 2026): the HR KPI permissions belong to HR, not Boss.

State only (no SQL, no table or grant change): it re-words the descriptions of the two permissions
`configure_hr_kpis` and `review_hr_performance` of KPIWeightVersion from "(Boss)" to "(HR)" so the
model state matches the model. The stored auth_permission.name of those two rows is synchronised
by accounts 0030_role_governance_reconciliation, which depends on this migration.
Reversing restores the previous "(Boss)" wording in the state; Django does not rewrite rows.
"""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("performance", "0019_daily_progress"),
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
                        "Configure and activate the HR department's KPI plans (HR)",
                    ),
                    (
                        "review_hr_performance",
                        "Review and finalize HR employees' months (HR)",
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
