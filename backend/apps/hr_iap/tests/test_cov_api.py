"""API coverage for HR IAP: every endpoint's happy path, its scope and the error envelope."""

from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.hr_iap import rotation, services
from apps.hr_iap.models import HrIapEvent, HrIapSettings, IapEvidence, PreIapProspect

from .conftest import GOOD_ROWS, PDF, csv_bytes, today

pytestmark = pytest.mark.django_db
BASE = "/api/v1/hr-iap"


# ---- access and settings -------------------------------------------------------------------------
def test_access_reports_roles_and_settings(hr, dme, admin, coordinator, client_for):
    body = client_for(hr).get(f"{BASE}/access/").json()
    assert body == {
        "is_hr": True,
        "is_dm": False,
        "can_read_all": False,
        "can_configure": False,
        "dm_coordinator_id": coordinator.pk,
        "event_based_from": None,
    }
    body = client_for(dme).get(f"{BASE}/access/").json()
    assert body["is_dm"] is True and body["is_hr"] is False
    body = client_for(admin).get(f"{BASE}/access/").json()
    assert body["can_configure"] is True and body["can_read_all"] is True


def test_access_before_configuration(hr, client_for):
    body = client_for(hr).get(f"{BASE}/access/").json()
    assert body["dm_coordinator_id"] is None and body["event_based_from"] is None


def test_settings_get_with_dm_not_live(admin, client_for):
    from apps.org.models import Department

    Department.objects.filter(code="DM").update(is_live=False)
    body = client_for(admin).get(f"{BASE}/settings/").json()
    assert body == {
        "dm_live": False,
        "dm_coordinator_id": None,
        "event_based_from": None,
        "candidates": [],
    }


def test_settings_put_sets_coordinator_and_rollout(admin, dme, client_for):
    emp = dme.employee
    first_next = (today().replace(day=1) + timedelta(days=32)).replace(day=1)
    r = client_for(admin).put(
        f"{BASE}/settings/",
        {"dm_coordinator_id": emp.pk, "event_based_from": str(first_next)},
        format="json",
    )
    assert r.status_code == 200
    body = r.json()
    assert body["dm_live"] is True and body["dm_coordinator_id"] == emp.pk
    assert body["event_based_from"] == str(first_next)
    assert {"id": emp.pk, "name": "Disha DME"} in body["candidates"]
    r = client_for(admin).put(f"{BASE}/settings/", {"event_based_from": ""}, format="json")
    assert r.status_code == 200 and r.json()["event_based_from"] is None
    assert HrIapSettings.objects.get(pk=1).event_based_from is None


def test_settings_put_invalid_coordinator_returns_envelope(admin, hr, client_for):
    r = client_for(admin).put(
        f"{BASE}/settings/", {"dm_coordinator_id": hr.employee.pk}, format="json"
    )
    assert r.status_code == 400
    assert r.json() == {
        "code": "validation_error",
        "message": "Some fields are not valid.",
        "fields": {"dm_coordinator": ["Choose an employee of the Digital Marketing department."]},
    }


# ---- prospects -----------------------------------------------------------------------------------
def test_prospect_list_is_owner_scoped(hr, hr_two, prospect_data, client_for):
    services.create_prospect(actor=hr, data=dict(prospect_data, org_name="A Co"))
    services.create_prospect(actor=hr, data=dict(prospect_data, org_name="B Co"))
    services.create_prospect(actor=hr_two, data=dict(prospect_data, org_name="C Co"))
    rows = client_for(hr).get(f"{BASE}/prospects/").json()
    assert [r["org_name"] for r in rows] == ["B Co", "A Co"]
    assert "calls" not in rows[0]


def test_prospect_detail_missing_is_404(hr, client_for):
    r = client_for(hr).get(f"{BASE}/prospects/999999/")
    assert r.status_code == 404 and r.json()["code"] == "not_found"


def test_call_and_reschedule_endpoints(hr, prospect, client_for):
    c = client_for(hr)
    when = (timezone.now() + timedelta(days=2)).isoformat()
    r = c.post(
        f"{BASE}/prospects/{prospect.pk}/calls/",
        {
            "called_at": timezone.now().isoformat(),
            "outcome": "BUSY_CALL_BACK",
            "notes": "call later",
            "next_followup_at": when,
        },
        format="json",
    )
    assert r.status_code == 200
    body = r.json()
    assert body["event_id"] is None and body["status"] == "OPEN"
    assert [c_["outcome"] for c_ in body["calls"]] == ["BUSY_CALL_BACK"]
    later = (timezone.now() + timedelta(days=5)).isoformat()
    r = c.post(
        f"{BASE}/prospects/{prospect.pk}/reschedule-followup/",
        {"next_followup_at": later, "reason": "Asked for next week", "version": body["version"]},
        format="json",
    )
    assert r.status_code == 200
    assert r.json()["followup_changes"][0]["reason"] == "Asked for next week"
    r = c.post(
        f"{BASE}/prospects/{prospect.pk}/calls/",
        {
            "called_at": timezone.now().isoformat(),
            "outcome": "NOT_INTERESTED",
            "not_interested_reason": "No budget",
        },
        format="json",
    )
    assert (
        r.json()["status"] == "NOT_INTERESTED" and r.json()["not_interested_reason"] == "No budget"
    )


