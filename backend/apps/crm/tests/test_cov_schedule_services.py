"""My Schedule services (apps.crm.schedule) called directly: the window, mode and party checks a
request cannot reach through the API serializers, the lead branch of the ownership rule, the
calendar range limits and the refusals of scheduling, rescheduling, filing and linking IAP plans.
Every refusal leaves the stored plan unchanged."""

from datetime import date, datetime

import pytest
import time_machine

from apps.audit.models import AuditLog
from apps.core.errors import ConflictError, FieldValidationError
from apps.core.timeutils import IST
from apps.crm import schedule
from apps.crm import services as crm
from apps.crm.models import IapScheduledSession, IapSession, IapStep, RmAppointment
from apps.leads.models import Lead

pytestmark = pytest.mark.django_db
NOW = (2026, 11, 2, 9, 0)  # a Monday, 09:00 IST


def at(*parts):
    return time_machine.travel(datetime(*parts, tzinfo=IST), tick=False)


def ist(*parts):
    return datetime(*parts, tzinfo=IST)


def _book(rm_emp, start=(2026, 11, 3, 11, 0), end=(2026, 11, 3, 12, 0), **kw):
    body = {"purpose": "Portfolio review", "mode": "IN_PERSON", **kw}
    with at(*NOW):
        return schedule.book_appointment(
            actor=rm_emp.user, starts_at=ist(*start), ends_at=ist(*end), **body
        )


@pytest.fixture
def own_lead(make_lead, assign, rm_emp):
    lead = make_lead(phone="+91 98765 22222")
    assign(lead["id"], rm_emp)
    return lead["id"]


def test_naive_or_missing_times_are_refused_by_the_service(rm_emp, client_obj):
    with at(*NOW), pytest.raises(FieldValidationError) as err:
        schedule.book_appointment(
            actor=rm_emp.user,
            starts_at=datetime(2026, 11, 3, 11, 0),
            ends_at=None,
            purpose="Review",
            mode="VIDEO",
            client=client_obj.pk,
        )
    assert set(err.value.fields) == {"starts_at", "ends_at"}
    assert not RmAppointment.objects.exists()


def test_an_unknown_mode_and_a_missing_party_are_refused(rm_emp, client_obj):
    with pytest.raises(FieldValidationError) as mode:
        _book(rm_emp, mode="CARRIER_PIGEON", client=client_obj.pk)
    assert "mode" in mode.value.fields
    with pytest.raises(FieldValidationError) as party:
        _book(rm_emp)
    assert party.value.fields == {"client": ["Choose a client or a lead."]}
    assert not RmAppointment.objects.exists()


def test_a_booking_with_a_client_and_a_lead_survives_the_lead_moving_away(
    rm_emp, rm2_emp, client_obj, own_lead
):
    booked = _book(rm_emp, client=client_obj.pk, lead=own_lead, location=" Office ", notes=" n ")
    assert (booked.client_id, booked.lead_id) == (client_obj.pk, own_lead)
    assert (booked.location, booked.notes) == ("Office", "n")
    assert schedule.party_still_owned(booked) is True
    with at(*NOW):
        shown = schedule.feed(rm_emp.user, date(2026, 11, 3), date(2026, 11, 3))
    assert shown[0]["lead"] == {"id": own_lead, "name": "Asha Verma"}
    Lead.objects.filter(pk=own_lead).update(assigned_rm=rm2_emp)
    booked.refresh_from_db()
    assert schedule.party_still_owned(booked) is True  # the client is still this RM's
    with at(*NOW):
        assert schedule.feed(rm_emp.user, date(2026, 11, 3), date(2026, 11, 3))[0]["lead"] is None
        moved = schedule.reschedule_appointment(
            actor=rm_emp.user,
            appointment_id=booked.pk,
            version=1,
            starts_at=ist(2026, 11, 4, 11, 0),
            ends_at=ist(2026, 11, 4, 12, 0),
        )
    assert moved.version == 2 and moved.starts_at == ist(2026, 11, 4, 11, 0)
    row = AuditLog.objects.get(action="crm.appointment_rescheduled")
    assert row.old_value["starts_at"].startswith("2026-11-03T05:30")


