"""Package 4 final hardening: the quarter-wide unresolved-evidence policy and its resolution flow,
who
`rms/<id>/` may name, and the aggregate quarter status."""

from datetime import date, timedelta

import pytest
import time_machine
from django.db import DatabaseError, transaction

from apps.accounts import roles
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.portfolio_review_kra import completion, snapshots
from apps.portfolio_review_kra.models import (
    EvidenceResolutionKind,
    QuarterAssignmentSnapshot,
    QuarterCompletionResult,
    QuarterEvidenceResolution,
)
from apps.portfolio_review_kra.quarters import Quarter
from apps.portfolio_review_kra.tests.helpers import (
    assign_at,
    ist,
    make_admin,
    make_client,
    make_rm,
    review,
)

pytestmark = pytest.mark.django_db

BASE = "/api/v1/portfolio-review-completion"
Q1 = Quarter(date(2027, 1, 1))
Q4_2026 = Quarter(date(2026, 10, 1))
START = Q1.start_at
BEFORE = START - timedelta(days=40)
OPEN_NOW = ist(2027, 2, 15, 11, 0)
CLOSED_NOW = Q1.end_at + timedelta(hours=2)
LATER = Q1.end_at + timedelta(days=3)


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
    params.setdefault("quarter", "2027Q1")  # after the close "the current quarter" is the next one
    with time_machine.travel(now, tick=False):
        return client_for(user).get(f"{BASE}/{path}", params)


def _snap(rm_):
    return QuarterAssignmentSnapshot.objects.get(rm=rm_, quarter_start=Q1.start)


def _statuses(client_for, rms_, now):
    return {
        r.pk: _get(client_for, r.user, "me/", now=now).json()["summary"]["quarter_status"]
        for r in rms_
    }


@pytest.fixture
def unresolved_world(rm, rm2):
    """Two RMs with proven clients, one approved; one client with no assignment history at all."""
    a, b = make_client(rm, BEFORE), make_client(rm, BEFORE)
    c = make_client(rm2, BEFORE)
    review(a, "APPROVED", decided_at=ist(2027, 2, 2, 10))
    unproven = make_client(rm, BEFORE, assign=False)
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    return (a, b, c), unproven


# --- 1. the quarter-wide unresolved policy and its resolution flow
# ----------------------------------------


def test_no_rm_is_official_until_the_unresolved_client_is_resolved(
    client_for, rm, rm2, unresolved_world
):
    for when in (OPEN_NOW, CLOSED_NOW):
        assert set(_statuses(client_for, (rm, rm2), when).values()) == {
            "OFFICIAL_EVIDENCE_INCOMPLETE"
        }
    for holder in (rm, rm2):
        block = completion.snapshot_block(_snap(holder))
        assert block["is_official"] is False and block["evidence_complete"] is False
    completion.close_quarter(Q1, CLOSED_NOW)
    assert not QuarterCompletionResult.objects.filter(
        is_official=True
    ).exists()  # nothing stored official
    assert completion.quarter_status_of(Q1, CLOSED_NOW) == "OFFICIAL_EVIDENCE_INCOMPLETE"
    for holder in (rm, rm2):  # even with a stored result a figure is never final
        body = _get(client_for, holder.user, "me/", now=CLOSED_NOW).json()
        assert body["summary"]["is_final"] is False and body["summary"]["is_official"] is False


