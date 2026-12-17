"""Package 4 hardening: unresolved-client privacy, per-RM endpoint privacy, result integrity and the
quarter status labels. (The migration rollback proof is run against a scratch database; see the
package report.)"""

from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

import pytest
import time_machine
from django.db import DatabaseError, connection, transaction

from apps.accounts import roles
from apps.portfolio_review_kra import completion, snapshots
from apps.portfolio_review_kra.models import (
    QuarterAssignmentSnapshot,
    QuarterCompletionResult,
    ResultBasis,
)
from apps.portfolio_review_kra.quarters import Quarter
from apps.portfolio_review_kra.tests.helpers import assign_at, ist, make_client, make_rm, review

pytestmark = pytest.mark.django_db

BASE = "/api/v1/portfolio-review-completion"
Q1 = Quarter(date(2027, 1, 1))
Q4_2026 = Quarter(date(2026, 10, 1))
START = Q1.start_at
BEFORE = START - timedelta(days=40)
OPEN_NOW = ist(2027, 2, 15, 11, 0)
CLOSED_NOW = Q1.end_at + timedelta(hours=2)


@pytest.fixture(autouse=True)
def _on(settings):
    settings.PORTFOLIO_REVIEW_TRACKER_ENABLED = True


@pytest.fixture
def rm(make_user):
    return make_rm(make_user, "Ravi RM")


@pytest.fixture
def rm2(make_user):
    return make_rm(make_user, "Rina RM")


def _get(client_for, user, path, *, now=OPEN_NOW, **params):
    with time_machine.travel(now, tick=False):
        return client_for(user).get(f"{BASE}/{path}", params or None)


@pytest.fixture
def unproven_world(rm, rm2):
    """rm has one proven client; three clients have unproven quarter-start assignments, each with a
    tempting hint to blame an RM: current owner (no history), a later assignment (gap), overlap."""
    proven = make_client(rm, BEFORE)
    no_history = make_client(rm, BEFORE, assign=False)  # current owner rm, no record at all
    gap = make_client(rm, BEFORE, assign=False)
    assign_at(gap, rm2, START + timedelta(days=10), close_previous=False)  # assigned to rm2 later
    overlap = make_client(rm, BEFORE)
    from apps.clients.models import ClientAssignment

    ClientAssignment.objects.filter(client=overlap).update(ended_at=START + timedelta(days=5))
    assign_at(overlap, rm2, BEFORE + timedelta(days=1), close_previous=False)
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    return proven, no_history, gap, overlap


# --- 1. unresolved clients belong to no RM
# -----------------------------------------------------------


def test_an_unresolved_client_is_attributed_to_no_rm_whatever_the_hint(rm, rm2, unproven_world):
    proven, no_history, gap, overlap = unproven_world
    for holder in (rm, rm2):
        snapshot = QuarterAssignmentSnapshot.objects.get(rm=holder, quarter_start=Q1.start)
        assert set(snapshot.clients.values_list("client_id", flat=True)) <= {proven.pk}
    # the audit list is quarter-wide: the same entries, with their reasons, in every snapshot
    lists = [
        QuarterAssignmentSnapshot.objects.get(rm=holder, quarter_start=Q1.start).unresolved
        for holder in (rm, rm2)
    ]
    assert lists[0] == lists[1]
    assert {(u["client_id"], u["reason"]) for u in lists[0]} == {
        (no_history.pk, snapshots.NO_ASSIGNMENT_HISTORY),
        (gap.pk, snapshots.ASSIGNMENT_GAP_AT_START),
        (overlap.pk, snapshots.OVERLAPPING_ASSIGNMENTS),
    }
    for holder in (rm, rm2):
        status = QuarterAssignmentSnapshot.objects.get(rm=holder, quarter_start=Q1.start)
        assert (
            status.assignment_data_status == "UNRESOLVED" and status.is_official
        )  # the quarter is official
        assert (
            completion.summary_block(status, Q1, completion.compute(status), None, OPEN_NOW)[
                "is_official"
            ]
            is False
        )  # ...but this figure is flagged until an Admin resolves it


