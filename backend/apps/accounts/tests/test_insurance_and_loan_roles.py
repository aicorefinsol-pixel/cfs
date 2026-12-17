"""Migration accounts 0023: the Insurance, Insurance Manager and Loan roles (Nov 2026).

Additive, reversible, grants exactly as documented; the Boss group's membership and the Admin
grants are untouched; the Loan role is own tasks / own responsibilities / create + assign task
only; the Insurance Manager role carries manage_renewals only."""

import importlib

import pytest
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.db.migrations.loader import MigrationLoader

from apps.accounts import roles
from apps.accounts.tests.factories import UserFactory
from apps.accounts.tests.legacy_boss import grant_legacy_boss_permissions

pytestmark = pytest.mark.django_db

MODULE = "apps.accounts.migrations.0023_insurance_and_loan_roles"
NEW_ROLES = {roles.INSURANCE, roles.INSURANCE_MANAGER, roles.LOAN}

DOCUMENTED = {
    "Insurance": {
        "insurance.access_prospects",
        "recurring.view_own_responsibilities",
        "tasks.view_own_tasks",
        "tasks.create_task",
        "tasks.assign",
    },
    "Insurance Manager": {"insurance.manage_renewals"},
    "Loan": {
        "tasks.view_own_tasks",
        "recurring.view_own_responsibilities",
        "tasks.create_task",
        "tasks.assign",
    },
}


def _migration():
    return importlib.import_module(MODULE)


def _codes(group):
    return {f"{p.content_type.app_label}.{p.codename}" for p in group.permissions.all()}


def _all_grants():
    return {group.name: _codes(group) for group in Group.objects.all()}


def _state_apps():
    return (
        MigrationLoader(connection)
        .project_state(("accounts", "0023_insurance_and_loan_roles"))
        .apps
    )


def test_the_three_roles_hold_exactly_the_documented_grants():
    for role, expected in DOCUMENTED.items():
        assert _codes(Group.objects.get(name=role)) == expected, role
        assert set(roles.ROLE_PERMISSIONS[role]) == expected, role
        assert {c for c in _migration().ADDED[role]} == expected, role


def test_the_new_roles_are_registered_and_start_with_no_members():
    assert NEW_ROLES <= set(roles.ROLE_NAMES)
    for role in NEW_ROLES:
        assert not Group.objects.get(name=role).user_set.exists(), role


def test_loan_is_own_tasks_own_responsibilities_and_create_assign_only():
    loan = _codes(Group.objects.get(name=roles.LOAN))
    assert loan == {
        "tasks.view_own_tasks",
        "recurring.view_own_responsibilities",
        "tasks.create_task",
        "tasks.assign",
    }
    forbidden_prefixes = (
        "insurance.",
        "clients.",
        "crm.",
        "leads.",
        "accounts.",
        "audit.",
        "org.",
        "performance.",
        "incentives.",
        "portfolio",
        "verification.",
    )
    assert not [c for c in loan if c.startswith(forbidden_prefixes)]
    for broad in (
        "tasks.view_all_tasks",
        "tasks.view_team_tasks",
        "tasks.manage_all_tasks",
        "tasks.delete_task",
        "recurring.view_all_responsibilities",
        "recurring.manage_all_responsibilities",
    ):
        assert broad not in loan


def test_a_loan_login_gets_no_permission_beyond_the_four():
    user = UserFactory(email="loan.user@example.com")
    user.groups.set(Group.objects.filter(name=roles.LOAN))
    assert set(user.get_all_permissions()) == DOCUMENTED["Loan"]
    assert not user.has_perm("insurance.access_prospects")


def test_the_insurance_manager_role_alone_carries_manage_renewals_and_nothing_else():
    assert _codes(Group.objects.get(name=roles.INSURANCE_MANAGER)) == {"insurance.manage_renewals"}
    # never an access grant: access comes only from the Insurance role
    assert "insurance.access_prospects" not in roles.ROLE_PERMISSIONS[roles.INSURANCE_MANAGER]
    user = UserFactory(email="mgr.only@example.com")
    user.groups.set(Group.objects.filter(name=roles.INSURANCE_MANAGER))
    assert not user.has_perm("insurance.access_prospects")


