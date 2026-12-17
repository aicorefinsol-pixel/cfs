"""Boss retirement: remove the legacy permission grants of the Boss group (owner decision).

accounts 0014 (applied history, never edited) created the "Boss" group with 17 grants. The role is
retired, so this migration removes ONLY those legacy seeded grants (the frozen Boss list of accounts
0030) from the group, and only when it still holds them:
- the Boss group is NOT deleted or recreated, a missing group is skipped silently;
- no user membership is read for change or changed; if ANY user is still a member the migration
  ABORTS with a clear error and changes nothing (a member would silently lose authority);
- a grant that is not on the legacy list (added by hand) is left alone;
- the codes actually removed are written once to the append-only audit log
  (action system.boss_legacy_grants_removed, old_value.codes) so the reverse can restore EXACTLY
  them, nothing more. No row is written when nothing was removed (for example production, where the
  group was already emptied by its own history).

Reverse: reads the latest removal record of the Boss group and re-adds exactly those codes (then
appends system.boss_legacy_grants_restored so a second reverse restores nothing). With no record, or
no Boss group, it does nothing. It never creates the group or changes any membership.
"""

import importlib

from django.conf import settings
from django.db import migrations

_previous = importlib.import_module("apps.accounts.migrations.0030_role_governance_reconciliation")
_permission = importlib.import_module(
    "apps.accounts.migrations.0015_hr_iap_verification"
)._permission

BOSS = "Boss"
LEGACY_GRANTS = tuple(_previous.ROLE_PERMISSIONS[BOSS])
REMOVED_ACTION = "system.boss_legacy_grants_removed"
RESTORED_ACTION = "system.boss_legacy_grants_restored"


class BossGroupHasMembers(RuntimeError):
    """Raised (nothing changed) when a user still holds the retired Boss role."""


def _codes(group):
    return {
        f"{p.content_type.app_label}.{p.codename}"
        for p in group.permissions.select_related("content_type")
    }


def _write(apps, action, group, codes):
    AuditLog = apps.get_model("audit", "AuditLog")
    AuditLog.objects.create(
        action=action,
        entity_type="group",
        entity_id=str(group.pk),
        old_value={"codes": sorted(codes)},
        new_value=None,
        context={"migration": "accounts.0031_retire_boss_legacy_grants"},
    )


def remove_legacy_grants(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    group = Group.objects.filter(name=BOSS).first()
    if group is None:
        return
    User = apps.get_model(*settings.AUTH_USER_MODEL.split("."))
    if User.objects.filter(groups=group).exists():
        raise BossGroupHasMembers(
            "The retired Boss role still has members. Nothing was changed. Remove the role from "
            "those accounts deliberately (and decide who takes over its duties) before migrating."
        )
    removed = sorted(_codes(group) & set(LEGACY_GRANTS))
    if not removed:
        return
    group.permissions.remove(*[_permission(apps, code) for code in removed])
    _write(apps, REMOVED_ACTION, group, removed)


def restore_legacy_grants(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    group = Group.objects.filter(name=BOSS).first()
    if group is None:
        return
    AuditLog = apps.get_model("audit", "AuditLog")
    last = (
        AuditLog.objects.filter(
            action__in=[REMOVED_ACTION, RESTORED_ACTION],
            entity_type="group",
            entity_id=str(group.pk),
        )
        .order_by("-id")
        .first()
    )
    if last is None or last.action != REMOVED_ACTION:
        return  # nothing was removed by this migration (or it was already restored)
    codes = list((last.old_value or {}).get("codes", []))
    if codes:
        group.permissions.add(*[_permission(apps, code) for code in codes])
        _write(apps, RESTORED_ACTION, group, codes)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0030_role_governance_reconciliation"),
        ("audit", "0002_append_only_trigger"),
    ]

    operations = [migrations.RunPython(remove_legacy_grants, restore_legacy_grants)]
