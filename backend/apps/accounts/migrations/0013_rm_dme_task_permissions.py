"""Grant ordinary task creation and assignment to RM and DME (approved minimal change).

- Relationship Manager and Digital Marketing Executive gain only `tasks.create_task` and
  `tasks.assign` in addition to their existing 0012 grants.
- All other roles are restated unchanged from 0012 because the role-seed helper replaces each
  group's full permission set.
- Reversing restores the exact 0012 role grants. Permission rows and groups are not deleted.

ROLE_PERMISSIONS is the frozen role-seed state for this migration.
"""

import importlib

from django.db import migrations

_phase2 = importlib.import_module("apps.accounts.migrations.0003_org_role_permissions")
_own_access = importlib.import_module("apps.accounts.migrations.0012_own_responsibility_permission")

DM = "Digital Marketing Executive"
RM = "Relationship Manager"
TASK_CREATION_ASSIGNMENT = ["tasks.create_task", "tasks.assign"]

ROLE_PERMISSIONS = {
    **{role: [*codes] for role, codes in _own_access.ROLE_PERMISSIONS.items()},
    DM: [*_own_access.ROLE_PERMISSIONS[DM], *TASK_CREATION_ASSIGNMENT],
    RM: [*_own_access.ROLE_PERMISSIONS[RM], *TASK_CREATION_ASSIGNMENT],
}


def grant_task_creation_assignment_permissions(apps, schema_editor):
    _phase2._apply(apps, ROLE_PERMISSIONS)


def restore_own_access_permissions(apps, schema_editor):
    _phase2._apply(apps, _own_access.ROLE_PERMISSIONS)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0012_own_responsibility_permission"),
    ]

    operations = [
        migrations.RunPython(
            grant_task_creation_assignment_permissions,
            restore_own_access_permissions,
        )
    ]