def test_no_other_role_holds_an_insurance_permission():
    for role, perms in roles.ROLE_PERMISSIONS.items():
        if role in (roles.INSURANCE, roles.INSURANCE_MANAGER):
            continue
        assert not [p for p in perms if p.startswith("insurance.")], role
    for name, codes in _all_grants().items():
        if name in (roles.INSURANCE, roles.INSURANCE_MANAGER):
            continue
        assert not [c for c in codes if c.startswith("insurance.")], name


def test_insurance_holds_no_user_audit_client_or_boss_permission():
    codes = _codes(Group.objects.get(name=roles.INSURANCE))
    assert not [
        c
        for c in codes
        if c.startswith(("accounts.", "audit.", "clients.", "crm.", "org.", "leads."))
    ]


def test_0023_is_additive_other_roles_have_the_same_frozen_grants_as_0022():
    previous = importlib.import_module(
        "apps.accounts.migrations.0022_portfolio_holdings_permissions"
    )
    frozen = _migration().ROLE_PERMISSIONS
    assert set(frozen) == set(previous.ROLE_PERMISSIONS) | NEW_ROLES
    for role, codes in previous.ROLE_PERMISSIONS.items():
        assert sorted(frozen[role]) == sorted(codes), role  # Admin, Boss, HR... untouched
    assert set(_migration().ADDED) == NEW_ROLES
    # 0025 (Dec 2026) later moved the Company Calendar grant from Admin to HR; nothing else differs.
    code = "calendars.manage_company_calendar"
    current = {k: sorted(v) for k, v in roles.ROLE_PERMISSIONS.items()}
    # since then accounts 0025 added one grant (RM Add Client, the RM role only)
    later = importlib.import_module("apps.accounts.migrations.0025_rm_add_client_permission")
    assert later.ADDED == {roles.RELATIONSHIP_MANAGER: [roles.PERM_ADD_OWN_CLIENT]}
    # and accounts 0030 (role governance: three grants to HR and Admin; Boss stays retired)
    final = importlib.import_module("apps.accounts.migrations.0030_role_governance_reconciliation")
    final_frozen = {k: sorted(v) for k, v in final.ROLE_PERMISSIONS.items()}
    # roles.py no longer defines the retired Boss role; the frozen copy keeps the legacy group
    assert {k: v for k, v in final_frozen.items() if k != roles.BOSS} == {
        k: sorted(
            [c for c in v if not (k == "HR" and c == code)] + ([code] if k == "Admin" else [])
        )
        for k, v in current.items()
    }
    assert {k: sorted(v) for k, v in later.ROLE_PERMISSIONS.items()} == {
        k: sorted(set(v) - set(final.ADDED.get(k, ()))) for k, v in final_frozen.items()
    }
    assert {k: sorted(v) for k, v in frozen.items()} == {
        k: sorted(set(v) - set(later.ADDED.get(k, ())) - set(final.ADDED.get(k, ())))
        for k, v in final_frozen.items()
    }


def test_0023_depends_on_0022_and_the_later_accounts_migrations_chain_to_one_leaf():
    migration_class = _migration().Migration
    assert ("accounts", "0022_portfolio_holdings_permissions") in migration_class.dependencies
    graph = MigrationLoader(connection).graph
    # Both 0025s (RM Add Client; HR Company Calendar), 0030 (role governance) and 0031 (Boss legacy
    # grants removed) are joined by the merge 0032, the leaf now
    leaf = ("accounts", "0032_merge_20261215_0851")
    assert graph.leaf_nodes("accounts") == [leaf]
    plan = graph.forwards_plan(leaf)
    assert ("accounts", "0025_hr_manages_company_calendar") in plan
    assert ("accounts", "0031_retire_boss_legacy_grants") in plan
    assert plan.index(("accounts", "0023_insurance_and_loan_roles")) < plan.index(
        ("accounts", "0024_role_grant_requests")
    )
    assert ("accounts", "0024_role_grant_requests") in plan


