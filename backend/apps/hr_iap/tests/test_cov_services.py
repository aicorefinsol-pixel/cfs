"""Additional service-level coverage for HR IAP: validation branches, idempotent retries, version
conflicts, follow-up queues and reminders, configuration and the session / evidence edge cases."""

from datetime import datetime, time, timedelta
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.core.timeutils import IST
from apps.hr_iap import services
from apps.hr_iap.errors import DmNotConfigured, HrIapConflict, HrIapNotAllowed, HrIapNotFound
from apps.hr_iap.models import (
    EventTransition,
    HrIapEvent,
    HrIapSettings,
    IapEvidence,
    PreIapCall,
    PreIapFollowupChange,
    ScheduleChange,
    ScheduleEntry,
)
from apps.org.tests.factories import EmployeeFactory

from .conftest import PDF, now, today

pytestmark = pytest.mark.django_db


def _confirm(hr, event, **kw):
    args = dict(
        event_date=today() + timedelta(days=10),
        start_time="15:00",
        end_time="16:30",
        venue="Hall",
        title="Retirement",
    )
    args.update(kw)
    return services.confirm_date(actor=hr, event_id=event.pk, **args)


def _fields(excinfo):
    return excinfo.value.fields


# ---- prospects -----------------------------------------------------------------------------------
def test_create_prospect_text_limits_and_required_contact(hr, prospect_data):
    with pytest.raises(FieldValidationError) as exc:
        services.create_prospect(actor=hr, data=dict(prospect_data, org_name="x" * 201))
    assert _fields(exc) == {"org_name": ["At most 200 characters."]}
    with pytest.raises(FieldValidationError) as exc:
        services.create_prospect(actor=hr, data=dict(prospect_data, contact_person="  "))
    assert _fields(exc) == {"contact_person": ["Contact person is required."]}
    with pytest.raises(FieldValidationError) as exc:
        services.create_prospect(actor=hr, data=dict(prospect_data, mobile=""))
    assert _fields(exc) == {"mobile": ["Mobile is required."]}


@pytest.mark.parametrize("bad", ["abc", "-3", "1.5", True])
def test_create_prospect_rejects_non_integer_staff_strength(hr, prospect_data, bad):
    with pytest.raises(FieldValidationError) as exc:
        services.create_prospect(actor=hr, data=dict(prospect_data, staff_strength=bad))
    assert _fields(exc) == {"staff_strength": ["Enter a whole number."]}


def test_create_prospect_blank_staff_and_string_followup_is_ist(hr, prospect_data):
    p = services.create_prospect(
        actor=hr,
        data=dict(prospect_data, staff_strength="", next_followup_at="2030-01-02T10:30:00"),
    )
    p.refresh_from_db()
    assert p.staff_strength is None
    assert p.next_followup_at == datetime(2030, 1, 2, 10, 30, tzinfo=IST)
    assert p.owner_id == hr.employee.pk and p.status == "OPEN" and p.version >= 1
    log = AuditLog.objects.get(action="hr_iap.prospect_created", entity_id=str(p.pk))
    assert log.actor_user_id == hr.pk and log.new_value == {"org": "Sharma Industries"}


def test_create_prospect_string_staff_is_converted(hr, prospect_data):
    p = services.create_prospect(actor=hr, data=dict(prospect_data, staff_strength="75"))
    assert p.staff_strength == 75


def test_create_prospect_invalid_followup_string(hr, prospect_data):
    with pytest.raises(FieldValidationError) as exc:
        services.create_prospect(actor=hr, data=dict(prospect_data, next_followup_at="tomorrow"))
    assert _fields(exc) == {"next_followup_at": ["Enter a valid date and time."]}


# ---- call log ------------------------------------------------------------------------------------
def test_log_call_rejects_unknown_outcome_and_missing_time(hr, prospect):
    with pytest.raises(FieldValidationError) as exc:
        services.log_call(actor=hr, prospect_id=prospect.pk, called_at=now(), outcome="MAYBE")
    assert _fields(exc) == {"outcome": ["Choose a call outcome."]}
    with pytest.raises(FieldValidationError) as exc:
        services.log_call(actor=hr, prospect_id=prospect.pk, called_at="", outcome="INTERESTED")
    assert _fields(exc) == {"called_at": ["Enter the call date and time."]}
    assert not PreIapCall.objects.exists()