def test_a_lead_only_booking_cannot_be_rescheduled_once_the_lead_moves(rm_emp, rm2_emp, own_lead):
    booked = _book(rm_emp, lead=own_lead)
    Lead.objects.filter(pk=own_lead).update(assigned_rm=rm2_emp)
    booked.refresh_from_db()
    assert schedule.party_still_owned(booked) is False
    with at(*NOW), pytest.raises(crm.CrmStateError) as err:
        schedule.reschedule_appointment(
            actor=rm_emp.user,
            appointment_id=booked.pk,
            version=1,
            starts_at=ist(2026, 11, 4, 11, 0),
            ends_at=ist(2026, 11, 4, 12, 0),
        )
    assert "no longer yours" in err.value.message
    assert RmAppointment.objects.get(pk=booked.pk).version == 1


def test_rescheduling_a_started_or_clashing_appointment_is_refused(rm_emp, client_obj):
    first = _book(rm_emp, client=client_obj.pk)
    second = _book(
        rm_emp, start=(2026, 11, 3, 14, 0), end=(2026, 11, 3, 15, 0), client=client_obj.pk
    )
    with at(*NOW), pytest.raises(schedule.ScheduleConflict) as clash:
        schedule.reschedule_appointment(
            actor=rm_emp.user,
            appointment_id=second.pk,
            version=1,
            starts_at=ist(2026, 11, 3, 11, 30),
            ends_at=ist(2026, 11, 3, 12, 30),
        )
    assert clash.value.code == "schedule_conflict"
    # moving an appointment onto its own slot is not a clash with itself
    with at(*NOW):
        same = schedule.reschedule_appointment(
            actor=rm_emp.user,
            appointment_id=first.pk,
            version=1,
            starts_at=ist(2026, 11, 3, 11, 15),
            ends_at=ist(2026, 11, 3, 12, 15),
        )
    assert same.version == 2
    with at(2026, 11, 3, 11, 20), pytest.raises(crm.CrmStateError) as started:
        schedule.reschedule_appointment(
            actor=rm_emp.user,
            appointment_id=first.pk,
            version=2,
            starts_at=ist(2026, 11, 5, 11, 0),
            ends_at=ist(2026, 11, 5, 12, 0),
        )
    assert "already started" in started.value.message


def test_another_rms_appointment_is_not_found(rm_emp, rm2_emp, client_obj):
    booked = _book(rm_emp, client=client_obj.pk)
    with pytest.raises(crm.CrmNotFound):
        schedule.own_appointment(rm2_emp.user, booked.pk)
    with pytest.raises(crm.CrmNotFound):
        schedule.complete_appointment(actor=rm2_emp.user, appointment_id=booked.pk, version=1)


def test_the_feed_range_is_checked_and_defaults_to_the_next_30_days(rm_emp, client_obj):
    with at(*NOW), pytest.raises(FieldValidationError) as backwards:
        schedule.feed(rm_emp.user, date(2026, 11, 5), date(2026, 11, 4))
    assert backwards.value.fields == {"to": ["The end date is before the start date."]}
    with at(*NOW), pytest.raises(FieldValidationError) as too_long:
        schedule.feed(rm_emp.user, date(2026, 11, 1), date(2027, 1, 15))
    assert too_long.value.fields == {"to": ["Ask for at most 62 days."]}
    near = _book(rm_emp, client=client_obj.pk)
    far = _book(
        rm_emp, start=(2026, 12, 20, 11, 0), end=(2026, 12, 20, 12, 0), client=client_obj.pk
    )
    with at(*NOW):
        events = schedule.feed(rm_emp.user)
    assert [e["id"] for e in events] == [near.pk]  # 2 Nov + 30 days ends before 20 Dec
    assert events[0]["client"] == {
        "id": client_obj.pk,
        "code": client_obj.client_code,
        "name": client_obj.name,
    }
    with at(*NOW):
        assert [e["id"] for e in schedule.feed(rm_emp.user, date(2026, 12, 1))] == [far.pk]


def test_ist_day_bounds_cover_whole_ist_days():
    start, end = schedule.ist_day_bounds(date(2026, 11, 3), date(2026, 11, 4))
    assert (start, end) == (ist(2026, 11, 3, 0, 0), ist(2026, 11, 5, 0, 0))


