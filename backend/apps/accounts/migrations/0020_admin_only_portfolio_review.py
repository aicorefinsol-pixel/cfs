"""30 Oct 2026 (owner decision): the portfolio review is an ADMIN-ONLY workflow. The Boss has no
authority in it.

- Admin group: GAINS clients.recommend_portfolio_review (it already holds
  clients.approve_portfolio_review), so the same eligible Admin may recommend / return a
  submitted proposal and then take the final decision.
- Boss group: LOSES clients.recommend_portfolio_review (it no longer holds
  clients.approve_portfolio_review since 0019).
A Boss always also holds Admin, so the grants alone would let it through: the service
(clients.portfolio) and the database (clients 0007 decision guard) refuse a Boss holder.
No other role, grant, membership or user-level permission is touched.
ROLE_PERMISSIONS is the frozen role-seed state after this migration; tests pin it against
apps/accounts/roles.py. Reverse: gives the grants back as they were after 0019.
"""

import importlib

from django.db import migrations

_previous = importlib.import_module("apps.accounts.migrations.0019_portfolio_recommend_authority")
_permission = importlib.import_module(
    "apps.accounts.migrations.0015_hr_iap_verification")._permission

ADDED = {"Admin": ["clients.recommend_portfolio_review"]}
REMOVED = {"Boss": ["clients.recommend_portfolio_review"]}
ROLE_PERMISSIONS = {
    role: [c for c in codes if c not in REMOVED.get(role, [])] + ADDED.get(role, [])
    for role, codes in _previous.ROLE_PERMISSIONS.items()
}


def _apply(apps, add, remove):
    Group = apps.get_model("auth", "Group")
    for role, codes in add.items():
        group = Group.objects.filter(name=role).first()
        if group is not None:
            group.permissions.add(*[_permission(apps, code) for code in codes])
    for role, codes in remove.items():
        group = Group.objects.filter(name=role).first()
        if group is not None:
            group.permissions.remove(*[_permission(apps, code) for code in codes])


def change_grants(apps, schema_editor):
    _apply(apps, ADDED, REMOVED)


def restore_grants(apps, schema_editor):
    _apply(apps, REMOVED, ADDED)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0019_portfolio_recommend_authority"),
        ("clients", "0006_portfolio_review_workflow"),  # defines the recommend permission
    ]

    operations = [migrations.RunPython(change_grants, restore_grants)]
