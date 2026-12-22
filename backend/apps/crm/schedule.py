"""P3 (27 Oct 2026): RM self-service scheduling - "My Schedule".

An RM books, reschedules, cancels and closes their OWN appointments with their own clients and
leads. Ownership always comes from the signed-in login's employee record; another RM's booking
answers 404, exactly like a missing one. Times are timezone-aware (stored in UTC, shown in IST).
Bookings of the same RM may not overlap: every change locks the RM's employee row first, so two
concurrent bookings are serialised and the second one sees the first. A booking is only a plan:
it creates no task, logs no activity and changes no KPI or KRA figure.
"""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.clients import confidentiality
from apps.core.errors import ConflictError, FieldValidationError
from apps.core.timeutils import to_ist

from .models import AppointmentStatus, MeetingMode, RmAppointment
from .services import CrmNotFound, CrmStateError, _employee

MIN_MINUTES = 15
MAX_MINUTES = 8 * 60
MAX_FEED_DAYS = 62


class ScheduleConflict(ConflictError):
    code = "schedule_conflict"
    message = "You already have something booked at that time."


def _limits() -> tuple[int, int]:
    return (
        int(getattr(settings, "APPOINTMENT_MIN_MINUTES", MIN_MINUTES)),
        int(getattr(settings, "APPOINTMENT_MAX_MINUTES", MAX_MINUTES)),
    )


def _validate_window(starts_at, ends_at, *, now=None) -> None:
    now = now or timezone.now()
    errors = {}
    if starts_at is None or timezone.is_naive(starts_at):
        errors["starts_at"] = ["Give the start date and time with its time zone."]
    if ends_at is None or timezone.is_naive(ends_at):
        errors["ends_at"] = ["Give the end date and time with its time zone."]
    if errors:
        raise FieldValidationError(fields=errors)
    if starts_at <= now:
        raise FieldValidationError(fields={"starts_at": ["Choose a time in the future."]})
    low, high = _limits()
    minutes = (ends_at - starts_at).total_seconds() / 60
    if minutes < low or minutes > high:
        raise FieldValidationError(
            fields={
                "ends_at": [f"An appointment lasts between {low} minutes and {high // 60} hours."]
            }
        )


def _lock_rm(employee):
    from apps.org.models import Employee

    return Employee.objects.select_for_update().get(pk=employee.pk)


def busy(employee, starts_at, ends_at, *, exclude_appointment=None, exclude_iap=None) -> bool:
    """True when the RM already has a SCHEDULED appointment or scheduled IAP overlapping
    [starts_at, ends_at). Touching end-to-start is not an overlap."""
    appointments = RmAppointment.objects.filter(
        rm=employee,
        status=AppointmentStatus.SCHEDULED,
        starts_at__lt=ends_at,
        ends_at__gt=starts_at,
    )
    if exclude_appointment is not None:
        appointments = appointments.exclude(pk=exclude_appointment)
    if appointments.exists():
        return True
    from .models import IapScheduledSession, IapScheduleStatus  # P4

    iaps = IapScheduledSession.objects.filter(
        engagement__rm=employee,
        status=IapScheduleStatus.SCHEDULED,
        starts_at__lt=ends_at,
        ends_at__gt=starts_at,
    )
    if exclude_iap is not None:
        iaps = iaps.exclude(pk=exclude_iap)
    return iaps.exists()


def _text(value, field, limit, *, required=False, label="This field"):
    value = (value or "").strip()
    if required and not value:
        raise FieldValidationError(fields={field: [f"{label} is required."]})
    return value[:limit]


def _party(actor, employee, client_id, lead_id):
    from apps.clients.models import Client
    from apps.leads.selectors import rm_leads

    if client_id is None and lead_id is None:
        raise FieldValidationError(fields={"client": ["Choose a client or a lead."]})
    client = lead = None
    if client_id is not None:
        client = Client.objects.filter(pk=client_id, assigned_rm=employee, is_active=True).first()
        if client is None or confidentiality.hidden_from(actor, client.pk):
            raise FieldValidationError(fields={"client": ["Choose one of your active clients."]})
    if lead_id is not None:
        lead = rm_leads(actor).filter(pk=lead_id).first()
        if lead is None:
            raise FieldValidationError(fields={"lead": ["Choose one of your open leads."]})
    return client, lead