def test_reverse_removes_only_the_documented_grants_and_keeps_rows_and_other_roles():
    boss = UserFactory(email="the.boss@example.com")
    grant_legacy_boss_permissions()  # a LEGACY Boss account (the role is retired)
    boss.groups.set(Group.objects.filter(name__in=[roles.ADMIN, roles.BOSS]))
    other_before = {k: v for k, v in _all_grants().items() if k not in NEW_ROLES}
    groups_before, permissions_before = Group.objects.count(), Permission.objects.count()

    _migration().remove_grants(_state_apps(), None)

    for role in NEW_ROLES:
        assert _codes(Group.objects.get(name=role)) == set(), role
    assert {k: v for k, v in _all_grants().items() if k not in NEW_ROLES} == other_before
    assert Group.objects.count() == groups_before  # group rows are kept
    assert Permission.objects.count() == permissions_before  # permission rows are kept
    assert sorted(boss.role_names) == sorted([roles.ADMIN, roles.BOSS])

    # forward again restores exactly the same state (idempotent, reversible)
    _migration().add_grants(_state_apps(), None)
    _migration().add_grants(_state_apps(), None)
    for role, expected in DOCUMENTED.items():
        assert _codes(Group.objects.get(name=role)) == expected
    assert {k: v for k, v in _all_grants().items() if k not in NEW_ROLES} == other_before


def test_running_the_migration_never_changes_boss_membership_or_admin_grants():
    boss = UserFactory(email="boss.member@example.com")
    grant_legacy_boss_permissions()  # a LEGACY Boss account (the role is retired)
    boss.groups.set(Group.objects.filter(name__in=[roles.ADMIN, roles.BOSS]))
    admin_grants = _codes(Group.objects.get(name=roles.ADMIN))
    boss_grants = _codes(Group.objects.get(name=roles.BOSS))
    members = {g.name: set(g.user_set.values_list("pk", flat=True)) for g in Group.objects.all()}

    _migration().add_grants(_state_apps(), None)
    _migration().remove_grants(_state_apps(), None)
    _migration().add_grants(_state_apps(), None)

    assert _codes(Group.objects.get(name=roles.ADMIN)) == admin_grants
    assert _codes(Group.objects.get(name=roles.BOSS)) == boss_grants
    assert not [c for c in admin_grants if c.startswith("insurance.")]
    assert not [c for c in boss_grants if c.startswith("insurance.")]
    assert members == {
        g.name: set(g.user_set.values_list("pk", flat=True)) for g in Group.objects.all()
    }
    assert sorted(boss.role_names) == sorted([roles.ADMIN, roles.BOSS])


def test_the_new_roles_do_not_change_the_forbidden_role_pairs():
    assert sorted(roles.EXCLUSIVE_ROLE_PAIRS) == sorted(
        [
            (roles.RELATIONSHIP_MANAGER, roles.DIGITAL_MARKETING_EXECUTIVE),
            (roles.HR, roles.DIGITAL_MARKETING_EXECUTIVE),
            (roles.HR, roles.ADMIN),
            (roles.BOSS, roles.HR),
            (roles.BOSS, roles.RELATIONSHIP_MANAGER),
            (roles.BOSS, roles.DIGITAL_MARKETING_EXECUTIVE),
            (roles.MIS_EXECUTIVE, roles.RELATIONSHIP_MANAGER),
            (roles.MIS_EXECUTIVE, roles.DIGITAL_MARKETING_EXECUTIVE),
            (roles.MIS_EXECUTIVE, roles.HR),
        ]
    )


def test_the_roles_endpoint_lists_the_three_new_roles_with_their_grants(admin_client):
    body = {row["name"]: row["permissions"] for row in admin_client.get("/api/v1/roles/").json()}
    for role, expected in DOCUMENTED.items():
        assert set(body[role]) == expected


def test_an_admin_can_assign_the_new_roles_to_another_user_only(admin_client, make_user):
    target = make_user(roles.EMPLOYEE, email="target@example.com")
    for combo in (
        [roles.EMPLOYEE, roles.INSURANCE],
        [roles.EMPLOYEE, roles.LOAN],
    ):
        response = admin_client.patch(
            f"/api/v1/users/{target.pk}/", {"roles": combo}, format="json"
        )
        assert response.status_code == 200, response.content
        target.refresh_from_db()
        assert sorted(target.role_names) == sorted(combo)
    # Insurance Manager is no longer assignable here: it needs an approved role-grant request
    # (accounts.role_grants; tests in test_role_grants_*.py).
    response = admin_client.patch(
        f"/api/v1/users/{target.pk}/",
        {"roles": [roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER]},
        format="json",
    )
    assert response.status_code == 400
    assert response.json()["code"] == "insurance_manager_requires_approval"
    target.refresh_from_db()
    assert roles.INSURANCE_MANAGER not in target.role_names
