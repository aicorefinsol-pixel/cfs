"""The quarter-start assignment snapshot (Package 4, rules 1 and 3): the exact boundary rule,
history
instead of current ownership, immutability and idempotence."""

from datetime import date, timedelta

import pytest

from apps.clients.models import ClientAssignment
from apps.portfolio_review_kra import snapshots
from apps.portfolio_review_kra.models import (
    AssignmentDataStatus,
    QuarterAssignmentSnapshot,
    SnapshotSource,
)
from apps.portfolio_review_kra.quarters import Quarter
from apps.portfolio_review_kra.snapshots import SnapshotNotAllowed
from apps.portfolio_review_kra.tests.helpers import assign_at, ist, make_client, make_rm, set_active

pytestmark = pytest.mark.django_db

Q1 = Quarter(date(2027, 1, 1))
START = Q1.start_at
BEFORE = START - timedelta(days=30)
AFTER = START + timedelta(days=10)


@pytest.fixture
def rm(make_user):
    return make_rm(make_user, "Ravi RM")


@pytest.fixture
def rm2(make_user):
    return make_rm(make_user, "Rina RM")


def _snap(rm, quarter=Q1):
    return QuarterAssignmentSnapshot.objects.get(quarter_start=quarter.start, rm=rm)


def _ids(snapshot):
    return set(snapshot.clients.values_list("client_id", flat=True))


def _run(now=None, quarter=Q1):
    return snapshots.ensure_snapshots(quarter, now or START + timedelta(minutes=30))


# --- the exact boundary rule ----------------------------------------------------------------------


def test_an_assignment_starting_exactly_at_the_quarter_start_is_held(rm):
    client = make_client(rm, BEFORE, assign=False)
    assign_at(client, rm, START, close_previous=False)  # assigned_at == start
    _run()
    assert _ids(_snap(rm)) == {client.pk}


def test_an_assignment_one_microsecond_after_the_start_is_not_held_and_is_a_gap(rm):
    client = make_client(rm, BEFORE, assign=False)
    assign_at(client, rm, START + timedelta(microseconds=1), close_previous=False)
    _run()
    snapshot = _snap(rm)
    assert _ids(snapshot) == set()
    assert snapshot.assignment_data_status == AssignmentDataStatus.UNRESOLVED
    assert snapshot.unresolved == [
        {"client_id": client.pk, "reason": snapshots.ASSIGNMENT_GAP_AT_START}
    ]


def test_an_assignment_ending_exactly_at_the_start_is_not_held_but_the_new_one_is(rm, rm2):
    client = make_client(rm, BEFORE)
    assign_at(client, rm2, START)  # ends rm's assignment at START, rm2's starts at START
    _run()
    assert _ids(_snap(rm)) == set() and _snap(rm).assignment_data_status == "COMPLETE"
    assert _ids(_snap(rm2)) == {client.pk}


def test_an_assignment_ending_one_microsecond_after_the_start_is_still_held(rm, rm2):
    client = make_client(rm, BEFORE)
    assign_at(client, rm2, START + timedelta(microseconds=1))
    _run()
    assert _ids(_snap(rm)) == {client.pk}
    assert _ids(_snap(rm2)) == set()


# --- changes after the start never move the denominator -------------------------------------------


def test_a_client_reassigned_later_in_the_quarter_stays_in_the_original_denominator(rm, rm2):
    client = make_client(rm, BEFORE)
    _run()
    first = _snap(rm)
    assign_at(client, rm2, AFTER)  # reassigned mid-quarter
    again = _run(AFTER + timedelta(days=1))
    assert again["created"] == 0
    assert _ids(_snap(rm)) == {client.pk} == _ids(first)
    assert _ids(_snap(rm2)) == set()


