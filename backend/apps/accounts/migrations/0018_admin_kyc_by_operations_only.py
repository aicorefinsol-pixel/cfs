"""K1 (28 Oct 2026, owner approval): KYC is recorded only by the Operations department verifiers.

The Admin group held clients.update_kyc, which let any Admin login (and a login holding Admin
together with another role) record a client's KYC as COMPLETED, bypassing the department-bound
verification rules. The code no longer honours that permission for KYC
(apps/clients/selectors.can_record_kyc); this REMOVES exactly that one grant from the Admin group
so the role matrix matches. Admin keeps verification.manage_verification_rules (it decides WHO
verifies) and every other grant. No other role, grant, membership, user-level permission or KYC
record is touched; historical KYC records and their audit rows stay as they are.
ROLE_PERMISSIONS is the frozen role-seed state after this migration; tests pin it against
apps/accounts/roles.py.
Reverse: gives exactly that one grant back to the Admin group.
"""

import importlib

from django.db import migrations

_previous = importlib.import_module("apps.accounts.migrations.0017_admin_verification_rules")
_permission = importlib.import_module(
    "apps.accounts.migrations.0015_hr_iap_verification")._permission

ADMIN = "Admin"
REMOVED = {ADMIN: ["clients.update_kyc"]}
ROLE_PERMISSIONS = {
    role: [c for c in codes if c not in REMOVED.get(role, [])]
    for role, codes in _previous.ROLE_PERMISSIONS.items()
}


def remove_grant(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for role, codes in REMOVED.items():
        group = Group.objects.filter(name=role).first()
        if group is not None:
            group.permissions.remove(*[_permission(apps, code) for code in codes])


def restore_grant(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for role, codes in REMOVED.items():
        group = Group.objects.filter(name=role).first()
        if group is not None:
            group.permissions.add(*[_permission(apps, code) for code in codes])


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0017_admin_verification_rules"),
        ("clients", "0001_initial"),  # defines the clients.update_kyc permission
    ]

    operations = [migrations.RunPython(remove_grant, restore_grant)]