# --- scheduled IAP sessions ----------------------------------------------------------------------


@pytest.fixture
def iap(rm_emp):
    with at(2026, 11, 1, 10, 0):
        return crm.create_iap(actor=rm_emp.user, company="Acme Hospital")


def _plan(rm_emp, iap, start=(2026, 11, 5, 15, 0), end=(2026, 11, 5, 17, 0), when=NOW, **kw):
    with at(*when):
        return schedule.schedule_iap(
            actor=rm_emp.user, iap_id=iap.pk, starts_at=ist(*start), ends_at=ist(*end), **kw
        )


def test_a_scheduled_iap_needs_a_live_iap_a_mode_and_a_sane_head_count(rm_emp, iap):
    with pytest.raises(FieldValidationError) as mode:
        _plan(rm_emp, iap, mode="SMOKE_SIGNALS")
    assert "mode" in mode.value.fields
    with pytest.raises(FieldValidationError) as count:
        _plan(rm_emp, iap, expected_attendees=-1)
    assert count.value.fields == {"expected_attendees": ["Cannot be negative."]}
    with at(*NOW):
        crm.advance_iap(actor=rm_emp.user, iap_id=iap.pk, version=1, step=IapStep.DROPPED)
    with pytest.raises(crm.CrmStateError) as dropped:
        _plan(rm_emp, iap)
    assert dropped.value.message == "This IAP was dropped."
    assert not IapScheduledSession.objects.exists()


def test_rescheduling_a_scheduled_iap_is_checked(rm_emp, iap, client_obj):
    plan = _plan(rm_emp, iap, topic=" Retirement ", venue=" Hall ", expected_attendees=0)
    assert (plan.topic, plan.venue, plan.expected_attendees) == ("Retirement", "Hall", 0)
    _book(rm_emp, start=(2026, 11, 6, 10, 0), end=(2026, 11, 6, 11, 0), client=client_obj.pk)
    with at(*NOW), pytest.raises(schedule.ScheduleConflict):
        schedule.reschedule_iap(
            actor=rm_emp.user,
            scheduled_id=plan.pk,
            version=1,
            starts_at=ist(2026, 11, 6, 10, 30),
            ends_at=ist(2026, 11, 6, 12, 0),
        )
    with at(*NOW), pytest.raises(ConflictError) as stale:
        schedule.reschedule_iap(
            actor=rm_emp.user,
            scheduled_id=plan.pk,
            version=9,
            starts_at=ist(2026, 11, 7, 10, 0),
            ends_at=ist(2026, 11, 7, 11, 0),
        )
    assert stale.value.code == "version_conflict"
    with at(2026, 11, 5, 15, 30), pytest.raises(crm.CrmStateError) as started:
        schedule.reschedule_iap(
            actor=rm_emp.user,
            scheduled_id=plan.pk,
            version=1,
            starts_at=ist(2026, 11, 7, 10, 0),
            ends_at=ist(2026, 11, 7, 11, 0),
        )
    assert "already started" in started.value.message
    with at(*NOW), pytest.raises(FieldValidationError) as reason:
        schedule.cancel_iap(actor=rm_emp.user, scheduled_id=plan.pk, version=1, reason="  ")
    assert "reason" in reason.value.fields
    stored = IapScheduledSession.objects.get(pk=plan.pk)
    assert (stored.version, stored.status, stored.starts_at) == (
        1,
        "SCHEDULED",
        ist(2026, 11, 5, 15, 0),
    )


def test_another_rms_scheduled_iap_is_not_found(rm_emp, rm2_emp, iap):
    plan = _plan(rm_emp, iap)
    with pytest.raises(crm.CrmNotFound):
        schedule.own_scheduled_iap(rm2_emp.user, plan.pk)
    assert schedule.own_scheduled_iap(rm_emp.user, plan.pk).engagement_id == iap.pk


