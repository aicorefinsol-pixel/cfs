"""The two Admin permissions (accounts 0022) and their explicit non-Boss checks.

A Boss always also holds Admin, so it INHERITS both permissions in its effective permission list;
the grant alone is therefore never enough, and access.py refuses a Boss explicitly. Making or
verifying a baseline is not a permission at all (it follows the Operations department rule), so
no role permission is tested for it here."""

import importlib

import pytest
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.db.migrations.loader import MigrationLoader

from apps.accounts import roles
from apps.portfolio_holdings import access, perms

pytestmark = pytest.mark.django_db
APPROVE = "portfolio_holdings.approve_pilot_scope"
RESOLVE = "portfolio_holdings.resolve_baseline_escalations"


def holders(code):
    app_label, codename = code.split(".")
    permission = Permission.objects.get(content_type__app_label=app_label, codename=codename)
    return sorted(Group.objects.filter(permissions=permission).values_list("name", flat=True))


def test_only_the_admin_group_holds_the_two_permissions_and_no_third_exists():
    assert holders(APPROVE) == ["Admin"] and holders(RESOLVE) == ["Admin"]
    assert APPROVE in roles.ROLE_PERMISSIONS[roles.ADMIN]
    assert RESOLVE in roles.ROLE_PERMISSIONS[roles.ADMIN]
    others = {n: p for n, p in roles.ROLE_PERMISSIONS.items() if n != roles.ADMIN}
    assert all(APPROVE not in p and RESOLVE not in p for p in others.values())
    # exactly two permissions belong to the app: acknowledging and manually resolving an
    # escalation are both covered by resolve_baseline_escalations
    codenames = set(
        Permission.objects.filter(content_type__app_label="portfolio_holdings").values_list(
            "codename", flat=True
        )
    )
    assert codenames == {"approve_pilot_scope", "resolve_baseline_escalations"}
    assert perms.APPROVE_PILOT_SCOPE == APPROVE and perms.RESOLVE_BASELINE_ESCALATIONS == RESOLVE


def test_a_non_boss_admin_has_both_permissions_and_passes_both_checks(admin_user):
    assert admin_user.has_perm(APPROVE) and admin_user.has_perm(RESOLVE)
    assert access.can_approve_pilot_scope(admin_user) is True
    assert access.can_resolve_baseline_escalations(admin_user) is True


def test_a_boss_inherits_the_permissions_but_fails_the_explicit_non_boss_checks(
    boss_admin, make_user
):
    assert boss_admin.has_perm(APPROVE) and boss_admin.has_perm(RESOLVE)  # inherited via Admin
    assert APPROVE in boss_admin.get_all_permissions()  # what /me would report
    assert access.can_approve_pilot_scope(boss_admin) is False
    assert access.can_resolve_baseline_escalations(boss_admin) is False
    boss_only = make_user(roles.BOSS, email="holdings-bossonly@example.com")
    assert not boss_only.has_perm(APPROVE)  # without the Admin role it has nothing at all
    assert access.can_approve_pilot_scope(boss_only) is False


def test_operations_employees_gain_neither_permission(maker, verifier, make_user):
    for user in (maker, verifier):
        assert not user.has_perm(APPROVE) and not user.has_perm(RESOLVE)
        assert access.can_approve_pilot_scope(user) is False
        assert access.can_resolve_baseline_escalations(user) is False
    for role in (
        roles.HR,
        roles.OPERATIONS_MANAGER,
        roles.MIS_EXECUTIVE,
        roles.RELATIONSHIP_MANAGER,
    ):
        user = make_user(role, email=f"holdings-{role[:3].lower()}@example.com")
        assert not user.has_perm(APPROVE) and not user.has_perm(RESOLVE)


def test_an_inactive_admin_and_an_anonymous_user_pass_neither_check(admin_user):
    admin_user.is_active = False
    admin_user.save(update_fields=["is_active"])
    assert access.can_approve_pilot_scope(admin_user) is False
    assert access.can_resolve_baseline_escalations(admin_user) is False
    assert access.can_approve_pilot_scope(None) is False
    assert access.can_resolve_baseline_escalations(None) is False


def test_the_grant_migration_adds_and_removes_exactly_those_two_grants():
    migration = importlib.import_module(
        "apps.accounts.migrations.0022_portfolio_holdings_permissions"
    )
    assert migration.ADDED == {"Admin": [APPROVE, RESOLVE]}
    # Re-run against migration-state models, not the live app registry.
    state = MigrationLoader(connection).project_state(
        ("accounts", "0022_portfolio_holdings_permissions")
    )

    def groups():
        return {
            g.name: sorted(f"{p.content_type.app_label}.{p.codename}" for p in g.permissions.all())
            for g in Group.objects.all()
        }

    before = groups()
    migration.remove_grant(state.apps, None)
    after = groups()
    assert holders(APPROVE) == [] and holders(RESOLVE) == []
    assert after["Admin"] == sorted(set(before["Admin"]) - {APPROVE, RESOLVE})
    assert {k: v for k, v in after.items() if k != "Admin"} == {
        k: v for k, v in before.items() if k != "Admin"
    }  # no other role changed
    migration.add_grant(state.apps, None)
    migration.add_grant(state.apps, None)  # idempotent
    assert groups() == before