def test_log_call_followup_must_be_after_call(hr, prospect):
    with pytest.raises(FieldValidationError) as exc:
        services.log_call(
            actor=hr,
            prospect_id=prospect.pk,
            called_at=now(),
            outcome="NO_ANSWER",
            next_followup_at=now() - timedelta(hours=2),
        )
    assert _fields(exc) == {"next_followup_at": ["Must be after the call."]}


def test_log_call_version_conflict(hr, prospect):
    with pytest.raises(HrIapConflict) as exc:
        services.log_call(
            actor=hr,
            prospect_id=prospect.pk,
            called_at=now(),
            outcome="WRONG_NUMBER",
            version=prospect.version + 7,
        )
    assert exc.value.code == "version_conflict"
    prospect.refresh_from_db()
    assert prospect.status == "OPEN"


def test_wrong_number_closes_prospect_and_records_call(hr, prospect):
    p, ev = services.log_call(
        actor=hr,
        prospect_id=prospect.pk,
        called_at=(now() - timedelta(minutes=3)).isoformat(),
        outcome="WRONG_NUMBER",
        notes="  dead line  ",
        version=prospect.version,
    )
    assert ev is None and p.status == "CLOSED" and p.closed_at is not None
    assert p.next_followup_at is None and p.version == prospect.version + 1
    call = PreIapCall.objects.get(prospect=p)
    assert call.outcome == "WRONG_NUMBER" and call.notes == "dead line"
    assert call.next_followup_at is None
    assert AuditLog.objects.filter(
        action="hr_iap.call_logged", entity_id=str(p.pk), new_value={"outcome": "WRONG_NUMBER"}
    ).exists()


def test_interested_event_copies_prospect_details(hr, prospect, prospect_data):
    _, ev = services.log_call(
        actor=hr, prospect_id=prospect.pk, called_at=now(), outcome="INTERESTED"
    )
    assert ev.org_name == "Sharma Industries"
    assert ev.org_details == "Manufacturer, Jaipur"
    assert ev.contact_mobile == prospect_data["mobile"] and ev.contact_email == "hr@sharma.example"
    t = EventTransition.objects.get(event=ev, action="created")
    assert t.to_status == "DATE_PENDING" and t.detail == {"prospect_id": prospect.pk}


# ---- follow-ups ----------------------------------------------------------------------------------
def test_reschedule_followup_validation(hr, prospect):
    with pytest.raises(FieldValidationError) as exc:
        services.reschedule_followup(
            actor=hr, prospect_id=prospect.pk, new_at=None, reason="Busy week"
        )
    assert _fields(exc) == {"next_followup_at": ["Choose the new follow-up."]}
    with pytest.raises(FieldValidationError) as exc:
        services.reschedule_followup(
            actor=hr, prospect_id=prospect.pk, new_at=now() + timedelta(days=1), reason="no"
        )
    assert _fields(exc) == {"reason": ["Give a reason."]}
    with pytest.raises(HrIapConflict) as exc:
        services.reschedule_followup(
            actor=hr,
            prospect_id=prospect.pk,
            new_at=now() + timedelta(days=1),
            reason="Busy week",
            version=999,
        )
    assert exc.value.code == "version_conflict"


def test_reschedule_followup_on_closed_prospect_refused(hr, prospect):
    services.log_call(actor=hr, prospect_id=prospect.pk, called_at=now(), outcome="WRONG_NUMBER")
    with pytest.raises(HrIapConflict) as exc:
        services.reschedule_followup(
            actor=hr, prospect_id=prospect.pk, new_at=now() + timedelta(days=1), reason="Later"
        )
    assert exc.value.code == "prospect_closed"
    assert not PreIapFollowupChange.objects.exists()


def test_reschedule_followup_records_change_and_audit(hr, prospect):
    new_at = now() + timedelta(days=3)
    p = services.reschedule_followup(
        actor=hr, prospect_id=prospect.pk, new_at=new_at, reason="Asked to call later"
    )
    assert p.next_followup_at == new_at
    ch = PreIapFollowupChange.objects.get(prospect=p)
    assert ch.old_at is None and ch.new_at == new_at and ch.changed_by_id == hr.pk
    assert AuditLog.objects.filter(
        action="hr_iap.followup_rescheduled", entity_id=str(p.pk)
    ).exists()


