"""The stored result of a closed quarter and the database guards (Package 4, rules 4 and 9):
append-only
history, superseding corrections, immutable snapshots and a data-based reverse refusal."""

import importlib
from datetime import date, timedelta

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction

from apps.portfolio_review_kra import completion, snapshots
from apps.portfolio_review_kra.models import (
    QuarterAssignmentSnapshot,
    QuarterAssignmentSnapshotClient,
    QuarterCompletionResult,
)
from apps.portfolio_review_kra.quarters import Quarter
from apps.portfolio_review_kra.tests.helpers import ist, make_client, make_rm, review

pytestmark = pytest.mark.django_db

Q1 = Quarter(date(2027, 1, 1))
Q4_2026 = Quarter(date(2026, 10, 1))
START = Q1.start_at
BEFORE = START - timedelta(days=30)
CLOSED = Q1.end_at + timedelta(hours=1)


@pytest.fixture
def rm(make_user):
    return make_rm(make_user, "Ravi RM")


@pytest.fixture
def built(rm):
    """Two clients, one approved in Q1 2027; the snapshot and the closed-quarter result."""
    a, b = make_client(rm, BEFORE), make_client(rm, BEFORE)
    review(a, "APPROVED", decided_at=ist(2027, 2, 2, 10))
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    snapshot = QuarterAssignmentSnapshot.objects.get(rm=rm, quarter_start=Q1.start)
    completion.close_quarter(Q1, CLOSED)
    return snapshot, a, b


def _refused(fn):
    with pytest.raises(DatabaseError), transaction.atomic():
        fn()


# --- quarter close --------------------------------------------------------------------------------


def test_close_stores_one_result_per_snapshot_with_the_evidence(built):
    snapshot, a, _ = built
    result = snapshot.results.get()
    assert (result.sequence, result.basis, result.supersedes) == (1, "CLOSE", None)
    assert (result.numerator, result.denominator, str(result.percentage)) == (1, 2, "50.0000")
    assert result.counted_client_ids == [a.pk]
    assert result.evidence["clients"][0]["first_review_id"]
    assert result.is_official and result.assignment_data_status == "COMPLETE"
    assert result.computed_at == CLOSED and result.quarter_start == Q1.start


def test_close_is_idempotent_and_never_duplicates(built):
    snapshot, _, _ = built
    again = completion.close_quarter(Q1, CLOSED + timedelta(days=3))
    assert again == {"quarter": "2027Q1", "created": 0, "existing": 1}
    assert snapshot.results.count() == 1


def test_a_quarter_that_has_not_closed_is_refused(built):
    with pytest.raises(completion.ResultNotAllowed):
        completion.close_quarter(Q1, Q1.end_at - timedelta(microseconds=1))


def test_a_zero_client_result_is_na(rm):
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    completion.close_quarter(Q1, CLOSED)
    result = QuarterCompletionResult.objects.get(rm=rm)
    assert (result.numerator, result.denominator, result.percentage) == (0, 0, None)
    assert result.na_reason == "NO_ELIGIBLE_CLIENTS"


def test_a_q4_2026_result_is_informational_never_official(rm):
    make_client(rm, ist(2026, 8, 1, 10))
    snapshots.ensure_snapshots(Q4_2026, ist(2026, 11, 16, 9))
    completion.close_quarter(Q4_2026, ist(2027, 1, 1, 1))
    result = QuarterCompletionResult.objects.get(rm=rm, quarter_start=Q4_2026.start)
    assert result.is_official is False


def test_an_unresolved_snapshot_never_yields_an_official_result(rm):
    make_client(rm, BEFORE, assign=False)  # no assignment history: unproven
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    completion.close_quarter(Q1, CLOSED)
    result = QuarterCompletionResult.objects.get(rm=rm)
    assert result.assignment_data_status == "UNRESOLVED" and result.is_official is False


# --- corrections ----------------------------------------------------------------------------------


def test_a_correction_creates_a_superseding_result_and_keeps_the_old_one(built):
    snapshot, _, _ = built
    first = snapshot.results.get()
    second = completion.supersede_result(
        snapshot, CLOSED + timedelta(days=5), reason="Late data fix"
    )
    assert (second.sequence, second.basis, second.reason) == (2, "CORRECTION", "Late data fix")
    assert second.supersedes_id == first.pk
    first.refresh_from_db()
    assert (first.numerator, first.sequence) == (1, 1)  # untouched
    third = completion.supersede_result(snapshot, CLOSED + timedelta(days=6), reason="Second fix")
    assert (third.sequence, third.supersedes_id) == (3, second.pk)
    assert completion.latest_result(snapshot).pk == third.pk


