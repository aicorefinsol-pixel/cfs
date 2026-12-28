import pytest

from apps.accounts import roles


@pytest.fixture
def admin_api(client_for, make_user):
    """The Admin who watches. No employee record, as in production."""
    return client_for(make_user(roles.ADMIN, email="watcher@example.com"))
