# ruff: noqa: E501, F811
"""19 Dec 2026 - RM pipeline Meeting Follow-up: book, held, did not happen -> reschedule.
One meeting record (RmAppointment); history is kept; an unsuccessful meeting is never completed;
the rescheduled date becomes the item's follow-up; no duplicates; no KPI points for a booking."""

from datetime import datetime

import pytest
import time_machine

from apps.audit.models import AuditLog
from apps.core.timeutils import IST
from apps.crm.models import OpportunityEvent, RmActivity, RmAppointment
from apps.leads.models import LeadCall

pytestmark = pytest.mark.django_db
P = "/api/v1/crm/pipeline/"
NOW = (2026, 11, 2, 9, 0)


def at(*parts):
    return time_machine.travel(datetime(*parts, tzinfo=IST), tick=False)


def iso(*parts):
    return datetime(*parts, tzinfo=IST).isoformat()


def body(start=(2026, 11, 3, 11, 0), end=(2026, 11, 3, 12, 0), **extra):
    return {
        "starts_at": iso(*start),
        "ends_at": iso(*end),
        "purpose": "Discuss the proposal",
        "mode": "IN_PERSON",
        **extra,
    }


@pytest.fixture
def item(assigned_lead, client_for, rm_emp):
    lead_id = assigned_lead()
    r = client_for(rm_emp.user).post(P + "interested/", {"lead": lead_id}, format="json")
    return r.json()["id"], lead_id


def book(api, opp, **kw):
    with at(*NOW):
        return api.post(f"{P}{opp}/meetings/", body(**kw), format="json")


def test_book_creates_one_meeting_and_sets_the_followup(item, client_for, rm_emp):
    opp, lead_id = item
    api = client_for(rm_emp.user)
    r = book(api, opp)
    assert r.status_code == 201, r.content
    appt = RmAppointment.objects.get()
    assert appt.lead_id == lead_id and appt.rm_id == rm_emp.pk and appt.status == "SCHEDULED"
    with at(*NOW):
        d = api.get(f"{P}{opp}/").json()
    assert d["followup_at"].startswith("2026-11-03T11:00") or d["followup_at"].startswith(
        "2026-11-03T05:30"
    )
    assert [m["id"] for m in d["meetings"]] == [appt.pk]
    # a booking is a plan: no call, no activity, no KPI record
    assert not RmActivity.objects.exists() and not LeadCall.objects.exists()


def test_a_second_open_meeting_is_refused(item, client_for, rm_emp):
    opp, _ = item
    api = client_for(rm_emp.user)
    assert book(api, opp).status_code == 201
    r = book(api, opp, start=(2026, 11, 4, 11, 0), end=(2026, 11, 4, 12, 0))
    assert r.status_code == 409 or r.status_code == 400, r.content
    assert RmAppointment.objects.count() == 1


def test_not_held_is_never_completed_and_the_new_date_is_the_followup(item, client_for, rm_emp):
    opp, _ = item
    api = client_for(rm_emp.user)
    first = book(api, opp).json()
    with at(2026, 11, 3, 13, 0):  # after the meeting time
        r = api.post(
            f"{P}{opp}/meetings/{first['id']}/not-held/",
            {
                "version": first["version"],
                "reason": "Client was travelling",
                "starts_at": iso(2026, 11, 5, 11, 0),
                "ends_at": iso(2026, 11, 5, 12, 0),
            },
            format="json",
        )
        assert r.status_code == 201, r.content
        d = api.get(f"{P}{opp}/").json()
    old = RmAppointment.objects.get(pk=first["id"])
    new = RmAppointment.objects.exclude(pk=old.pk).get()
    assert old.status == "NOT_HELD" and old.status != "COMPLETED"
    assert old.cancel_reason == "Client was travelling"
    assert new.status == "SCHEDULED" and new.rescheduled_from_id == old.pk
    assert d["followup_at"].startswith(("2026-11-05T11:00", "2026-11-05T05:30"))
    assert {m["status"] for m in d["meetings"]} == {"NOT_HELD", "SCHEDULED"}
    kinds = list(OpportunityEvent.objects.filter(opportunity_id=opp).values_list("kind", flat=True))
    assert "MEETING_NOT_HELD" in kinds and "MEETING_RESCHEDULED" in kinds
    assert AuditLog.objects.filter(action="crm.appointment_not_held_rescheduled").count() == 1
    assert not RmActivity.objects.exists()  # still no KPI record