def test_followup_queues_split_overdue_today_upcoming(hr, hr_two, prospect_data):
    ref = datetime.combine(today(), time(12, 0), tzinfo=IST)
    made = {}
    for key, at in (
        ("overdue", ref - timedelta(days=2)),
        ("today_late", ref + timedelta(hours=5)),
        ("today_early", ref - timedelta(hours=1)),
        ("upcoming", ref + timedelta(days=3)),
    ):
        made[key] = services.create_prospect(
            actor=hr, data=dict(prospect_data, org_name=key, next_followup_at=at)
        )
    services.create_prospect(actor=hr, data=dict(prospect_data, org_name="no followup"))
    services.create_prospect(
        actor=hr_two, data=dict(prospect_data, org_name="other", next_followup_at=ref)
    )
    q = services.followup_queues(hr, now=ref)
    assert [p.org_name for p in q["overdue"]] == ["overdue"]
    assert [p.org_name for p in q["due_today"]] == ["today_early", "today_late"]
    assert [p.org_name for p in q["upcoming"]] == ["upcoming"]


def test_followup_queues_refuse_non_hr(admin):
    with pytest.raises(HrIapNotAllowed):
        services.followup_queues(admin)


def test_send_due_reminders_once_and_skips_inactive_owner(hr, hr_two, prospect_data):
    from apps.notifications.models import Notification

    past = now() - timedelta(hours=1)
    mine = services.create_prospect(
        actor=hr, data=dict(prospect_data, org_name="Due Co", next_followup_at=past)
    )
    services.create_prospect(
        actor=hr,
        data=dict(prospect_data, org_name="Later Co", next_followup_at=now() + timedelta(days=2)),
    )
    services.create_prospect(
        actor=hr_two, data=dict(prospect_data, org_name="Inactive Co", next_followup_at=past)
    )
    hr_two.is_active = False
    hr_two.save(update_fields=["is_active"])
    assert services.send_due_reminders() == 1
    assert services.send_due_reminders() == 0  # dedup key makes the refresh a no-op
    n = Notification.objects.get(recipient=hr)
    assert n.title == "Pre-IAP follow-up due: Due Co"
    assert n.body == "Follow up with Mr Sharma (Due Co)."
    assert n.dedup_key.startswith(f"hriap-fu:{mine.pk}:")
    assert not Notification.objects.filter(recipient=hr_two).exists()


# ---- configuration -------------------------------------------------------------------------------
def test_set_dm_coordinator_refusals_and_clearing(admin, hr, coordinator, dm_dept, make_user):
    with pytest.raises(HrIapNotAllowed):
        services.set_dm_coordinator(actor=hr, employee_id=coordinator.pk)
    with pytest.raises(FieldValidationError) as exc:
        services.set_dm_coordinator(actor=admin, employee_id=987654)
    assert _fields(exc) == {"dm_coordinator": ["Choose an employee."]}
    no_login = EmployeeFactory(department=dm_dept, user=None, full_name="No Login")
    with pytest.raises(FieldValidationError) as exc:
        services.set_dm_coordinator(actor=admin, employee_id=no_login.pk)
    assert _fields(exc) == {"dm_coordinator": ["Choose an active employee with a login."]}
    cfg = services.set_dm_coordinator(actor=admin, employee_id="")
    assert cfg.dm_coordinator_id is None
    assert HrIapSettings.objects.get(pk=1).dm_coordinator_id is None
    log = AuditLog.objects.filter(action="hr_iap.dm_coordinator_set").order_by("-id").first()
    assert log.old_value == {"employee_id": coordinator.pk} and log.new_value == {
        "employee_id": None
    }


def _first_of_next_month():
    return (today().replace(day=1) + timedelta(days=32)).replace(day=1)


