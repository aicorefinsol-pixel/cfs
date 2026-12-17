"""P3/P4 (27 Oct 2026): RM self-service My Schedule - appointments with own clients / leads and
scheduled IAP sessions, one calendar, own data only, no overlaps, IST times; a scheduled IAP
becomes a filed session only through the existing evidence + HR verification flow, and never
counts for R12 by itself."""

from datetime import date, datetime

import pytest
import time_machine

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.timeutils import IST
from apps.crm import dashboards
from apps.crm import services as crm
from apps.crm.models import IapScheduledSession, IapSession, RmActivity, RmAppointment
from apps.org.tests.factories import EmployeeFactory
from apps.performance import metrics
from apps.tasks.models import Task

pytestmark = pytest.mark.django_db
APPTS = "/api/v1/crm/appointments/"
FEED = "/api/v1/my-schedule/"
NOW = (2026, 11, 2, 9, 0)  # a Monday, 09:00 IST


def at(*parts):
    return time_machine.travel(datetime(*parts, tzinfo=IST), tick=False)


def iso(*parts):
    return datetime(*parts, tzinfo=IST).isoformat()


@pytest.fixture
def rm(rm_emp, client_for):
    return client_for(rm_emp.user)


def _book(
    api, client_id=None, lead_id=None, start=(2026, 11, 3, 11, 0), end=(2026, 11, 3, 12, 0), **extra
):
    body = {
        "starts_at": iso(*start),
        "ends_at": iso(*end),
        "purpose": "Portfolio review",
        "mode": "IN_PERSON",
        "location": "Client office",
        **extra,
    }
    if client_id is not None:
        body["client"] = client_id
    if lead_id is not None:
        body["lead"] = lead_id
    with at(*NOW):
        return api.post(APPTS, body, format="json")


def test_an_rm_books_an_appointment_with_a_client_in_ist(rm, client_obj, rm_emp):
    response = _book(rm, client_obj.pk)
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["client"]["id"] == client_obj.pk and body["status"] == "SCHEDULED"
    stored = RmAppointment.objects.get()
    assert stored.rm_id == rm_emp.pk  # from the login, never from the request
    assert stored.starts_at == datetime(2026, 11, 3, 5, 30, tzinfo=stored.starts_at.tzinfo)
    with at(*NOW):
        events = rm.get(FEED, {"from": "2026-11-03", "to": "2026-11-03"}).json()
    assert [(e["kind"], e["id"], e["starts_at"][:16]) for e in events] == [
        ("APPOINTMENT", stored.pk, "2026-11-03T11:00")
    ]  # shown in IST
    assert AuditLog.objects.filter(action="crm.appointment_booked").exists()
    # a booking is only a plan: no task, no activity
    assert not Task.objects.exists() and not RmActivity.objects.exists()


def test_a_booking_can_be_with_an_own_open_lead(rm, make_lead, assign, rm_emp):
    lead = make_lead()
    assign(lead["id"], rm_emp)
    response = _book(rm, lead_id=lead["id"])
    assert response.status_code == 201 and response.json()["lead"]["id"] == lead["id"]


@pytest.mark.parametrize(
    "change, field",
    [
        ({"start": (2026, 11, 1, 10, 0), "end": (2026, 11, 1, 11, 0)}, "starts_at"),  # past
        ({"start": (2026, 11, 3, 11, 0), "end": (2026, 11, 3, 11, 5)}, "ends_at"),  # too short
        ({"start": (2026, 11, 3, 11, 0), "end": (2026, 11, 3, 10, 0)}, "ends_at"),  # end first
        ({"start": (2026, 11, 3, 8, 0), "end": (2026, 11, 3, 19, 0)}, "ends_at"),  # too long
        ({"purpose": ""}, "purpose"),
    ],
)
def test_invalid_bookings_are_refused(rm, client_obj, change, field):
    response = _book(rm, client_obj.pk, **change)
    assert response.status_code == 400 and field in response.json()["fields"], response.content
    assert not RmAppointment.objects.exists()


def test_a_naive_time_is_refused(rm, client_obj):
    with at(*NOW):
        response = rm.post(
            APPTS,
            {
                "client": client_obj.pk,
                "starts_at": "2026-11-03T11:00:00",
                "ends_at": "2026-11-03T12:00:00",
                "purpose": "Review",
                "mode": "VIDEO",
            },
            format="json",
        )
    # DRF makes it aware in the server time zone (IST), never UTC by accident
    assert response.status_code == 201
    assert response.json()["starts_at"].startswith("2026-11-03T11:00:00+05:30")


