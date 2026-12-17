"""Role governance (owner decision, Nov 2026; accounts 0030_role_governance_reconciliation).

Boss stays retired. HR gets configure_hr_kpis and review_hr_performance, Admin gets
configure_incentives, Admin keeps the final Portfolio Review decision, accounts.manage_boss_role and
clients.update_kyc stay with nobody. The migration is additive, its reverse removes exactly its
three grants, and it neither reuses a production-only migration name nor touches any membership."""

import importlib

import pytest
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.db.migrations.loader import MigrationLoader

from apps.accounts import roles
from apps.accounts.models import User
from apps.clients import portfolio
from apps.org import department_access
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db

NAME = "0030_role_governance_reconciliation"
KEY = ("accounts", NAME)
HR_NEW = ("performance.configure_hr_kpis", "performance.review_hr_performance")
ADMIN_NEW = ("incentives.configure_incentives",)
ALL_NEW = (*HR_NEW, *ADMIN_NEW)
# The 17 migration names that exist only in the production history; never reused or renamed.
PRODUCTION_ONLY = {
    ("accounts", "0015_insurance_role"),
    ("accounts", "0016_retire_boss_merge_admin"),
    ("accounts", "0018_merge_boss_retirement_and_verification"),
    ("accounts", "0019_restore_admin_performance_permissions"),
    ("accounts", "0020_ensure_insurance_role_group"),
    ("accounts", "0021_insurance_manager_role"),
    ("accounts", "0022_insurance_view_own_responsibilities"),
    ("accounts", "0023_insurance_view_own_tasks"),
    ("accounts", "0024_insurance_task_assignment"),
    ("accounts", "0025_loan_role"),
    ("accounts", "0026_loan_task_assignment"),
    ("accounts", "0027_merge_loan_and_portfolio_review_lines"),
    ("accounts", "0028_admin_portfolio_final_decision"),
    ("accounts", "0029_alter_user_options"),
    ("notifications", "0007_insurance_renewal_kinds"),
    ("notifications", "0010_merge_insurance_and_leave_kinds"),
    ("notifications", "0011_notification_kind_union"),
}


def _migration():
    return importlib.import_module(f"apps.accounts.migrations.{NAME}")


def _state_apps():
    return MigrationLoader(connection).project_state(KEY).apps


def _codes(group):
    perms = group.permissions.select_related("content_type")
    return {f"{p.content_type.app_label}.{p.codename}" for p in perms}


def _snapshot():
    """Every group's grants and members, the group and permission rows, and the two labels."""
    return {
        "grants": {g.name: sorted(_codes(g)) for g in Group.objects.all()},
        "members": {
            g.name: sorted(g.user_set.values_list("pk", flat=True)) for g in Group.objects.all()
        },
        "groups": sorted(Group.objects.values_list("name", flat=True)),
        "permissions": Permission.objects.count(),
        "labels": dict(
            Permission.objects.filter(
                content_type__app_label="performance",
                codename__in=[c.split(".")[1] for c in HR_NEW],
            ).values_list("codename", "name")
        ),
    }


# --- the migration itself ----------------------------------------------------------------------


def test_the_name_is_new_and_no_production_only_name_is_reused_or_present():
    disk = set(MigrationLoader(None, ignore_no_migrations=True).disk_migrations)
    assert KEY in disk
    assert not (PRODUCTION_ONLY & disk)  # none of the 17 exists in this branch
    assert NAME not in {name for _, name in PRODUCTION_ONLY}


def test_it_follows_the_branch_chain_and_is_followed_by_the_boss_retirement_leaf():
    assert _migration().Migration.dependencies == [
        ("accounts", "0025_rm_add_client_permission"),
        ("performance", "0020_hr_permission_descriptions"),
    ]
    graph = MigrationLoader(connection).graph
    # 0032 joins this chain with the HR company-calendar branch
    # (accounts 0025_hr_manages_company_calendar)
    leaf = ("accounts", "0032_merge_20261215_0851")
    assert graph.leaf_nodes("accounts") == [leaf]
    assert ("accounts", "0031_retire_boss_legacy_grants") in graph.forwards_plan(leaf)
    assert KEY in graph.forwards_plan(leaf)
    assert ("accounts", "0025_rm_add_client_permission") in graph.forwards_plan(KEY)