def test_set_event_based_from_validation(admin, hr):
    with pytest.raises(HrIapNotAllowed):
        services.set_event_based_from(actor=hr, start=_first_of_next_month())
    with pytest.raises(FieldValidationError) as exc:
        services.set_event_based_from(actor=admin, start=_first_of_next_month() + timedelta(days=1))
    assert _fields(exc) == {"event_based_from": ["Use the first day of a month."]}
    past_first = (today().replace(day=1) - timedelta(days=1)).replace(day=1)
    with pytest.raises(FieldValidationError) as exc:
        services.set_event_based_from(actor=admin, start=past_first)
    assert _fields(exc) == {"event_based_from": ["Cannot start in a past month."]}


def test_set_event_based_from_can_be_cleared_before_start(admin):
    start = _first_of_next_month()
    services.set_event_based_from(actor=admin, start=start)
    cfg = services.set_event_based_from(actor=admin, start=None)
    assert cfg.event_based_from is None
    assert not services.event_based_for(start)
    log = AuditLog.objects.filter(action="hr_iap.event_based_from_set").order_by("-id").first()
    assert log.old_value == {"from": str(start)} and log.new_value == {"from": "None"}


def test_set_event_based_from_locked_once_started(admin):
    HrIapSettings.objects.update_or_create(
        pk=1, defaults={"event_based_from": today().replace(day=1)}
    )
    with pytest.raises(HrIapConflict) as exc:
        services.set_event_based_from(actor=admin, start=_first_of_next_month())
    assert exc.value.code == "rollout_locked"
    assert services.event_based_for(today().replace(day=1))


def test_set_event_based_from_refuses_month_with_approved_manual_submission(admin, hr):
    from apps.hr_performance.models import HrMonth, Revision

    start = _first_of_next_month()
    month = HrMonth.objects.create(employee=hr.employee, year=start.year, month=start.month)
    Revision.objects.create(month=month, revision_no=1, state="APPROVED", created_by=hr)
    with pytest.raises(HrIapConflict) as exc:
        services.set_event_based_from(actor=admin, start=start)
    assert exc.value.code == "rollout_conflict"
    assert not HrIapSettings.objects.filter(event_based_from__isnull=False).exists()
    later = (start + timedelta(days=32)).replace(day=1)  # after the manual month: allowed
    cfg = services.set_event_based_from(actor=admin, start=later)
    assert cfg.event_based_from == later


def test_event_based_for_is_false_until_configured():
    assert services.event_based_for(today()) is False


def test_dm_target_requires_dm_department(hr, event, coordinator):
    from apps.org.models import Department

    Department.objects.filter(code="DM").update(code="DMX")
    with pytest.raises(DmNotConfigured):
        services._dm_target()


def test_dm_target_rejects_coordinator_outside_dm(hr, event, coordinator):
    from apps.org.models import Department

    other, _ = Department.objects.get_or_create(code="OPS", defaults={"name": "Operations"})
    coordinator.department = other
    coordinator.save()
    with pytest.raises(DmNotConfigured) as exc:
        _confirm(hr, event)
    assert exc.value.code == "dm_not_configured"


def test_missing_pamphlet_template_blocks_confirmation(hr, event, coordinator):
    from apps.tasks.models import Task, TaskTemplate

    TaskTemplate.objects.filter(code=services.PAMPHLET_TEMPLATE).update(is_active=False)
    with pytest.raises(DmNotConfigured) as exc:
        _confirm(hr, event)
    assert "Prepare IAP Pamphlet" in exc.value.message
    event.refresh_from_db()
    assert event.status == "DATE_PENDING" and not Task.objects.exists()
    assert not ScheduleEntry.objects.exists()


# ---- event details -------------------------------------------------------------------------------
def test_update_event_fields_mode_and_attendees(hr, event):
    ev = services.update_event(
        actor=hr,
        event_id=event.pk,
        version=event.version,
        title="Tax basics",
        notes="Bring projector",
        expected_attendees="40",
        mode="ONLINE",
    )
    assert (ev.title, ev.notes, ev.expected_attendees, ev.mode) == (
        "Tax basics",
        "Bring projector",
        40,
        "ONLINE",
    )
    t = EventTransition.objects.get(event=ev, action="details_updated")
    assert set(t.detail["fields"]) == {"title", "notes", "expected_attendees", "mode"}
    ev2 = services.update_event(actor=hr, event_id=event.pk, expected_attendees="")
    assert ev2.expected_attendees is None


