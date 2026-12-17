"""Test helper: model a LEGACY Boss account for the tests of the retained Boss security guards.

The Boss role is retired. accounts 0031 empties the Boss group's grants, so a migrated database has
a Boss group that holds no permission. The guards that must keep working for an old Boss account
(portfolio "never a Boss" rules, Boss-target approval guards, audit-row hiding, role-grant
eligibility) are tested against an account that still has the historical grants. This helper adds
exactly those frozen grants (accounts 0031 LEGACY_GRANTS) to the Boss group INSIDE the calling test;
the test database is rolled back afterwards. It is never used by application code, never seeds
anything globally, and does nothing when the group already holds grants."""

import importlib

from django.contrib.auth.models import Group, Permission

BOSS = "Boss"


def grant_legacy_boss_permissions() -> None:
    group = Group.objects.filter(name=BOSS).first()
    if group is None or group.permissions.exists():
        return
    legacy = importlib.import_module("apps.accounts.migrations.0031_retire_boss_legacy_grants")
    for code in legacy.LEGACY_GRANTS:
        app_label, codename = code.split(".")
        group.permissions.add(
            Permission.objects.get(content_type__app_label=app_label, codename=codename)
        )
