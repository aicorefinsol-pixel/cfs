"""Own-record access for the two Lead Management roles (approved: DME and RM see only the
responsibilities currently assigned to themselves, read-only).

- Digital Marketing Executive and Relationship Manager gain `recurring.view_own_responsibilities`
  and `tasks.view_own_tasks`. Both permission codes are also created by this migration's
  dependencies (recurring 0006, tasks 0014), so the rows exist before the grants run.
- No other role changes: Employee, Operations Manager, HR and Admin are restated exactly as in
  0011 (the helper replaces a group's permission set, so every existing grant is listed).
- Reversing restores 0011's grants for all six roles. It never deletes a group or a permission.

ROLE_PERMISSIONS is a frozen copy of apps/accounts/roles.py; a test checks the two agree.
"""

import importlib

from django.db import migrations

_phase2 = importlib.import_module("apps.accounts.migrations.0003_org_role_permissions")
_lead = importlib.import_module("apps.accounts.migrations.0011_lead_roles_permissions")

DM = "Digital Marketing Executive"
RM = "Relationship Manager"
OWN_ACCESS = ["tasks.view_own_tasks", "recurring.view_own_responsibilities"]

ROLE_PERMISSIONS = {
    **{role: [*codes] for role, codes in _lead.ROLE_PERMISSIONS.items()},
    DM: [*_lead.ROLE_PERMISSIONS[DM], *OWN_ACCESS],
    RM: [*_lead.ROLE_PERMISSIONS[RM], *OWN_ACCESS],
}


def grant_own_access_permissions(apps, schema_editor):
    _phase2._apply(apps, ROLE_PERMISSIONS)


def restore_lead_permissions(apps, schema_editor):
    _phase2._apply(apps, _lead.ROLE_PERMISSIONS)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0011_lead_roles_permissions"),
        ("recurring", "0006_view_own_responsibilities_permission"),
        ("tasks", "0014_view_own_tasks_permission"),
    ]

    operations = [
        migrations.RunPython(grant_own_access_permissions, restore_lead_permissions)
    ]
