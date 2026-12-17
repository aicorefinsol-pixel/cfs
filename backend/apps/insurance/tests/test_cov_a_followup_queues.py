# ruff: noqa: F811, F401
"""Prospect follow-up list queues / prospect filter / cancel endpoint and the combined follow-up
overview for closed renewal follow-ups. Insurance users see only follow-ups of their own prospects
and cases; an out-of-scope id answers the same 404 as a missing one."""

from datetime import timedelta

import pytest

from apps.audit.models import AuditLog
from apps.insurance import renewal_services as rs
from apps.insurance import services
from apps.insurance.errors import InsuranceAccessDenied
from apps.insurance.followup_overview import combined_follow_ups
from apps.insurance.models import (
    InsuranceFollowUp,
    InsurancePolicyTerm,
    RenewalCase,
    RenewalFollowUp,
)

from .cov_a_support import (  # noqa: F401
    FOLLOWUPS,
    OVERVIEW,
    TODAY,
    at,
    frozen_today,
    make_mgr_client,
    make_mgr_policy,
    mgr_company,
    outsider,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def board(frozen_today, ins_user, make_prospect):
    """One prospect of the plain Insurance user with five follow-ups in every state."""
    prospect = make_prospect(name="Queue Prospect")
    make = services.create_insurance_followup
    rows = {
        "overdue": make(
            actor=ins_user, prospect_id=prospect["id"], scheduled_at=at(TODAY - timedelta(days=2))
        ),
        "today": make(actor=ins_user, prospect_id=prospect["id"], scheduled_at=at(TODAY, 18)),
        "upcoming": make(
            actor=ins_user, prospect_id=prospect["id"], scheduled_at=at(TODAY + timedelta(days=4))
        ),
        "completed": make(
            actor=ins_user, prospect_id=prospect["id"], scheduled_at=at(TODAY - timedelta(days=1))
        ),
        "cancelled": make(
            actor=ins_user, prospect_id=prospect["id"], scheduled_at=at(TODAY + timedelta(days=9))
        ),
    }
    services.complete_insurance_followup(
        actor=ins_user,
        followup_id=rows["completed"].pk,
        contact_data={
            "contacted_at": at(TODAY, 10),
            "mode": "CALL",
            "outcome": "CONNECTED",
            "notes": "Spoke.",
        },
    )
    services.cancel_insurance_followup(actor=ins_user, followup_id=rows["cancelled"].pk)
    return {"prospect": prospect, **rows}


def _ids(response):
    assert response.status_code == 200, response.content
    return [row["id"] for row in response.json()["results"]]


@pytest.mark.parametrize(
    ("queue", "expected"),
    [
        ("overdue", ["overdue"]),
        ("today", ["today"]),
        ("upcoming", ["upcoming"]),
        ("completed", ["completed"]),
        ("cancelled", ["cancelled"]),
    ],
)
def test_each_follow_up_queue_returns_only_its_own_follow_ups(ins_client, board, queue, expected):
    got = _ids(ins_client.get(FOLLOWUPS, {"queue": queue}))
    assert got == [board[name].pk for name in expected]


def test_queue_all_is_default_and_case_insensitive_and_ordered_by_time(ins_client, board):
    everything = _ids(ins_client.get(FOLLOWUPS))
    assert len(everything) == 5
    assert everything == _ids(ins_client.get(FOLLOWUPS, {"queue": "ALL"}))
    expected_order = sorted(
        (board[n] for n in ("overdue", "today", "upcoming", "completed", "cancelled")),
        key=lambda f: (f.scheduled_at, f.pk),
    )
    assert everything == [f.pk for f in expected_order]


def test_an_unknown_queue_is_a_field_error(ins_client, board):
    response = ins_client.get(FOLLOWUPS, {"queue": "someday"})
    assert response.status_code == 400
    assert response.json()["fields"]["queue"] == ["Invalid queue filter."]


def test_prospect_filter_narrows_to_one_prospect_and_rejects_bad_ids(
    ins_client, board, make_prospect, ins_user
):
    other = make_prospect(name="Second Prospect")
    extra = services.create_insurance_followup(
        actor=ins_user, prospect_id=other["id"], scheduled_at=at(TODAY + timedelta(days=1))
    )
    assert _ids(ins_client.get(FOLLOWUPS, {"prospect": other["id"]})) == [extra.pk]
    assert len(_ids(ins_client.get(FOLLOWUPS, {"prospect": board["prospect"]["id"]}))) == 5
    for bad in ("abc", "0", "-3", "1.5"):
        response = ins_client.get(FOLLOWUPS, {"prospect": bad})
        assert response.status_code == 400, bad
        assert response.json()["fields"]["prospect"] == ["Enter a valid prospect ID."]
    assert ins_client.get(FOLLOWUPS, {"prospect": 999999}).status_code == 404


def test_cancel_endpoint_cancels_a_pending_follow_up_and_audits_it(
    ins_client,
    board,
    ins_user,
    frozen_today,
):
    target = board["upcoming"]
    response = ins_client.post(f"{FOLLOWUPS}{target.pk}/cancel/")
    assert response.status_code == 200, response.content
    assert response.json()["id"] == target.pk and response.json()["status"] == "CANCELLED"
    target.refresh_from_db()
    assert target.status == InsuranceFollowUp.Status.CANCELLED
    assert target.cancelled_by == ins_user and target.cancelled_at is not None
    assert AuditLog.objects.filter(
        action="insurance.followup_cancelled", entity_id=str(target.pk)
    ).exists()
    # cancelling again is refused (only a pending follow-up can be cancelled)
    again = ins_client.post(f"{FOLLOWUPS}{target.pk}/cancel/")
    assert again.status_code == 400
    assert "followup" in again.json()["fields"]


def test_cancel_endpoint_refuses_a_request_body_and_changes_nothing(ins_client, board):
    target = board["today"]
    response = ins_client.post(f"{FOLLOWUPS}{target.pk}/cancel/", {"reason": "x"}, format="json")
    assert response.status_code == 400
    assert response.json()["fields"]["body"] == ["This endpoint does not accept a request body."]
    target.refresh_from_db()
    assert target.status == InsuranceFollowUp.Status.PENDING


def test_a_colleague_cannot_cancel_or_list_follow_ups_of_another_users_prospect(
    ins_client_two, board
):
    target = board["today"]
    foreign = ins_client_two.post(f"{FOLLOWUPS}{target.pk}/cancel/")
    missing = ins_client_two.post(f"{FOLLOWUPS}999999/cancel/")
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()
    assert ins_client_two.get(FOLLOWUPS, {"queue": "overdue"}).json()["count"] == 0
    target.refresh_from_db()
    assert target.status == InsuranceFollowUp.Status.PENDING


# --- combined overview: closed renewal follow-ups ---------------------------------------------


@pytest.fixture
def renewal_board(frozen_today, ins_manager, make_mgr_client, make_mgr_policy):
    client = make_mgr_client()
    policy = make_mgr_policy(
        client,
        policy_number="RN-9",
        start_date="2025-12-01",
        expiry_date="2026-11-30",
        responsible_employee=ins_manager.employee.pk,
    )
    rs.run_renewal_schedule(at(TODAY))
    case = RenewalCase.objects.get(
        term=InsurancePolicyTerm.objects.get(policy_id=policy["id"], sequence=1)
    )

    def schedule(note):
        case.refresh_from_db()
        return rs.schedule_follow_up(
            actor=ins_manager,
            case_id=case.pk,
            version=case.version,
            data={"scheduled_on": (TODAY + timedelta(days=2)).isoformat(), "notes": note},
        )

    done = schedule("to complete")
    dropped = schedule("to cancel")
    still_open = schedule("stays open")
    rs.complete_follow_up(
        actor=ins_manager,
        follow_up_id=done.pk,
        data={"completed_on": TODAY.isoformat(), "outcome": "Client will renew."},
    )
    rs.cancel_follow_up(actor=ins_manager, follow_up_id=dropped.pk, reason="Client unreachable")
    return {"done": done, "dropped": dropped, "open": still_open, "case": case}


def test_overview_shows_closed_renewal_follow_ups_with_their_state_detail(
    manager_client, renewal_board
):
    def rows(status):
        response = manager_client.get(OVERVIEW, {"status": status, "source": "renewal"})
        assert response.status_code == 200, response.content
        return {r["id"]: r for r in response.json()["results"]}

    done = rows("done")
    row = done[f"RENEWAL_FOLLOW_UP-{renewal_board['done'].pk}"]
    assert row["state"] == "DONE"
    assert row["state_detail"] == f"Completed on {TODAY.isoformat()}"
    assert len(done) == 1

    cancelled = rows("cancelled")
    row = cancelled[f"RENEWAL_FOLLOW_UP-{renewal_board['dropped'].pk}"]
    assert row["state"] == "CANCELLED" and row["state_detail"] == "Cancelled"
    assert len(cancelled) == 1

    open_rows = rows("open")
    assert list(open_rows) == [f"RENEWAL_FOLLOW_UP-{renewal_board['open'].pk}"]
    assert RenewalFollowUp.objects.count() == 3


def test_overview_closed_renewal_follow_ups_are_invisible_to_other_insurance_users(
    ins_client, renewal_board
):
    for status in ("done", "cancelled", "all"):
        response = ins_client.get(OVERVIEW, {"status": status})
        assert response.status_code == 200
        assert response.json()["results"] == []


def test_overview_service_refuses_a_user_without_insurance_access(outsider, ins_manager):
    with pytest.raises(InsuranceAccessDenied):
        combined_follow_ups(actor=outsider, params={})
    assert combined_follow_ups(actor=ins_manager, params={}) == []


def test_selector_refuses_an_unknown_queue_even_when_called_directly(ins_user, ins_user_two):
    from apps.core.errors import FieldValidationError
    from apps.insurance import selectors

    with pytest.raises(FieldValidationError) as exc:
        selectors.followups(ins_user, queue="someday")
    assert exc.value.fields == {"queue": ["Invalid queue filter."]}
    assert list(selectors.followups(ins_user_two, queue="all")) == []