def test_no_unresolved_client_reaches_any_rm_not_even_the_one_it_was_assigned_to_later(
    client_for, rm, rm2, unproven_world
):
    proven, no_history, gap, overlap = unproven_world
    for holder in (rm, rm2):
        body = _get(client_for, holder.user, "me/").json()
        text = str(body)
        for hidden in (no_history, gap, overlap):
            assert hidden.client_code not in text and hidden.name not in text
            assert (
                f"'client_id': {hidden.pk}," not in text
                and f"'client_id': {hidden.pk}}}" not in text
            )
        warning = next(w for w in body["warnings"] if w["code"] == "ASSIGNMENT_EVIDENCE_INCOMPLETE")
        assert "clients" not in warning
        assert warning["unresolved_count"] == 3  # the count and the reasons stay visible
        assert warning["reasons"] == {
            snapshots.NO_ASSIGNMENT_HISTORY: 1,
            snapshots.ASSIGNMENT_GAP_AT_START: 1,
            snapshots.OVERLAPPING_ASSIGNMENTS: 1,
        }
    # rm2 was assigned the gap client during the quarter: still hidden from rm2's added-later list
    assert _get(client_for, rm2.user, "me/").json()["added_after_quarter_start"] == []
    assert {c["client_id"] for c in _get(client_for, rm.user, "me/").json()["clients"]} == {
        proven.pk
    }


def test_only_an_admin_sees_the_unresolved_identities(
    client_for, make_user, admin_user, rm, rm2, unproven_world
):
    _, no_history, gap, overlap = unproven_world
    expected = {no_history.pk, gap.pk, overlap.pk}

    body = _get(client_for, admin_user, f"rms/{rm2.pk}/").json()
    warning = next(w for w in body["warnings"] if w["code"] == "ASSIGNMENT_EVIDENCE_INCOMPLETE")
    assert {c["client_id"] for c in warning["clients"]} == expected
    assert gap.pk in {
        c["client_id"] for c in body["added_after_quarter_start"]
    }  # an Admin may see it

    summaries = _get(client_for, admin_user, "rms/").json()
    assert {u["client_id"] for u in summaries["unresolved_clients"]} == expected

    reader = make_user(roles.MIS_EXECUTIVE, email="mis@example.com")  # view_all_clients, not Admin
    response = _get(client_for, reader, f"rms/{rm.pk}/")
    assert response.status_code == 200
    text = str(response.json())
    assert all(h.client_code not in text for h in (no_history, gap, overlap))
    assert "unresolved_clients" not in text
    assert _get(client_for, make_user(email="x@example.com"), "rms/").status_code == 403


def test_a_boss_never_gets_unresolved_identities_or_client_ids(
    client_for, make_user, unproven_world
):
    boss = make_user(roles.BOSS, email="boss-h@example.com")
    response = _get(client_for, boss, "rms/")
    if response.status_code != 200:
        pytest.skip("this role set does not let a Boss read the summaries")
    body = response.json()
    assert "unresolved_clients" not in body
    assert "counted_client_ids" not in str(body) and all(
        "clients" not in w for r in body["rms"] for w in r["warnings"]
    )


def test_the_job_reports_the_unresolved_count_without_naming_an_rm(rm, rm2):
    make_client(rm, BEFORE, assign=False)
    result = snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    assert result["unresolved_clients"] == 1 and "unattributed_unresolved" not in result


# --- 2. per-RM endpoint privacy
# -----------------------------------------------------------------------


def test_the_per_rm_endpoint_discloses_no_name_for_a_non_rm_or_unknown_employee(
    client_for, admin_user, rm, make_user
):
    from apps.org.tests.factories import EmployeeFactory

    outsider = EmployeeFactory(full_name="Secret Outsider")  # not in the RM department, no clients
    for target in (outsider.pk, 999999):
        for quarter in ("2027Q1", "2026Q2", "2027Q3"):
            response = _get(client_for, admin_user, f"rms/{target}/", quarter=quarter)
            assert response.status_code == 404
            assert "Secret Outsider" not in response.content.decode()


def test_an_rm_with_no_snapshot_yet_still_gets_the_honest_pending_answer(
    client_for, admin_user, rm
):
    body = _get(client_for, admin_user, f"rms/{rm.pk}/").json()
    assert (body["available"], body["reason"], body["rm"]["name"]) == (
        False,
        "SNAPSHOT_PENDING",
        "Ravi RM",
    )


def test_an_rm_reads_only_their_own_and_no_other_rms_name(client_for, rm, rm2):
    assert _get(client_for, rm.user, f"rms/{rm2.pk}/").status_code == 403
    body = _get(client_for, rm.user, "me/").json()
    assert body["rm"] == {"id": rm.pk, "name": "Ravi RM"} and "Rina" not in str(body)