def test_a_snapshot_taken_late_equals_the_one_taken_on_time_despite_a_later_reassignment(rm, rm2):
    client = make_client(rm, BEFORE)
    assign_at(client, rm2, AFTER)
    late = _run(AFTER + timedelta(days=5))  # first run only after the reassignment
    assert _ids(_snap(rm)) == {client.pk}  # rebuilt from history, NOT from current ownership
    assert _ids(_snap(rm2)) == set()
    assert _snap(rm).source == SnapshotSource.RECONSTRUCTED
    assert late["source"] == "RECONSTRUCTED"


def test_the_on_time_run_is_scheduled_and_a_later_one_reconstructed(rm):
    make_client(rm, BEFORE)
    _run(START + timedelta(hours=1))
    assert _snap(rm).source == SnapshotSource.SCHEDULED


def test_a_client_onboarded_after_the_start_is_excluded_even_exactly_at_the_start(rm):
    on_start = make_client(rm, START)  # onboarded_at == start: NOT before it
    later = make_client(rm, AFTER)
    before = make_client(rm, START - timedelta(microseconds=1))
    _run()
    assert _ids(_snap(rm)) == {before.pk}
    assert on_start.pk not in _ids(_snap(rm)) and later.pk not in _ids(_snap(rm))


def test_repeating_the_run_never_duplicates_or_changes_a_snapshot(rm):
    make_client(rm, BEFORE)
    assert _run()["created"] == 1
    snapshot = _snap(rm)
    for _ in range(3):
        assert _run()["created"] == 0
    assert QuarterAssignmentSnapshot.objects.filter(quarter_start=Q1.start, rm=rm).count() == 1
    assert _snap(rm).digest == snapshot.digest and _snap(rm).taken_at == snapshot.taken_at


def test_a_client_is_in_at_most_one_snapshot_per_quarter(rm, rm2):
    make_client(rm, BEFORE)
    make_client(rm2, BEFORE)
    _run()
    ids = [c for s in QuarterAssignmentSnapshot.objects.all() for c in _ids(s)]
    assert len(ids) == len(set(ids)) == 2


# --- active status --------------------------------------------------------------------------------


def test_active_status_follows_the_events_around_the_start(rm):
    inactive_throughout = make_client(rm, BEFORE, active=False)
    set_active(inactive_throughout, False, BEFORE + timedelta(days=1))
    reactivated_before = make_client(rm, BEFORE)
    set_active(reactivated_before, False, BEFORE + timedelta(days=1))
    set_active(reactivated_before, True, BEFORE + timedelta(days=2))
    deactivated_after = make_client(rm, BEFORE)
    set_active(deactivated_after, False, AFTER)
    reactivated_after = make_client(rm, BEFORE)
    set_active(reactivated_after, False, BEFORE + timedelta(days=1))
    set_active(reactivated_after, True, AFTER)  # inactive AT the start
    never_touched = make_client(rm, BEFORE)
    _run()
    assert _ids(_snap(rm)) == {reactivated_before.pk, deactivated_after.pk, never_touched.pk}


def test_an_event_exactly_at_the_start_counts_as_after_it(rm):
    deactivated_at_start = make_client(rm, BEFORE)
    set_active(deactivated_at_start, False, START)  # state changes AT the start: was active before
    reactivated_at_start = make_client(rm, BEFORE, active=True)
    set_active(reactivated_at_start, False, BEFORE + timedelta(days=1))
    set_active(reactivated_at_start, True, START)
    _run()
    assert _ids(_snap(rm)) == {deactivated_at_start.pk}


# --- evidence that is missing is never guessed
# -----------------------------------------------------


def test_a_client_with_no_assignment_history_is_unresolved_and_in_no_denominator(rm):
    proven = make_client(rm, BEFORE)
    unproven = make_client(rm, BEFORE, assign=False)  # created outside conversion: no history
    _run()
    snapshot = _snap(rm)
    assert _ids(snapshot) == {proven.pk}
    assert snapshot.client_count == 1
    assert snapshot.assignment_data_status == AssignmentDataStatus.UNRESOLVED
    assert snapshot.unresolved == [
        {"client_id": unproven.pk, "reason": snapshots.NO_ASSIGNMENT_HISTORY}
    ]
    assert snapshot.is_official  # the quarter is official; this RM's figure is flagged unresolved