def test_a_correction_needs_a_reason_a_stored_result_and_a_closed_quarter(built, rm):
    snapshot, _, _ = built
    with pytest.raises(completion.ResultNotAllowed):
        completion.supersede_result(snapshot, CLOSED, reason="   ")
    with pytest.raises(completion.ResultNotAllowed):
        completion.supersede_result(snapshot, Q1.end_at - timedelta(days=1), reason="early")
    QuarterCompletionResult.objects.filter(snapshot=snapshot)  # the first result exists
    other = QuarterAssignmentSnapshot.objects.get(pk=snapshot.pk)
    assert other.results.count() == 1


# --- append-only / immutable
# ---------------------------------------------------------------------------


def test_results_are_append_only(built):
    snapshot, _, _ = built
    result = snapshot.results.get()
    _refused(lambda: QuarterCompletionResult.objects.filter(pk=result.pk).update(numerator=2))
    _refused(lambda: QuarterCompletionResult.objects.filter(pk=result.pk).delete())


def test_snapshots_and_their_clients_are_immutable(built):
    snapshot, _, _ = built
    row = snapshot.clients.first()
    _refused(
        lambda: QuarterAssignmentSnapshot.objects.filter(pk=snapshot.pk).update(client_count=9)
    )
    _refused(lambda: QuarterAssignmentSnapshot.objects.filter(pk=snapshot.pk).delete())
    _refused(lambda: QuarterAssignmentSnapshotClient.objects.filter(pk=row.pk).delete())
    _refused(
        lambda: QuarterAssignmentSnapshotClient.objects.filter(pk=row.pk).update(
            client_id=row.client_id
        )
    )


def test_truncate_is_refused(built):
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")  # no pending deferred trigger events
        for table in ("prkra_snapshot", "prkra_snapshot_client", "prkra_result"):
            cursor.execute(f"ALTER TABLE {table} ENABLE TRIGGER {table}_no_truncate")
            with pytest.raises(DatabaseError), transaction.atomic():
                cursor.execute(f"TRUNCATE {table} CASCADE")
            cursor.execute(f"ALTER TABLE {table} DISABLE TRIGGER {table}_no_truncate")


def test_a_snapshot_is_one_per_quarter_and_rm(built, rm):
    snapshot, _, _ = built
    with pytest.raises(IntegrityError), transaction.atomic():
        QuarterAssignmentSnapshot.objects.create(
            quarter_start=Q1.start,
            rm=rm,
            source="SCHEDULED",
            is_official=True,
            taken_at=START,
            client_count=0,
            digest=snapshots.digest_of([]),
        )


def _new_snapshot(rm, **over):
    values = dict(
        quarter_start=Q1.start,
        rm=rm,
        source="SCHEDULED",
        is_official=True,
        taken_at=START + timedelta(hours=1),
        client_count=0,
        digest=snapshots.digest_of([]),
    )
    values.update(over)
    return QuarterAssignmentSnapshot.objects.create(**values)


@pytest.mark.parametrize(
    "over",
    [
        {"quarter_start": date(2027, 2, 1)},  # not a quarter start
        {"quarter_start": date(2026, 7, 1), "is_official": False},  # before Q4 2026: never invented
        {
            "quarter_start": date(2026, 10, 1),
            "is_official": True,
            "taken_at": ist(2026, 11, 1),
        },  # Q4 2026 is informational
        {
            "quarter_start": date(2027, 4, 1),
            "is_official": True,
            "taken_at": ist(2027, 3, 1),
        },  # taken before the quarter started
        {"assignment_data_status": "UNRESOLVED"},  # unresolved without any unproven client
        {"unresolved": [{"client_id": 1, "reason": "X"}]},  # unproven clients but marked COMPLETE
    ],
)
def test_the_database_refuses_an_invalid_snapshot(make_user, over):
    other = make_rm(make_user, "Other RM")
    with pytest.raises(DatabaseError), transaction.atomic():
        _new_snapshot(other, **over)