def test_it_declares_exactly_the_three_approved_grants_and_nothing_else():
    assert _migration().ADDED == {
        "HR": list(HR_NEW),
        "Admin": list(ADMIN_NEW),
    }
    names = [type(op).__name__ for op in _migration().Migration.operations]
    assert names == ["RunPython"]  # no schema change, no model-state change, no data deletion
    # the permission wording is a state-only change of the performance app, one step earlier
    wording = importlib.import_module("apps.performance.migrations.0020_hr_permission_descriptions")
    assert wording.Migration.dependencies == [("performance", "0019_daily_progress")]
    assert [type(op).__name__ for op in wording.Migration.operations] == ["AlterModelOptions"]
    assert wording.Migration.operations[0].name == "kpiweightversion"
    graph = MigrationLoader(connection).graph
    leaves = [key for key in graph.leaf_nodes() if key[0] == "performance"]
    # 0024 (RM lifecycle) set the old wording back by mistake; 0025 restores exactly this wording
    leaf = ("performance", "0025_restore_hr_permission_labels")
    assert leaves == [leaf]
    assert ("performance", "0020_hr_permission_descriptions") in graph.forwards_plan(leaf)
    restore = importlib.import_module(f"apps.performance.migrations.{leaf[1]}").Migration
    assert [type(op).__name__ for op in restore.operations] == ["AlterModelOptions"]
    assert restore.operations[0].name == wording.Migration.operations[0].name
    assert restore.operations[0].options == wording.Migration.operations[0].options


def test_forward_adds_only_the_three_grants_and_reverse_removes_exactly_those():
    before = _snapshot()
    _migration().remove_grants(_state_apps(), None)
    after_reverse = _snapshot()
    removed = {
        role: sorted(set(before["grants"][role]) - set(after_reverse["grants"][role]))
        for role in before["grants"]
    }
    assert {k: v for k, v in removed.items() if v} == {
        "HR": sorted(HR_NEW),
        "Admin": sorted(ADMIN_NEW),
    }
    # nothing was added, no group or permission row was deleted, no membership changed
    for role in before["grants"]:
        assert set(after_reverse["grants"][role]) <= set(before["grants"][role]), role
    assert after_reverse["members"] == before["members"]
    assert after_reverse["groups"] == before["groups"]
    assert after_reverse["permissions"] == before["permissions"]
    assert set(after_reverse["labels"].values()) == {
        "Configure and activate the HR department's KPI plans (Boss)",
        "Review and finalize HR employees' months (Boss)",
    }
    # forward again (twice: idempotent) restores the original state exactly
    _migration().add_grants(_state_apps(), None)
    _migration().add_grants(_state_apps(), None)
    assert _snapshot() == before


def test_reverse_is_safe_when_a_group_is_missing_and_never_creates_one():
    Group.objects.filter(name="HR").delete()
    count = Group.objects.count()
    _migration().remove_grants(_state_apps(), None)
    assert Group.objects.count() == count
    assert not Group.objects.filter(name="HR").exists()


def test_a_hand_edited_label_is_not_overwritten():
    Permission.objects.filter(codename="configure_hr_kpis").update(name="Custom label")
    _migration().remove_grants(_state_apps(), None)
    _migration().add_grants(_state_apps(), None)
    assert Permission.objects.get(codename="configure_hr_kpis").name == "Custom label"


# --- the approved ownership --------------------------------------------------------------------


def test_hr_holds_the_two_hr_permissions_and_only_hr_does():
    hr = _codes(Group.objects.get(name=roles.HR))
    assert set(HR_NEW) <= hr
    for group in Group.objects.exclude(name__in=[roles.HR, roles.BOSS]):
        assert not (set(HR_NEW) & _codes(group)), group.name
    for code in HR_NEW:
        assert code in roles.ROLE_PERMISSIONS[roles.HR]
        assert [r for r, c in roles.ROLE_PERMISSIONS.items() if code in c] == [roles.HR]


def test_admin_holds_incentive_configuration_and_no_other_current_role_does():
    code = "incentives.configure_incentives"
    assert code in _codes(Group.objects.get(name=roles.ADMIN))
    assert [r for r, c in roles.ROLE_PERMISSIONS.items() if code in c] == [roles.ADMIN]


def test_the_user_level_checks_follow_the_roles(make_user):
    hr = make_user(roles.HR, email="hr.gov@example.com")
    admin = make_user(roles.ADMIN, email="admin.gov@example.com")
    assert hr.has_perm("performance.configure_hr_kpis")
    assert hr.has_perm("performance.review_hr_performance")
    assert not hr.has_perm("incentives.configure_incentives")
    assert admin.has_perm("incentives.configure_incentives")
    assert not admin.has_perm("performance.configure_hr_kpis")
    assert not admin.has_perm("performance.review_hr_performance")