def test_resolving_the_evidence_makes_the_correct_status_and_result_flow_possible(
    client_for, rm, rm2, unresolved_world
):
    _, unproven = unresolved_world
    admin = make_admin()
    completion.close_quarter(Q1, CLOSED_NOW)
    assert completion.quarter_status_of(Q1, CLOSED_NOW) == "OFFICIAL_EVIDENCE_INCOMPLETE"

    row = completion.resolve_unresolved(
        Q1, unproven.pk, actor=admin, reason="Checked the file: onboarded 2027-01-10", now=LATER
    )
    assert row.resolution == EvidenceResolutionKind.NOT_ELIGIBLE
    # the frozen snapshots are untouched; the evidence is now complete
    assert _snap(rm).unresolved and completion.evidence_complete(_snap(rm))
    # ... but the stored results were stored while the evidence was incomplete: nothing is final yet
    assert completion.quarter_status_of(Q1, LATER) == "OFFICIAL_PENDING_FINALIZATION"
    assert set(_statuses(client_for, (rm, rm2), LATER).values()) == {
        "OFFICIAL_PENDING_FINALIZATION"
    }

    completion.supersede_result(_snap(rm), LATER, reason="Evidence resolved", actor=admin)
    assert (
        completion.quarter_status_of(Q1, LATER) == "OFFICIAL_PARTIALLY_FINALIZED"
    )  # rm2 still pending
    completion.supersede_result(_snap(rm2), LATER, reason="Evidence resolved", actor=admin)
    assert completion.quarter_status_of(Q1, LATER) == "OFFICIAL_FINALIZED"

    for holder in (rm, rm2):
        summary = _get(client_for, holder.user, "me/", now=LATER).json()["summary"]
        assert summary["quarter_status"] == "OFFICIAL_FINALIZED" and summary["is_final"] is True
        assert summary["is_official"] is True and summary["stored_result"]["sequence"] == 2
    final = _snap(rm).results.get(sequence=2)
    assert final.is_official is True and final.numerator == 1 and final.denominator == 2
    assert _snap(rm).results.get(sequence=1).is_official is False  # the history keeps both


def test_only_some_resolved_keeps_the_quarter_incomplete(rm, rm2):
    a = make_client(rm, BEFORE)
    u1 = make_client(rm, BEFORE, assign=False)
    u2 = make_client(rm2, BEFORE, assign=False)
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    admin = make_admin()
    completion.resolve_unresolved(Q1, u1.pk, actor=admin, reason="verified", now=OPEN_NOW)
    assert [u["client_id"] for u in completion.remaining_unresolved(_snap(rm))] == [u2.pk]
    assert completion.quarter_status_of(Q1, OPEN_NOW) == "OFFICIAL_EVIDENCE_INCOMPLETE"
    completion.resolve_unresolved(Q1, u2.pk, actor=admin, reason="verified", now=OPEN_NOW)
    assert completion.remaining_unresolved(_snap(rm)) == []
    assert completion.quarter_status_of(Q1, OPEN_NOW) == "OFFICIAL_IN_PROGRESS"
    assert a.pk in _snap(rm).clients.values_list(
        "client_id", flat=True
    )  # denominators never changed


def test_who_may_resolve_and_what(rm, rm2, make_user, unresolved_world):
    _, unproven = unresolved_world
    a_proven = make_client(rm, BEFORE)
    admin = make_admin()
    with pytest.raises(completion.ResultNotAllowed):  # an RM
        completion.resolve_unresolved(Q1, unproven.pk, actor=rm.user, reason="x", now=OPEN_NOW)
    boss = make_user(roles.BOSS, email="boss-res@example.com")
    with pytest.raises(completion.ResultNotAllowed):
        completion.resolve_unresolved(Q1, unproven.pk, actor=boss, reason="x", now=OPEN_NOW)
    with pytest.raises(completion.ResultNotAllowed):  # no reason
        completion.resolve_unresolved(Q1, unproven.pk, actor=admin, reason="  ", now=OPEN_NOW)
    with pytest.raises(completion.ResultNotAllowed):  # not an unresolved client of the quarter
        completion.resolve_unresolved(Q1, a_proven.pk, actor=admin, reason="x", now=OPEN_NOW)
    first = completion.resolve_unresolved(
        Q1, unproven.pk, actor=admin, reason="checked", now=OPEN_NOW
    )
    again = completion.resolve_unresolved(
        Q1, unproven.pk, actor=admin, reason="checked again", now=OPEN_NOW
    )
    assert first.pk == again.pk and QuarterEvidenceResolution.objects.count() == 1  # idempotent


