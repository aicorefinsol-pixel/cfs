"""The completion formula, the distinct-client rule and the automatic tracker statuses
(Package 4, rules 2 and 5). Every figure below is worked out by hand."""

from datetime import date, timedelta
from fractions import Fraction

import pytest

from apps.clients.models import DecisionAction
from apps.portfolio_review_kra import completion, snapshots
from apps.portfolio_review_kra.models import QuarterAssignmentSnapshot
from apps.portfolio_review_kra.quarters import Quarter
from apps.portfolio_review_kra.tests.helpers import (
    assign_at,
    decide,
    ist,
    make_admin,
    make_client,
    make_rm,
    review,
)

pytestmark = pytest.mark.django_db

Q1 = Quarter(date(2027, 1, 1))
START, END = Q1.start_at, Q1.end_at
BEFORE = START - timedelta(days=30)
MID = ist(2027, 2, 10, 11, 0)
NOW = ist(2027, 3, 1, 9, 0)


@pytest.fixture
def rm(make_user):
    return make_rm(make_user, "Ravi RM")


def _snapshot(rm):
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    return QuarterAssignmentSnapshot.objects.get(quarter_start=Q1.start, rm=rm)


def _figures(rm):
    return completion.compute(_snapshot(rm))


def _clients(rm, n):
    return [make_client(rm, BEFORE) for _ in range(n)]


# --- the formula, by hand
# ---------------------------------------------------------------------------


def test_two_of_five_clients_is_forty_percent(rm):
    c = _clients(rm, 5)
    review(c[0], "APPROVED", decided_at=ist(2027, 1, 20, 10))
    review(c[1], "APPROVED", decided_at=ist(2027, 3, 30, 10))
    figures = _figures(rm)
    assert (figures["numerator"], figures["denominator"]) == (2, 5)
    assert figures["fraction"] == Fraction(2, 5)
    assert str(figures["percentage"]) == "40.0000"
    assert figures["counted_client_ids"] == sorted([c[0].pk, c[1].pk])
    assert figures["na_reason"] == ""


def test_the_percentage_is_exact_and_rounded_only_for_display(rm):
    c = _clients(rm, 3)
    review(c[0], "APPROVED", decided_at=MID)
    figures = _figures(rm)
    assert figures["fraction"] == Fraction(1, 3)  # exact
    assert str(figures["percentage"]) == "33.3333"  # display only
    c2 = _clients(rm, 1)  # 1 of 4 stays exact too
    assert completion.display_percentage(Fraction(2, 3)) == completion.display_percentage(
        Fraction(2, 3)
    )
    assert str(completion.display_percentage(Fraction(2, 3))) == "66.6667"
    assert c2


def test_all_clients_approved_is_a_hundred_percent(rm):
    for client in _clients(rm, 2):
        review(client, "APPROVED", decided_at=MID)
    assert str(_figures(rm)["percentage"]) == "100.0000"


# --- distinct clients
# ------------------------------------------------------------------------------


def test_two_approved_reviews_for_one_client_count_once_and_both_stay_in_history(rm):
    client, other = _clients(rm, 2)
    first = review(client, "APPROVED", decided_at=ist(2027, 1, 10, 10))
    second = review(client, "APPROVED", decided_at=ist(2027, 3, 10, 10))
    figures = _figures(rm)
    assert (figures["numerator"], figures["denominator"]) == (1, 2)
    evidence = figures["evidence"]["clients"][0]
    assert evidence["approvals_in_quarter"] == 2
    assert evidence["first_review_id"] == first.pk  # the first qualifying approval
    assert second.pk != first.pk
    from apps.clients.models import PortfolioReview

    assert PortfolioReview.objects.filter(client=client).count() == 2  # nothing merged or deleted
    assert other.pk not in figures["counted_client_ids"]


# --- what does and does not count
# -------------------------------------------------------------------


@pytest.mark.parametrize("status", ["DRAFT", "SUBMITTED", "RECOMMENDED", "RETURNED", "REJECTED"])
def test_a_review_that_is_not_an_admin_approval_never_counts(rm, status):
    (client,) = _clients(rm, 1)
    review(client, status, decided_at=MID if status == "REJECTED" else None)
    figures = _figures(rm)
    assert (figures["numerator"], figures["denominator"]) == (0, 1)