def test_boss_is_retired_no_definition_no_default_grants_no_members_and_manage_boss_role_unused():
    assert roles.BOSS not in roles.ROLE_NAMES
    assert roles.BOSS not in roles.ROLE_PERMISSIONS
    assert not User.objects.filter(groups__name=roles.BOSS).exists()  # nobody is made Boss
    assert not [r for r, c in roles.ROLE_PERMISSIONS.items() if roles.PERM_MANAGE_BOSS_ROLE in c]
    for name in (roles.HR, roles.ADMIN):
        assert roles.PERM_MANAGE_BOSS_ROLE not in _codes(Group.objects.get(name=name))
    # the migration neither grants the Boss group anything nor touches its members
    assert roles.BOSS not in _migration().ADDED


def test_admin_keeps_the_final_portfolio_review_authority(make_user):
    admin = make_user(roles.ADMIN, email="admin.final@example.com")
    for code in (roles.PERM_APPROVE_PORTFOLIO_REVIEW, roles.PERM_RECOMMEND_PORTFOLIO_REVIEW):
        assert code in roles.ROLE_PERMISSIONS[roles.ADMIN]
        assert code in _codes(Group.objects.get(name=roles.ADMIN))
    assert portfolio.holds_final_authority(admin, roles.PERM_APPROVE_PORTFOLIO_REVIEW) is True
    assert not [
        r
        for r, c in roles.ROLE_PERMISSIONS.items()
        if r != roles.ADMIN and roles.PERM_APPROVE_PORTFOLIO_REVIEW in c
    ]


def test_the_kyc_permission_ownership_is_unchanged_nobody_holds_it():
    assert roles.PERM_UPDATE_KYC == "clients.update_kyc"
    assert not [r for r, c in roles.ROLE_PERMISSIONS.items() if roles.PERM_UPDATE_KYC in c]
    assert not Group.objects.filter(
        permissions__content_type__app_label="clients", permissions__codename="update_kyc"
    ).exists()
    assert roles.PERM_UPDATE_KYC not in sum(_migration().ADDED.values(), [])


def test_hr_holding_the_review_permission_gets_no_department_derived_verifier_access(make_user):
    assert "performance.review_hr_performance" in department_access.SEPARATED_PERMISSIONS
    hr = make_user(roles.HR, email="hr.sep@example.com")
    EmployeeFactory(user=hr, department=Department.objects.get(code="OPS"))
    hr = User.objects.get(pk=hr.pk)
    assert hr.has_perm("performance.review_hr_performance")
    assert department_access.department_code(hr) is None
    assert department_access.verifies_kyc(hr) is False
    assert not department_access.transaction_buckets(hr)


# --- accounts 0031: the legacy Boss grants are removed (group kept, memberships untouched) -------

RETIRE = "0031_retire_boss_legacy_grants"


def _retire():
    return importlib.import_module(f"apps.accounts.migrations.{RETIRE}")


def _retire_apps():
    return MigrationLoader(connection).project_state(("accounts", RETIRE)).apps


def _legacy_boss(codes=None):
    group = Group.objects.get(name=roles.BOSS)
    group.permissions.set(
        [
            Permission.objects.get(
                content_type__app_label=c.split(".")[0], codename=c.split(".")[1]
            )
            for c in (codes or _retire().LEGACY_GRANTS)
        ]
    )
    return group


def test_0031_depends_on_0030_and_the_audit_log_and_is_not_a_production_name():
    assert ("accounts", RETIRE) not in PRODUCTION_ONLY
    assert set(_retire().Migration.dependencies) == {
        KEY,
        ("audit", "0002_append_only_trigger"),
    }


def test_a_fresh_database_ends_with_an_empty_boss_group_that_still_exists():
    group = Group.objects.get(name=roles.BOSS)
    assert _codes(group) == set()
    assert not group.user_set.exists()


def test_0031_removes_only_the_legacy_grants_and_keeps_the_group_and_everything_else():
    group = _legacy_boss([*_retire().LEGACY_GRANTS, "tasks.view_own_tasks"])  # one extra, by hand
    before = {g.name: sorted(_codes(g)) for g in Group.objects.exclude(name=roles.BOSS)}
    groups, permissions = Group.objects.count(), Permission.objects.count()
    _retire().remove_legacy_grants(_retire_apps(), None)
    group.refresh_from_db()
    assert _codes(group) == {"tasks.view_own_tasks"}  # the hand-made grant stays
    assert {g.name: sorted(_codes(g)) for g in Group.objects.exclude(name=roles.BOSS)} == before
    assert (Group.objects.count(), Permission.objects.count()) == (groups, permissions)


