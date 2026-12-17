import pytest
from django.db import connection


@pytest.fixture
def required_guards_enabled(db):
    """Make the test database look like a real one to cfs_precheck.

    backend/conftest.py DISABLES every *_no_truncate guard for the pytest session (transaction=True
    tests flush with TRUNCATE), and cfs_precheck now requires them ENABLED. Inside the test's own
    transaction - PostgreSQL DDL is transactional, so it is rolled back when the test ends and the
    session state is restored - enable every trigger the precheck requires."""
    from apps.core.management.commands import cfs_precheck as precheck

    with connection.cursor() as cursor:
        for group in precheck.REQUIRED_TRIGGERS.values():
            for trigger, (table, _function, _type) in group.items():
                cursor.execute(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}")