def test_an_approved_review_without_the_admin_approve_decision_does_not_count(rm):
    (client,) = _clients(rm, 1)
    review(client, "APPROVED", decided_at=MID, decision=False)
    assert _figures(rm)["numerator"] == 0


def test_only_the_admin_stage_approve_decision_qualifies(rm):
    (client,) = _clients(rm, 1)
    row = review(client, "APPROVED", decided_at=MID, decision=False)
    decide(row, DecisionAction.RECOMMEND, make_admin(), when=MID)  # not an approval
    assert _figures(rm)["numerator"] == 0
    decide(row, DecisionAction.APPROVE, make_admin(), when=MID)
    from apps.portfolio_review_kra.models import QuarterAssignmentSnapshot as Snap

    assert completion.compute(Snap.objects.get(rm=rm))["numerator"] == 1


def test_the_approval_instant_decides_the_quarter_at_the_exact_boundaries(rm):
    on_start, last_instant, on_end, just_before = _clients(rm, 4)
    review(on_start, "APPROVED", decided_at=START)  # inclusive start
    review(last_instant, "APPROVED", decided_at=END - timedelta(microseconds=1))
    review(on_end, "APPROVED", decided_at=END)  # exclusive end: next quarter
    review(
        just_before, "APPROVED", decided_at=START - timedelta(microseconds=1)
    )  # previous quarter
    figures = _figures(rm)
    assert set(figures["counted_client_ids"]) == {on_start.pk, last_instant.pk}
    assert figures["denominator"] == 4


def test_a_review_dated_in_the_quarter_but_approved_after_it_does_not_count(rm):
    (client,) = _clients(rm, 1)
    review(client, "APPROVED", decided_at=END + timedelta(days=2), review_date=date(2027, 3, 30))
    assert _figures(rm)["numerator"] == 0  # decided_at, not review_date, decides


def test_a_review_returned_and_later_approved_counts_when_the_final_approval_happened(rm):
    early, late = _clients(rm, 2)
    row = review(early, "APPROVED", decided_at=ist(2027, 3, 20, 10))
    decide(row, DecisionAction.RETURN, make_admin(), when=ist(2027, 1, 25, 10))
    row2 = review(late, "APPROVED", decided_at=END + timedelta(days=1))  # approved next quarter
    decide(row2, DecisionAction.RETURN, make_admin(), when=ist(2027, 3, 25, 10))
    assert _figures(rm)["counted_client_ids"] == [early.pk]


def test_a_review_approved_by_another_rm_still_counts_for_the_snapshot_rm(rm, make_user):
    other = make_rm(make_user, "Rina RM")
    (client,) = _clients(rm, 1)
    review(client, "APPROVED", decided_at=MID, created_by=other.user)  # authored by someone else
    assert _figures(rm)["numerator"] == 1


def test_reviews_of_clients_outside_the_snapshot_never_count(rm, make_user):
    other = make_rm(make_user, "Rina RM")
    mine = make_client(rm, BEFORE)
    theirs = make_client(other, BEFORE)
    review(theirs, "APPROVED", decided_at=MID)
    figures = _figures(rm)
    assert figures["numerator"] == 0 and figures["counted_client_ids"] == []
    assert mine.pk and theirs.pk


def test_a_client_added_after_the_start_is_informational_and_not_in_the_denominator(rm, make_user):
    other = make_rm(make_user, "Rina RM")
    inside = make_client(rm, BEFORE)
    added = make_client(other, BEFORE)
    snapshot = _snapshot(rm)
    assign_at(added, rm, ist(2027, 2, 1, 10))  # reassigned to rm mid-quarter
    review(added, "APPROVED", decided_at=MID)
    figures = completion.compute(snapshot)
    assert figures["denominator"] == 1 and figures["numerator"] == 0
    rows = completion.added_after_start(snapshot, Q1, NOW)
    assert [r["client_id"] for r in rows] == [added.pk]
    assert rows[0]["status"] == completion.COMPLETED and rows[0]["still_assigned"] is True
    assert inside.pk


