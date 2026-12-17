"""HR owns the Company Calendar (Dec 2026).

Moves calendars.manage_company_calendar from the Admin group to the HR group. Admin, Boss and every
other signed-in user keep READ access (reading needs no permission). No other grant, role or
membership is touched. A user who holds both roles keeps the right through HR (Admin + HR cannot be
combined anyway: EXCLUSIVE_ROLE_PAIRS).

ROLE_PERMISSIONS is the frozen role-seed state after this migration (a test pins it against
apps/accounts/roles.py). Reverse gives the grant back to Admin and removes it from HR.
"""

import importlib

from django.db import migrations

_previous = importlib.import_module("apps.accounts.migrations.0023_insurance_and_loan_roles")
_permission = importlib.import_module(
    "apps.accounts.migrations.0015_hr_iap_verification"
)._permission

CODE = "calendars.manage_company_calendar"
ROLE_PERMISSIONS = {
    role: [c for c in codes if not (role == "Admin" and c == CODE)] + ([CODE] if role == "HR" and CODE not in codes else [])
    for role, codes in _previous.ROLE_PERMISSIONS.items()
}


def forward(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    perm = _permission(apps, CODE)
    admin = Group.objects.filter(name="Admin").first()
    if admin is not None:
        admin.permissions.remove(perm)
    hr, _ = Group.objects.get_or_create(name="HR")
    hr.permissions.add(perm)


def backward(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    perm = _permission(apps, CODE)
    hr = Group.objects.filter(name="HR").first()
    if hr is not None:
        hr.permissions.remove(perm)
    admin, _ = Group.objects.get_or_create(name="Admin")
    admin.permissions.add(perm)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0024_role_grant_requests"),
        ("calendars", "0003_working_hours"),
    ]

    operations = [migrations.RunPython(forward, backward)]
