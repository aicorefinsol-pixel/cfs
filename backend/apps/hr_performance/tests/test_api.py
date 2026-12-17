"""HTTP-level checks: who gets which status code."""

import pytest

from apps.hr_performance import services

pytestmark = pytest.mark.django_db
BASE = "/api/v1/hr-performance"


def test_anonymous_gets_401(api_client):
    assert api_client.get(f"{BASE}/access/").status_code in (401, 403)
    assert api_client.get(f"{BASE}/queue/").status_code in (401, 403)


def test_access_flags_per_role(client_for, hr, verifier, boss, make_user):
    from apps.accounts import roles

    flags = lambda u: client_for(u).get(f"{BASE}/access/").json()  # noqa: E731
    assert flags(hr) == {
        "can_submit": True,
        "can_verify": False,
        "can_read_all": False,
        "scoring_enabled": False,
    }
    assert flags(verifier)["can_verify"] is True and flags(verifier)["can_submit"] is False
    assert flags(boss) == {
        "can_submit": False,
        "can_verify": False,
        "can_read_all": True,
        "scoring_enabled": False,
    }
    other = make_user(roles.EMPLOYEE, email="plain@example.com")
    assert flags(other) == {
        "can_submit": False,
        "can_verify": False,
        "can_read_all": False,
        "scoring_enabled": False,
    }


def test_hr_full_flow_over_http(
    client_for, hr, verifier, boss, period, entry_data, upload, private_media
):
    c = client_for(hr)
    draft = c.post(f"{BASE}/my/months/{period[0]}/{period[1]}/draft/")
    assert draft.status_code == 200 and draft.json()["can_edit"] is True
    rid = draft.json()["id"]
    assert c.post(f"{BASE}/revisions/{rid}/entries/", entry_data, format="json").status_code == 201
    up = c.post(
        f"{BASE}/revisions/{rid}/evidence/",
        {"file": upload(), "kind": "ATTENDANCE_SHEET"},
        format="multipart",
    )
    assert up.status_code == 201
    version = up.json()["version"]
    sub = c.post(f"{BASE}/revisions/{rid}/submit/", {"expected_version": version}, format="json")
    assert sub.status_code == 200 and sub.json()["state"] == "SUBMITTED"

    queue = client_for(verifier).get(f"{BASE}/queue/").json()
    assert [r["id"] for r in queue] == [rid]
    assert client_for(boss).get(f"{BASE}/queue/").status_code == 200  # Boss reads
    assert client_for(hr).get(f"{BASE}/queue/").status_code == 403  # HR does not

    # Boss reads but cannot decide; HR cannot decide; Admin can.
    assert (
        client_for(boss)
        .post(f"{BASE}/revisions/{rid}/decide/", {"decision": "APPROVE"}, format="json")
        .status_code
        == 403
    )
    assert (
        c.post(
            f"{BASE}/revisions/{rid}/decide/", {"decision": "APPROVE"}, format="json"
        ).status_code
        == 403
    )
    rej = client_for(verifier).post(
        f"{BASE}/revisions/{rid}/decide/", {"decision": "REJECT", "reason": "x"}, format="json"
    )
    assert rej.status_code == 400 and "reason" in rej.json()["fields"]
    ok = client_for(verifier).post(
        f"{BASE}/revisions/{rid}/decide/", {"decision": "APPROVE"}, format="json"
    )
    assert ok.status_code == 200 and ok.json()["revision"]["state"] == "APPROVED"
    assert ok.json()["recalculation_state"] == "NO_CALCULATION"


def test_admin_and_boss_cannot_edit_submitted_actuals(
    client_for, submitted, verifier, boss, entry_data
):
    entry = submitted.entries.first()
    for user in (verifier, boss):
        c = client_for(user)
        assert (
            c.patch(f"{BASE}/entries/{entry.pk}/", {"attendees": 1}, format="json").status_code
            == 403
        )
        assert (
            c.post(
                f"{BASE}/revisions/{submitted.pk}/entries/", entry_data, format="json"
            ).status_code
            == 403
        )
        assert (
            c.patch(f"{BASE}/revisions/{submitted.pk}/", {"notes": "x"}, format="json").status_code
            == 403
        )
        assert c.post(f"{BASE}/entries/{entry.pk}/remove/", {}, format="json").status_code == 403
        assert (
            c.post(f"{BASE}/revisions/{submitted.pk}/submit/", {}, format="json").status_code == 403
        )
    submitted.refresh_from_db()
    assert submitted.entries.first().attendees == 30


def test_other_hr_gets_404(client_for, hr_two, submitted):
    c = client_for(hr_two)
    assert c.get(f"{BASE}/revisions/{submitted.pk}/").status_code == 404
    assert c.get(f"{BASE}/my/months/").json() == []


def test_boss_reads_detail_and_history(client_for, approved, boss):
    body = client_for(boss).get(f"{BASE}/revisions/{approved.pk}/").json()
    assert body["state"] == "APPROVED" and body["can_edit"] is False and body["can_decide"] is False
    assert [e["kind"] for e in body["events"]] == ["CREATED", "SUBMITTED", "APPROVED"]


def test_plain_employee_blocked(client_for, make_user):
    from apps.accounts import roles

    c = client_for(make_user(roles.EMPLOYEE, email="e1@example.com"))
    assert c.get(f"{BASE}/my/months/").status_code == 403
    assert c.get(f"{BASE}/queue/").status_code == 403
    assert c.post(f"{BASE}/my/months/2026/12/draft/").status_code == 403


def test_admin_and_boss_cannot_read_a_working_draft(client_for, hr, verifier, boss, period):
    draft = services.open_draft(hr, period[0], period[1])
    for user in (verifier, boss):
        assert client_for(user).get(f"{BASE}/revisions/{draft.pk}/").status_code == 404
    assert client_for(hr).get(f"{BASE}/revisions/{draft.pk}/").status_code == 200
