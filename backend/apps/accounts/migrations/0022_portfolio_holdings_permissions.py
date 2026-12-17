"""Portfolio holdings baseline, Phase 2A (Nov 2026): the Admin may approve the pilot scope and
acknowledge / manually resolve baseline escalations.

ADDITIVE: adds portfolio_holdings.approve_pilot_scope and
portfolio_holdings.resolve_baseline_escalations to the Admin group only. No other role, grant or
membership is touched - in particular the Boss group gains nothing as a separate grant, and since
a Boss also holds Admin, every check pairs the permission with an explicit non-Boss test
(portfolio_holdings.access). Making or verifying a baseline is NOT a permission: it follows the
Operations department rule of the PORTFOLIO verification category. resolve_baseline_escalations
authorizes both acknowledgement and manual resolution; there is no third permission.
ROLE_PERMISSIONS is the frozen role-seed state after this migration; tests pin it against
apps/accounts/roles.py.
Reverse: removes exactly those two grants from Admin.
"""

import importlib

from django.db import migrations

_previous = importlib.import_module("apps.accounts.migrations.0021_manage_products_permission")
_permission = importlib.import_module(
    "apps.accounts.migrations.0015_hr_iap_verification")._permission

ADMIN = "Admin"
ADDED = {
    ADMIN: [
        "portfolio_holdings.approve_pilot_scope",
        "portfolio_holdings.resolve_baseline_escalations",
    ]
}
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
        ("accounts", "0021_manage_products_permission"),
        ("portfolio_holdings", "0001_initial"),
    ]

    operations = [migrations.RunPython(add_grant, remove_grant)]