def _direct(rm_emp, iap, held_on=date(2026, 11, 5), sheet="Sheet A", when=(2026, 11, 6, 9, 0)):
    with at(*when):
        return crm.record_iap_session(
            actor=rm_emp.user,
            iap_id=iap.pk,
            held_on=held_on,
            attendee_count=30,
            attendance_evidence_ref=sheet,
            lead_list_evidence_ref="Leads",
        )


def _file(rm_emp, plan, version=1, sheet="Sheet A", when=(2026, 11, 6, 10, 0), **kw):
    with at(*when):
        return schedule.file_scheduled_iap(
            actor=rm_emp.user,
            scheduled_id=plan.pk,
            version=version,
            held_on=kw.pop("held_on", date(2026, 11, 5)),
            attendee_count=30,
            attendance_evidence_ref=sheet,
            lead_list_evidence_ref="Leads",
            **kw,
        )


def test_filing_a_sheet_already_linked_to_another_plan_is_refused(rm_emp, iap):
    first = _plan(rm_emp, iap)
    second = _plan(rm_emp, iap, start=(2026, 11, 5, 18, 0), end=(2026, 11, 5, 19, 0))
    filed = _file(rm_emp, first)
    assert filed.status == "FILED"
    with pytest.raises(ConflictError) as err:
        _file(rm_emp, second)
    assert err.value.code == "iap_session_duplicate"
    assert "already linked to another plan" in err.value.message
    assert err.value.fields == {"existing_session": [str(filed.filed_session_id)]}
    assert IapSession.objects.count() == 1
    assert IapScheduledSession.objects.get(pk=second.pk).status == "SCHEDULED"


def test_a_confirmed_distinct_batch_is_filed_and_audited(rm_emp, iap):
    plan = _plan(rm_emp, iap)
    direct = _direct(rm_emp, iap, sheet="Batch 1 sheet")
    filed = _file(rm_emp, plan, sheet="Batch 2 sheet", confirm_distinct=True)
    assert filed.status == "FILED" and filed.filed_session_id != direct.pk
    row = AuditLog.objects.get(action="crm.iap_scheduled_session_filed")
    assert row.new_value["confirmed_distinct_from"] == [direct.pk]
    assert row.new_value["session"] == filed.filed_session_id


def test_linking_a_plan_to_a_filed_session_is_checked(rm_emp, iap):
    plan = _plan(rm_emp, iap)
    other = _plan(rm_emp, iap, start=(2026, 11, 5, 18, 0), end=(2026, 11, 5, 19, 0))
    with at(2026, 11, 5, 14, 0), pytest.raises(crm.CrmStateError) as early:
        schedule.link_scheduled_iap(
            actor=rm_emp.user, scheduled_id=plan.pk, version=1, session_id=1
        )
    assert "once its scheduled start has passed" in early.value.message
    with at(2026, 11, 6, 10, 0), pytest.raises(FieldValidationError) as missing:
        schedule.link_scheduled_iap(
            actor=rm_emp.user, scheduled_id=plan.pk, version=1, session_id=999999
        )
    assert "session" in missing.value.fields
    old = _direct(
        rm_emp, iap, held_on=date(2026, 10, 31), sheet="Old sheet", when=(2026, 11, 1, 9, 0)
    )
    with at(2026, 11, 6, 10, 0), pytest.raises(FieldValidationError) as before_plan:
        schedule.link_scheduled_iap(
            actor=rm_emp.user, scheduled_id=plan.pk, version=1, session_id=old.pk
        )
    assert before_plan.value.fields == {
        "session": ["That session was held before this plan was made."]
    }
    direct = _direct(rm_emp, iap)
    with at(2026, 11, 6, 10, 0):
        linked = schedule.link_scheduled_iap(
            actor=rm_emp.user, scheduled_id=plan.pk, version=1, session_id=direct.pk
        )
    assert (linked.status, linked.filed_session_id, linked.version) == ("FILED", direct.pk, 2)
    with at(2026, 11, 6, 10, 0), pytest.raises(ConflictError) as taken:
        schedule.link_scheduled_iap(
            actor=rm_emp.user, scheduled_id=other.pk, version=1, session_id=direct.pk
        )
    assert taken.value.code == "iap_session_already_linked"
    assert IapScheduledSession.objects.get(pk=other.pk).status == "SCHEDULED"