def test_update_event_without_changes_writes_nothing(hr, event):
    before = event.version
    ev = services.update_event(actor=hr, event_id=event.pk, unknown="ignored")
    assert ev.version == before
    assert not EventTransition.objects.filter(event=event, action="details_updated").exists()


def test_update_event_validation(hr, event):
    with pytest.raises(FieldValidationError) as exc:
        services.update_event(actor=hr, event_id=event.pk, mode="TELEPATHY")
    assert _fields(exc) == {"mode": ["Choose a mode."]}
    with pytest.raises(FieldValidationError) as exc:
        services.update_event(actor=hr, event_id=event.pk, expected_attendees=0)
    assert _fields(exc) == {"expected_attendees": ["Enter a whole number of at least 1."]}
    with pytest.raises(FieldValidationError):
        services.update_event(actor=hr, event_id=event.pk, expected_attendees=True)
    with pytest.raises(FieldValidationError) as exc:
        services.update_event(actor=hr, event_id=event.pk, venue="v" * 251)
    assert _fields(exc) == {"venue": ["At most 250 characters."]}
    with pytest.raises(HrIapConflict) as exc:
        services.update_event(actor=hr, event_id=event.pk, version=event.version + 1, title="x")
    assert exc.value.code == "version_conflict"


def test_update_event_locked_after_cancel_and_scoped_to_owner(hr, hr_two, event):
    with pytest.raises(HrIapNotFound):
        services.update_event(actor=hr_two, event_id=event.pk, title="Hijack")
    services.cancel_event(actor=hr, event_id=event.pk, reason="Org postponed")
    with pytest.raises(HrIapConflict) as exc:
        services.update_event(actor=hr, event_id=event.pk, title="Late edit")
    assert exc.value.code == "event_locked"


# ---- date confirmation ---------------------------------------------------------------------------
def test_confirm_date_input_validation(hr, event, coordinator):
    with pytest.raises(FieldValidationError) as exc:
        _confirm(hr, event, event_date="not-a-date")
    assert _fields(exc) == {"event_date": ["Enter a valid date."]}
    with pytest.raises(FieldValidationError) as exc:
        _confirm(hr, event, start_time="25:99")
    assert _fields(exc) == {"start_time": ["Enter a valid time (HH:MM)."]}
    with pytest.raises(FieldValidationError) as exc:
        _confirm(hr, event, start_time=time(16, 0), end_time=time(16, 0))
    assert _fields(exc) == {"end_time": ["The end time must be after the start time."]}
    with pytest.raises(FieldValidationError) as exc:
        _confirm(hr, event, mode="CARRIER_PIGEON")
    assert _fields(exc) == {"mode": ["Choose a mode."]}
    with pytest.raises(FieldValidationError) as exc:
        _confirm(hr, event, title="")
    assert _fields(exc) == {"title": ["Topic is required to confirm the date."]}
    with pytest.raises(FieldValidationError) as exc:
        _confirm(hr, event, venue="  ")
    assert _fields(exc) == {"venue": ["Venue is required to confirm the date."]}
    event.refresh_from_db()
    assert event.status == "DATE_PENDING" and not ScheduleEntry.objects.exists()


def test_confirm_date_with_attendees_mode_and_string_date(hr, event, coordinator):
    day = today() + timedelta(days=12)
    ev, entry = _confirm(hr, event, event_date=str(day), expected_attendees="60", mode="ONLINE")
    assert ev.status == "DATE_CONFIRMED" and ev.event_date == day
    assert ev.expected_attendees == 60 and ev.mode == "ONLINE"
    assert entry.task.assigned_to_id == coordinator.pk
    assert "Expected attendees: 60" in entry.task.description
    assert f"HR event: /hr-iap/events/{ev.pk}" in entry.task.description
    audit = AuditLog.objects.get(action="hr_iap.date_confirmed", entity_id=str(ev.pk))
    assert audit.new_value["task_id"] == entry.task_id


