"""Boss role (D-01), now RETIRED: the assignment command refuses, nobody is made Boss, Boss
cannot be granted through user management; the retained guards still protect any legacy
Boss account."""

from io import StringIO

import pytest
from django.contrib.auth.models import Group
from django.core.management import CommandError, call_command

from apps.accounts import roles, services
from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError

pytestmark = pytest.mark.django_db


def test_no_one_is_boss_after_migrations(admin_user):
    assert not Group.objects.get(name=roles.BOSS).user_set.exists()
    assert not admin_user.has_perm("accounts.manage_boss_role")


def test_assign_initial_boss_is_retired_it_refuses_with_and_without_apply(admin_user):
    for extra in ([], ["--apply"]):
        out, err = StringIO(), StringIO()
        with pytest.raises(CommandError):
            call_command(
                "assign_initial_boss",
                "--email",
                "admin@example.com",
                *extra,
                stdout=out,
                stderr=err,
            )
        assert "retired" in err.getvalue()
    assert not admin_user.groups.filter(name=roles.BOSS).exists()
    assert not Group.objects.get(name=roles.BOSS).user_set.exists()
    assert not AuditLog.objects.filter(action="system.initial_boss_assigned").exists()
    result = services.assign_initial_boss(email="admin@example.com", apply=True)
    assert result["applied"] is False and result["problems"] == [services.BOSS_RETIRED_MESSAGE]


@pytest.mark.parametrize("problem", ["missing", "inactive", "not_admin"])
def test_assign_initial_boss_stops_on_inconsistent_account(make_user, problem):
    if problem == "inactive":
        make_user(roles.ADMIN, email="admin@example.com", is_active=False)
    elif problem == "not_admin":
        make_user(roles.HR, email="admin@example.com")
    with pytest.raises(CommandError):
        call_command(
            "assign_initial_boss", "--email", "admin@example.com", "--apply", stdout=StringIO()
        )
    assert not Group.objects.get(name=roles.BOSS).user_set.exists()


def test_admin_cannot_grant_boss_through_the_users_api(admin_client, make_user):
    target = make_user(roles.ADMIN, email="other-admin@example.com")
    r = admin_client.patch(
        f"/api/v1/users/{target.pk}/",
        {"roles": [roles.ADMIN, roles.BOSS], "version": 1},
        format="json",
    )
    # Boss is retired: it is no longer a valid role choice, so the API refuses it outright.
    assert r.status_code == 400
    assert not target.groups.filter(name=roles.BOSS).exists()
    created = admin_client.post(
        "/api/v1/users/",
        {"email": "new@example.com", "password": "Ledger-Proxy-2026", "roles": [roles.BOSS]},
        format="json",
    )
    assert created.status_code == 400
    assert not User.objects.filter(email="new@example.com").exists()


def test_boss_is_retired_user_management_no_longer_grants_it_and_the_last_one_stays(
    make_user, client_for
):
    """Boss is no longer a defined role (roles.ROLE_NAMES): even a legacy Boss holder cannot grant
    it through user management, and the last legacy Boss still cannot lose the group."""
    boss = make_user(roles.ADMIN, roles.BOSS, email="boss@example.com")
    other = make_user(roles.ADMIN, email="second@example.com")
    assert roles.BOSS not in roles.ROLE_NAMES
    with pytest.raises(FieldValidationError):
        services.update_user(actor=boss, user=other, roles=[roles.ADMIN, roles.BOSS])
    assert not other.groups.filter(name=roles.BOSS).exists()
    with pytest.raises(services.LastBossProtected):
        services.update_user(actor=boss, user=boss, roles=[roles.ADMIN])


def test_admin_cannot_reset_the_boss_password(make_user, admin_user):
    boss = make_user(roles.ADMIN, roles.BOSS, email="boss@example.com")
    with pytest.raises(services.BossAuthorityRequired):
        services.set_password_by_admin(actor=admin_user, user=boss, password="Another-Pass-2026")


def test_last_active_admin_cannot_remove_own_admin_role_or_be_deactivated(admin_user):
    """A-4: user management can never leave the company with no active Admin."""
    with pytest.raises(services.LastAdminProtected):
        services.update_user(actor=admin_user, user=admin_user, roles=[roles.EMPLOYEE])
    with pytest.raises(services.LastAdminProtected):
        services.update_user(actor=admin_user, user=admin_user, is_active=False)
    admin_user.refresh_from_db()
    assert admin_user.is_active and admin_user.groups.filter(name=roles.ADMIN).exists()


def test_an_admin_can_be_removed_while_another_active_admin_remains(admin_user, make_user):
    other = make_user(roles.ADMIN, email="second@example.com")
    services.update_user(actor=admin_user, user=other, is_active=False)
    other.refresh_from_db()
    assert not other.is_active
    with pytest.raises(services.LastAdminProtected):  # the remaining one is now the last
        services.update_user(actor=admin_user, user=admin_user, roles=[roles.HR])