def _snapshot(a: RmAppointment) -> dict:
    return {
        "starts_at": a.starts_at.isoformat(),
        "ends_at": a.ends_at.isoformat(),
        "status": a.status,
        "client": a.client_id,
        "lead": a.lead_id,
        "mode": a.mode,
    }


def party_still_owned(a: RmAppointment) -> bool:
    """False once the client was reassigned / the lead moved away from the booking's RM; the
    RM then no longer sees who it was with (review L5)."""
    from apps.leads.models import LeadStage

    if a.client_id and a.client.assigned_rm_id != a.rm_id:
        return False
    if a.lead_id and (a.lead.assigned_rm_id != a.rm_id or a.lead.stage != LeadStage.ASSIGNED):
        return a.client_id is not None and a.client.assigned_rm_id == a.rm_id
    return True


def own_appointment(actor, appointment_id, *, lock=False) -> RmAppointment:
    employee = _employee(actor)
    qs = RmAppointment.objects.select_for_update() if lock else RmAppointment.objects
    appointment = qs.filter(pk=appointment_id, rm=employee).first()
    if appointment is None or confidentiality.hidden_from(actor, appointment.client_id):
        raise CrmNotFound()
    return appointment


@transaction.atomic
def book_appointment(
    *,
    actor,
    starts_at,
    ends_at,
    purpose: str,
    mode: str,
    client=None,
    lead=None,
    location: str = "",
    notes: str = "",
) -> RmAppointment:
    employee = _lock_rm(_employee(actor))
    _validate_window(starts_at, ends_at)
    if mode not in MeetingMode.values:
        raise FieldValidationError(fields={"mode": ["Choose how you will meet."]})
    client_obj, lead_obj = _party(actor, employee, client, lead)
    purpose = _text(purpose, "purpose", 300, required=True, label="The purpose")
    if busy(employee, starts_at, ends_at):
        raise ScheduleConflict()
    appointment = RmAppointment.objects.create(
        rm=employee,
        client=client_obj,
        lead=lead_obj,
        starts_at=starts_at,
        ends_at=ends_at,
        purpose=purpose,
        mode=mode,
        location=_text(location, "location", 200),
        notes=_text(notes, "notes", 4000),
        created_by=actor,
    )
    record(
        action="crm.appointment_booked",
        entity_type="crm_appointment",
        entity_id=appointment.pk,
        actor=actor,
        new=_snapshot(appointment),
    )
    return appointment


def _guard_future(appointment, version):
    if appointment.version != version:
        raise ConflictError(
            "This appointment changed since you opened it. Reload and try again.",
            code="version_conflict",
        )
    if appointment.status != AppointmentStatus.SCHEDULED:
        raise CrmStateError("Only a scheduled appointment can be changed.")


@transaction.atomic
def reschedule_appointment(
    *, actor, appointment_id, version: int, starts_at, ends_at
) -> RmAppointment:
    employee = _lock_rm(_employee(actor))
    appointment = own_appointment(actor, appointment_id, lock=True)
    _guard_future(appointment, version)
    if appointment.starts_at <= timezone.now():
        raise CrmStateError("An appointment that has already started cannot be rescheduled.")
    if not party_still_owned(appointment):  # review L5
        raise CrmStateError("The client or lead is no longer yours; cancel this appointment.")
    _validate_window(starts_at, ends_at)
    if busy(employee, starts_at, ends_at, exclude_appointment=appointment.pk):
        raise ScheduleConflict()
    old = _snapshot(appointment)
    appointment.starts_at, appointment.ends_at = starts_at, ends_at
    appointment.version += 1
    appointment.save(update_fields=["starts_at", "ends_at", "version", "updated_at"])
    record(
        action="crm.appointment_rescheduled",
        entity_type="crm_appointment",
        entity_id=appointment.pk,
        actor=actor,
        old=old,
        new=_snapshot(appointment),
    )
    return appointment


@transaction.atomic
def cancel_appointment(*, actor, appointment_id, version: int, reason: str) -> RmAppointment:
    appointment = own_appointment(actor, appointment_id, lock=True)
    _guard_future(appointment, version)
    # An appointment that did not take place can be cancelled after its start too (with the
    # reason); one that took place is marked completed instead (review L1: same rule as IAPs).
    reason = _text(reason, "reason", 1000, required=True, label="The reason")
    appointment.status = AppointmentStatus.CANCELLED
    appointment.cancel_reason = reason
    appointment.version += 1
    appointment.save(update_fields=["status", "cancel_reason", "version", "updated_at"])
    record(
        action="crm.appointment_cancelled",
        entity_type="crm_appointment",
        entity_id=appointment.pk,
        actor=actor,
        new={"status": appointment.status},
        extra={"reason": reason},
    )
    return appointment