def test_resolutions_are_append_only_and_only_for_unresolved_clients_in_the_database(
    rm, unresolved_world
):
    _, unproven = unresolved_world
    admin = make_admin()
    row = completion.resolve_unresolved(
        Q1, unproven.pk, actor=admin, reason="checked", now=OPEN_NOW
    )
    with pytest.raises(DatabaseError), transaction.atomic():
        QuarterEvidenceResolution.objects.filter(pk=row.pk).update(reason="changed")
    with pytest.raises(DatabaseError), transaction.atomic():
        row.delete()
    proven = make_client(rm, BEFORE)
    with (
        pytest.raises(DatabaseError),
        transaction.atomic(),
    ):  # bypassing the service: the trigger refuses
        QuarterEvidenceResolution.objects.create(
            quarter_start=Q1.start,
            client=proven,
            resolution=EvidenceResolutionKind.NOT_ELIGIBLE,
            reason="x",
            resolved_by=admin,
            resolved_at=OPEN_NOW,
        )
    with pytest.raises(DatabaseError), transaction.atomic():  # no reason
        QuarterEvidenceResolution.objects.create(
            quarter_start=Q1.start,
            client=unproven,
            resolution=EvidenceResolutionKind.NOT_ELIGIBLE,
            reason="",
            resolved_by=admin,
            resolved_at=OPEN_NOW,
        )


def test_the_database_refuses_an_official_result_while_evidence_is_unresolved(rm, unresolved_world):
    completion.close_quarter(Q1, CLOSED_NOW)
    first = _snap(rm).results.get(sequence=1)
    fields = dict(
        snapshot=first.snapshot,
        quarter_start=first.quarter_start,
        rm=first.rm,
        sequence=2,
        basis="CORRECTION",
        supersedes=first,
        reason="try",
        numerator=first.numerator,
        denominator=first.denominator,
        percentage=first.percentage,
        na_reason="",
        counted_client_ids=list(first.counted_client_ids),
        evidence={},
        is_official=True,
        assignment_data_status=first.assignment_data_status,
        computed_at=LATER,
    )
    with pytest.raises(DatabaseError), transaction.atomic():
        QuarterCompletionResult.objects.create(**fields)


def test_unresolved_ids_stay_admin_only_before_and_after_a_partial_resolution(
    client_for, make_user, admin_user, rm, rm2
):
    u1 = make_client(rm, BEFORE, assign=False)
    u2 = make_client(rm2, BEFORE, assign=False)
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    completion.resolve_unresolved(Q1, u1.pk, actor=make_admin(), reason="verified", now=OPEN_NOW)
    body = _get(client_for, admin_user, "rms/").json()
    assert [u["client_id"] for u in body["unresolved_clients"]] == [
        u2.pk
    ]  # only what is still open
    for holder in (rm, rm2):
        text = _get(client_for, holder.user, "me/").content.decode()
        assert (
            u1.client_code not in text
            and u2.client_code not in text
            and "unresolved_clients" not in text
        )
    boss = make_user(roles.BOSS, email="boss-unres@example.com")
    assert "unresolved_clients" not in _get(client_for, boss, "rms/").json()


# --- 2. who rms/<id>/ may name and what each caller may see
# ------------------------------------------------


def _non_rm_department():
    return Department.objects.exclude(code="RM").first()


def test_the_rm_reads_only_their_own_tracker(client_for, rm, rm2):
    make_client(rm, BEFORE)
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    assert _get(client_for, rm.user, "me/").status_code == 200
    for path in ("rms/", f"rms/{rm.pk}/", f"rms/{rm2.pk}/", "quarters/x/"):
        assert _get(client_for, rm.user, path).status_code in (403, 404)


def test_a_former_rm_is_reachable_by_an_admin_but_an_admin_with_only_a_past_assignment_is_not(
    client_for, admin_user, rm, make_user
):
    make_client(rm, BEFORE)
    former = make_rm(make_user, "Gone RM")
    former.is_active = False
    former.save(update_fields=["is_active"])
    historic = EmployeeFactory(
        full_name="Past Holder",
        department=_non_rm_department(),
        user=make_user(email="past@example.com"),
    )
    old = make_client(rm, BEFORE - timedelta(days=100))
    assign_at(old, historic, BEFORE - timedelta(days=90), close_previous=True)
    assign_at(
        old, rm, BEFORE - timedelta(days=60), close_previous=True
    )  # ended before the quarter starts
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))

    response = _get(client_for, admin_user, f"rms/{former.pk}/")  # RM department, now inactive
    assert response.status_code == 200 and response.json()["rm"]["name"] == "Gone RM"
    assert not _snap_exists(historic)  # a past assignment alone builds no snapshot
    denied = _get(client_for, admin_user, f"rms/{historic.pk}/")
    assert denied.status_code == 404 and "Past Holder" not in denied.content.decode()


def _snap_exists(employee):
    return QuarterAssignmentSnapshot.objects.filter(rm=employee).exists()