def test_call_endpoint_conflict_envelope(hr, prospect, client_for):
    r = client_for(hr).post(
        f"{BASE}/prospects/{prospect.pk}/calls/",
        {"called_at": timezone.now().isoformat(), "outcome": "WRONG_NUMBER", "version": 99},
        format="json",
    )
    assert r.status_code == 409
    assert r.json()["code"] == "version_conflict"


def test_followup_queue_endpoint_sends_reminders(hr, prospect_data, client_for):
    from apps.notifications.models import Notification

    services.create_prospect(
        actor=hr,
        data=dict(prospect_data, next_followup_at=timezone.now() - timedelta(days=3)),
    )
    body = client_for(hr).get(f"{BASE}/followups/").json()
    assert set(body) == {"overdue", "due_today", "upcoming"}
    assert [p["org_name"] for p in body["overdue"]] == ["Sharma Industries"]
    assert Notification.objects.filter(recipient=hr).count() == 1


# ---- events --------------------------------------------------------------------------------------
def test_event_list_scope_and_status_filter(hr, dme, event, client_for, make_user):
    from apps.accounts import roles

    rows = client_for(hr).get(f"{BASE}/events/").json()
    assert [r["id"] for r in rows] == [event.pk] and rows[0]["status"] == "DATE_PENDING"
    assert client_for(hr).get(f"{BASE}/events/?status=HELD").json() == []
    assert client_for(dme).get(f"{BASE}/events/").json() == []  # not confirmed yet
    rm = make_user(roles.RELATIONSHIP_MANAGER, email="hriap-cov-rm@example.com")
    assert client_for(rm).get(f"{BASE}/events/").status_code == 403


def test_dm_sees_confirmed_event(dme, confirmed, client_for):
    rows = client_for(dme).get(f"{BASE}/events/").json()
    assert [r["id"] for r in rows] == [confirmed.pk]
    body = client_for(dme).get(f"{BASE}/events/{confirmed.pk}/").json()
    assert body["schedule"]["event_id"] == confirmed.pk
    assert body["schedule"]["task_reference"]


def test_event_detail_pending_preview_and_patch(hr, event, client_for):
    c = client_for(hr)
    body = c.get(f"{BASE}/events/{event.pk}/").json()
    assert body["min_attendees_preview"] == 25 and body["schedule"] is None
    assert body["transitions"][0]["action"] == "created"
    r = c.patch(
        f"{BASE}/events/{event.pk}/",
        {"title": "Mutual funds 101", "version": body["version"]},
        format="json",
    )
    assert r.status_code == 200
    assert r.json()["title"] == "Mutual funds 101" and r.json()["version"] == body["version"] + 1


def test_event_detail_unknown_is_404(hr, client_for):
    r = client_for(hr).get(f"{BASE}/events/424242/")
    assert r.status_code == 404 and r.json() == {
        "code": "not_found",
        "message": "Not found.",
        "fields": {},
    }


def test_full_event_flow_through_the_api(hr, event, coordinator, client_for, private_media):
    c = client_for(hr)
    r = c.post(
        f"{BASE}/events/{event.pk}/confirm-date/",
        {
            "event_date": str(today() + timedelta(days=5)),
            "start_time": "10:00",
            "end_time": "11:30",
            "venue": "Board room",
            "title": "Retirement",
            "expected_attendees": 30,
            "mode": "ONLINE",
        },
        format="json",
    )
    assert r.status_code == 200 and r.json()["status"] == "DATE_CONFIRMED"
    r = c.post(
        f"{BASE}/events/{event.pk}/reschedule/",
        {
            "event_date": str(today() + timedelta(days=6)),
            "start_time": "10:00",
            "end_time": "11:30",
            "reason": "Hall booked",
        },
        format="json",
    )
    assert r.status_code == 200 and r.json()["event_date"] == str(today() + timedelta(days=6))
    assert r.json()["schedule"]["changes"][0]["reason"] == "Hall booked"
    HrIapEvent.objects.filter(pk=event.pk).update(event_date=today() - timedelta(days=1))
    r = c.post(
        f"{BASE}/events/{event.pk}/session/",
        {
            "held": True,
            "actual_date": str(today() - timedelta(days=1)),
            "actual_start": "10:00",
            "actual_end": "11:30",
            "attendees": 28,
        },
        format="json",
    )
    assert r.status_code == 200 and r.json()["status"] == "HELD"
    assert r.json()["evidence_missing"] == ["ATTENDANCE_SHEET", "LEAD_LIST"]
    r = c.post(
        f"{BASE}/events/{event.pk}/evidence/", {"kind": "ATTENDANCE_SHEET"}, format="multipart"
    )
    assert r.status_code == 400 and r.json()["fields"] == {"file": ["Choose a file."]}
    r = c.post(
        f"{BASE}/events/{event.pk}/evidence/",
        {"kind": "ATTENDANCE_SHEET", "file": SimpleUploadedFile("sheet.pdf", PDF)},
        format="multipart",
    )
    assert r.status_code == 201 and r.json()["evidence_missing"] == ["LEAD_LIST"]
    r = c.post(
        f"{BASE}/events/{event.pk}/evidence/",
        {"kind": "LEAD_LIST", "file": SimpleUploadedFile("leads.csv", csv_bytes(GOOD_ROWS))},
        format="multipart",
    )
    assert r.status_code == 201
    assert {e["kind"] for e in r.json()["evidence"]} == {"ATTENDANCE_SHEET", "LEAD_LIST"}
    r = c.post(f"{BASE}/events/{event.pk}/submit/", {}, format="json")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "HANDED_OVER" and body["h05_eligible"] is True
    assert body["participants_summary"] == {
        "total": 5,
        "invalid": 0,
        "qualified": 3,
        "no_consent": 1,
    }


