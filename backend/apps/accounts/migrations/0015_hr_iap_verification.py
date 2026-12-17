"""N5 (27 Oct 2026): HR verifies the evidence of RM IAP sessions (owner statement of 27 Oct).

ADDITIVE: adds crm.verify_iap_session to the HR group only. No other role, grant or membership
is touched, so grants added by hand in production survive (unlike the restating 0014).
ROLE_PERMISSIONS is the frozen role-seed state after this migration (0014 + this grant); tests
pin it against apps/accounts/roles.py.
Reverse: removes exactly that one grant from HR.
"""

import importlib

from django.db import migrations

_phase2 = importlib.import_module("apps.accounts.migrations.0003_org_role_permissions")
_previous = importlib.import_module("apps.accounts.migrations.0014_boss_mis_roles_and_grants")

HR = "HR"
ADDED = {HR: ["crm.verify_iap_session"]}
ROLE_PERMISSIONS = {
    role: [*codes, *ADDED.get(role, [])] for role, codes in _previous.ROLE_PERMISSIONS.items()
}


def _permission(apps, code):
    from django.contrib.auth.management import create_permissions

    for app_config in apps.get_app_configs():  # permissions are normally made after migrate
        app_config.models_module = True
        create_permissions(app_config, apps=apps, verbosity=0)
        app_config.models_module = None
    app_label, codename = code.split(".")
    Permission = apps.get_model("auth", "Permission")
    return Permission.objects.get(content_type__app_label=app_label, codename=codename)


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
        ("accounts", "0014_boss_mis_roles_and_grants"),
        ("crm", "0004_iap_session_decisions"),
    ]

    operations = [migrations.RunPython(add_grant, remove_grant)]
