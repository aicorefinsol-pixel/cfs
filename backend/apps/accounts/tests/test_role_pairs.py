"""F-05 (18 Oct, round 2): direct tests for the forbidden role combinations (approved O-11, D-01,
D-03, D-05). Every pair is refused when it is newly created - through the service and through
the users API - and nothing is written. An existing legacy combination is never silently
broken by an unrelated edit (the pre-check reports it instead)."""

import pytest

from apps.accounts import roles, services
from apps.accounts.models import User
from apps.audit import actions
from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError

pytestmark = pytest.mark.django_db
USERS = "/api/v1/users/"
PASSWORD = "Jaipur-Ledger-Blue-77"

# The approved list, written out literally so a change to roles.py cannot pass unnoticed.
FORBIDDEN = [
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


# Boss is retired (not in roles.ROLE_NAMES): its three legacy pairs stay listed above but can no
# longer be reached, because the role itself is refused first. The other six remain live.
ACTIVE_PAIRS = [pair for pair in FORBIDDEN if roles.BOSS not in pair]


@pytest.fixture
def boss(make_user):
    return make_user(roles.ADMIN, roles.BOSS, email="boss@example.com")


def test_the_forbidden_list_is_exactly_the_approved_one():
    assert sorted(roles.EXCLUSIVE_ROLE_PAIRS) == sorted(FORBIDDEN)


def test_the_retired_boss_role_is_refused_before_any_pair_rule(boss):
    with pytest.raises(FieldValidationError) as refused:
        services.create_user(
            actor=boss,
            email="new@example.com",
            roles=[roles.ADMIN, roles.BOSS],
            password=PASSWORD,
        )
    assert refused.value.code != "role_conflict"
    assert not User.objects.filter(email="new@example.com").exists()


@pytest.mark.parametrize("pair", ACTIVE_PAIRS, ids=lambda p: f"{p[0]}+{p[1]}")
def test_each_forbidden_pair_is_refused_on_create(boss, pair):
    # A legacy Boss actor satisfies the Boss-authority guard; only the pair rule decides.
    with pytest.raises(FieldValidationError) as refused:
        services.create_user(
            actor=boss, email="new@example.com", roles=list(pair), password=PASSWORD
        )
    assert refused.value.code == "role_conflict"
    assert any(pair[0] in m and pair[1] in m for m in refused.value.fields["roles"])
    assert not User.objects.filter(email="new@example.com").exists()
    assert not AuditLog.objects.filter(action=actions.USER_CREATED).exists()


@pytest.mark.parametrize("pair", ACTIVE_PAIRS, ids=lambda p: f"{p[0]}+{p[1]}")
def test_each_forbidden_pair_is_refused_when_a_role_is_added(boss, make_user, pair):
    user = make_user(pair[1], email="held@example.com")
    with pytest.raises(FieldValidationError) as refused:
        services.update_user(actor=boss, user=user, roles=list(pair))
    assert refused.value.code == "role_conflict"
    user.refresh_from_db()
    assert user.role_names == [pair[1]]
    assert not AuditLog.objects.filter(action=actions.USER_ROLE_CHANGED).exists()


@pytest.mark.parametrize(
    "pair",
    [
        (roles.HR, roles.ADMIN),
        (roles.MIS_EXECUTIVE, roles.RELATIONSHIP_MANAGER),
        (roles.MIS_EXECUTIVE, roles.HR),
    ],
)
def test_the_users_api_refuses_a_forbidden_pair(admin_client, pair):
    response = admin_client.post(
        USERS, {"email": "api@example.com", "roles": list(pair), "password": PASSWORD}
    )
    assert response.status_code == 400
    assert response.json()["code"] == "role_conflict"
    assert not User.objects.filter(email="api@example.com").exists()


@pytest.mark.parametrize(
    "combination",
    [
        (roles.EMPLOYEE, roles.RELATIONSHIP_MANAGER),
        (roles.EMPLOYEE, roles.DIGITAL_MARKETING_EXECUTIVE),
        (roles.EMPLOYEE, roles.MIS_EXECUTIVE),
        (roles.ADMIN, roles.MIS_EXECUTIVE),
    ],
)
def test_allowed_combinations_are_accepted(boss, combination):
    user = services.create_user(
        actor=boss, email="ok@example.com", roles=list(combination), password=PASSWORD
    )
    assert sorted(user.role_names) == sorted(combination)


def test_an_existing_legacy_pair_is_not_broken_by_an_unrelated_edit(admin_client, make_user):
    """Created before the rule (directly in the database). Editing the name, or saving the same
    roles again, is allowed; the pre-check lists such users so they are fixed deliberately."""
    legacy = make_user(roles.HR, roles.ADMIN, email="legacy@example.com")
    renamed = admin_client.patch(f"{USERS}{legacy.pk}/", {"first_name": "Legacy"})
    assert renamed.status_code == 200
    same = admin_client.patch(f"{USERS}{legacy.pk}/", {"roles": [roles.HR, roles.ADMIN]})
    assert same.status_code == 200
    legacy.refresh_from_db()
    assert sorted(legacy.role_names) == sorted([roles.HR, roles.ADMIN])
