"""P2 (27 Oct 2026): the Admin configures the verification rules (Admin -> Verification rules).

ADDITIVE: adds verification.manage_verification_rules to the Admin group only. No other role,
grant or membership is touched. ROLE_PERMISSIONS is the frozen role-seed state after this
migration; tests pin it against apps/accounts/roles.py.
Reverse: removes exactly that one grant from Admin.
"""

import importlib

from django.db import migrations

_previous = importlib.import_module(
    "apps.accounts.migrations.0016_mis_department_bound_verification")
_permission = importlib.import_module(
    "apps.accounts.migrations.0015_hr_iap_verification")._permission

ADMIN = "Admin"
ADDED = {ADMIN: ["verification.manage_verification_rules"]}
ROLE_PERMISSIONS = {
    role: [*codes, *ADDED.get(role, [])] for role, codes in _previous.ROLE_PERMISSIONS.items()
}


def add_grant(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for role, codes in ADDED.items():
        group, _ = Group.objects.get_or_create(name=role)
        group.permissions.add(*[_permission(apps, code) for code in codes])


def remove_grant(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for role, codes in ADDED.items():
        group = Group.objects.filter(name=role).first()
        if group is not None:
            group.permissions.remove(*[_permission(apps, code) for code in codes])


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0016_mis_department_bound_verification"),
        ("verification", "0001_initial"),
    ]

    operations = [migrations.RunPython(add_grant, remove_grant)]
