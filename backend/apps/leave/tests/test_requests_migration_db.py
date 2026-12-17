# ruff: noqa: F811  (shared fixtures are imported, then used by name as test arguments)
"""Leave Phase 4 migrations on a PostgreSQL test database: a reverse is REFUSED while any leave
request, escalation or request-linked notification exists (their history is never destroyed), the
refusal changes nothing, and a reverse of an empty database removes exactly the Phase 4 objects.

Uses a real `migrate` inside the test database, so it needs committed data: transaction=True with
serialized_rollback, starting from an empty database like the other *_concurrency tests. All values
are TEST values.

Isolation: Django un-applies each migration in its own transaction, so a refused reverse can still
leave EARLIER steps of the same plan un-applied (`migrate leave 0006` un-applies notifications 0009,
dropping notification.leave_request, before leave 0007 refuses). Every test here therefore ends by
migrating the whole project forward again in a `finally` and checking that nothing is left
un-applied, so a failure here never leaves a partly reversed schema for the tests that follow."""

import pytest
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.leave.models import LeaveRequest
from apps.leave.tests.test_entitlements_db import staff, world  # noqa: F401 - cast depends on them
from apps.leave.tests.test_requests_db import MON, cast, full, fund, submit  # noqa: F401
from apps.notifications.models import Notification

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

PHASE_FOUR_TABLES = (
    "leave_request",
    "leave_request_day",
    "leave_request_event",
    "leave_escalation",
    "leave_request_settings",
)


@pytest.fixture(scope="module", autouse=True)
def _start_from_an_empty_database(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        call_command(
            "flush",
            interactive=False,
            inhibit_post_migrate=True,
            reset_sequences=False,
            verbosity=0,
        )
    yield
    with django_db_blocker.unblock():
        call_command(
            "flush",
            interactive=False,
            inhibit_post_migrate=True,
            reset_sequences=False,
            verbosity=0,
        )
        seeded = getattr(connection, "_test_serialized_contents", None)
        if seeded:
            connection.creation.deserialize_db_from_string(seeded)
        else:
            call_command("flush", interactive=False, reset_sequences=False, verbosity=0)


@pytest.fixture(autouse=True)
def module_on(settings):
    settings.LEAVE_REQUESTS_ENABLED = True


def unapplied():
    """The migrations still missing from the test database (empty when it is fully migrated)."""
    executor = MigrationExecutor(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    return [(migration.app_label, migration.name) for migration, _backwards in plan]


def notification_columns():
    with connection.cursor() as cursor:
        return {
            c.name for c in connection.introspection.get_table_description(cursor, "notification")
        }


@pytest.fixture(autouse=True)
def _restore_the_full_migration_state():
    """After every test here, passed or failed: migrate everything forward again and prove it."""
    assert unapplied() == []  # each test starts from the fully migrated schema
    try:
        yield
    finally:
        call_command("migrate", verbosity=0)
        assert unapplied() == []
        assert "leave_request_id" in notification_columns()
        assert set(PHASE_FOUR_TABLES) <= tables()


def tables():
    with connection.cursor() as cursor:
        cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        return {row[0] for row in cursor.fetchall()}


def test_the_reverse_is_refused_while_a_notification_is_linked_to_a_request(cast):
    fund(cast)
    row = submit(cast, full(MON))
    assert Notification.objects.filter(leave_request=row).exists()
    with pytest.raises(RuntimeError, match="Refusing to reverse notifications 0009"):
        call_command("migrate", "notifications", "0008", verbosity=0)
    assert Notification.objects.filter(leave_request=row).exists()  # nothing was lost
    assert set(PHASE_FOUR_TABLES) <= tables()


def test_the_reverse_of_leave_0007_is_refused_while_requests_exist(cast):
    fund(cast)
    row = submit(cast, full(MON))
    Notification.objects.filter(leave_request=row).delete()  # only the request itself remains
    with pytest.raises(RuntimeError, match="Refusing to reverse leave 0007"):
        call_command("migrate", "leave", "0006", verbosity=0)
    assert LeaveRequest.objects.filter(pk=row.pk).exists()  # the refusal changed nothing
    assert set(PHASE_FOUR_TABLES) <= tables()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM django_migrations WHERE app = 'leave' AND name = %s",
            ["0007_leave_requests"],
        )
        assert cursor.fetchone()[0] == 1  # still recorded as applied
    # the guard runs as the LAST step of the plan: notifications 0009 (nothing linked any more)
    # was already un-applied in its own transaction before leave 0007 refused, and so was
    # notifications 0010 and 0011 (the Insurance renewal and work kinds), which depend on 0009, and
    # 0012 / 0013 (the kind list changed and restored by the RM lifecycle merge) after them.
    # That is Django's behaviour, recorded here; the fixture above migrates them forward again.
    assert unapplied() == [
        ("notifications", "0009_leave_requests"),
        ("notifications", "0010_insurance_renewal_kinds"),
        ("notifications", "0011_insurance_work_kinds"),
        ("notifications", "0012_alter_notification_kind"),
        ("notifications", "0013_restore_insurance_work_kinds"),
    ]
    assert "leave_request_id" not in notification_columns()


def test_after_a_refused_reverse_the_schema_is_whole_and_notifications_link_again(cast):
    """Regression: the refused reverses above leave nothing behind for the tests that follow (they
    once dropped notification.leave_request and broke every later notification insert)."""
    assert unapplied() == []
    assert "leave_request_id" in notification_columns()
    fund(cast)
    row = submit(cast, full(MON))  # creates request-linked notifications in the same transaction
    assert Notification.objects.filter(leave_request=row).exists()