@transaction.atomic
def complete_appointment(*, actor, appointment_id, version: int) -> RmAppointment:
    """Closes a booking that took place. It records nothing else: the RM logs the meeting itself
    (client activity) as before, so no KPI is counted from a booking."""
    appointment = own_appointment(actor, appointment_id, lock=True)
    _guard_future(appointment, version)
    if appointment.starts_at > timezone.now():
        raise CrmStateError("An appointment can be marked completed once it has started.")
    appointment.status = AppointmentStatus.COMPLETED
    appointment.version += 1
    appointment.save(update_fields=["status", "version", "updated_at"])
    record(
        action="crm.appointment_completed",
        entity_type="crm_appointment",
        entity_id=appointment.pk,
        actor=actor,
        new={"status": appointment.status},
    )
    return appointment


def ist_day_bounds(day_from, day_to):
    """[start of day_from, start of the day after day_to) in IST, as aware datetimes."""
    from datetime import datetime, time

    from apps.core.timeutils import IST

    start = datetime.combine(day_from, time.min, tzinfo=IST)
    end = datetime.combine(day_to + timedelta(days=1), time.min, tzinfo=IST)
    return start, end


def feed(actor, day_from=None, day_to=None) -> list[dict]:
    """One calendar for the RM: their appointments and scheduled IAP sessions in the IST days
    [day_from, day_to] (default: today and the next 30 days; at most 62 days)."""
    employee = _employee(actor)
    today = to_ist(timezone.now()).date()
    day_from = day_from or today
    day_to = day_to or day_from + timedelta(days=30)
    if day_to < day_from:
        raise FieldValidationError(fields={"to": ["The end date is before the start date."]})
    if (day_to - day_from).days > MAX_FEED_DAYS:
        raise FieldValidationError(fields={"to": [f"Ask for at most {MAX_FEED_DAYS} days."]})
    start, end = ist_day_bounds(day_from, day_to)
    events = []
    appointments = RmAppointment.objects.filter(
        rm=employee, starts_at__lt=end, ends_at__gt=start
    ).select_related("client", "lead")
    # The whole booking is left out: its purpose and location are free text.
    for a in confidentiality.hide(appointments, actor):
        events.append(
            {
                "kind": "APPOINTMENT",
                "id": a.pk,
                "title": a.purpose,
                "starts_at": a.starts_at,
                "ends_at": a.ends_at,
                "status": a.status,
                "mode": a.mode,
                "location": a.location,
                "client": {"id": a.client_id, "code": a.client.client_code, "name": a.client.name}
                if a.client_id and a.client.assigned_rm_id == employee.pk
                else None,
                "lead": {"id": a.lead_id, "name": a.lead.name}
                if a.lead_id and a.lead.assigned_rm_id == employee.pk
                else None,
                "iap": None,
                "version": a.version,
            }
        )
    from .models import IapScheduledSession  # P4

    for s in IapScheduledSession.objects.filter(
        engagement__rm=employee, starts_at__lt=end, ends_at__gt=start
    ).select_related("engagement"):
        events.append(
            {
                "kind": "IAP",
                "id": s.pk,
                "title": s.topic or f"IAP at {s.engagement.company}",
                "starts_at": s.starts_at,
                "ends_at": s.ends_at,
                "status": s.status,
                "mode": s.mode,
                "location": s.venue,
                "client": None,
                "lead": None,
                "iap": {
                    "id": s.engagement_id,
                    "company": s.engagement.company,
                    "filed_session": s.filed_session_id,
                },
                "version": s.version,
            }
        )
    events.sort(key=lambda e: (e["starts_at"], e["kind"], e["id"]))
    return events


# --- P4 (27 Oct 2026): scheduled IAP sessions -----------------------------------------------------


def _iap_snapshot(s) -> dict:
    return {
        "starts_at": s.starts_at.isoformat(),
        "ends_at": s.ends_at.isoformat(),
        "status": s.status,
        "engagement": s.engagement_id,
        "filed_session": s.filed_session_id,
    }


