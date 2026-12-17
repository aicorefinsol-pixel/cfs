"""Coordinated 18 Oct implementation: the Boss and MIS Executive roles and the grants for
clients, CRM, incentives, lead import and the KRA policy layer (approved D-01..D-05, D-21, D-26).

- Creates the two NEW groups "Boss" and "MIS Executive" (empty of members). NOBODY is made Boss
  here: the owner assigns the existing Boss account with the read-only-first command
  `manage.py assign_initial_boss --email ... [--apply]` (D-01). Boss is never granted to every
  Admin.
- Adds `accounts.manage_boss_role` (only Boss grants or removes Boss).
- Restates every role's FULL grant set (the role-seed helper replaces each group's set), i.e.
  0013 plus: Admin (configure_kpis for non-HR plans, clients / CRM / incentive approval rights),
  DME (leads.import_leads), RM (own clients, own CRM activities, own incentive statements).
- Reversing restores the exact 0013 grants and empties the Boss / MIS groups (groups,
  permission rows and memberships are never deleted).

ROLE_PERMISSIONS is the frozen role-seed state for this migration (tests pin it).
"""

import importlib

from django.db import migrations

_phase2 = importlib.import_module("apps.accounts.migrations.0003_org_role_permissions")
_previous = importlib.import_module("apps.accounts.migrations.0013_rm_dme_task_permissions")

ADMIN = "Admin"
DM = "Digital Marketing Executive"
RM = "Relationship Manager"
BOSS = "Boss"
MIS = "MIS Executive"

ADMIN_ADDED = [
    "performance.configure_kpis",
    "clients.view_all_clients", "clients.manage_all_clients", "clients.reassign_client",
    "clients.deactivate_client", "clients.override_duplicate_mobile",
    "clients.approve_portfolio_review", "clients.manage_client_options", "clients.update_kyc",
    "crm.view_all_activities", "crm.manage_crm_options", "crm.view_rm_dashboards",
    "incentives.view_incentives", "incentives.approve_incentive",
    "incentives.mark_incentive_paid", "incentives.hold_incentive",
]
DM_ADDED = ["leads.import_leads"]
RM_ADDED = ["clients.work_own_clients", "crm.work_own_activities",
            "incentives.view_own_incentives"]
BOSS_GRANTS = [
    "accounts.manage_boss_role", "audit.view_audit_log",
    "performance.configure_kpis", "performance.configure_hr_kpis",
    "performance.approve_kpi_config", "performance.manage_performance",
    "performance.finalize_performance", "performance.reopen_performance",
    "performance.review_hr_performance",
    "clients.view_all_clients", "clients.approve_portfolio_review",
    "crm.view_all_activities", "crm.view_rm_dashboards",
    "incentives.view_incentives", "incentives.configure_incentives",
    "incentives.approve_incentive", "incentives.mark_incentive_paid", "incentives.hold_incentive",
]
MIS_GRANTS = [
    "performance.enter_kpi_actuals", "crm.verify_transaction", "clients.view_all_clients",
    "crm.view_all_activities", "clients.update_kyc",
]

ROLE_PERMISSIONS = {
    **{role: [*codes] for role, codes in _previous.ROLE_PERMISSIONS.items()},
    ADMIN: [*_previous.ROLE_PERMISSIONS[ADMIN], *ADMIN_ADDED],
    DM: [*_previous.ROLE_PERMISSIONS[DM], *DM_ADDED],
    RM: [*_previous.ROLE_PERMISSIONS[RM], *RM_ADDED],
    BOSS: BOSS_GRANTS,
    MIS: MIS_GRANTS,
}


def grant(apps, schema_editor):
    _phase2._apply(apps, ROLE_PERMISSIONS)


def restore_previous(apps, schema_editor):
    _phase2._apply(apps, {**_previous.ROLE_PERMISSIONS, BOSS: [], MIS: []})


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0013_rm_dme_task_permissions"),
        ("leads", "0005_source_campaign_closure_evidence"),
        ("tasks", "0015_work_report_completion_review"),
        ("calendars", "0003_working_hours"),
        ("performance", "0008_policy_plans_seed"),
        ("clients", "0002_seed_client_choices"),
        ("crm", "0002_seed_options"),
        ("incentives", "0002_seed_rm_incentive_draft"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="user",
            options={
                "ordering": ["email"],
                "permissions": [
                    ("manage_users", "Create, edit, activate and deactivate users"),
                    ("manage_boss_role", "Grant or remove the Boss role (Boss only)"),
                ],
            },
        ),
        migrations.RunPython(grant, restore_previous),
    ]
