"""Portfolio redesign (Nov 2026): the Admin may manage the Product Master.

ADDITIVE: adds portfolio_changes.manage_products to the Admin group only. No other role, grant or
membership is touched - in particular the Boss group gains nothing (the permission is also
refused to a Boss holder by the service, the API and the database). ROLE_PERMISSIONS is the frozen
role-seed state after this migration; tests pin it against apps/accounts/roles.py.
Reverse: removes exactly that one grant from Admin.
"""

import importlib

from django.db import migrations

_previous = importlib.import_module("apps.accounts.migrations.0020_admin_only_portfolio_review")
_permission = importlib.import_module(
    "apps.accounts.migrations.0015_hr_iap_verification")._permission

ADMIN = "Admin"
ADDED = {ADMIN: ["portfolio_changes.manage_products"]}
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
        ("accounts", "0020_admin_only_portfolio_review"),
        ("portfolio_changes", "0001_initial"),
    ]

    operations = [migrations.RunPython(add_grant, remove_grant)]
