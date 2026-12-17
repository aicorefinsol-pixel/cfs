"""Release B (30 Oct 2026, owner decision): portfolio reviews are RECOMMENDED (or returned) by the
Boss and finally decided by a non-Boss Admin.

- Boss group: GAINS clients.recommend_portfolio_review (defined by clients 0006) and LOSES
  clients.approve_portfolio_review.
- Admin keeps clients.approve_portfolio_review. A Boss always also holds Admin, so the service
  (clients.portfolio.can_final_decide) and the database (clients 0006 decision guard) refuse the
  final decision to any holder of the Boss role - removing the grant here alone would not.
No other role, grant, membership or user-level permission is touched.
ROLE_PERMISSIONS is the frozen role-seed state after this migration; tests pin it against
apps/accounts/roles.py. Reverse: gives the approval grant back to Boss and removes the
recommend grant.
"""

import importlib

from django.db import migrations

_previous = importlib.import_module("apps.accounts.migrations.0018_admin_kyc_by_operations_only")
_permission = importlib.import_module(
    "apps.accounts.migrations.0015_hr_iap_verification")._permission

BOSS = "Boss"
ADDED = {BOSS: ["clients.recommend_portfolio_review"]}
REMOVED = {BOSS: ["clients.approve_portfolio_review"]}
ROLE_PERMISSIONS = {
    role: [c for c in codes if c not in REMOVED.get(role, [])] + ADDED.get(role, [])
    for role, codes in _previous.ROLE_PERMISSIONS.items()
}


def change_grants(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    group = Group.objects.filter(name=BOSS).first()
    if group is None:
        return
    group.permissions.add(*[_permission(apps, code) for code in ADDED[BOSS]])
    group.permissions.remove(*[_permission(apps, code) for code in REMOVED[BOSS]])


def restore_grants(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    group = Group.objects.filter(name=BOSS).first()
    if group is None:
        return
    group.permissions.add(*[_permission(apps, code) for code in REMOVED[BOSS]])
    group.permissions.remove(*[_permission(apps, code) for code in ADDED[BOSS]])


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0018_admin_kyc_by_operations_only"),
        ("clients", "0006_portfolio_review_workflow"),  # defines the recommend permission
    ]

    operations = [migrations.RunPython(change_grants, restore_grants)]