def own_scheduled_iap(actor, scheduled_id, *, lock=False):
    from .models import IapScheduledSession

    employee = _employee(actor)
    qs = (
        IapScheduledSession.objects.select_for_update(of=("self",))
        if lock
        else IapScheduledSession.objects
    )
    found = qs.select_related("engagement").filter(pk=scheduled_id, engagement__rm=employee).first()
    if found is None:
        raise CrmNotFound()
    return found


@transaction.atomic
def schedule_iap(
    *,
    actor,
    iap_id: int,
    starts_at,
    ends_at,
    topic: str = "",
    venue: str = "",
    mode: str = MeetingMode.IN_PERSON,
    expected_attendees=None,
    notes: str = "",
):
    from .models import IapScheduledSession, IapStep
    from .services import _own_iap

    employee = _lock_rm(_employee(actor))
    iap = _own_iap(actor, iap_id)
    if iap.current_step == IapStep.DROPPED:
        raise CrmStateError("This IAP was dropped.")
    _validate_window(starts_at, ends_at)
    if mode not in MeetingMode.values:
        raise FieldValidationError(fields={"mode": ["Choose how the session is held."]})
    if expected_attendees is not None and expected_attendees < 0:
        raise FieldValidationError(fields={"expected_attendees": ["Cannot be negative."]})
    if busy(employee, starts_at, ends_at):
        raise ScheduleConflict()
    scheduled = IapScheduledSession.objects.create(
        engagement=iap,
        starts_at=starts_at,
        ends_at=ends_at,
        topic=_text(topic, "topic", 300),
        venue=_text(venue, "venue", 200),
        mode=mode,
        expected_attendees=expected_attendees,
        notes=_text(notes, "notes", 4000),
        created_by=actor,
    )
    record(
        action="crm.iap_session_scheduled",
        entity_type="crm_iap",
        entity_id=iap.pk,
        actor=actor,
        new={"scheduled": scheduled.pk, **_iap_snapshot(scheduled)},
    )
    # Dec 2026: scheduling confirms the date, so Digital Marketing gets its pamphlet task now.
    from .iap_handover import try_ensure_dm_task

    try_ensure_dm_task(actor=actor, scheduled=scheduled)
    return scheduled


def _guard_iap(scheduled, version):
    from .models import IapScheduleStatus

    if scheduled.version != version:
        raise ConflictError(
            "This scheduled session changed since you opened it. Reload and try again.",
            code="version_conflict",
        )
    if scheduled.status != IapScheduleStatus.SCHEDULED:
        raise CrmStateError("Only a scheduled session can be changed.")


@transaction.atomic
def reschedule_iap(*, actor, scheduled_id: int, version: int, starts_at, ends_at):
    employee = _lock_rm(_employee(actor))
    scheduled = own_scheduled_iap(actor, scheduled_id, lock=True)
    _guard_iap(scheduled, version)
    if scheduled.starts_at <= timezone.now():
        raise CrmStateError(
            "A session that has already started cannot be rescheduled; record "
            "it as held, or cancel it if it did not take place."
        )
    _validate_window(starts_at, ends_at)
    if busy(employee, starts_at, ends_at, exclude_iap=scheduled.pk):
        raise ScheduleConflict()
    old = _iap_snapshot(scheduled)
    scheduled.starts_at, scheduled.ends_at = starts_at, ends_at
    scheduled.version += 1
    scheduled.save(update_fields=["starts_at", "ends_at", "version", "updated_at"])
    record(
        action="crm.iap_session_rescheduled",
        entity_type="crm_iap",
        entity_id=scheduled.engagement_id,
        actor=actor,
        old=old,
        new={"scheduled": scheduled.pk, **_iap_snapshot(scheduled)},
    )
    from .iap_handover import comment_on_dm_task

    comment_on_dm_task(
        actor=actor,
        scheduled=scheduled,
        text=f"The session was rescheduled to {to_ist(starts_at):%d %b %Y, %H:%M}.",
    )
    return scheduled


