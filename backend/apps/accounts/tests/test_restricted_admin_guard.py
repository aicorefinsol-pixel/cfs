"""M-1: an Admin who also has Digital Marketing access cannot lift that restriction, or work
round it through user management. Another Admin without that access can."""

import pytest

from apps.accounts import roles, services
from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.crm.tests.intake_support import restrict
from apps.leads.internal import holds_marketing_access

pytestmark = pytest.mark.django_db
PASSWORD = "Wm7!quiet-orchard-lamp"
DME = roles.DIGITAL_MARKETING_EXECUTIVE


def _again(user):
    return User.objects.get(pk=user.pk)


@pytest.fixture
def restricted(make_user):
    return make_user(roles.ADMIN, DME, email="both@example.com")


@pytest.fixture
def clear(make_user):
    return make_user(roles.ADMIN, email="clear@example.com")


def _refused():
    return AuditLog.objects.filter(action="user.independent_admin_required")


def test_a_restricted_admin_cannot_remove_their_own_marketing_role(restricted, clear):
    with pytest.raises(services.IndependentAdminRequired):
        services.update_user(actor=restricted, user=restricted, roles=[roles.ADMIN])
    assert DME in _again(restricted).role_names
    assert _refused().count() == 1
    services.update_user(actor=clear, user=restricted, roles=[roles.ADMIN])
    assert DME not in _again(restricted).role_names


def test_a_restricted_admin_cannot_create_or_make_an_unrestricted_admin(
    restricted, clear, make_user
):
    with pytest.raises(services.IndependentAdminRequired):
        services.create_user(
            actor=restricted, email="new@example.com", roles=[roles.ADMIN], password=PASSWORD
        )
    assert not User.objects.filter(email="new@example.com").exists()
    plain = make_user(roles.EMPLOYEE, email="plain@example.com")
    with pytest.raises(services.IndependentAdminRequired):
        services.update_user(actor=restricted, user=plain, roles=[roles.ADMIN])
    other = make_user(roles.ADMIN, DME, email="other.both@example.com")
    with pytest.raises(services.IndependentAdminRequired):
        services.update_user(actor=restricted, user=other, roles=[roles.ADMIN])
    services.create_user(
        actor=clear, email="new@example.com", roles=[roles.ADMIN], password=PASSWORD
    )


def test_a_restricted_admin_cannot_take_over_an_unrestricted_admin(restricted, clear):
    with pytest.raises(services.IndependentAdminRequired):
        services.set_password_by_admin(actor=restricted, user=clear, password=PASSWORD)
    with pytest.raises(services.IndependentAdminRequired):
        services.update_user(actor=restricted, user=clear, email="moved@example.com")
    assert _again(clear).email == "clear@example.com"


def test_other_user_management_is_unchanged(restricted, make_user):
    created = services.create_user(
        actor=restricted, email="staff@example.com", roles=[roles.EMPLOYEE], password=PASSWORD
    )
    services.update_user(actor=restricted, user=created, first_name="Staff")
    services.create_user(
        actor=restricted,
        email="second.both@example.com",
        roles=[roles.ADMIN, DME],
        password=PASSWORD,
    )
    assert not _refused().exists()


# --- marketing access held outside the standard role --------------------------------------------


def test_saving_roles_cannot_drop_a_restriction_held_through_a_custom_group(make_user, clear):
    mine = restrict(make_user(roles.ADMIN, email="custom@example.com"), "group")
    with pytest.raises(services.IndependentAdminRequired):
        services.update_user(actor=mine, user=mine, roles=[roles.ADMIN])
    assert holds_marketing_access(_again(mine))
    assert _refused().count() == 1
    services.update_user(actor=clear, user=mine, roles=[roles.ADMIN])
    assert not holds_marketing_access(_again(mine))


def test_a_restricted_admin_cannot_unrestrict_another_custom_group_admin(restricted, make_user):
    other = restrict(make_user(roles.ADMIN, email="custom.other@example.com"), "group")
    with pytest.raises(services.IndependentAdminRequired):
        services.update_user(actor=restricted, user=other, roles=[roles.ADMIN])
    assert holds_marketing_access(_again(other))


def test_a_role_change_that_keeps_a_direct_restriction_is_allowed(make_user):
    mine = restrict(make_user(roles.ADMIN, email="direct@example.com"), "direct")
    services.update_user(actor=mine, user=mine, roles=[roles.ADMIN, roles.EMPLOYEE])
    assert holds_marketing_access(_again(mine))
    assert not _refused().exists()
