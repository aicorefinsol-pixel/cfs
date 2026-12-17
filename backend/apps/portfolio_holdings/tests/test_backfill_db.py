"""Migration 0005 backfill against a real database: ownership from the earliest SUBMITTED event of
EVERY previously submitted snapshot (any status, proven by the digest), recoverable authorship, and
a
safe refusal - with a report and no change - on a conflict or an unrecoverable history.

The migration runs the backfill BEFORE its new triggers exist; here they exist, so each test removes
what the live triggers just wrote (with triggers bypassed, exactly like a database that predates
them) and then calls the migration's own function."""

import importlib
from types import SimpleNamespace

import pytest
from django.apps import apps as django_apps
from django.db import connection

from apps.portfolio_holdings.models import (
    BaselineSnapshot,
    MandateReferenceOwner,
    SnapshotContentEvent,
    SnapshotEvent,
    SnapshotLegacyProvenance,
)
from apps.portfolio_holdings.tests.conftest import (
    add_evidence,
    add_mandate,
    move,
    new_snapshot,
    run,
    settle,
)

pytestmark = pytest.mark.django_db
MODULE = importlib.import_module(
    "apps.portfolio_holdings.migrations.0005_authorship_independence_mandate_ownership"
)


def _fake_schema_editor():
    def execute(sql):
        with connection.cursor() as cursor:
            cursor.execute(sql)

    return SimpleNamespace(connection=connection, execute=execute)


def _become_a_historical_database():
    """Forget what the new triggers recorded: ownership, authorship, provenance (bypassing
    triggers)."""
    run("SET LOCAL session_replication_role = replica")
    run("DELETE FROM portfolio_holdings_mandate_owner")
    run("DELETE FROM portfolio_holdings_content_event")
    run("DELETE FROM portfolio_holdings_legacy_provenance")
    run("SET LOCAL session_replication_role = origin")


def _backfill():
    run(
        "SET LOCAL session_replication_role = replica"
    )  # the real migration runs before the triggers
    try:
        MODULE.backfill_history(django_apps, _fake_schema_editor())
    finally:
        run("SET LOCAL session_replication_role = origin")


def _mandate_draft(maker, client, product, reference="UMRN-1"):
    snapshot = new_snapshot(maker, client)
    mandate = add_mandate(snapshot, product, reference=reference)
    add_evidence(maker, mandate_line=mandate)
    return snapshot


def _first_submission_time(snapshot):
    return (
        SnapshotEvent.objects.filter(snapshot=snapshot, action="SUBMITTED")
        .order_by("created_at", "id")
        .first()
        .created_at
    )


def test_ownership_authorship_and_provenance_are_rebuilt_from_the_history(maker, pilot, product):
    snapshot = _mandate_draft(maker, pilot, product)
    move(snapshot, maker, "PENDING", "Submitted")
    settle()
    _become_a_historical_database()
    assert not MandateReferenceOwner.objects.exists()
    _backfill()
    owner = MandateReferenceOwner.objects.get()
    assert (owner.client_id, owner.reference_key, owner.first_snapshot_id) == (
        pilot.pk,
        "UMRN-1",
        snapshot.pk,
    )
    assert owner.created_at == _first_submission_time(snapshot)  # the earliest submission event
    authored = list(
        SnapshotContentEvent.objects.values_list("content_kind", "operation", "actor_id")
    )
    assert authored == [("EVIDENCE", "ADD", maker.pk)]  # only what was really recorded
    assert list(SnapshotLegacyProvenance.objects.values_list("snapshot_id", flat=True)) == [
        snapshot.pk  # its mandate line has no recorded author: marked incomplete, never invented
    ]
    assert BaselineSnapshot.objects.get(pk=snapshot.pk).status == "PENDING"  # kept unchanged


def test_a_snapshot_returned_to_draft_without_changes_still_proves_its_first_submission(
    maker, verifier, pilot, product
):
    snapshot = _mandate_draft(maker, pilot, product)
    snapshot = move(snapshot, maker, "PENDING", "Submitted")
    settle()
    move(snapshot, verifier, "DRAFT", "Needs a date")  # returned: now a DRAFT, content unchanged
    _become_a_historical_database()
    _backfill()
    owner = MandateReferenceOwner.objects.get()
    assert owner.client_id == pilot.pk and owner.created_at == _first_submission_time(snapshot)


def test_a_withdrawn_snapshot_that_was_submitted_earlier_is_included_too(
    maker, verifier, pilot, product
):
    snapshot = _mandate_draft(maker, pilot, product)
    snapshot = move(snapshot, maker, "PENDING", "Submitted")
    settle()
    snapshot = move(snapshot, verifier, "DRAFT", "Returned")
    move(snapshot, maker, "WITHDRAWN", "Dropped")
    _become_a_historical_database()
    _backfill()
    assert MandateReferenceOwner.objects.get().client_id == pilot.pk  # not released by withdrawal


def test_the_earliest_submission_is_used_when_the_content_has_not_changed(
    maker, verifier, pilot, product
):
    snapshot = _mandate_draft(maker, pilot, product)
    snapshot = move(snapshot, maker, "PENDING", "First")
    settle()
    snapshot = move(snapshot, verifier, "DRAFT", "Returned")
    snapshot = move(snapshot, maker, "PENDING", "Second, identical content")
    settle()
    _become_a_historical_database()
    _backfill()
    assert MandateReferenceOwner.objects.get().created_at == _first_submission_time(snapshot)
    assert SnapshotEvent.objects.filter(snapshot=snapshot, action="SUBMITTED").count() == 2


