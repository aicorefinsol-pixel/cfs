"""BEFORE TRUNCATE protection of every snapshot-side table, each trigger tested ON ITS OWN.

backend/conftest.py DISABLES every TRUNCATE guard for the pytest session (the flush of transaction
tests truncates). The migration installs them enabled. For one test's own transaction (rolled back
at its end) exactly ONE guard is enabled again, so a refusal can only come from that trigger. The
rows of the fixtures were created in this same transaction, so their foreign-key checks are still
pending; PostgreSQL refuses ALTER TABLE while events are pending, hence SET CONSTRAINTS ALL
IMMEDIATE first (it runs those checks, it does not skip them). CASCADE is used because most of
these tables are referenced by another one; only the enabled guard can refuse."""

import pytest
from django.db import DatabaseError, transaction

from apps.portfolio_holdings.models import BaselineSnapshot, PilotClient, SnapshotEvent
from apps.portfolio_holdings.tests.conftest import (
    complete_units_draft,
    run,
    scalar,
)

pytestmark = pytest.mark.django_db

TABLES = [
    "portfolio_holdings_pilot_client",
    "portfolio_holdings_import_batch",
    "portfolio_holdings_snapshot",
    "portfolio_holdings_snapshot_line",
    "portfolio_holdings_snapshot_lot",
    "portfolio_holdings_snapshot_mandate",
    "portfolio_holdings_snapshot_evidence",
    "portfolio_holdings_snapshot_event",
    "portfolio_holdings_content_event",
    "portfolio_holdings_mandate_owner",
    "portfolio_holdings_legacy_provenance",
]


@pytest.fixture
def data(maker, pilot, product):
    from apps.portfolio_holdings.models import BaselineImportBatch

    BaselineImportBatch.objects.create(created_by=maker)
    from apps.portfolio_holdings.tests.conftest import add_mandate

    snapshot, line, lots = complete_units_draft(maker, pilot, product)
    add_mandate(snapshot, product)
    return snapshot


def enable(table):
    run("SET CONSTRAINTS ALL IMMEDIATE")
    run(f"ALTER TABLE {table} ENABLE TRIGGER {table}_no_truncate")
    state = scalar("SELECT tgenabled FROM pg_trigger WHERE tgname = %s", [f"{table}_no_truncate"])
    assert state in ("O", "A")


@pytest.mark.parametrize("table", TABLES)
def test_each_table_cannot_be_truncated_and_the_data_survives(data, table):
    enable(table)
    with pytest.raises(DatabaseError, match=f"{table} is never truncated"):
        with transaction.atomic():
            run(f"TRUNCATE {table} CASCADE")
    assert BaselineSnapshot.objects.count() == 1
    assert PilotClient.objects.count() == 1
    assert SnapshotEvent.objects.count() == 1


@pytest.mark.parametrize("table", TABLES)
def test_with_every_other_guard_still_off_only_the_enabled_one_refuses(data, table):
    """A statement that truncates the table is refused by ITS trigger and by no other: the guard
    of a different table (disabled in this session) is not what stops it."""
    enable(table)
    with pytest.raises(DatabaseError) as caught:
        with transaction.atomic():
            run(f"TRUNCATE {table} CASCADE")
    message = str(caught.value)
    assert f"{table} is never truncated" in message
    others = [t for t in TABLES if t != table and f"{t} is never truncated" in message]
    # a longer table name that starts with this one (snapshot / snapshot_line ...) is not "another"
    assert all(t.startswith(table) for t in others)


def test_every_protection_trigger_and_function_exists():
    names = {row[0] for row in run("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")}
    expected = {f"{table}_no_truncate" for table in TABLES} | {
        "portfolio_holdings_snapshot_guard",
        "portfolio_holdings_snapshot_event_writer",
        "portfolio_holdings_snapshot_completeness",
        "portfolio_holdings_snapshot_event_guard",
        "portfolio_holdings_line_guard",
        "portfolio_holdings_lot_guard",
        "portfolio_holdings_mandate_guard",
        "portfolio_holdings_evidence_guard",
        "portfolio_holdings_pilot_guard",
        "portfolio_holdings_import_batch_no_delete",
        "portfolio_holdings_content_event_guard",
        "portfolio_holdings_mandate_owner_guard",
        "portfolio_holdings_legacy_provenance_guard",
        "portfolio_holdings_one_verified",
    }
    assert expected <= names
    # the completeness check is a DEFERRABLE INITIALLY DEFERRED constraint trigger
    deferrable, initially = run(
        "SELECT tgdeferrable, tginitdeferred FROM pg_trigger "
        "WHERE tgname = 'portfolio_holdings_snapshot_completeness'"
    )[0]
    assert deferrable and initially
