"""Role governance (owner decision, Nov 2026): the retired Boss duties move to HR and Admin.

ADDITIVE, exactly three grants and nothing else:
  HR    gains performance.configure_hr_kpis and performance.review_hr_performance
  Admin gains incentives.configure_incentives
No group is created for a role that does not exist beyond what sibling migrations already do
(get_or_create of the named group), no membership is touched, and nothing is removed or granted to
any other role. In particular the Boss group is neither recreated nor repopulated and
accounts.manage_boss_role stays with nobody; Admin keeps its Portfolio Review approval and
recommendation grants; clients.update_kyc is not touched.

The model-state change that re-words two permission descriptions of performance.KPIWeightVersion
("(Boss)" -> "(HR)") lives in performance 0020_hr_permission_descriptions, on which this migration
depends (an operation can only change a model of its own app). Here the RunPython then makes the
stored auth_permission.name of exactly those two permissions agree (it renames only a row that
still carries the old text, and changes no grant). incentives.configure_incentives has no role in
its description, so incentives needs no change.

Numbering and history: the production database already holds 17 accounts / notifications
migrations that do not exist in this branch (including accounts 0026-0029 under other names). This
migration is identified by its NAME, uses a number above every one of them (0030) and does not
reuse or rename any production-only name. It depends only on this branch's accounts leaf
(0025_rm_add_client_permission) and on performance 0020 (the performance leaf), so it
does not assume that any production-only migration of the same number is equivalent.

ROLE_PERMISSIONS is the frozen role-seed state after this migration (it still lists the legacy
Boss group that the applied history created; roles.py no longer defines it). Tests pin it.
Reverse: removes exactly the three grants (a missing group or grant is skipped) and restores the
two previous labels; no group, membership or other grant is touched.
"""

import importlib

from django.db import migrations

_previous = importlib.import_module("apps.accounts.migrations.0025_rm_add_client_permission")
_permission = importlib.import_module(
    "apps.accounts.migrations.0015_hr_iap_verification"
)._permission

HR = "HR"
ADMIN = "Admin"
ADDED = {
    HR: ["performance.configure_hr_kpis", "performance.review_hr_performance"],
    ADMIN: ["incentives.configure_incentives"],
}
ROLE_PERMISSIONS = {
    role: [*codes, *ADDED.get(role, [])] for role, codes in _previous.ROLE_PERMISSIONS.items()
}


LABELS = {  # codename: (new description, old description)
    "configure_hr_kpis": (
        "Configure and activate the HR department's KPI plans (HR)",
        "Configure and activate the HR department's KPI plans (Boss)",
    ),
    "review_hr_performance": (
        "Review and finalize HR employees' months (HR)",
        "Review and finalize HR employees' months (Boss)",
    ),
}


def _relabel(apps, *, forward):
    Permission = apps.get_model("auth", "Permission")
    for codename, (new, old) in LABELS.items():
        source, target = (old, new) if forward else (new, old)
        Permission.objects.filter(
            content_type__app_label="performance",
            content_type__model="kpiweightversion",
            codename=codename,
            name=source,
        ).update(name=target)


def add_grants(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for role, codes in ADDED.items():
        group, _ = Group.objects.get_or_create(name=role)
        group.permissions.add(*[_permission(apps, code) for code in codes])
    _relabel(apps, forward=True)


def remove_grants(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for role, codes in ADDED.items():
        group = Group.objects.filter(name=role).first()
        if group is not None:
            group.permissions.remove(*[_permission(apps, code) for code in codes])
    _relabel(apps, forward=False)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0025_rm_add_client_permission"),
        ("performance", "0020_hr_permission_descriptions"),
    ]

    operations = [migrations.RunPython(add_grants, remove_grants)]