def test_the_quarter_list_and_summaries_carry_no_client_ids_for_anyone(
    client_for, admin_user, rm, rm2
):
    make_client(rm, BEFORE)
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    body = _get(client_for, admin_user, "rms/").json()
    assert "counted_client_ids" not in str(body)


# --- 3. result integrity
# ------------------------------------------------------------------------------


def _result(snapshot, **over):
    """A syntactically complete correction row of the (closed) snapshot, with overrides."""
    first = snapshot.results.get(sequence=1)
    fields = dict(
        snapshot=snapshot,
        quarter_start=snapshot.quarter_start,
        rm=snapshot.rm,
        sequence=2,
        basis=ResultBasis.CORRECTION,
        supersedes=first,
        reason="recount",
        numerator=first.numerator,
        denominator=first.denominator,
        percentage=first.percentage,
        na_reason=first.na_reason,
        counted_client_ids=list(first.counted_client_ids),
        evidence={},
        is_official=first.is_official,
        assignment_data_status=first.assignment_data_status,
        computed_at=CLOSED_NOW,
    )
    fields.update(over)
    return QuarterCompletionResult(**fields)


def _refused(row):
    with pytest.raises(DatabaseError), transaction.atomic():
        row.save()


@pytest.fixture
def closed(rm, rm2):
    a, b, c = (make_client(rm, BEFORE) for _ in range(3))
    review(a, "APPROVED", decided_at=ist(2027, 2, 2, 10))
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    completion.close_quarter(Q1, CLOSED_NOW)
    return (
        QuarterAssignmentSnapshot.objects.get(rm=rm, quarter_start=Q1.start),  # 1 of 3
        QuarterAssignmentSnapshot.objects.get(rm=rm2, quarter_start=Q1.start),  # 0 clients: N/A
        (a, b, c),
    )


def test_a_correct_correction_is_accepted(closed):
    snapshot, _, _ = closed
    row = _result(snapshot)
    row.save()
    assert row.percentage == Decimal("33.3333")


@pytest.mark.parametrize(
    "over",
    [
        {"numerator": 4, "percentage": Decimal("133.3333")},  # numerator above the denominator
        {"numerator": 2},  # numerator disagrees with the counted ids and the percentage
        {"percentage": Decimal("33.3334")},  # off by one in the 4th decimal
        {"percentage": Decimal("33.33")},  # not at the declared precision
        {"percentage": Decimal("100.0000")},
        {"percentage": None},  # a positive denominator needs its percentage
        {"na_reason": "NO_ELIGIBLE_CLIENTS"},  # N/A reason on a positive denominator
    ],
)
def test_an_inconsistent_positive_denominator_result_is_refused(closed, over):
    snapshot, _, _ = closed
    _refused(_result(snapshot, **over))


@pytest.mark.parametrize(
    "over",
    [
        {"percentage": Decimal("0.0000")},  # 0 clients is N/A (NULL), never 0 %
        {"percentage": Decimal("100.0000")},  # ... and never 100 %
        {"na_reason": ""},  # N/A needs its reason
        {"na_reason": "SOMETHING_ELSE"},
        {"numerator": 1},
    ],
)
def test_an_inconsistent_zero_denominator_result_is_refused(closed, over):
    _, empty, _ = closed
    assert empty.client_count == 0 and empty.results.get().percentage is None
    _refused(_result(empty, **over))


def test_the_stored_na_result_is_null_with_its_reason(closed):
    _, empty, _ = closed
    stored = empty.results.get()
    assert (stored.percentage, stored.na_reason, stored.denominator, stored.numerator) == (
        None,
        "NO_ELIGIBLE_CLIENTS",
        0,
        0,
    )


def test_a_negative_numerator_is_refused(closed):
    snapshot, _, _ = closed
    _refused(_result(snapshot, numerator=-1))