def test_a_snapshot_of_the_requested_quarter_is_what_proves_a_non_rm_department_holder(
    client_for, admin_user, rm, make_user
):
    holder = EmployeeFactory(
        full_name="Interim Holder",
        department=_non_rm_department(),
        user=make_user(email="interim@example.com"),
    )
    client = make_client(rm, BEFORE)
    assign_at(
        client, holder, BEFORE + timedelta(days=1), close_previous=True
    )  # holds it at the start
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    assert _get(client_for, admin_user, f"rms/{holder.pk}/", quarter="2027Q1").status_code == 200
    # another quarter has no snapshot for them: nothing proves they are an RM there
    assert _get(client_for, admin_user, f"rms/{holder.pk}/", quarter="2026Q4").status_code == 404


def test_an_unrelated_or_unknown_employee_is_a_404_with_no_name(client_for, admin_user, rm):
    stranger = EmployeeFactory(full_name="Totally Unrelated", department=_non_rm_department())
    for target in (stranger.pk, 987654):
        response = _get(client_for, admin_user, f"rms/{target}/")
        assert response.status_code == 404 and "Totally Unrelated" not in response.content.decode()


def test_the_authorized_readers_see_what_their_rule_allows_and_no_more(
    client_for, make_user, admin_user, rm
):
    client = make_client(rm, BEFORE)
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    # Admin: summaries (names) AND the client-level tracker
    assert _get(client_for, admin_user, "rms/").status_code == 200
    detail = _get(client_for, admin_user, f"rms/{rm.pk}/").json()
    assert {c["client_id"] for c in detail["clients"]} == {client.pk}
    # a client-level reader without the dashboards permission (MIS Executive): the tracker, not the
    # summaries
    reader = make_user(roles.MIS_EXECUTIVE, email="mis-final@example.com")
    assert _get(client_for, reader, f"rms/{rm.pk}/").status_code == 200
    assert _get(client_for, reader, "rms/").status_code == 403
    # Boss: figures and names only (the existing summary policy), never a client or the
    # client-level view
    boss = make_user(roles.BOSS, email="boss-final@example.com")
    summaries = _get(client_for, boss, "rms/")
    assert summaries.status_code == 200
    text = summaries.content.decode()
    assert "Ravi RM" in text  # names are part of the summary policy ...
    assert client.client_code not in text and client.name not in text  # ... client data is not
    assert "counted_client_ids" not in text and '"clients"' not in text
    assert _get(client_for, boss, f"rms/{rm.pk}/").status_code == 403
    assert _get(client_for, boss, "me/").status_code == 403


# --- 3. the aggregate quarter status
# --------------------------------------------------------------------------


@pytest.fixture
def two_rms(rm, rm2):
    a = make_client(rm, BEFORE)
    make_client(rm2, BEFORE)
    review(a, "APPROVED", decided_at=ist(2027, 2, 2, 10))
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    return rm, rm2


def test_an_open_quarter_is_in_progress_even_if_a_result_row_exists(two_rms):
    assert completion.quarter_status_of(Q1, OPEN_NOW) == "OFFICIAL_IN_PROGRESS"


def test_closed_with_no_stored_result_is_pending_finalization(client_for, two_rms):
    assert completion.quarter_status_of(Q1, CLOSED_NOW) == "OFFICIAL_PENDING_FINALIZATION"
    listed = _get(client_for, two_rms[0].user, "quarters/", now=CLOSED_NOW).json()["quarters"]
    assert {q["quarter"]: q["quarter_status"] for q in listed}[
        "2027Q1"
    ] == "OFFICIAL_PENDING_FINALIZATION"


def test_a_partial_close_is_partially_finalized_and_agrees_with_each_rm(client_for, two_rms):
    rm_, rm2_ = two_rms
    with transaction.atomic():
        completion._create_result(
            _snap(rm_), CLOSED_NOW, sequence=1, basis="CLOSE"
        )  # only one RM closed
    assert completion.quarter_status_of(Q1, CLOSED_NOW) == "OFFICIAL_PARTIALLY_FINALIZED"
    listed = _get(client_for, rm_.user, "quarters/", now=CLOSED_NOW).json()["quarters"]
    assert {q["quarter"]: q["quarter_status"] for q in listed}[
        "2027Q1"
    ] == "OFFICIAL_PARTIALLY_FINALIZED"
    assert _statuses(client_for, (rm_, rm2_), CLOSED_NOW) == {
        rm_.pk: "OFFICIAL_FINALIZED",
        rm2_.pk: "OFFICIAL_PENDING_FINALIZATION",
    }
    summaries = _get(client_for, make_admin(), "rms/", now=CLOSED_NOW)
    if summaries.status_code == 200:
        assert summaries.json()["quarter_status"] == "OFFICIAL_PARTIALLY_FINALIZED"