def test_an_inactive_client_with_no_deactivation_event_is_unresolved(rm):
    client = make_client(rm, BEFORE, active=False)  # inactive today, nothing recorded
    _run()
    snapshot = _snap(rm)
    assert _ids(snapshot) == set()
    assert snapshot.unresolved == [
        {"client_id": client.pk, "reason": snapshots.ACTIVE_STATE_UNPROVEN}
    ]


def test_overlapping_assignments_are_unresolved_for_both_rms(rm, rm2):
    client = make_client(rm, BEFORE)
    # rm's assignment was closed late (after rm2's began): both cover the start instant
    ClientAssignment.objects.filter(client=client).update(ended_at=START + timedelta(days=5))
    assign_at(client, rm2, BEFORE + timedelta(days=1), close_previous=False)
    _run()
    for holder in (rm, rm2):
        snapshot = _snap(holder)
        assert _ids(snapshot) == set()
        assert snapshot.unresolved == [
            {"client_id": client.pk, "reason": snapshots.OVERLAPPING_ASSIGNMENTS}
        ]


def test_a_client_provably_not_assigned_at_the_start_is_simply_not_eligible(rm):
    client = make_client(rm, BEFORE)
    ClientAssignment.objects.filter(client=client).update(ended_at=BEFORE + timedelta(days=2))
    _run()
    snapshot = _snap(rm)
    assert _ids(snapshot) == set() and snapshot.assignment_data_status == "COMPLETE"


def test_an_rm_with_no_clients_still_gets_an_empty_snapshot(rm):
    _run()
    snapshot = _snap(rm)
    assert snapshot.client_count == 0 and _ids(snapshot) == set()


# --- the record -----------------------------------------------------------------------------------


def test_the_snapshot_records_quarter_rm_source_digest_and_evidence(rm):
    a, b = make_client(rm, BEFORE), make_client(rm, BEFORE)
    _run()
    snapshot = _snap(rm)
    assert snapshot.quarter_start == Q1.start and snapshot.rm_id == rm.pk
    assert snapshot.digest == snapshots.digest_of([a.pk, b.pk])
    assert snapshot.evidence["boundary_rule"] == snapshots.BOUNDARY_RULE
    assert snapshot.evidence["quarter_start_instant"] == START.isoformat()
    row = snapshot.clients.get(client=a)
    assert row.assignment.rm_id == rm.pk and row.active_basis == "NEVER_DEACTIVATED"
    assert snapshot.is_official is True


def test_q4_2026_is_informational(rm):
    q4 = Quarter(date(2026, 10, 1))
    make_client(rm, ist(2026, 8, 1, 10))
    snapshots.ensure_snapshots(q4, ist(2026, 11, 16, 9))
    assert QuarterAssignmentSnapshot.objects.get(quarter_start=q4.start, rm=rm).is_official is False


def test_history_before_q4_2026_and_future_quarters_are_never_built(rm):
    with pytest.raises(SnapshotNotAllowed):
        snapshots.ensure_snapshots(Quarter(date(2026, 7, 1)), ist(2026, 11, 16))
    with pytest.raises(SnapshotNotAllowed):
        snapshots.ensure_snapshots(Q1, START - timedelta(microseconds=1))
    assert not QuarterAssignmentSnapshot.objects.exists()


def test_it_agrees_with_the_existing_metric_history_helper_off_the_boundary(rm, rm2):
    from apps.performance.metrics.rm import _clients_held_at

    kept = make_client(rm, BEFORE)
    moved = make_client(rm, BEFORE)
    assign_at(moved, rm2, BEFORE + timedelta(days=3))
    gone = make_client(rm, BEFORE)
    set_active(gone, False, BEFORE + timedelta(days=4))
    _run()
    assert _ids(_snap(rm)) == _clients_held_at(rm, START) == {kept.pk}
    assert _ids(_snap(rm2)) == _clients_held_at(rm2, START) == {moved.pk}