@pytest.mark.parametrize(
    "numerator,denominator",
    [
        (1, 3),
        (2, 3),
        (1, 7),
        (1, 8),
        (1, 16),
        (1, 3200),
        (3, 3200),
        (1, 6400),
        (5, 3200),
        (9999, 10000),
        (1, 1),
        (0, 5),
    ],
)
def test_python_and_postgresql_round_the_percentage_identically(numerator, denominator):
    """Ties included (1/3200 = 0.03125 %): the CHECK uses PostgreSQL round(); storage uses
    display_percentage(); they must agree for every fraction."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT round(%s::numeric * 100 / %s, 4)", [numerator, denominator])
        in_db = cursor.fetchone()[0]
    assert completion.display_percentage(Fraction(numerator, denominator)) == in_db


def test_result_history_stays_append_only(closed):
    snapshot, _, _ = closed
    first = snapshot.results.get(sequence=1)
    with pytest.raises(DatabaseError), transaction.atomic():
        QuarterCompletionResult.objects.filter(pk=first.pk).update(percentage=Decimal("99.0000"))
    with pytest.raises(DatabaseError), transaction.atomic():
        first.delete()


# --- 4. quarter status labels
# ---------------------------------------------------------------------------


def test_the_status_labels_by_quarter_state():
    in_quarter, after = Q1.start_at + timedelta(days=30), Q1.end_at + timedelta(hours=1)
    assert completion.quarter_status(Q1, in_quarter, False) == "OFFICIAL_IN_PROGRESS"
    # a result can never make an open quarter look finalized
    assert completion.quarter_status(Q1, in_quarter, True) == "OFFICIAL_IN_PROGRESS"
    assert completion.quarter_status(Q1, after, True) == "OFFICIAL_FINALIZED"
    assert completion.quarter_status(Q1, after, False) == "OFFICIAL_PENDING_FINALIZATION"
    for state in (in_quarter, after, Q4_2026.start_at + timedelta(days=1)):
        assert completion.quarter_status(Q4_2026, state, True) == "RECONSTRUCTED_INFORMATIONAL"
        assert completion.quarter_status(Q4_2026, state, False) == "RECONSTRUCTED_INFORMATIONAL"


def test_the_api_never_calls_an_open_quarter_finalized_and_finalizes_after_the_close(
    client_for, closed, rm
):
    # the closed fixture stored results at the close; look at the quarter while it was still open
    open_body = _get(client_for, rm.user, "me/", now=OPEN_NOW).json()
    assert open_body["summary"]["quarter_status"] == "OFFICIAL_IN_PROGRESS"
    assert open_body["summary"]["is_final"] is False
    done = _get(client_for, rm.user, "me/", now=CLOSED_NOW, quarter="2027Q1").json()
    assert (
        done["summary"]["quarter_status"] == "OFFICIAL_FINALIZED"
        and done["summary"]["is_final"] is True
    )
    assert done["summary"]["percentage"] == "33.3333"  # the STORED result
    listed = _get(client_for, rm.user, "quarters/", now=CLOSED_NOW).json()["quarters"]
    assert {q["quarter"]: q["quarter_status"] for q in listed}["2027Q1"] == "OFFICIAL_FINALIZED"


def test_a_closed_quarter_without_its_stored_result_is_pending_finalization(client_for, rm):
    make_client(rm, BEFORE)
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    body = _get(client_for, rm.user, "me/", now=CLOSED_NOW, quarter="2027Q1").json()
    assert body["summary"]["quarter_status"] == "OFFICIAL_PENDING_FINALIZATION"
    assert body["summary"]["is_final"] is False


def test_q4_2026_stays_reconstructed_informational_even_with_a_stored_result(client_for, rm):
    make_client(rm, ist(2026, 8, 1, 10))
    snapshots.ensure_snapshots(Q4_2026, ist(2026, 10, 1, 0, 30))
    completion.close_quarter(Q4_2026, ist(2027, 1, 2, 1))
    body = _get(client_for, rm.user, "me/", now=ist(2027, 1, 3, 9), quarter="2026Q4").json()
    assert body["summary"]["quarter_status"] == "RECONSTRUCTED_INFORMATIONAL"
    assert body["summary"]["is_official"] is False and body["summary"]["is_final"] is False


def test_an_official_quarter_with_unresolved_evidence_is_never_labelled_finalized(
    client_for, rm, unproven_world
):
    assert (
        completion.quarter_status(Q1, CLOSED_NOW, True, evidence_complete=False)
        == "OFFICIAL_EVIDENCE_INCOMPLETE"
    )
    assert (
        completion.quarter_status(Q1, OPEN_NOW, False, evidence_complete=False)
        == "OFFICIAL_EVIDENCE_INCOMPLETE"
    )
    body = _get(client_for, rm.user, "me/").json()
    assert (
        body["summary"]["quarter_status"] == "OFFICIAL_EVIDENCE_INCOMPLETE"
        and body["summary"]["is_final"] is False
    )
    completion.close_quarter(Q1, CLOSED_NOW)
    done = _get(client_for, rm.user, "me/", now=CLOSED_NOW, quarter="2027Q1").json()
    assert (
        done["summary"]["quarter_status"] == "OFFICIAL_EVIDENCE_INCOMPLETE"
        and done["summary"]["is_final"] is False
    )