def test_cancel_endpoint(hr, confirmed, client_for):
    r = client_for(hr).post(
        f"{BASE}/events/{confirmed.pk}/cancel/", {"reason": "Org closed"}, format="json"
    )
    assert r.status_code == 200
    assert r.json()["status"] == "CANCELLED" and r.json()["cancel_reason"] == "Org closed"


def test_session_endpoint_cancel_path_needs_reason(hr, confirmed, client_for):
    r = client_for(hr).post(
        f"{BASE}/events/{confirmed.pk}/session/", {"held": False}, format="json"
    )
    assert r.status_code == 400
    assert r.json()["fields"] == {"cancel_reason": ["Give a reason."]}


def test_evidence_download_missing_row_is_404(hr, client_for):
    r = client_for(hr).get(f"{BASE}/evidence/777777/download/")
    assert r.status_code == 404 and r.json()["code"] == "not_found"


def test_evidence_download_returns_file(submitted, hr, client_for):
    row = IapEvidence.objects.get(event=submitted, kind="LEAD_LIST")
    r = client_for(hr).get(f"{BASE}/evidence/{row.pk}/download/")
    assert r.status_code == 200
    assert b"".join(r.streaming_content) == csv_bytes(GOOD_ROWS)
    assert 'filename="leads.csv"' in r["Content-Disposition"]


# ---- Digital Marketing ---------------------------------------------------------------------------
def test_dm_handover_rotation_and_complete_through_api(submitted, dme, hr, rms, client_for):
    c = client_for(dme)
    rows = c.get(f"{BASE}/dm/handovers/").json()
    assert [r["id"] for r in rows] == [submitted.pk]
    names = {r["name"] for r in c.get(f"{BASE}/dm/rms/").json()}
    assert {"RM 0", "RM 1", "RM 2"} <= names
    r = c.post(f"{BASE}/events/{submitted.pk}/accept/", {}, format="json")
    assert r.status_code == 200 and r.json()["status"] == "ROTATION_PENDING"
    ids = [e.pk for e in rms]
    pre = c.post(
        f"{BASE}/events/{submitted.pk}/rotation/preview/",
        {"rm_ids": [*ids, "x"]},  # non-numeric ids are dropped
        format="json",
    ).json()
    assert pre["counts"]["NEW_LEAD"] == 3 and len(pre["sequence"]) == 3
    r = c.post(
        f"{BASE}/events/{submitted.pk}/rotation/commit/",
        {"rm_ids": ids, "token": "stale"},
        format="json",
    )
    assert r.status_code == 409 and r.json()["code"] == "stale_preview"
    r = c.post(
        f"{BASE}/events/{submitted.pk}/rotation/commit/",
        {"rm_ids": ids, "token": pre["token"]},
        format="json",
    )
    assert r.status_code == 200 and r.json()["assigned"] == 3 and r.json()["committed"] is True
    res = client_for(hr).get(f"{BASE}/events/{submitted.pk}/rotation/").json()
    assert res["status"] == "ASSIGNED" and sum(res["per_rm"].values()) == 3
    r = client_for(hr).post(f"{BASE}/events/{submitted.pk}/complete/", {}, format="json")
    assert r.status_code == 200 and r.json()["status"] == "COMPLETED"
    again = rotation.complete(actor=dme, event_id=submitted.pk)
    assert again.status == "COMPLETED"


def test_rotation_preview_requires_rms(submitted, dme, client_for):
    rotation.accept_handover(actor=dme, event_id=submitted.pk)
    r = client_for(dme).post(
        f"{BASE}/events/{submitted.pk}/rotation/preview/", {"rm_ids": []}, format="json"
    )
    assert r.status_code == 400
    assert r.json()["fields"] == {
        "rm_ids": ["Select at least one Relationship Manager, each only once."]
    }


def test_complete_before_rotation_is_conflict(submitted, hr, client_for):
    r = client_for(hr).post(f"{BASE}/events/{submitted.pk}/complete/", {}, format="json")
    assert r.status_code == 409 and r.json()["code"] == "bad_status"


def test_dm_cannot_create_prospects(dme, prospect_data, client_for):
    r = client_for(dme).post(f"{BASE}/prospects/", prospect_data, format="json")
    assert r.status_code == 403
    assert not PreIapProspect.objects.exists()
