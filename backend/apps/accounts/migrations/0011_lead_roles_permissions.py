"""Lead Management roles and permissions (approved C-1, C-4, O-12). Safe to run more than once.

- Adds the two roles `Digital Marketing Executive` and `Relationship Manager` (held on top of
  `Employee`).
- Admin gains view-only lead access (list/detail and the original source); HR gains nothing.
ROLE_PERMISSIONS is a frozen copy of apps/accounts/roles.py; a test checks the two agree. Every
existing grant is restated unchanged (the helper replaces a group's permission set), and a test
proves the four original roles keep exactly their 0010 grants, apart from Admin's two lead
permissions. Reversing restores 0010's grants; the two new groups are removed only when no user
belongs to them.
"""

import importlib

from django.db import migrations

_phase2 = importlib.import_module("apps.accounts.migrations.0003_org_role_permissions")
_phase7 = importlib.import_module("apps.accounts.migrations.0010_phase7_performance_permissions")

DM = "Digital Marketing Executive"
RM = "Relationship Manager"

ROLE_PERMISSIONS = {
    "Employee": [*_phase7.ROLE_PERMISSIONS["Employee"]],
    "Operations Manager": [*_phase7.ROLE_PERMISSIONS["Operations Manager"]],
    "HR": [*_phase7.ROLE_PERMISSIONS["HR"]],
    "Admin": [*_phase7.ROLE_PERMISSIONS["Admin"], "leads.view_all_leads", "leads.view_lead_source"],
    DM: [
        "leads.create_lead",
        "leads.edit_lead_details",
        "leads.override_duplicate",
        "leads.assign_lead",
        "leads.decide_closure",
        "leads.view_all_leads",
        "leads.view_lead_source",
    ],
    RM: ["leads.work_own_leads"],
}


def grant_lead_permissions(apps, schema_editor):
    _phase2._apply(apps, ROLE_PERMISSIONS)


def restore_phase7_permissions(apps, schema_editor):
    _phase2._apply(apps, _phase7.ROLE_PERMISSIONS)
    Group = apps.get_model("auth", "Group")
    for name in (DM, RM):
        group = Group.objects.filter(name=name).first()
        if group is not None and not group.user_set.exists():
            group.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0010_phase7_performance_permissions"),
        ("leads", "0001_initial"),
    ]

    operations = [migrations.RunPython(grant_lead_permissions, restore_phase7_permissions)]