def test_0031_aborts_without_any_change_when_the_boss_group_has_a_member(make_user):
    group = _legacy_boss()
    make_user(roles.ADMIN, email="legacy.boss@example.com").groups.add(group)
    granted = _codes(group)
    with pytest.raises(_retire().BossGroupHasMembers) as refused:
        _retire().remove_legacy_grants(_retire_apps(), None)
    assert "Nothing was changed" in str(refused.value)
    assert _codes(Group.objects.get(name=roles.BOSS)) == granted
    assert group.user_set.count() == 1


def test_0031_reverse_restores_exactly_what_it_removed_and_only_once():
    group = _legacy_boss(["accounts.manage_boss_role", "performance.configure_kpis"])
    _retire().remove_legacy_grants(_retire_apps(), None)
    assert _codes(group) == set()
    _retire().restore_legacy_grants(_retire_apps(), None)
    assert _codes(group) == {"accounts.manage_boss_role", "performance.configure_kpis"}
    group.permissions.clear()
    _retire().restore_legacy_grants(_retire_apps(), None)  # already restored: nothing again
    assert _codes(group) == set()


def test_the_fresh_database_bootstrap_event_records_exactly_the_removed_legacy_grants():
    """Migrating a fresh database removed the seeded Boss grants and left ONE append-only audit row
    naming exactly them (this is why audit-empty assumptions in other tests use a baseline)."""
    from apps.audit.models import AuditLog

    rows = AuditLog.objects.filter(action=_retire().REMOVED_ACTION, entity_type="group")
    first = rows.order_by("id").first()
    assert first is not None
    assert first.old_value == {"codes": sorted(_retire().LEGACY_GRANTS)}
    assert first.context == {"migration": "accounts.0031_retire_boss_legacy_grants"}


def test_0031_seeded_scenario_records_the_exact_codes_and_reverse_restores_exactly_those():
    from apps.audit.models import AuditLog

    group = _legacy_boss()  # the normal seeded state: every legacy grant held
    before = AuditLog.objects.filter(
        action__in=[_retire().REMOVED_ACTION, _retire().RESTORED_ACTION]
    ).count()
    _retire().remove_legacy_grants(_retire_apps(), None)
    assert _codes(group) == set()
    event = AuditLog.objects.filter(action=_retire().REMOVED_ACTION).order_by("-id").first()
    assert event.entity_id == str(group.pk)
    assert event.old_value == {"codes": sorted(_retire().LEGACY_GRANTS)}
    _retire().restore_legacy_grants(_retire_apps(), None)
    assert _codes(group) == set(_retire().LEGACY_GRANTS)
    restored = AuditLog.objects.filter(action=_retire().RESTORED_ACTION).order_by("-id").first()
    assert restored.old_value == event.old_value
    after = AuditLog.objects.filter(
        action__in=[_retire().REMOVED_ACTION, _retire().RESTORED_ACTION]
    ).count()
    assert after == before + 2  # exactly one removal event and one restore event


def test_0031_with_no_legacy_grants_removes_nothing_records_nothing_and_restores_nothing():
    """A genuine pre-migration state: a Boss group that never held a legacy grant (a new group, so
    no earlier removal record can belong to it). No audit row is deleted or hidden."""
    from apps.audit.models import AuditLog

    Group.objects.filter(name=roles.BOSS).delete()  # the migration-seeded group, rolled back
    group = Group.objects.create(name=roles.BOSS)
    assert _codes(group) == set()
    audit_before = AuditLog.objects.count()
    _retire().remove_legacy_grants(_retire_apps(), None)
    assert AuditLog.objects.count() == audit_before  # no removal event
    assert _codes(group) == set()
    _retire().restore_legacy_grants(_retire_apps(), None)
    assert AuditLog.objects.count() == audit_before  # and no restore event
    assert _codes(group) == set()  # reverse restores nothing


def test_0031_with_only_a_hand_made_grant_leaves_it_and_records_nothing():
    from apps.audit.models import AuditLog

    Group.objects.filter(name=roles.BOSS).delete()
    group = Group.objects.create(name=roles.BOSS)
    group.permissions.add(Permission.objects.get(codename="view_own_tasks"))
    audit_before = AuditLog.objects.count()
    _retire().remove_legacy_grants(_retire_apps(), None)
    assert _codes(group) == {"tasks.view_own_tasks"}
    assert AuditLog.objects.count() == audit_before


def test_0031_handles_a_missing_boss_group_in_both_directions():
    Group.objects.filter(name=roles.BOSS).delete()
    _retire().remove_legacy_grants(_retire_apps(), None)
    _retire().restore_legacy_grants(_retire_apps(), None)
    assert not Group.objects.filter(name=roles.BOSS).exists()  # never created here