def test_not_held_needs_a_reason_and_cannot_be_repeated(item, client_for, rm_emp):
    opp, _ = item
    api = client_for(rm_emp.user)
    first = book(api, opp).json()
    payload = {
        "version": first["version"],
        "starts_at": iso(2026, 11, 5, 11, 0),
        "ends_at": iso(2026, 11, 5, 12, 0),
    }
    with at(2026, 11, 3, 13, 0):
        assert (
            api.post(
                f"{P}{opp}/meetings/{first['id']}/not-held/",
                {**payload, "reason": " "},
                format="json",
            ).status_code
            == 400
        )
        assert (
            api.post(
                f"{P}{opp}/meetings/{first['id']}/not-held/",
                {**payload, "reason": "No show"},
                format="json",
            ).status_code
            == 201
        )
        again = api.post(
            f"{P}{opp}/meetings/{first['id']}/not-held/",
            {**payload, "reason": "No show"},
            format="json",
        )
    assert again.status_code in (400, 409)
    assert RmAppointment.objects.count() == 2


def test_not_held_before_the_start_is_refused(item, client_for, rm_emp):
    opp, _ = item
    api = client_for(rm_emp.user)
    first = book(api, opp).json()
    with at(*NOW):
        r = api.post(
            f"{P}{opp}/meetings/{first['id']}/not-held/",
            {
                "version": first["version"],
                "reason": "x",
                "starts_at": iso(2026, 11, 5, 11, 0),
                "ends_at": iso(2026, 11, 5, 12, 0),
            },
            format="json",
        )
    assert r.status_code in (400, 409) and RmAppointment.objects.count() == 1


def test_held_completes_the_meeting_only_after_it_started(item, client_for, rm_emp):
    opp, _ = item
    api = client_for(rm_emp.user)
    first = book(api, opp).json()
    with at(*NOW):
        assert api.post(
            f"{P}{opp}/meetings/{first['id']}/held/", {"version": first["version"]}, format="json"
        ).status_code in (400, 409)
    with at(2026, 11, 3, 13, 0):
        r = api.post(
            f"{P}{opp}/meetings/{first['id']}/held/", {"version": first["version"]}, format="json"
        )
    assert r.status_code == 200 and r.json()["status"] == "COMPLETED"


def test_another_rm_cannot_touch_the_meeting(item, client_for, rm_emp, rm2_emp):
    opp, _ = item
    first = book(client_for(rm_emp.user), opp).json()
    other = client_for(rm2_emp.user)
    with at(2026, 11, 3, 13, 0):
        r = other.post(
            f"{P}{opp}/meetings/{first['id']}/held/", {"version": first["version"]}, format="json"
        )
        r2 = other.post(f"{P}{opp}/meetings/", body(), format="json")
    assert r.status_code == 404 and r2.status_code == 404


def test_reschedule_keeps_one_active_followup_one_calendar_slot_and_no_notification(
    item, client_for, rm_emp
):
    """21 Dec 2026 reminder audit: a planned meeting is on My Schedule; after "did not happen" the
    old booking stays as history (NOT_HELD), the new one is the single active SCHEDULED entry, the
    pipeline follow-up is the new date, and no notification of any kind is created or points at
    the replaced booking."""
    from apps.notifications.models import Notification

    opp, _ = item
    api = client_for(rm_emp.user)
    first = book(api, opp).json()
    with at(*NOW):
        feed = api.get("/api/v1/my-schedule/?from=2026-11-02&to=2026-11-10").json()
    appts = [e for e in feed if e["kind"] == "APPOINTMENT"]
    assert [(e["id"], e["status"]) for e in appts] == [(first["id"], "SCHEDULED")]
    with at(2026, 11, 3, 13, 0):
        r = api.post(
            f"{P}{opp}/meetings/{first['id']}/not-held/",
            {
                "version": first["version"],
                "reason": "Client was travelling",
                "starts_at": iso(2026, 11, 5, 11, 0),
                "ends_at": iso(2026, 11, 5, 12, 0),
            },
            format="json",
        )
        assert r.status_code == 201, r.content
        feed = api.get("/api/v1/my-schedule/?from=2026-11-02&to=2026-11-10").json()
        rows = api.get(P).json()["items"]
    statuses = sorted(e["status"] for e in feed if e["kind"] == "APPOINTMENT")
    assert statuses == ["NOT_HELD", "SCHEDULED"]  # history kept, one active
    row = next(x for x in rows if x["id"] == opp)
    assert row["followup_at"].startswith(("2026-11-05T11:00", "2026-11-05T05:30"))
    assert RmAppointment.objects.filter(status="SCHEDULED").count() == 1
    assert Notification.objects.count() == 0  # no meeting notification exists to go stale