def test_content_changed_after_the_earliest_submission_fails_with_a_report_and_changes_nothing(
    maker, verifier, pilot, product
):
    snapshot = _mandate_draft(maker, pilot, product)
    snapshot = move(snapshot, maker, "PENDING", "First")
    settle()
    snapshot = move(snapshot, verifier, "DRAFT", "Returned")
    add_mandate(snapshot, product, reference="UMRN-2")  # edited after the first submission
    _become_a_historical_database()
    with pytest.raises(RuntimeError) as caught:
        _backfill()
    report = str(caught.value)
    assert "UNRESOLVED" in report and f"snapshot {snapshot.pk}" in report
    assert "EARLIEST submission" in report and "never chooses an owner" in report
    assert not MandateReferenceOwner.objects.exists()
    assert not SnapshotLegacyProvenance.objects.exists()


def test_the_same_reference_for_two_clients_fails_with_a_conflict_report(
    maker, pilot, second_pilot, product
):
    first = _mandate_draft(maker, pilot, product)
    move(first, maker, "PENDING", "Submitted")
    settle()
    _become_a_historical_database()  # as if the older rules had let both clients submit it
    second = _mandate_draft(maker, second_pilot, product)
    move(second, maker, "PENDING", "Submitted")
    settle()
    _become_a_historical_database()
    with pytest.raises(RuntimeError) as caught:
        _backfill()
    report = str(caught.value)
    assert "CONFLICT" in report and "UMRN-1" in report
    assert f"client {pilot.pk} via snapshot {first.pk}" in report
    assert f"client {second_pilot.pk} via snapshot {second.pk}" in report
    assert not MandateReferenceOwner.objects.exists()  # nothing chosen, nothing written


def test_a_submitted_state_without_a_submitted_event_is_refused(maker, pilot, product):
    snapshot = _mandate_draft(maker, pilot, product)
    move(snapshot, maker, "PENDING", "Submitted")
    settle()
    _become_a_historical_database()
    run("SET LOCAL session_replication_role = replica")
    run("DELETE FROM portfolio_holdings_snapshot_event WHERE action = 'SUBMITTED'")
    run("SET LOCAL session_replication_role = origin")
    with pytest.raises(RuntimeError, match="no SUBMITTED event"):
        _backfill()


# --- strict, atomic and actionable
# ---------------------------------------------------------------------------


def test_the_migration_is_explicitly_atomic_and_the_backfill_writes_only_after_every_check():
    import inspect

    assert MODULE.Migration.atomic is True  # one PostgreSQL transaction: all or nothing
    source = inspect.getsource(MODULE.backfill_history)
    # every refusal comes BEFORE the first write (bulk_create), so a refusal has nothing to undo
    assert source.index("raise RuntimeError(format_conflict_report") < source.index("bulk_create")


def test_a_missing_earliest_submission_digest_is_unresolved_and_reported(maker, pilot, product):
    snapshot = _mandate_draft(maker, pilot, product)
    move(snapshot, maker, "PENDING", "Submitted")
    settle()
    _become_a_historical_database()
    run("SET LOCAL session_replication_role = replica")
    run(
        "UPDATE portfolio_holdings_snapshot_event SET content_digest = '' WHERE action = "
        "'SUBMITTED'"
    )
    run("SET LOCAL session_replication_role = origin")
    with pytest.raises(RuntimeError) as caught:
        _backfill()
    report = str(caught.value)
    assert "records no content digest" in report
    assert f"snapshot {snapshot.pk} (client {pilot.pk}, status PENDING)" in report  # actionable ids
    assert not MandateReferenceOwner.objects.exists()


@pytest.mark.parametrize("scenario", ["conflict", "returned_and_edited", "no_digest"])
def test_a_refused_backfill_leaves_no_partial_writes_in_any_table(
    scenario, maker, verifier, pilot, second_pilot, product
):
    first = _mandate_draft(maker, pilot, product)
    first = move(first, maker, "PENDING", "Submitted")
    settle()
    if scenario == "conflict":
        _become_a_historical_database()
        second = _mandate_draft(maker, second_pilot, product)
        move(second, maker, "PENDING", "Submitted")
        settle()
    elif scenario == "returned_and_edited":
        first = move(first, verifier, "DRAFT", "Returned")
        add_mandate(first, product, reference="UMRN-EDITED")
    else:
        run("SET LOCAL session_replication_role = replica")
        run("UPDATE portfolio_holdings_snapshot_event SET content_digest = ''")
        run("SET LOCAL session_replication_role = origin")
    _become_a_historical_database()
    with pytest.raises(RuntimeError):
        _backfill()
    for model in (MandateReferenceOwner, SnapshotContentEvent, SnapshotLegacyProvenance):
        assert not model.objects.exists(), (scenario, model.__name__)


def test_a_failure_after_the_inserts_rolls_back_every_write_inside_the_transaction(
    maker, pilot, product
):
    """What atomic = True gives: even if something fails AFTER the inserts (here, the final
    constraint
    check), the whole transaction - ownership, authorship and provenance rows - disappears."""
    from django.db import transaction

    snapshot = _mandate_draft(maker, pilot, product)
    move(snapshot, maker, "PENDING", "Submitted")
    settle()
    _become_a_historical_database()
    schema_editor = _fake_schema_editor()
    original = schema_editor.execute
    calls = []

    def failing(sql):
        calls.append(sql)
        if "IMMEDIATE" in sql:
            raise RuntimeError("simulated failure after the inserts")
        original(sql)

    schema_editor.execute = failing
    run("SET LOCAL session_replication_role = replica")
    with pytest.raises(RuntimeError, match="simulated failure"), transaction.atomic():
        MODULE.backfill_history(django_apps, schema_editor)
    run("SET LOCAL session_replication_role = origin")
    assert calls and not MandateReferenceOwner.objects.exists()
    assert (
        not SnapshotContentEvent.objects.exists() and not SnapshotLegacyProvenance.objects.exists()
    )