@pytest.mark.django_db(transaction=True)
def test_snapshot_clients_need_their_own_transaction_and_count_and_digest_must_match(make_user):
    """One transactional test (it flushes the seed data when it ends): committed state is needed to
    prove the txid rule and the commit-time count / digest check."""
    rm = make_rm(make_user, "Tx RM")
    client = make_client(rm, BEFORE)
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))  # committed
    snapshot = QuarterAssignmentSnapshot.objects.get(rm=rm)
    other = make_client(rm, BEFORE)
    with pytest.raises(DatabaseError), transaction.atomic():  # a later transaction cannot add one
        QuarterAssignmentSnapshotClient.objects.create(
            snapshot=snapshot,
            quarter_start=Q1.start,
            client=other,
            assignment=other.assignments.get(),
            active_basis="NEVER_DEACTIVATED",
        )
    assert client.assignments.get() and snapshot.clients.count() == 1
    third = make_rm(make_user, "Tx RM 2")
    with pytest.raises(DatabaseError), transaction.atomic():
        _new_snapshot(
            third, client_count=3
        )  # no clients inserted: refused when the transaction commits
    with pytest.raises(DatabaseError), transaction.atomic():
        _new_snapshot(third, digest="0" * 64)
    assert not QuarterAssignmentSnapshot.objects.filter(rm=third).exists()


def _result_values(snapshot, **over):
    values = dict(
        snapshot=snapshot,
        quarter_start=snapshot.quarter_start,
        rm_id=snapshot.rm_id,
        sequence=1,
        basis="CLOSE",
        numerator=0,
        denominator=snapshot.client_count,
        percentage=0,
        counted_client_ids=[],
        evidence={},
        is_official=True,
        assignment_data_status="COMPLETE",
        computed_at=CLOSED,
    )
    values.update(over)
    return values


def test_the_database_refuses_an_invalid_result(rm):
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    make_client(rm, BEFORE)  # a client after the snapshot: not in it
    snapshot = QuarterAssignmentSnapshot.objects.get(rm=rm)  # zero clients
    bad_cases = [
        {"denominator": 5, "percentage": 0},  # not the frozen client count
        {"computed_at": Q1.end_at - timedelta(microseconds=1)},  # the quarter is still open
        {
            "numerator": 1,
            "counted_client_ids": [999999],
            "denominator": 0,
        },  # CHECK + not a snapshot client
        {"is_official": False},  # must repeat the snapshot's status
        {"assignment_data_status": "UNRESOLVED"},
        {"quarter_start": date(2026, 10, 1)},
        {"sequence": 2, "basis": "CORRECTION", "reason": "x"},  # supersedes nothing
    ]
    for over in bad_cases:
        with pytest.raises(DatabaseError), transaction.atomic():
            values = _result_values(
                snapshot, denominator=0, percentage=None, na_reason="NO_ELIGIBLE_CLIENTS"
            )
            values.update(over)
            QuarterCompletionResult.objects.create(**values)


def test_a_result_counts_each_snapshot_client_once_and_only_snapshot_clients(built):
    snapshot, a, _ = built
    with pytest.raises(DatabaseError), transaction.atomic():
        QuarterCompletionResult.objects.create(
            **_result_values(
                snapshot,
                sequence=2,
                basis="CORRECTION",
                reason="x",
                supersedes=snapshot.results.get(),
                numerator=2,
                counted_client_ids=[a.pk, a.pk],
                percentage=100,
            )
        )


def test_a_correction_must_supersede_the_previous_result_of_the_same_snapshot(built, make_user):
    snapshot, _, _ = built
    first = snapshot.results.get()
    with pytest.raises(DatabaseError), transaction.atomic():  # skips a sequence number
        QuarterCompletionResult.objects.create(
            **_result_values(
                snapshot,
                sequence=3,
                basis="CORRECTION",
                reason="x",
                supersedes=first,
                numerator=1,
                counted_client_ids=first.counted_client_ids,
                percentage=50,
            )
        )


# --- the migration --------------------------------------------------------------------------------


def _migration():
    return importlib.import_module(
        "apps.portfolio_review_kra.migrations.0001_quarterly_review_completion"
    )


def test_the_reverse_is_refused_while_snapshot_or_result_history_exists(rm):
    from django.apps import apps as live

    migration = _migration()
    migration.refuse_reverse_with_data(live, None)  # empty: allowed
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    with pytest.raises(RuntimeError) as caught:
        migration.refuse_reverse_with_data(live, None)
    assert "Nothing was changed" in str(caught.value)


def test_the_refusal_is_the_last_operation_so_a_reversal_hits_it_first():
    operations = _migration().Migration.operations
    assert operations[-1].reverse_code is _migration().refuse_reverse_with_data
