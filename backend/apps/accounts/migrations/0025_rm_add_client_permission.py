"""RM Add Client: grant the dedicated permission to the Relationship Manager role only.

ADDITIVE: adds clients.add_own_client to the Relationship Manager group. No other role, grant or
membership is touched, and no Lead create or assign permission is granted. ROLE_PERMISSIONS is
the frozen role-seed state after this migration (accounts 0024 added a table and no grant, so
the previous frozen state is that of 0023); tests pin it against apps/accounts/roles.py.
Reverse: removes exactly that one grant."""

import importlib

from django.db import migrations

_previous = importlib.import_module("apps.accounts.migrations.0023_insurance_and_loan_roles")
_permission = importlib.import_module(
    "apps.accounts.migrations.0015_hr_iap_verification"
)._permission

RELATIONSHIP_MANAGER = "Relationship Manager"
ADDED = {RELATIONSHIP_MANAGER: ["clients.add_own_client"]}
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
        ("accounts", "0024_role_grant_requests"),
        ("clients", "0009_client_intake"),
    ]

    operations = [migrations.RunPython(add_grant, remove_grant)]