def test_confirm_date_retry_is_idempotent_and_change_needs_reschedule(hr, event, coordinator):
    from apps.tasks.models import Task

    day = today() + timedelta(days=10)
    ev1, entry1 = _confirm(hr, event, event_date=day)
    ev2, entry2 = _confirm(hr, event, event_date=day, version=999)  # retry ignores the version
    assert entry1.pk == entry2.pk and ev2.version == ev1.version
    assert ScheduleEntry.objects.count() == 1 and Task.objects.count() == 1
    with pytest.raises(HrIapConflict) as exc:
        _confirm(hr, event, event_date=day + timedelta(days=1), version=ev1.version)
    assert exc.value.code == "bad_status"


# ---- reschedule / cancel -------------------------------------------------------------------------
def test_reschedule_refuses_past_date_and_unconfirmed_event(hr, event):
    with pytest.raises(FieldValidationError) as exc:
        services.reschedule_event(
            actor=hr,
            event_id=event.pk,
            event_date=today() - timedelta(days=1),
            start_time="10:00",
            end_time="11:00",
            reason="Clash",
        )
    assert _fields(exc) == {"event_date": ["The date cannot be in the past."]}
    with pytest.raises(HrIapConflict) as exc:
        services.reschedule_event(
            actor=hr,
            event_id=event.pk,
            event_date=today() + timedelta(days=4),
            start_time="10:00",
            end_time="11:00",
            reason="Clash",
        )
    assert exc.value.code == "bad_status"


def test_reschedule_comments_on_pamphlet_task(hr, confirmed):
    from apps.tasks.models import TaskComment

    new_day = today() + timedelta(days=15)
    services.reschedule_event(
        actor=hr,
        event_id=confirmed.pk,
        event_date=new_day,
        start_time="09:00",
        end_time="10:00",
        reason="Venue clash",
        version=confirmed.version,
    )
    entry = ScheduleEntry.objects.get(event=confirmed)
    assert entry.start_time == time(9, 0) and entry.event_date == new_day
    comment = TaskComment.objects.get(task=entry.task)
    assert comment.body == (
        f"Event rescheduled from {confirmed.event_date} to {new_day}. Reason: Venue clash"
    )
    audit = AuditLog.objects.get(action="hr_iap.rescheduled", entity_id=str(confirmed.pk))
    assert audit.new_value == {"date": str(new_day)} and audit.context["reason"] == "Venue clash"


def test_cancel_pending_event_without_schedule_entry(hr, event):
    ev = services.cancel_event(actor=hr, event_id=event.pk, reason="Org postponed")
    assert ev.status == "CANCELLED" and ev.cancel_reason == "Org postponed"
    assert not ScheduleChange.objects.exists()
    t = EventTransition.objects.get(event=ev, action="cancelled")
    assert (t.from_status, t.to_status) == ("DATE_PENDING", "CANCELLED")


def test_cancel_confirmed_event_comments_on_task(hr, confirmed):
    from apps.tasks.models import TaskComment

    services.cancel_event(actor=hr, event_id=confirmed.pk, reason="Client withdrew")
    entry = ScheduleEntry.objects.get(event=confirmed)
    assert entry.is_cancelled
    assert ScheduleChange.objects.get(entry=entry).new_date is None
    assert TaskComment.objects.get(task=entry.task).body == (
        "Event cancelled. Reason: Client withdrew"
    )


# ---- session -------------------------------------------------------------------------------------
def test_record_session_only_for_confirmed(hr, event):
    with pytest.raises(HrIapConflict) as exc:
        services.record_session(actor=hr, event_id=event.pk, held=False, cancel_reason="nope")
    assert exc.value.code == "bad_status"


@pytest.mark.parametrize("bad", [None, "", "-1", "ten", True])
def test_record_session_attendee_count_validation(hr, confirmed, bad):
    from apps.hr_iap.models import HrIapEvent as Ev

    Ev.objects.filter(pk=confirmed.pk).update(event_date=today() - timedelta(days=1))
    with pytest.raises(FieldValidationError) as exc:
        services.record_session(
            actor=hr,
            event_id=confirmed.pk,
            held=True,
            actual_date=today() - timedelta(days=1),
            actual_start="10:00",
            actual_end="11:00",
            attendees=bad,
        )
    assert _fields(exc) == {"attendees": ["Enter the number of attendees (0 or more)."]}