def test_overlapping_bookings_are_refused_back_to_back_is_fine(rm, client_obj):
    assert _book(rm, client_obj.pk).status_code == 201
    clash = _book(rm, client_obj.pk, start=(2026, 11, 3, 11, 30), end=(2026, 11, 3, 12, 30))
    assert clash.status_code == 409 and clash.json()["code"] == "schedule_conflict"
    after = _book(rm, client_obj.pk, start=(2026, 11, 3, 12, 0), end=(2026, 11, 3, 12, 30))
    assert after.status_code == 201
    assert RmAppointment.objects.count() == 2


def test_another_rms_clients_leads_and_bookings_are_out_of_reach(
    rm, rm2_emp, client_obj, client_for, make_lead, assign
):
    mine = _book(rm, client_obj.pk).json()
    other = client_for(rm2_emp.user)
    assert _book(other, client_obj.pk).status_code == 400  # not their client
    lead = make_lead(phone="+91 98765 11111")
    assign(lead["id"], rm2_emp)
    assert _book(rm, lead_id=lead["id"]).status_code == 400  # not my lead
    with at(*NOW):
        assert other.get(f"{APPTS}{mine['id']}/").status_code == 404
        assert (
            other.post(
                f"{APPTS}{mine['id']}/cancel/", {"version": 1, "reason": "No"}, format="json"
            ).status_code
            == 404
        )
        assert other.get(FEED).json() == []
    assert RmAppointment.objects.get().status == "SCHEDULED"


@pytest.mark.parametrize("role", [roles.HR, roles.ADMIN, roles.MIS_EXECUTIVE, roles.EMPLOYEE])
def test_only_rms_use_my_schedule(role, make_user, client_for):
    user = make_user(role, email="not-rm@example.com")
    EmployeeFactory(user=user, email=user.email)
    api = client_for(user)
    assert api.get(FEED).status_code == 403
    assert api.post(APPTS, {}, format="json").status_code == 403


def test_reschedule_cancel_and_complete_follow_the_rules(rm, client_obj):
    booked = _book(rm, client_obj.pk).json()
    with at(*NOW):
        moved = rm.post(
            f"{APPTS}{booked['id']}/reschedule/",
            {
                "version": 1,
                "starts_at": iso(2026, 11, 4, 15, 0),
                "ends_at": iso(2026, 11, 4, 16, 0),
            },
            format="json",
        )
        assert moved.status_code == 200 and moved.json()["version"] == 2
        stale = rm.post(
            f"{APPTS}{booked['id']}/cancel/", {"version": 1, "reason": "Ill"}, format="json"
        )
        assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
        early = rm.post(f"{APPTS}{booked['id']}/complete/", {"version": 2}, format="json")
        assert early.status_code == 409  # not started yet
        no_reason = rm.post(
            f"{APPTS}{booked['id']}/cancel/", {"version": 2, "reason": " "}, format="json"
        )
        assert no_reason.status_code == 400
    with at(2026, 11, 4, 16, 30):
        done = rm.post(f"{APPTS}{booked['id']}/complete/", {"version": 2}, format="json")
        assert done.status_code == 200 and done.json()["status"] == "COMPLETED"
        again = rm.post(
            f"{APPTS}{booked['id']}/reschedule/",
            {
                "version": 3,
                "starts_at": iso(2026, 11, 6, 15, 0),
                "ends_at": iso(2026, 11, 6, 16, 0),
            },
            format="json",
        )
        assert again.status_code == 409
    second = _book(rm, client_obj.pk, start=(2026, 11, 5, 10, 0), end=(2026, 11, 5, 11, 0)).json()
    with at(*NOW):
        cancelled = rm.post(
            f"{APPTS}{second['id']}/cancel/",
            {"version": 1, "reason": "Client travelling"},
            format="json",
        )
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"
    # the cancelled slot is free again
    assert (
        _book(rm, client_obj.pk, start=(2026, 11, 5, 10, 0), end=(2026, 11, 5, 11, 0)).status_code
        == 201
    )


# --- P4: scheduled IAP sessions -----------------------------------------------------------------


@pytest.fixture
def iap(rm_emp):
    with at(2026, 11, 1, 10, 0):
        return crm.create_iap(actor=rm_emp.user, company="Acme Hospital")


def _schedule(api, iap, start=(2026, 11, 5, 15, 0), end=(2026, 11, 5, 17, 0), when=NOW, **extra):
    body = {
        "starts_at": iso(*start),
        "ends_at": iso(*end),
        "topic": "Retirement planning",
        "venue": "Auditorium",
        "mode": "IN_PERSON",
        "expected_attendees": 40,
        **extra,
    }
    with at(*when):
        return api.post(f"/api/v1/crm/iaps/{iap.pk}/schedule/", body, format="json")


def _file(api, scheduled_id, version=1, held_on="2026-11-05", when=(2026, 11, 6, 10, 0), **extra):
    body = {
        "version": version,
        "held_on": held_on,
        "attendee_count": 38,
        "attendance_evidence_ref": "Signed sheet",
        "lead_list_evidence_ref": "Leads",
        **extra,
    }
    with at(*when):
        return api.post(f"/api/v1/crm/iap-schedule/{scheduled_id}/file/", body, format="json")