@transaction.atomic
def cancel_iap(*, actor, scheduled_id: int, version: int, reason: str):
    from .models import IapScheduleStatus

    scheduled = own_scheduled_iap(actor, scheduled_id, lock=True)
    _guard_iap(scheduled, version)
    reason = _text(reason, "reason", 1000, required=True, label="The reason")
    scheduled.status = IapScheduleStatus.CANCELLED
    scheduled.cancel_reason = reason
    scheduled.version += 1
    scheduled.save(update_fields=["status", "cancel_reason", "version", "updated_at"])
    record(
        action="crm.iap_session_schedule_cancelled",
        entity_type="crm_iap",
        entity_id=scheduled.engagement_id,
        actor=actor,
        new={"scheduled": scheduled.pk, "status": scheduled.status},
        extra={"reason": reason},
    )
    from .iap_handover import comment_on_dm_task

    comment_on_dm_task(
        actor=actor,
        scheduled=scheduled,
        text=f"The session was cancelled. Reason: {reason}. The pamphlet is no longer needed.",
    )
    return scheduled


@transaction.atomic
def file_scheduled_iap(
    *,
    actor,
    scheduled_id: int,
    version: int,
    held_on,
    attendee_count,
    attendance_evidence_ref: str,
    lead_list_evidence_ref: str,
    notes: str = "",
    confirm_distinct: bool = False,
):
    """Record the session that actually took place, through the EXISTING filing
    (crm.services.record_iap_session: evidence required, filing window, R12 rules unchanged),
    and link the plan to it - once. The actual date may differ from the plan, but never before
    the day the plan was made (scheduling is never a way to back-date attendance) and never in
    the future.

    P6 (owner decision, 27 Oct 2026): an IAP may hold several genuine sessions (batches) on one
    day. The same session is never filed twice (same day + same attendance sheet ->
    iap_session_duplicate, with the link offered when that session has no plan). When other
    sessions of the IAP were filed directly that day, the RM either links the plan to the one
    it was, or confirms that this was a different session (confirm_distinct). A plan is linked
    to at most one filed session."""
    from .models import IapEngagement, IapScheduledSession, IapScheduleStatus
    from .services import (
        duplicate_iap_session,
        duplicate_session_error,
        live_iap_sessions_on,
        record_iap_session,
    )

    scheduled = own_scheduled_iap(actor, scheduled_id, lock=True)
    _guard_iap(scheduled, version)
    if scheduled.starts_at > timezone.now():
        raise CrmStateError("A session can be recorded once its scheduled start has passed.")
    planned_on = to_ist(scheduled.created_at).date()
    if held_on is not None and held_on < planned_on:
        raise FieldValidationError(
            fields={"held_on": ["The session cannot have been held before it was scheduled."]}
        )
    # Lock the IAP before looking at its sessions (the filing below locks the same row).
    IapEngagement.objects.select_for_update().filter(pk=scheduled.engagement_id).first()
    duplicate = duplicate_iap_session(scheduled.engagement_id, held_on, attendance_evidence_ref)
    if duplicate is not None:  # review M1: never a second filing of the same session
        if IapScheduledSession.objects.filter(filed_session=duplicate).exists():
            raise duplicate_session_error(
                duplicate, extra=" That session is already linked to another plan."
            )
        raise duplicate_session_error(
            duplicate,
            extra=" If this plan was that session, link the plan to it.",
            fields={"linkable_session": [str(duplicate.pk)]},
        )
    same_day = [
        s
        for s in live_iap_sessions_on(scheduled.engagement_id, held_on)
        if not IapScheduledSession.objects.filter(filed_session=s).exists()
    ]
    if same_day and not confirm_distinct:
        ids = ", ".join(str(s.pk) for s in same_day)
        raise ConflictError(
            f"Session(s) {ids} of this IAP held on {held_on.isoformat()} were already filed "
            f"without a plan. If this plan was one of them, link the plan to it. If it was a "
            f"different session (another batch), confirm that and file it.",
            code="iap_same_day_session_filed",
            fields={"same_day_sessions": [str(s.pk) for s in same_day]},
        )
    session = record_iap_session(
        actor=actor,
        iap_id=scheduled.engagement_id,
        held_on=held_on,
        attendee_count=attendee_count,
        attendance_evidence_ref=attendance_evidence_ref,
        lead_list_evidence_ref=lead_list_evidence_ref,
        notes=notes,
    )
    scheduled.status = IapScheduleStatus.FILED
    scheduled.filed_session = session
    scheduled.version += 1
    scheduled.save(update_fields=["status", "filed_session", "version", "updated_at"])
    record(
        action="crm.iap_scheduled_session_filed",
        entity_type="crm_iap",
        entity_id=scheduled.engagement_id,
        actor=actor,
        new={
            "scheduled": scheduled.pk,
            "session": session.pk,
            **({"confirmed_distinct_from": [s.pk for s in same_day]} if same_day else {}),
        },
    )
    return scheduled