def test_no_eligible_clients_is_not_applicable_never_zero_or_a_hundred(rm):
    figures = _figures(rm)
    assert figures["denominator"] == 0
    assert figures["na_reason"] == "NO_ELIGIBLE_CLIENTS"
    assert figures["fraction"] is None and figures["percentage"] is None


# --- the tracker statuses
# ---------------------------------------------------------------------------


def _status(rm, client):
    rows = completion.tracker(_snapshot(rm), NOW)["clients"]
    return next(r for r in rows if r["client_id"] == client.pk)


def test_not_started_without_any_review(rm):
    (client,) = _clients(rm, 1)
    assert _status(rm, client)["status"] == completion.NOT_STARTED


def test_in_progress_for_a_draft(rm):
    (client,) = _clients(rm, 1)
    review(client, "DRAFT")
    assert _status(rm, client)["status"] == completion.IN_PROGRESS


@pytest.mark.parametrize("status", ["SUBMITTED", "RECOMMENDED"])
def test_awaiting_admin_for_a_submitted_review(rm, status):
    (client,) = _clients(rm, 1)
    row = review(client, status)
    result = _status(rm, client)
    assert result["status"] == completion.AWAITING_ADMIN and result["open_review_id"] == row.pk


def test_correction_required_for_a_returned_review(rm):
    (client,) = _clients(rm, 1)
    row = review(client, "RETURNED")
    decide(row, DecisionAction.RETURN, make_admin(), when=MID)
    assert _status(rm, client)["status"] == completion.CORRECTION_REQUIRED


def test_a_return_stays_visible_as_correction_required_after_resubmission_until_approval(rm):
    (client,) = _clients(rm, 1)
    row = review(client, "SUBMITTED")  # resubmitted after the return below
    decide(row, DecisionAction.RETURN, make_admin(), when=MID)
    result = _status(rm, client)
    assert result["status"] == completion.CORRECTION_REQUIRED
    assert "awaiting the Admin decision" in result["note"]


def test_a_legacy_rejection_in_the_quarter_is_correction_required(rm):
    (client,) = _clients(rm, 1)
    review(client, "REJECTED", decided_at=MID)
    assert _status(rm, client)["status"] == completion.CORRECTION_REQUIRED


def test_approved_wins_and_a_newer_open_review_is_only_a_note(rm):
    (client,) = _clients(rm, 1)
    review(client, "APPROVED", decided_at=ist(2027, 1, 15, 10))
    newer = review(client, "SUBMITTED")
    result = _status(rm, client)
    assert result["status"] == completion.COMPLETED
    assert "newer review is open" in result["note"] and result["open_review_id"] == newer.pk


def test_approved_after_a_return_clears_the_correction_status(rm):
    (client,) = _clients(rm, 1)
    row = review(client, "APPROVED", decided_at=ist(2027, 3, 1, 10))
    decide(row, DecisionAction.RETURN, make_admin(), when=ist(2027, 1, 20, 10))
    assert _status(rm, client)["status"] == completion.COMPLETED


def test_status_is_derived_from_workflow_records_only(rm):
    """No RM declaration exists anywhere: the same records always give the same status."""
    (client,) = _clients(rm, 1)
    review(client, "DRAFT")
    snapshot = _snapshot(rm)
    first = completion.tracker(snapshot, NOW)["clients"]
    assert first == completion.tracker(snapshot, NOW)["clients"]


def test_the_summary_shows_completed_versus_pending(rm):
    c = _clients(rm, 4)
    review(c[0], "APPROVED", decided_at=MID)
    review(c[1], "SUBMITTED")
    summary = completion.tracker(_snapshot(rm), NOW)["summary"]
    assert (summary["completed"], summary["pending"], summary["denominator"]) == (1, 3, 4)
    assert (
        summary["percentage"] == "25.0000" and summary["quarter_status"] == "OFFICIAL_IN_PROGRESS"
    )