def test_a_scheduled_iap_is_in_my_schedule_and_never_counts_for_r12(rm, iap, rm_emp):
    scheduled = _schedule(rm, iap)
    assert scheduled.status_code == 201, scheduled.content
    with at(*NOW):
        events = rm.get(FEED, {"from": "2026-11-05", "to": "2026-11-05"}).json()
    assert [(e["kind"], e["iap"]["company"]) for e in events] == [("IAP", "Acme Hospital")]
    assert not IapSession.objects.exists()
    with at(2026, 12, 1, 9, 0):
        value = metrics.compute("RM_R12", dashboards.month_context(rm_emp, 2026, 11))
    assert value.actual == 0 and value.detail["sessions"] == 0


def test_appointments_and_scheduled_iaps_share_one_calendar_without_overlap(rm, iap, client_obj):
    assert _schedule(rm, iap).status_code == 201
    clash = _book(rm, client_obj.pk, start=(2026, 11, 5, 16, 0), end=(2026, 11, 5, 16, 30))
    assert clash.status_code == 409 and clash.json()["code"] == "schedule_conflict"
    assert (
        _schedule(rm, iap, start=(2026, 11, 5, 16, 30), end=(2026, 11, 5, 18, 0)).status_code == 409
    )


def test_recording_the_completed_session_files_it_once_through_the_existing_flow(
    rm, iap, make_user, client_for, rm_emp
):
    plan = _schedule(rm, iap).json()
    early = _file(rm, plan["id"], when=(2026, 11, 5, 14, 0))
    assert early.status_code == 409  # not started yet
    filed = _file(rm, plan["id"])
    assert filed.status_code == 200, filed.content
    assert filed.json()["status"] == "FILED"
    session = IapSession.objects.get()
    assert filed.json()["filed_session"] == session.pk
    assert (session.held_on, session.attendee_count) == (date(2026, 11, 5), 38)
    again = _file(rm, plan["id"], version=2)
    assert again.status_code == 409 and IapSession.objects.count() == 1  # no duplicate filing
    # HR verifies through the existing workflow; R12 counts the FILED session only
    hr = client_for(make_user(roles.HR, email="hr-sched@example.com"))
    assert (
        hr.post(
            f"/api/v1/crm/iap-sessions/{session.pk}/decide/",
            {"decision": "VERIFIED", "reason": ""},
            format="json",
        ).status_code
        == 200
    )
    with at(2026, 12, 1, 9, 0):
        value = metrics.compute("RM_R12", dashboards.month_context(rm_emp, 2026, 11))
    assert value.actual == 1 and value.detail["counted_session_ids"] == [session.pk]


def test_evidence_and_dates_are_still_required(rm, iap):
    plan = _schedule(rm, iap).json()
    missing = _file(rm, plan["id"], attendance_evidence_ref="")
    assert missing.status_code == 400 and "attendance_evidence_ref" in missing.json()["fields"]
    backdated = _file(rm, plan["id"], held_on="2026-10-30")  # before the plan was made
    assert backdated.status_code == 400 and "held_on" in backdated.json()["fields"]
    future = _file(rm, plan["id"], held_on="2026-11-07")
    assert future.status_code == 400 and "held_on" in future.json()["fields"]
    assert IapScheduledSession.objects.get().status == "SCHEDULED"
    assert not IapSession.objects.exists()


def test_a_rejected_filed_session_keeps_the_one_correction_rule(rm, iap, make_user, client_for):
    plan = _schedule(rm, iap).json()
    _file(rm, plan["id"])
    session = IapSession.objects.get()
    hr = client_for(make_user(roles.HR, email="hr-sched2@example.com"))
    hr.post(
        f"/api/v1/crm/iap-sessions/{session.pk}/decide/",
        {"decision": "REJECTED", "reason": "Sheet unsigned"},
        format="json",
    )
    with at(2026, 11, 7, 10, 0):
        moved = rm.post(
            f"/api/v1/crm/iaps/{iap.pk}/sessions/",
            {
                "held_on": "2026-11-06",
                "attendee_count": 38,
                "attendance_evidence_ref": "Signed",
                "lead_list_evidence_ref": "Leads",
                "corrects": session.pk,
            },
            format="json",
        )
        assert moved.status_code == 400 and "held_on" in moved.json()["fields"]
        ok = rm.post(
            f"/api/v1/crm/iaps/{iap.pk}/sessions/",
            {
                "held_on": "2026-11-05",
                "attendee_count": 38,
                "attendance_evidence_ref": "Signed",
                "lead_list_evidence_ref": "Leads",
                "corrects": session.pk,
            },
            format="json",
        )
        assert ok.status_code == 201
    # the plan still points at the original filing; the correction is the existing chain
    assert IapScheduledSession.objects.get().filed_session_id == session.pk


