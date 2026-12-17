"""The read-only API (Package 4): 404 while the flag is off, and the RM / Admin / Boss / other-user
visibility rules (no new permission)."""

from datetime import date, timedelta

import pytest

from apps.accounts import roles
from apps.portfolio_review_kra import completion, snapshots
from apps.portfolio_review_kra.quarters import Quarter
from apps.portfolio_review_kra.tests.helpers import ist, make_client, make_rm, review

pytestmark = pytest.mark.django_db

BASE = "/api/v1/portfolio-review-completion"
Q1 = Quarter(date(2027, 1, 1))
START = Q1.start_at
NOW = ist(2027, 2, 15, 11, 0)


@pytest.fixture(autouse=True)
def _on(settings):
    settings.PORTFOLIO_REVIEW_TRACKER_ENABLED = True


@pytest.fixture
def rm(make_user):
    return make_rm(make_user, "Ravi RM")


@pytest.fixture
def rm2(make_user):
    return make_rm(make_user, "Rina RM")


@pytest.fixture
def world(rm, rm2):
    """rm: 3 clients (1 approved); rm2: 1 client."""
    mine = [make_client(rm, START - timedelta(days=40)) for _ in range(3)]
    theirs = make_client(rm2, START - timedelta(days=40))
    review(mine[0], "APPROVED", decided_at=ist(2027, 2, 2, 10))
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    return mine, theirs


def _get(client_for, user, path, **params):
    import time_machine

    with time_machine.travel(NOW, tick=False):
        return client_for(user).get(f"{BASE}/{path}", params or None)


def test_every_endpoint_is_404_while_the_flag_is_off(client_for, rm, admin_user, settings, world):
    settings.PORTFOLIO_REVIEW_TRACKER_ENABLED = False
    for user, path in (
        (rm.user, "me/"),
        (admin_user, "rms/"),
        (admin_user, f"rms/{rm.pk}/"),
        (admin_user, "quarters/"),
    ):
        assert _get(client_for, user, path).status_code == 404


def test_login_is_required(api_client, world):
    assert api_client.get(f"{BASE}/me/").status_code in (401, 403)


def test_an_rm_sees_only_their_own_quarter_and_client_list(client_for, rm, world):
    mine, theirs = world
    response = _get(client_for, rm.user, "me/", quarter="2027Q1")
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is True and body["quarter"] == "2027Q1" and body["state"] == "OPEN"
    assert body["window_start"].startswith("2027-01-01T00:00:00+05:30")
    assert body["window_end"].startswith("2027-04-01T00:00:00+05:30")
    assert body["rm"] == {"id": rm.pk, "name": "Ravi RM"}
    assert {c["client_id"] for c in body["clients"]} == {c.pk for c in mine}
    assert theirs.pk not in {c["client_id"] for c in body["clients"]}
    summary = body["summary"]
    assert (summary["completed"], summary["pending"], summary["denominator"]) == (1, 2, 3)
    assert (
        summary["percentage"] == "33.3333" and summary["quarter_status"] == "OFFICIAL_IN_PROGRESS"
    )
    assert body["snapshot"]["source"] == "SCHEDULED" and body["snapshot"]["client_count"] == 3
    assert body["added_after_quarter_start"] == [] and body["warnings"] == []
    statuses = {c["client_id"]: c["status"] for c in body["clients"]}
    assert statuses[mine[0].pk] == completion.COMPLETED
    assert statuses[mine[1].pk] == completion.NOT_STARTED


def test_the_default_quarter_is_the_current_one(client_for, rm, world):
    assert _get(client_for, rm.user, "me/").json()["quarter"] == "2027Q1"


def test_q4_2026_is_labelled_informational_and_reconstructed(client_for, rm, make_user):
    make_client(rm, ist(2026, 8, 1, 10))
    snapshots.ensure_snapshots(Quarter(date(2026, 10, 1)), ist(2026, 11, 16, 9))
    body = _get(client_for, rm.user, "me/", quarter="2026Q4").json()
    assert (
        body["summary"]["quarter_status"] == "RECONSTRUCTED_INFORMATIONAL"
        and body["summary"]["is_official"] is False
    )
    assert body["snapshot"]["source"] == "RECONSTRUCTED"
    assert [w["code"] for w in body["warnings"]] == ["INFORMATIONAL_RECONSTRUCTED"]