def test_held_session_can_be_corrected_but_not_cancelled(hr, held):
    with pytest.raises(HrIapConflict) as exc:
        services.record_session(actor=hr, event_id=held.pk, held=False, cancel_reason="oops")
    assert exc.value.code == "bad_status"
    ev = services.record_session(
        actor=hr,
        event_id=held.pk,
        held=True,
        actual_date=today() - timedelta(days=1),
        actual_start="15:00",
        actual_end="17:00",
        attendees="31",
        notes="  corrected count ",
    )
    assert (
        ev.status == "HELD" and ev.actual_attendees == 31 and ev.session_notes == "corrected count"
    )
    t = EventTransition.objects.get(event=ev, action="session_corrected")
    assert t.from_status == "HELD" and t.detail["attendees"] == 31


def test_cancel_via_session_records_schedule_change(hr, confirmed):
    ev = services.record_session(
        actor=hr, event_id=confirmed.pk, held=False, cancel_reason="Power failure"
    )
    assert ev.status == "CANCELLED" and ev.cancel_reason == "Power failure"
    entry = ScheduleEntry.objects.get(event=confirmed)
    assert entry.is_cancelled and ScheduleChange.objects.filter(entry=entry).count() == 1


# ---- evidence and submission ---------------------------------------------------------------------
def test_upload_evidence_unknown_kind(hr, held):
    with pytest.raises(FieldValidationError) as exc:
        services.upload_evidence(
            actor=hr, event_id=held.pk, kind="SELFIE", upload=SimpleUploadedFile("a.pdf", PDF)
        )
    assert _fields(exc) == {"kind": ["Choose the evidence type."]}


def test_upload_evidence_refused_before_session(hr, confirmed, private_media):
    with pytest.raises(HrIapConflict) as exc:
        services.upload_evidence(
            actor=hr,
            event_id=confirmed.pk,
            kind="ATTENDANCE_SHEET",
            upload=SimpleUploadedFile("a.pdf", PDF),
        )
    assert exc.value.code == "bad_status"
    assert not IapEvidence.objects.exists()


def test_same_file_twice_returns_existing_row(hr, held, private_media):
    first = services.upload_evidence(
        actor=hr,
        event_id=held.pk,
        kind="ATTENDANCE_SHEET",
        upload=SimpleUploadedFile("sheet.pdf", PDF),
    )
    again = services.upload_evidence(
        actor=hr,
        event_id=held.pk,
        kind="ATTENDANCE_SHEET",
        upload=SimpleUploadedFile("copy.pdf", PDF),
    )
    assert again.pk == first.pk and again.original_filename == "sheet.pdf"
    assert IapEvidence.objects.count() == 1
    assert EventTransition.objects.filter(event=held, action="evidence_filed").count() == 1


def test_submit_requires_held_and_version(hr, confirmed, held):
    with pytest.raises(HrIapConflict) as exc:
        services.submit_to_dm(actor=hr, event_id=held.pk, version=held.version + 5)
    assert exc.value.code == "version_conflict"


def test_submit_refused_before_session(hr, confirmed):
    with pytest.raises(HrIapConflict) as exc:
        services.submit_to_dm(actor=hr, event_id=confirmed.pk)
    assert exc.value.code == "bad_status"


def test_h05_facts_for_unheld_event(event):
    assert services.h05_facts(event) == (False, Decimal("0"), None)


def test_recompute_month_with_no_events_is_a_noop(hr):
    services.recompute_month(hr.employee, 2001, 1)
    assert not HrIapEvent.objects.filter(h05_eligible=True).exists()


def test_next_day_handover_earns_half_credit_and_is_audited(submitted):
    # The held fixture ended yesterday at 16:30 (deadline: end of yesterday); the handover is
    # today, inside the 48-hour late window, so the credit is halved.
    ev = HrIapEvent.objects.get(pk=submitted.pk)
    assert ev.status == "HANDED_OVER" and ev.h05_eligible is True
    assert ev.h05_credit == Decimal("0.50") and ev.month_order == 1
    audit = AuditLog.objects.get(action="hr_iap.handed_over", entity_id=str(ev.pk))
    assert audit.new_value == {"participants": 5, "credit": "0.50"}
    assert ev.handed_over_at <= timezone.now()