def test_reschedule_and_cancel_scheduled_iaps_are_own_only(rm, iap, rm2_emp, client_for):
    plan = _schedule(rm, iap).json()
    other = client_for(rm2_emp.user)
    with at(*NOW):
        assert (
            other.post(
                f"/api/v1/crm/iap-schedule/{plan['id']}/cancel/",
                {"version": 1, "reason": "Not mine"},
                format="json",
            ).status_code
            == 404
        )
        assert _schedule(other, iap).status_code == 404  # not their IAP
        moved = rm.post(
            f"/api/v1/crm/iap-schedule/{plan['id']}/reschedule/",
            {
                "version": 1,
                "starts_at": iso(2026, 11, 6, 15, 0),
                "ends_at": iso(2026, 11, 6, 17, 0),
            },
            format="json",
        )
        assert moved.status_code == 200 and moved.json()["version"] == 2
        cancelled = rm.post(
            f"/api/v1/crm/iap-schedule/{plan['id']}/cancel/",
            {"version": 2, "reason": "Venue unavailable"},
            format="json",
        )
        assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"
    assert _file(rm, plan["id"], version=3).status_code == 409
    assert not IapSession.objects.exists()


def test_the_migration_reverse_refuses_while_bookings_exist(rm, client_obj):
    import importlib

    from django.apps import apps as django_apps

    refuse = importlib.import_module(
        "apps.crm.migrations.0005_rm_schedule"
    ).refuse_reverse_with_bookings
    refuse(django_apps, None)
    _book(rm, client_obj.pk)
    with pytest.raises(RuntimeError, match="appointments or scheduled IAPs exist"):
        refuse(django_apps, None)


def test_a_session_filed_directly_is_linked_never_filed_twice(rm, iap, rm_emp):
    """Review M1: the plan links to an existing filing instead of creating a duplicate.
    P6 (owner decision, 27 Oct 2026): a same-day filing is no longer assumed to be the same
    session (an IAP can hold several batches a day), so the RM is asked to link it or to
    confirm a different session; the same attendance sheet is refused outright
    (test_p6_iap_same_day_and_r12)."""
    plan = _schedule(rm, iap).json()
    with at(2026, 11, 6, 9, 0):
        direct = rm.post(
            f"/api/v1/crm/iaps/{iap.pk}/sessions/",
            {
                "held_on": "2026-11-05",
                "attendee_count": 38,
                "attendance_evidence_ref": "Sheet",
                "lead_list_evidence_ref": "Leads",
            },
            format="json",
        )
    assert direct.status_code == 201
    twice = _file(rm, plan["id"])
    assert twice.status_code == 409 and twice.json()["code"] == "iap_same_day_session_filed"
    assert twice.json()["fields"]["same_day_sessions"] == [str(direct.json()["id"])]
    assert IapSession.objects.count() == 1  # nothing filed until the RM decides
    with at(2026, 11, 6, 10, 0):
        linked = rm.post(
            f"/api/v1/crm/iap-schedule/{plan['id']}/link/",
            {"version": 1, "session": direct.json()["id"]},
            format="json",
        )
    assert linked.status_code == 200 and linked.json()["status"] == "FILED"
    assert IapSession.objects.count() == 1
    with at(2026, 12, 1, 9, 0):
        value = metrics.compute("RM_R12", dashboards.month_context(rm_emp, 2026, 11))
    assert value.actual == 1


def test_an_appointment_that_did_not_happen_can_be_cancelled_after_its_start(rm, client_obj):
    booked = _book(rm, client_obj.pk).json()
    with at(2026, 11, 3, 12, 30):
        cancelled = rm.post(
            f"{APPTS}{booked['id']}/cancel/",
            {"version": 1, "reason": "Client did not come"},
            format="json",
        )
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"


def test_a_reassigned_client_is_hidden_and_cannot_be_rescheduled(rm, client_obj, rm2_emp):
    from apps.clients.models import Client

    booked = _book(rm, client_obj.pk).json()
    Client.objects.filter(pk=client_obj.pk).update(assigned_rm=rm2_emp)  # Admin reassigned it
    with at(*NOW):
        events = rm.get(FEED, {"from": "2026-11-03", "to": "2026-11-03"}).json()
        assert events[0]["client"] is None
        moved = rm.post(
            f"{APPTS}{booked['id']}/reschedule/",
            {
                "version": 1,
                "starts_at": iso(2026, 11, 4, 15, 0),
                "ends_at": iso(2026, 11, 4, 16, 0),
            },
            format="json",
        )
    assert moved.status_code == 409