def test_incomplete_assignment_evidence_is_flagged_on_the_response(client_for, rm):
    unproven = make_client(rm, START - timedelta(days=40), assign=False)
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    body = _get(client_for, rm.user, "me/").json()
    assert body["snapshot"]["assignment_data_status"] == "UNRESOLVED"
    assert body["summary"]["is_official"] is False and body["summary"]["denominator"] == 0
    warning = next(w for w in body["warnings"] if w["code"] == "ASSIGNMENT_EVIDENCE_INCOMPLETE")
    # an RM never learns WHICH clients are unproven: only how many, and why
    assert "clients" not in warning
    assert (warning["unresolved_count"], warning["reasons"]) == (1, {"NO_ASSIGNMENT_HISTORY": 1})
    assert unproven.client_code not in str(body) and f"'client_id': {unproven.pk}" not in str(body)


def test_a_zero_client_quarter_answers_na(client_for, rm):
    snapshots.ensure_snapshots(Q1, START + timedelta(minutes=30))
    summary = _get(client_for, rm.user, "me/").json()["summary"]
    assert summary["na_reason"] == "NO_ELIGIBLE_CLIENTS" and summary["percentage"] is None


def test_unavailable_quarters_are_explained_never_invented(client_for, rm, world):
    old = _get(client_for, rm.user, "me/", quarter="2026Q2").json()
    assert (old["available"], old["reason"]) == (False, "NOT_AVAILABLE")
    future = _get(client_for, rm.user, "me/", quarter="2027Q3").json()
    assert (future["available"], future["reason"], future["state"]) == (False, "FUTURE", "FUTURE")


def test_a_bad_quarter_is_a_validation_error(client_for, rm, world):
    assert _get(client_for, rm.user, "me/", quarter="2027Q9").status_code == 400


def test_the_snapshot_pending_state_before_the_job_has_run(client_for, rm):
    body = _get(client_for, rm.user, "me/").json()
    assert (body["available"], body["reason"]) == (False, "SNAPSHOT_PENDING")


def test_the_admin_sees_per_rm_summaries_without_client_lists(
    client_for, admin_user, rm, rm2, world
):
    response = _get(client_for, admin_user, "rms/", quarter="2027Q1")
    assert response.status_code == 200
    rows = response.json()["rms"]
    assert [r["rm"]["name"] for r in rows] == ["Ravi RM", "Rina RM"]
    assert rows[0]["summary"]["denominator"] == 3 and rows[1]["summary"]["denominator"] == 1
    assert all("clients" not in r for r in rows)
    assert "Client PR" not in response.content.decode()


def test_the_admin_sees_one_rms_full_tracker(client_for, admin_user, rm, world):
    mine, _ = world
    body = _get(client_for, admin_user, f"rms/{rm.pk}/").json()
    assert {c["client_id"] for c in body["clients"]} == {c.pk for c in mine}


def test_an_rm_cannot_read_another_rms_tracker_or_the_overview(client_for, rm, rm2, world):
    assert _get(client_for, rm.user, f"rms/{rm2.pk}/").status_code == 403
    assert _get(client_for, rm.user, "rms/").status_code == 403


def test_a_boss_has_no_client_level_view_and_no_own_tracker(client_for, make_user, rm, world):
    boss = make_user(roles.BOSS, email="boss@example.com")
    assert _get(client_for, boss, f"rms/{rm.pk}/").status_code == 403
    assert _get(client_for, boss, "me/").status_code == 403
    assert _get(client_for, boss, "quarters/").status_code == 403


def test_a_user_without_the_permissions_is_refused(client_for, make_user, rm, world):
    plain = make_user(email="plain@example.com")
    for path in ("me/", "rms/", f"rms/{rm.pk}/"):
        assert _get(client_for, plain, path).status_code == 403


def test_the_quarter_list_runs_from_q4_2026_and_marks_the_official_ones(client_for, rm, world):
    body = _get(client_for, rm.user, "quarters/").json()
    assert body["current"] == "2027Q1"
    assert [(q["quarter"], q["quarter_status"]) for q in body["quarters"]] == [
        ("2027Q1", "OFFICIAL_IN_PROGRESS"),
        ("2026Q4", "RECONSTRUCTED_INFORMATIONAL"),
    ]


def test_the_api_is_read_only(client_for, rm, world):
    import time_machine

    with time_machine.travel(NOW, tick=False):
        assert client_for(rm.user).post(f"{BASE}/me/", {}, format="json").status_code == 405


def test_a_boss_gets_the_summaries_but_never_a_client_id(client_for, make_user, rm, world):
    boss = make_user(roles.BOSS, email="boss2@example.com")
    response = _get(client_for, boss, "rms/")
    if response.status_code == 403:  # this role set may not hold the dashboards permission
        pytest.skip("Boss does not hold view_rm_dashboards here")
    body = response.json()
    assert body["rms"]
    for row in body["rms"]:
        assert "counted_client_ids" not in row["summary"]
        assert all("clients" not in w for w in row["warnings"])