def test_fully_closed_with_complete_evidence_is_finalized_everywhere(
    client_for, two_rms, admin_user
):
    completion.close_quarter(Q1, CLOSED_NOW)
    assert completion.quarter_status_of(Q1, CLOSED_NOW) == "OFFICIAL_FINALIZED"
    assert set(_statuses(client_for, two_rms, CLOSED_NOW).values()) == {"OFFICIAL_FINALIZED"}
    body = _get(client_for, admin_user, "rms/", now=CLOSED_NOW).json()
    assert body["quarter_status"] == "OFFICIAL_FINALIZED"
    assert {r["summary"]["quarter_status"] for r in body["rms"]} == {"OFFICIAL_FINALIZED"}


def test_a_reconstructed_quarter_is_never_finalized_and_a_quarter_with_no_snapshots_is_not_either(
    rm,
):
    make_client(rm, ist(2026, 8, 1, 10))
    snapshots.ensure_snapshots(Q4_2026, ist(2026, 10, 1, 0, 30))
    completion.close_quarter(Q4_2026, ist(2027, 1, 2, 1))
    assert (
        completion.quarter_status_of(Q4_2026, ist(2027, 1, 3, 9)) == "RECONSTRUCTED_INFORMATIONAL"
    )
    assert (
        completion.quarter_status_of(Q1, CLOSED_NOW) == "OFFICIAL_PENDING_FINALIZATION"
    )  # no snapshot yet


def test_the_quarter_is_incomplete_when_a_later_snapshot_lists_another_unresolved_client(rm, rm2):
    from apps.portfolio_review_kra.models import AssignmentDataStatus, SnapshotSource

    make_client(rm, BEFORE)
    snapshots.ensure_snapshots(
        Q1, START + timedelta(minutes=30)
    )  # rm and (no clients) are complete
    assert completion.quarter_status_of(Q1, OPEN_NOW) == "OFFICIAL_IN_PROGRESS"
    stray = make_client(rm, BEFORE, assign=False)
    other = EmployeeFactory(full_name="Late RM", department=Department.objects.get(code="RM"))
    with transaction.atomic():  # a snapshot built later from history that now shows another gap
        QuarterAssignmentSnapshot.objects.create(
            quarter_start=Q1.start,
            rm=other,
            source=SnapshotSource.RECONSTRUCTED,
            assignment_data_status=AssignmentDataStatus.UNRESOLVED,
            is_official=True,
            taken_at=OPEN_NOW,
            client_count=0,
            digest=snapshots.digest_of([]),
            unresolved=[{"client_id": stray.pk, "reason": snapshots.NO_ASSIGNMENT_HISTORY}],
        )
    assert [u["client_id"] for u in completion.quarter_unresolved(Q1.start)] == [stray.pk]
    assert [u["client_id"] for u in completion.remaining_unresolved(_snap(rm))] == [stray.pk]
    assert completion.quarter_status_of(Q1, OPEN_NOW) == "OFFICIAL_EVIDENCE_INCOMPLETE"
    completion.resolve_unresolved(Q1, stray.pk, actor=make_admin(), reason="verified", now=OPEN_NOW)
    assert completion.quarter_status_of(Q1, OPEN_NOW) == "OFFICIAL_IN_PROGRESS"


def test_a_whitespace_only_reason_is_refused_by_the_database(unresolved_world):
    _, unproven = unresolved_world
    with pytest.raises(DatabaseError), transaction.atomic():
        QuarterEvidenceResolution.objects.create(
            quarter_start=Q1.start,
            client=unproven,
            resolution=EvidenceResolutionKind.NOT_ELIGIBLE,
            reason="   ",
            resolved_by=make_admin(),
            resolved_at=OPEN_NOW,
        )
