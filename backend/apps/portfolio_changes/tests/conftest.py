import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission

from apps.accounts import roles
from apps.crm.models import ProductCategory
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.portfolio_changes import services


@pytest.fixture
def baseline_on(settings):
    """PORTFOLIO_BASELINE_ENABLED on (it is OFF everywhere else, including this test's default)."""
    settings.PORTFOLIO_BASELINE_ENABLED = True
    return settings


@pytest.fixture
def category(db):
    obj, _ = ProductCategory.objects.get_or_create(
        code="LUMPSUM_MF", defaults={"name": "Mutual fund lump sum"}
    )
    return obj


@pytest.fixture
def manager(make_user):
    """An Admin who is not a Boss holder: the only user kind who may manage the Product Master."""
    return make_user(roles.ADMIN, email="pm-admin@example.com")


@pytest.fixture
def boss_admin(make_user):
    """A Boss always also holds Admin, so it inherits manage_products through the group."""
    return make_user(roles.ADMIN, roles.BOSS, email="pm-boss@example.com")


@pytest.fixture
def ops_member(make_user):
    """An eligible Operations employee (active login, active OPS employee, no separated role)."""
    user = make_user(roles.EMPLOYEE, email="pm-ops@example.com")
    EmployeeFactory(user=user, email=user.email, department=Department.objects.get(code="OPS"))
    return user


@pytest.fixture
def permission_holder(make_user):
    """D-16: a NON-Admin who holds manage_products through a group of its own. The permission
    alone must never authorize anybody (the Admin group is not among its groups)."""
    permission = Permission.objects.get(
        content_type__app_label="portfolio_changes", codename="manage_products"
    )
    group = Group.objects.create(name="PM permission only (test)")
    group.permissions.add(permission)
    user = make_user(email="pm-permission-only@example.com")
    user.groups.add(group)
    return user


@pytest.fixture
def superuser_without_admin(make_user):
    """D-16: the superuser flag makes has_perm true for every permission; without Admin-group
    membership it must still not manage the Product Master (the application never sets the flag;
    this is a hand-set one)."""
    return make_user(email="pm-superuser@example.com", is_superuser=True)


@pytest.fixture
def roleless_user(make_user):
    """D-16: an active login with no role at all."""
    return make_user(email="pm-roleless@example.com")


# The four kinds of login that must never manage the Product Master, by fixture name (D-16).
# A test takes one with request.getfixturevalue(name).
REFUSED_KINDS = ("boss_admin", "permission_holder", "superuser_without_admin", "roleless_user")


@pytest.fixture
def fresh():
    """Reload a user so that its permission cache (has_perm caches per object) is empty."""

    def _fresh(user):
        return get_user_model().objects.get(pk=user.pk)

    return _fresh


# Example data only. The product-type list, the plan / option values and the identifier rules are
# open decisions: nothing validates these strings beyond a short upper-case code.
EXAMPLE = {
    "code": "EXAMPLE_FUND_A",
    "name": "Example Fund A",
    "product_type": "MUTUAL_FUND",
    "provider": "Example AMC",
    "plan": "REGULAR",
    "option": "GROWTH",
    "exit_load_disclosure": "Example disclosure text.",
    "reason": "Initial entry from the approved product list",
}


@pytest.fixture
def new_product(manager, category, settings):
    """Create a product through the service. The Product Master services refuse while the baseline
    flag is off, so the flag is on for this one call only and the test's own value is restored."""

    def _make(actor=None, **over):
        values = {**EXAMPLE, "category_id": category.pk, **over}
        had = hasattr(settings, "PORTFOLIO_BASELINE_ENABLED")
        before = getattr(settings, "PORTFOLIO_BASELINE_ENABLED", None)
        settings.PORTFOLIO_BASELINE_ENABLED = True
        try:
            return services.create_product(actor=actor or manager, **values)
        finally:
            if had:
                settings.PORTFOLIO_BASELINE_ENABLED = before
            else:
                del settings.PORTFOLIO_BASELINE_ENABLED

    return _make