@transaction.atomic
def link_scheduled_iap(*, actor, scheduled_id: int, version: int, session_id: int):
    """Review M1: when the RM already filed the session directly, close the plan by linking it
    to that filing (once) instead of filing a duplicate. Same checks as filing: own IAP, the
    plan has started, the session was held on or after the day the plan was made."""
    from .models import IapScheduleStatus, IapSession

    scheduled = own_scheduled_iap(actor, scheduled_id, lock=True)
    _guard_iap(scheduled, version)
    if scheduled.starts_at > timezone.now():
        raise CrmStateError("A session can be recorded once its scheduled start has passed.")
    session = (
        IapSession.objects.select_for_update()
        .filter(pk=session_id, engagement_id=scheduled.engagement_id)
        .first()
    )
    if session is None:
        raise FieldValidationError(fields={"session": ["Choose a filed session of this IAP."]})
    if type(scheduled).objects.filter(filed_session=session).exists():
        raise ConflictError(
            "This session is already linked to another plan.", code="iap_session_already_linked"
        )
    if session.held_on < to_ist(scheduled.created_at).date():
        raise FieldValidationError(
            fields={"session": ["That session was held before this plan was made."]}
        )
    scheduled.status = IapScheduleStatus.FILED
    scheduled.filed_session = session
    scheduled.version += 1
    scheduled.save(update_fields=["status", "filed_session", "version", "updated_at"])
    record(
        action="crm.iap_scheduled_session_linked",
        entity_type="crm_iap",
        entity_id=scheduled.engagement_id,
        actor=actor,
        new={"scheduled": scheduled.pk, "session": session.pk},
    )
    return scheduled


@transaction.atomic
def reschedule_missed_appointment(
    *, actor, appointment_id, version: int, starts_at, ends_at, reason: str
) -> RmAppointment:
    """19 Dec 2026. A meeting that was due but did NOT take place is closed as NOT_HELD (never
    COMPLETED) and a NEW booking is made for the new date. The old row stays as history and the
    new row points back to it. Runs under the row lock, so a double submit makes one new booking."""
    employee = _lock_rm(_employee(actor))
    old = own_appointment(actor, appointment_id, lock=True)
    _guard_future(old, version)
    if old.starts_at > timezone.now():
        raise CrmStateError("This meeting has not started yet; use Reschedule instead.")
    if not party_still_owned(old):
        raise CrmStateError("The client or lead is no longer yours; cancel this appointment.")
    reason = _text(
        reason, "reason", 1000, required=True, label="The reason the meeting did not happen"
    )
    _validate_window(starts_at, ends_at)
    if busy(employee, starts_at, ends_at):
        raise ScheduleConflict()
    before = _snapshot(old)
    old.status = AppointmentStatus.NOT_HELD
    old.cancel_reason = reason
    old.version += 1
    old.save(update_fields=["status", "cancel_reason", "version", "updated_at"])
    new = RmAppointment.objects.create(
        rm=employee,
        client=old.client,
        lead=old.lead,
        starts_at=starts_at,
        ends_at=ends_at,
        purpose=old.purpose,
        mode=old.mode,
        location=old.location,
        notes=old.notes,
        rescheduled_from=old,
        created_by=actor,
    )
    record(
        action="crm.appointment_not_held_rescheduled",
        entity_type="crm_appointment",
        entity_id=old.pk,
        actor=actor,
        old=before,
        new={"status": old.status, "rescheduled_to": new.pk, "starts_at": starts_at.isoformat()},
        extra={"reason": reason},
    )
    return new


def meeting_history(appointment: RmAppointment) -> list[RmAppointment]:
    """The chain of bookings behind this one, oldest first, ending with this booking."""
    chain = [appointment]
    seen = {appointment.pk}
    cur = appointment
    while cur.rescheduled_from_id and cur.rescheduled_from_id not in seen:
        cur = cur.rescheduled_from
        seen.add(cur.pk)
        chain.append(cur)
    return list(reversed(chain))
