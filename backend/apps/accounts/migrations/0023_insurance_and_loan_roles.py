"""Insurance, Insurance Manager and Loan roles (Nov 2026, friend-project integration).

ADDITIVE ONLY, and written fresh for the current graph (the friend's migration lines are not used):
it creates three groups with NO members and gives them exactly the grants below. No existing role,
grant or membership is touched: the Boss group keeps its members and the Admin group gains and loses
nothing. Nobody is given any of the three roles here; an Admin assigns them on the Users screen, and
never to themselves (apps/insurance/guards.py).

  Insurance          insurance.access_prospects, recurring.view_own_responsibilities,
                     tasks.view_own_tasks, tasks.create_task, tasks.assign
  Insurance Manager insurance.manage_renewals
  Loan               tasks.view_own_tasks, recurring.view_own_responsibilities, tasks.create_task,
                     tasks.assign

The role alone opens nothing: Insurance access also needs an active login, an active linked employee,
and the record being ASSIGNED to the user (object-level scope).

ROLE_PERMISSIONS is the frozen role-seed state after this migration (a test pins it against
apps/accounts/roles.py). Reverse removes exactly these grants from the three groups (the group rows
and the permission rows are kept, as in earlier role migrations).
"""

import importlib

from django.db import migrations

_previous = importlib.import_module("apps.accounts.migrations.0022_portfolio_holdings_permissions")
_permission = importlib.import_module(
    "apps.accounts.migrations.0015_hr_iap_verification"
)._permission

ADDED = {
    "Insurance": [
        "insurance.access_prospects",
        "recurring.view_own_responsibilities",
        "tasks.view_own_tasks",
        "tasks.create_task",
        "tasks.assign",
    ],
    "Insurance Manager": ["insurance.manage_renewals"],
    "Loan": [
        "tasks.view_own_tasks",
        "recurring.view_own_responsibilities",
        "tasks.create_task",
        "tasks.assign",
    ],
}
ROLE_PERMISSIONS = {
    **{role: [*codes] for role, codes in _previous.ROLE_PERMISSIONS.items()},
    **{role: [*codes] for role, codes in ADDED.items()},
}


def add_grants(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for role, codes in ADDED.items():
        group, _ = Group.objects.get_or_create(name=role)
        group.permissions.add(*[_permission(apps, code) for code in codes])


def remove_grants(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for role, codes in ADDED.items():
        group = Group.objects.filter(name=role).first()
        if group is not None:
            group.permissions.remove(*[_permission(apps, code) for code in codes])


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0022_portfolio_holdings_permissions"),
        ("insurance", "0013_insurance_client_call"),
        ("tasks", "0014_view_own_tasks_permission"),
        ("recurring", "0006_view_own_responsibilities_permission"),
    ]

    operations = [migrations.RunPython(add_grants, remove_grants)]
