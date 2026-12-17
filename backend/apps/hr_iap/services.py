"""HR IAP business rules: Pre-IAP prospects, call logs, follow-ups, events, date confirmation (with
the DME schedule entry and the Digital Marketing pamphlet task), session recording, evidence and
the handover to Digital Marketing. Every rule is enforced here; the API is thin.

Concurrency: each write locks the row it changes (SELECT ... FOR UPDATE) inside one transaction.
Idempotency: one event per prospect (unique key), one schedule entry per event (unique key), one
task per schedule entry (unique key), one evidence row per (event, kind), and a retried call that
finds the work already done returns the existing record instead of writing again."""

from datetime import datetime, time, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.calendars import services as calendar
from apps.core.errors import FieldValidationError
from apps.core.timeutils import IST, to_ist
from apps.leads.phone import PhoneError, normalize_phone
from apps.org.models import Department, Employee

from . import access, kra, register
from .errors import DmNotConfigured, HrIapConflict, HrIapNotAllowed, HrIapNotFound
from .evidence import inspect_attendance_sheet, inspect_lead_list
from .models import (
    FOLLOW_UP_OUTCOMES,
    EventMode,
    EventStatus,
    EventTransition,
    EvidenceKind,
    HrIapEvent,
    HrIapSettings,
    IapEvidence,
    Outcome,
    Participant,
    PreIapCall,
    PreIapFollowupChange,
    PreIapProspect,
    ProspectStatus,
    ScheduleChange,
    ScheduleEntry,
)

CLOCK_SKEW = timedelta(minutes=5)
HELD_FAMILY = (
    EventStatus.HELD,
    EventStatus.HANDED_OVER,
    EventStatus.ROTATION_PENDING,
    EventStatus.ASSIGNED,
    EventStatus.COMPLETED,
)
HANDED_FAMILY = HELD_FAMILY[1:]
AFTER_HOURS = time(18, 0)
NEXT_DAY_DEADLINE = time(10, 0)
LATE_WINDOW = timedelta(hours=48)
FULL_CREDIT, HALF_CREDIT = Decimal("1.00"), Decimal("0.50")
PAMPHLET_TEMPLATE = "HR_IAP_PAMPHLET"
PAMPHLET_CATEGORY = "HR_IAP"


# ----------------------------------------------------------------------------------------------
# helpers
def _text(data, key, limit, *, required=False, label=None):
    value = str(data.get(key) or "").strip()
    if required and not value:
        raise FieldValidationError(
            fields={key: [f"{label or key.replace('_', ' ').capitalize()} is required."]}
        )
    if len(value) > limit:
        raise FieldValidationError(fields={key: [f"At most {limit} characters."]})
    return value


def _reason(value, field="reason"):
    text = str(value or "").strip()
    if len(text) < 3:
        raise FieldValidationError(fields={field: ["Give a reason."]})
    return text[:1000]


def _aware(value, field):
    if value is None or value == "":
        return None
    if isinstance(value, str):
        from django.utils.dateparse import parse_datetime

        parsed = parse_datetime(value)
        if parsed is None:
            raise FieldValidationError(fields={field: ["Enter a valid date and time."]})
        value = parsed
    return value if value.tzinfo else value.replace(tzinfo=IST)


def _hr_employee(actor):
    if not access.is_hr(actor):
        raise HrIapNotAllowed()
    return access.employee_of(actor)


def _own_prospect(actor, prospect_id, *, lock=False) -> PreIapProspect:
    employee = _hr_employee(actor)
    qs = PreIapProspect.objects.select_for_update() if lock else PreIapProspect.objects
    try:
        prospect = qs.get(pk=prospect_id, owner=employee)
    except PreIapProspect.DoesNotExist:
        raise HrIapNotFound() from None
    return prospect


def _own_event(actor, event_id, *, lock=False) -> HrIapEvent:
    employee = _hr_employee(actor)
    qs = HrIapEvent.objects.select_for_update() if lock else HrIapEvent.objects
    try:
        return qs.get(pk=event_id, hr_owner=employee)
    except HrIapEvent.DoesNotExist:
        raise HrIapNotFound() from None


def _version(obj, version):
    if version is not None and version != obj.version:
        raise HrIapConflict(
            "This record changed. Reload it and try again.", code="version_conflict"
        )


def _bump(obj, fields):
    obj.version += 1
    obj.save(update_fields=[*fields, "version", "updated_at"])


def _transition(event, action, actor, *, from_status="", to_status="", reason="", detail=None):
    return EventTransition.objects.create(
        event=event,
        action=action,
        from_status=from_status,
        to_status=to_status,
        reason=reason,
        detail=detail or {},
        actor=actor,
    )


def _audit(action, entity, entity_id, actor, *, old=None, new=None, extra=None):
    audit.record(
        action=action,
        entity_type=entity,
        entity_id=entity_id,
        old=old,
        new=new,
        actor=actor,
        extra=extra,
    )


# ----------------------------------------------------------------------------------------------
# Pre-IAP prospects
def create_prospect(*, actor, data: dict) -> PreIapProspect:
    employee = _hr_employee(actor)
    mobile = _text(data, "mobile", 32, required=True, label="Mobile")
    try:
        normalize_phone(mobile)
    except PhoneError as exc:
        raise FieldValidationError(fields={"mobile": [str(exc)]}) from None
    staff = data.get("staff_strength")
    if staff in ("", None):
        staff = None
    elif isinstance(staff, bool) or not str(staff).isdigit():
        raise FieldValidationError(fields={"staff_strength": ["Enter a whole number."]})
    else:
        staff = int(staff)
    followup = _aware(data.get("next_followup_at"), "next_followup_at")
    with transaction.atomic():
        prospect = PreIapProspect.objects.create(
            org_name=_text(data, "org_name", 200, required=True, label="Organisation name"),
            org_type=_text(data, "org_type", 80),
            address=_text(data, "address", 1000),
            location=_text(data, "location", 120),
            city=_text(data, "city", 100),
            contact_person=_text(
                data, "contact_person", 150, required=True, label="Contact person"
            ),
            designation=_text(data, "designation", 100),
            mobile=mobile,
            email=_text(data, "email", 254),
            staff_strength=staff,
            initial_remarks=_text(data, "initial_remarks", 2000),
            next_followup_at=followup,
            owner=employee,
            created_by=actor,
        )
        _audit(
            "hr_iap.prospect_created",
            "hr_iap_prospect",
            prospect.pk,
            actor,
            new={"org": prospect.org_name},
        )
    return prospect


def log_call(
    *,
    actor,
    prospect_id,
    called_at,
    outcome,
    notes="",
    next_followup_at=None,
    not_interested_reason="",
    version=None,
):
    """Append a call row and apply its consequence. Returns (prospect, event or None).

    Interested -> exactly one event (idempotent: a repeat call returns the existing event and
    writes no second event or call row). Not Interested -> reason mandatory, follow-up closed."""
    if outcome not in Outcome.values:
        raise FieldValidationError(fields={"outcome": ["Choose a call outcome."]})
    called_at = _aware(called_at, "called_at")
    if called_at is None:
        raise FieldValidationError(fields={"called_at": ["Enter the call date and time."]})
    if called_at > timezone.now() + CLOCK_SKEW:
        raise FieldValidationError(fields={"called_at": ["Cannot be in the future."]})
    next_followup_at = _aware(next_followup_at, "next_followup_at")
    notes = str(notes or "").strip()[:2000]
    with transaction.atomic():
        prospect = _own_prospect(actor, prospect_id, lock=True)
        if outcome == Outcome.INTERESTED and prospect.status == ProspectStatus.INTERESTED:
            return prospect, HrIapEvent.objects.get(prospect=prospect)  # retry / double click
        _version(prospect, version)
        if prospect.status != ProspectStatus.OPEN:
            raise HrIapConflict("This prospect is already closed.", code="prospect_closed")
        event = None
        fields = ["status", "next_followup_at", "closed_at", "not_interested_reason"]
        if outcome in FOLLOW_UP_OUTCOMES:
            if next_followup_at is None:
                raise FieldValidationError(
                    fields={"next_followup_at": ["Choose the next follow-up."]}
                )
            if next_followup_at < called_at:
                raise FieldValidationError(fields={"next_followup_at": ["Must be after the call."]})
            prospect.next_followup_at = next_followup_at
        elif outcome == Outcome.NOT_INTERESTED:
            reason = _reason(not_interested_reason, "not_interested_reason")
            prospect.status = ProspectStatus.NOT_INTERESTED
            prospect.not_interested_reason = reason
            prospect.next_followup_at = None
            prospect.closed_at = timezone.now()
        elif outcome == Outcome.WRONG_NUMBER:
            prospect.status = ProspectStatus.CLOSED
            prospect.next_followup_at = None
            prospect.closed_at = timezone.now()
        else:  # INTERESTED
            prospect.status = ProspectStatus.INTERESTED
            prospect.next_followup_at = None
            prospect.closed_at = timezone.now()
        PreIapCall.objects.create(
            prospect=prospect,
            called_at=called_at,
            outcome=outcome,
            notes=notes,
            next_followup_at=prospect.next_followup_at if outcome in FOLLOW_UP_OUTCOMES else None,
            created_by=actor,
        )
        _bump(prospect, fields)
        if outcome == Outcome.INTERESTED:
            event = _create_event_for(prospect, actor)
        _audit(
            "hr_iap.call_logged", "hr_iap_prospect", prospect.pk, actor, new={"outcome": outcome}
        )
    return prospect, event


def _create_event_for(prospect, actor) -> HrIapEvent:
    event, created = HrIapEvent.objects.get_or_create(
        prospect=prospect,
        defaults={
            "org_name": prospect.org_name,
            "org_details": ", ".join(
                p for p in (prospect.org_type, prospect.address, prospect.city) if p
            ),
            "contact_person": prospect.contact_person,
            "contact_mobile": prospect.mobile,
            "contact_email": prospect.email,
            "hr_owner": prospect.owner,
            "created_by": actor,
        },
    )
    if created:
        _transition(
            event, "created", actor, to_status=event.status, detail={"prospect_id": prospect.pk}
        )
        _audit(
            "hr_iap.event_created",
            "hr_iap_event",
            event.pk,
            actor,
            new={"prospect_id": prospect.pk},
        )
    return event


def reschedule_followup(*, actor, prospect_id, new_at, reason, version=None) -> PreIapProspect:
    new_at = _aware(new_at, "next_followup_at")
    if new_at is None:
        raise FieldValidationError(fields={"next_followup_at": ["Choose the new follow-up."]})
    reason = _reason(reason)
    with transaction.atomic():
        prospect = _own_prospect(actor, prospect_id, lock=True)
        _version(prospect, version)
        if prospect.status != ProspectStatus.OPEN:
            raise HrIapConflict("This prospect is already closed.", code="prospect_closed")
        PreIapFollowupChange.objects.create(
            prospect=prospect,
            old_at=prospect.next_followup_at,
            new_at=new_at,
            reason=reason,
            changed_by=actor,
        )
        prospect.next_followup_at = new_at
        _bump(prospect, ["next_followup_at"])
        _audit(
            "hr_iap.followup_rescheduled",
            "hr_iap_prospect",
            prospect.pk,
            actor,
            new={"at": new_at.isoformat()},
        )
    return prospect


def followup_queues(actor, now=None):
    """Due Today / Overdue / Upcoming for the HR user's own open prospects, soonest first."""
    employee = _hr_employee(actor)
    now = now or timezone.now()
    today = to_ist(now).date()
    start = datetime.combine(today, time.min, tzinfo=IST)
    end = start + timedelta(days=1)
    open_ = PreIapProspect.objects.filter(
        owner=employee, status=ProspectStatus.OPEN, next_followup_at__isnull=False
    ).order_by("next_followup_at", "id")
    return {
        "overdue": list(open_.filter(next_followup_at__lt=start)),
        "due_today": list(open_.filter(next_followup_at__gte=start, next_followup_at__lt=end)),
        "upcoming": list(open_.filter(next_followup_at__gte=end)),
    }


def send_due_reminders(now=None) -> int:
    """In-app reminders for follow-ups that are due, through the existing notification table. The
    dedup key (prospect + follow-up time) makes every refresh and every retry a no-op."""
    from apps.notifications.models import Notification, NotificationKind

    now = now or timezone.now()
    rows = []
    due = PreIapProspect.objects.filter(
        status=ProspectStatus.OPEN, next_followup_at__isnull=False, next_followup_at__lte=now
    ).select_related("owner__user")
    for prospect in due:
        user = prospect.owner.user
        if user is None or not user.is_active:
            continue
        rows.append(
            Notification(
                recipient=user,
                kind=NotificationKind.FOLLOWUP_DUE,
                title=f"Pre-IAP follow-up due: {prospect.org_name}"[:200],
                body=f"Follow up with {prospect.contact_person} ({prospect.org_name}).",
                dedup_key=f"hriap-fu:{prospect.pk}:{int(prospect.next_followup_at.timestamp())}",
            )
        )
    before = Notification.objects.count()
    Notification.objects.bulk_create(rows, ignore_conflicts=True)
    return Notification.objects.count() - before


# ----------------------------------------------------------------------------------------------
# Configuration (Admin / Boss)
def set_dm_coordinator(*, actor, employee_id) -> HrIapSettings:
    if not access.can_configure(actor):
        raise HrIapNotAllowed()
    with transaction.atomic():
        HrIapSettings.objects.get_or_create(pk=1)
        cfg = HrIapSettings.objects.select_for_update().get(pk=1)
        old = cfg.dm_coordinator_id
        if employee_id in (None, ""):
            cfg.dm_coordinator = None
        else:
            try:
                emp = Employee.objects.select_related("department", "user").get(pk=employee_id)
            except Employee.DoesNotExist:
                raise FieldValidationError(
                    fields={"dm_coordinator": ["Choose an employee."]}
                ) from None
            if not emp.is_active or emp.user is None or not emp.user.is_active:
                raise FieldValidationError(
                    fields={"dm_coordinator": ["Choose an active employee with a login."]}
                )
            if emp.department.code != "DM":
                raise FieldValidationError(
                    fields={
                        "dm_coordinator": [
                            "Choose an employee of the Digital Marketing department."
                        ]
                    }
                )
            cfg.dm_coordinator = emp
        cfg.updated_by, cfg.updated_at = actor, timezone.now()
        cfg.save(update_fields=["dm_coordinator", "updated_by", "updated_at"])
        _audit(
            "hr_iap.dm_coordinator_set",
            "hr_iap_settings",
            1,
            actor,
            old={"employee_id": old},
            new={"employee_id": cfg.dm_coordinator_id},
        )
    return cfg


def set_event_based_from(*, actor, start) -> HrIapSettings:
    """Effective-period switch: months starting on/after `start` use event-derived H05-H07."""
    from apps.hr_performance.models import Revision, RevisionState

    if not access.can_configure(actor):
        raise HrIapNotAllowed()
    with transaction.atomic():
        HrIapSettings.objects.get_or_create(pk=1)
        cfg = HrIapSettings.objects.select_for_update().get(pk=1)
        today = to_ist(timezone.now()).date()
        if cfg.event_based_from is not None and cfg.event_based_from <= today.replace(day=1):
            raise HrIapConflict(
                "The event-based period has already started and cannot be changed.",
                code="rollout_locked",
            )
        if start is not None:
            if start.day != 1:
                raise FieldValidationError(
                    fields={"event_based_from": ["Use the first day of a month."]}
                )
            if start < today.replace(day=1):
                raise FieldValidationError(
                    fields={"event_based_from": ["Cannot start in a past month."]}
                )
            for rev in Revision.objects.filter(state=RevisionState.APPROVED).select_related(
                "month"
            ):
                if (rev.month.year, rev.month.month) >= (start.year, start.month):
                    raise HrIapConflict(
                        (
                            "An approved manual HR submission exists from that "
                            "month; the two methods are never mixed."
                        ),
                        code="rollout_conflict",
                    )
        old = cfg.event_based_from
        cfg.event_based_from, cfg.updated_by, cfg.updated_at = start, actor, timezone.now()
        cfg.save(update_fields=["event_based_from", "updated_by", "updated_at"])
        _audit(
            "hr_iap.event_based_from_set",
            "hr_iap_settings",
            1,
            actor,
            old={"from": str(old)},
            new={"from": str(start)},
        )
    return cfg


def event_based_for(period_start) -> bool:
    cfg = HrIapSettings.objects.filter(pk=1).only("event_based_from").first()
    return bool(cfg and cfg.event_based_from and period_start >= cfg.event_based_from)


def _dm_target():
    """(department, coordinator) or raise the Admin configuration error."""
    dm = Department.objects.filter(code="DM").first()
    cfg = (
        HrIapSettings.objects.filter(pk=1)
        .select_related("dm_coordinator__user", "dm_coordinator__department")
        .first()
    )
    coordinator = cfg.dm_coordinator if cfg else None
    if (
        dm is None
        or not dm.is_live
        or coordinator is None
        or not coordinator.is_active
        or coordinator.user is None
        or not coordinator.user.is_active
        or coordinator.department_id != dm.pk
    ):
        raise DmNotConfigured()
    return dm, coordinator


# ----------------------------------------------------------------------------------------------
# Event details, date confirmation, reschedule, cancel
_EDITABLE = (
    "title",
    "org_name",
    "org_details",
    "contact_person",
    "contact_mobile",
    "contact_email",
    "venue",
    "notes",
)


def update_event(*, actor, event_id, version=None, **data) -> HrIapEvent:
    with transaction.atomic():
        event = _own_event(actor, event_id, lock=True)
        _version(event, version)
        if event.status not in (EventStatus.DATE_PENDING, EventStatus.DATE_CONFIRMED):
            raise HrIapConflict("The event details are closed.", code="event_locked")
        changed = []
        for key in _EDITABLE:
            if key in data:
                setattr(
                    event, key, _text(data, key, 1000 if key in ("org_details", "notes") else 250)
                )
                changed.append(key)
        if "expected_attendees" in data:
            value = data["expected_attendees"]
            event.expected_attendees = (
                None if value in ("", None) else _positive(value, "expected_attendees")
            )
            changed.append("expected_attendees")
        if "mode" in data:
            if data["mode"] not in EventMode.values:
                raise FieldValidationError(fields={"mode": ["Choose a mode."]})
            event.mode = data["mode"]
            changed.append("mode")
        if changed:
            _bump(event, changed)
            _transition(
                event,
                "details_updated",
                actor,
                from_status=event.status,
                to_status=event.status,
                detail={"fields": changed},
            )
    return event


def _positive(value, field):
    if isinstance(value, bool) or not str(value).isdigit() or int(value) < 1:
        raise FieldValidationError(fields={field: ["Enter a whole number of at least 1."]})
    return int(value)


def _times(start, end):
    def parse(v, f):
        if isinstance(v, time):
            return v
        try:
            return time.fromisoformat(str(v))
        except ValueError:
            raise FieldValidationError(fields={f: ["Enter a valid time (HH:MM)."]}) from None

    start, end = parse(start, "start_time"), parse(end, "end_time")
    if end <= start:
        raise FieldValidationError(
            fields={"end_time": ["The end time must be after the start time."]}
        )
    return start, end


def _date(value, field):
    if hasattr(value, "year") and not isinstance(value, str):
        return value
    from django.utils.dateparse import parse_date

    parsed = parse_date(str(value or ""))
    if parsed is None:
        raise FieldValidationError(fields={field: ["Enter a valid date."]})
    return parsed


def _pamphlet_description(event, schedule_url):
    return (
        f"Prepare the IAP pamphlet for this HR-led Investor Awareness Programme.\n\n"
        f"Organisation: {event.org_name}\n"
        f"Organisation details: {event.org_details or '-'}\n"
        f"Topic: {event.title}\n"
        f"Date: {event.event_date:%d %b %Y}\n"
        f"Time: {event.start_time:%H:%M} to {event.end_time:%H:%M}\n"
        f"Venue: {event.venue} ({event.get_mode_display()})\n"
        f"Expected attendees: "
        f"{event.expected_attendees if event.expected_attendees is not None else '-'}\n"
        f"HR owner: {event.hr_owner.full_name}\n"
        f"Notes: {event.notes or '-'}\n\n"
        f"HR event: {schedule_url}"
    )


def confirm_date(
    *,
    actor,
    event_id,
    event_date,
    start_time,
    end_time,
    venue=None,
    title=None,
    version=None,
    expected_attendees=None,
    mode=None,
):
    """Confirm the event date atomically: minimum-attendee snapshot, DME schedule entry and the
    Digital Marketing pamphlet task are created together or not at all. A retry of the same
    confirmation returns the existing result (no second entry, no second task)."""
    day = _date(event_date, "event_date")
    start, end = _times(start_time, end_time)
    if day < to_ist(timezone.now()).date():
        raise FieldValidationError(
            fields={"event_date": ["The date cannot be in the past. Future dates are allowed."]}
        )
    with transaction.atomic():
        event = _own_event(actor, event_id, lock=True)
        if (
            event.status == EventStatus.DATE_CONFIRMED
            and event.event_date == day
            and event.start_time == start
            and event.end_time == end
        ):
            return event, getattr(event, "schedule_entry", None)  # idempotent retry
        _version(event, version)
        if event.status != EventStatus.DATE_PENDING:
            raise HrIapConflict(
                "The date is already confirmed or the event is closed. Use reschedule.",
                code="bad_status",
            )
        if title is not None:
            event.title = _text({"title": title}, "title", 200)
        if venue is not None:
            event.venue = _text({"venue": venue}, "venue", 250)
        if expected_attendees not in (None, ""):
            event.expected_attendees = _positive(expected_attendees, "expected_attendees")
        if mode:
            if mode not in EventMode.values:
                raise FieldValidationError(fields={"mode": ["Choose a mode."]})
            event.mode = mode
        for key, label in (("title", "Topic"), ("venue", "Venue")):
            if not getattr(event, key):
                raise FieldValidationError(
                    fields={key: [f"{label} is required to confirm the date."]}
                )
        dm, coordinator = _dm_target()  # raises the Admin configuration error first
        params = kra.effective_h05(day)
        event.event_date, event.start_time, event.end_time = day, start, end
        event.status = EventStatus.DATE_CONFIRMED
        event.min_attendees_snapshot = params.min_attendees
        event.min_attendees_source = params.source
        event.min_attendees_plan_version_id = params.plan_version_id
        event.min_snapshot_at = timezone.now()
        _bump(
            event,
            [
                "title",
                "venue",
                "expected_attendees",
                "mode",
                "event_date",
                "start_time",
                "end_time",
                "status",
                "min_attendees_snapshot",
                "min_attendees_source",
                "min_attendees_plan_version",
                "min_snapshot_at",
            ],
        )
        entry = ScheduleEntry.objects.create(
            event=event, event_date=day, start_time=start, end_time=end
        )
        task = _create_pamphlet_task(actor, event, dm, coordinator)
        entry.task = task
        entry.save(update_fields=["task", "updated_at"])
        _transition(
            event,
            "date_confirmed",
            actor,
            from_status=EventStatus.DATE_PENDING,
            to_status=EventStatus.DATE_CONFIRMED,
            detail={
                "date": str(day),
                "min_attendees": params.min_attendees,
                "min_source": params.source,
                "kra_plan_version_id": params.plan_version_id,
                "task_id": task.pk,
            },
        )
        _audit(
            "hr_iap.date_confirmed",
            "hr_iap_event",
            event.pk,
            actor,
            new={"date": str(day), "min_attendees": params.min_attendees, "task_id": task.pk},
        )
    return event, entry


def _create_pamphlet_task(actor, event, dm, coordinator):
    from apps.notifications.models import Notification, NotificationKind
    from apps.tasks import services as task_services
    from apps.tasks.models import TaskCategory, TaskTemplate

    template = TaskTemplate.objects.filter(code=PAMPHLET_TEMPLATE, is_active=True).first()
    category = TaskCategory.objects.filter(code=PAMPHLET_CATEGORY, is_active=True).first()
    if template is None or category is None:
        raise DmNotConfigured(
            "The 'Prepare IAP Pamphlet' task type or its category is "
            "missing or inactive. An Admin must activate it in Task "
            "configuration."
        )
    task = task_services.create_task(
        actor=actor,
        title=f"Prepare IAP Pamphlet — {event.org_name}"[:200],
        description=_pamphlet_description(event, f"/hr-iap/events/{event.pk}"),
        assigned_to=coordinator,
        department=dm,
        category=category,
        template=template,
    )
    Notification.objects.bulk_create(
        [
            Notification(
                recipient=coordinator.user,
                task=task,
                kind=NotificationKind.TASK_GENERATED,
                title=f"{task.reference} assigned to you: {task.title}"[:200],
                body="An HR IAP date was confirmed. Please prepare the pamphlet before the event.",
                dedup_key=f"hriap-pamphlet:{task.pk}:{coordinator.user_id}",
            )
        ],
        ignore_conflicts=True,
    )
    return task


def _sync_task(actor, entry, text):
    """Best effort: tell the DM coordinator about a change on the linked task (never blocks)."""
    if entry.task_id is None:
        return
    try:
        from apps.tasks import services as task_services

        with transaction.atomic():
            task_services.add_comment(actor=actor, task=entry.task, body=text)
    except Exception:  # noqa: BLE001 - the schedule entry is the record; the comment is a courtesy
        pass


def reschedule_event(*, actor, event_id, event_date, start_time, end_time, reason, version=None):
    day = _date(event_date, "event_date")
    start, end = _times(start_time, end_time)
    reason = _reason(reason)
    if day < to_ist(timezone.now()).date():
        raise FieldValidationError(fields={"event_date": ["The date cannot be in the past."]})
    with transaction.atomic():
        event = _own_event(actor, event_id, lock=True)
        _version(event, version)
        if event.status != EventStatus.DATE_CONFIRMED:
            raise HrIapConflict("Only a confirmed event can be rescheduled.", code="bad_status")
        entry = ScheduleEntry.objects.select_for_update().get(event=event)
        old = {
            "date": str(event.event_date),
            "start": str(event.start_time),
            "end": str(event.end_time),
        }
        ScheduleChange.objects.create(
            entry=entry, old_date=event.event_date, new_date=day, reason=reason, actor=actor
        )
        event.event_date, event.start_time, event.end_time = day, start, end
        entry.event_date, entry.start_time, entry.end_time = day, start, end
        entry.save(update_fields=["event_date", "start_time", "end_time", "updated_at"])
        _bump(event, ["event_date", "start_time", "end_time"])
        _transition(
            event,
            "rescheduled",
            actor,
            from_status=event.status,
            to_status=event.status,
            reason=reason,
            detail={"old": old, "new": {"date": str(day), "start": str(start), "end": str(end)}},
        )
        _audit(
            "hr_iap.rescheduled",
            "hr_iap_event",
            event.pk,
            actor,
            old=old,
            new={"date": str(day)},
            extra={"reason": reason},
        )
        _sync_task(actor, entry, f"Event rescheduled from {old['date']} to {day}. Reason: {reason}")
    return event


def cancel_event(*, actor, event_id, reason, version=None):
    reason = _reason(reason)
    with transaction.atomic():
        event = _own_event(actor, event_id, lock=True)
        _version(event, version)
        if event.status not in (EventStatus.DATE_PENDING, EventStatus.DATE_CONFIRMED):
            raise HrIapConflict("This event can no longer be cancelled.", code="bad_status")
        old_status = event.status
        entry = ScheduleEntry.objects.select_for_update().filter(event=event).first()
        if entry is not None:
            ScheduleChange.objects.create(
                entry=entry, old_date=entry.event_date, new_date=None, reason=reason, actor=actor
            )
            entry.is_cancelled = True
            entry.save(update_fields=["is_cancelled", "updated_at"])
            _sync_task(actor, entry, f"Event cancelled. Reason: {reason}")
        event.status, event.cancel_reason = EventStatus.CANCELLED, reason
        _bump(event, ["status", "cancel_reason"])
        _transition(
            event, "cancelled", actor, from_status=old_status, to_status=event.status, reason=reason
        )
        _audit("hr_iap.cancelled", "hr_iap_event", event.pk, actor, extra={"reason": reason})
    return event


# ----------------------------------------------------------------------------------------------
# Session, evidence, handover, H05 facts
def record_session(
    *,
    actor,
    event_id,
    held,
    actual_date=None,
    actual_start=None,
    actual_end=None,
    attendees=None,
    notes="",
    cancel_reason="",
    version=None,
):
    with transaction.atomic():
        event = _own_event(actor, event_id, lock=True)
        _version(event, version)
        if event.status not in (EventStatus.DATE_CONFIRMED, EventStatus.HELD):
            raise HrIapConflict(
                "The session can only be recorded for a confirmed event.", code="bad_status"
            )
        old_status = event.status
        if not held:
            if old_status == EventStatus.HELD:
                raise HrIapConflict(
                    "A held session cannot be cancelled; correct it instead.", code="bad_status"
                )
            return cancel_event_locked(actor, event, cancel_reason)
        day = _date(actual_date, "actual_date")
        start, end = _times(actual_start, actual_end)
        now_ist = to_ist(timezone.now())
        if day > now_ist.date() or (day == now_ist.date() and end > now_ist.time()):
            raise FieldValidationError(
                fields={"actual_date": ["The session cannot end in the future."]}
            )
        count = attendees
        if isinstance(count, bool) or not str(count if count is not None else "").isdigit():
            raise FieldValidationError(
                fields={"attendees": ["Enter the number of attendees (0 or more)."]}
            )
        event.actual_date, event.actual_start, event.actual_end = day, start, end
        event.actual_attendees = int(count)
        event.session_notes = str(notes or "").strip()[:2000]
        event.session_recorded_at = timezone.now()
        event.status = EventStatus.HELD
        _bump(
            event,
            [
                "actual_date",
                "actual_start",
                "actual_end",
                "actual_attendees",
                "session_notes",
                "session_recorded_at",
                "status",
            ],
        )
        _transition(
            event,
            "session_recorded" if old_status == EventStatus.DATE_CONFIRMED else "session_corrected",
            actor,
            from_status=old_status,
            to_status=EventStatus.HELD,
            detail={"date": str(day), "attendees": int(count)},
        )
        _audit(
            "hr_iap.session_recorded",
            "hr_iap_event",
            event.pk,
            actor,
            new={"date": str(day), "attendees": int(count)},
        )
    return event


def cancel_event_locked(actor, event, reason):
    reason = _reason(reason, "cancel_reason")
    entry = ScheduleEntry.objects.select_for_update().filter(event=event).first()
    old_status = event.status
    if entry is not None:
        ScheduleChange.objects.create(
            entry=entry, old_date=entry.event_date, new_date=None, reason=reason, actor=actor
        )
        entry.is_cancelled = True
        entry.save(update_fields=["is_cancelled", "updated_at"])
        _sync_task(actor, entry, f"Event cancelled. Reason: {reason}")
    event.status, event.cancel_reason = EventStatus.CANCELLED, reason
    _bump(event, ["status", "cancel_reason"])
    _transition(
        event, "cancelled", actor, from_status=old_status, to_status=event.status, reason=reason
    )
    _audit("hr_iap.cancelled", "hr_iap_event", event.pk, actor, extra={"reason": reason})
    return event


def upload_evidence(*, actor, event_id, kind, upload):
    """Store a private file for a held, not-yet-submitted event. One current file per kind; a
    replacement keeps the earlier file's facts in the history."""
    if kind not in EvidenceKind.values:
        raise FieldValidationError(fields={"kind": ["Choose the evidence type."]})
    checked = (
        inspect_attendance_sheet if kind == EvidenceKind.ATTENDANCE_SHEET else inspect_lead_list
    )(upload)
    if kind == EvidenceKind.LEAD_LIST:
        register.parse(checked.original_filename, upload.read())  # header and shape check
        upload.seek(0)
    with transaction.atomic():
        event = _own_event(actor, event_id, lock=True)
        if event.status != EventStatus.HELD:
            raise HrIapConflict(
                "Evidence is filed after the session is recorded and before it is submitted.",
                code="bad_status",
            )
        current = IapEvidence.objects.filter(event=event, kind=kind).first()
        if current is not None and current.sha256 == checked.sha256:
            return current  # same file again: no duplicate record
        if current is not None:
            _transition(
                event,
                "evidence_replaced",
                actor,
                from_status=event.status,
                to_status=event.status,
                detail={
                    "kind": kind,
                    "old_filename": current.original_filename,
                    "old_sha256": current.sha256,
                },
            )
            current.file, current.original_filename = upload, checked.original_filename
            current.size_bytes, current.sha256, current.uploaded_by = (
                checked.size_bytes,
                checked.sha256,
                actor,
            )
            current.save()
            row = current
        else:
            row = IapEvidence.objects.create(
                event=event,
                kind=kind,
                file=upload,
                original_filename=checked.original_filename,
                size_bytes=checked.size_bytes,
                sha256=checked.sha256,
                uploaded_by=actor,
            )
            _transition(
                event,
                "evidence_filed",
                actor,
                from_status=event.status,
                to_status=event.status,
                detail={"kind": kind, "filename": row.original_filename, "sha256": row.sha256},
            )
        _audit(
            "hr_iap.evidence_filed",
            "hr_iap_event",
            event.pk,
            actor,
            new={"kind": kind, "sha256": row.sha256},
        )
    return row


def event_end_at(event):
    return datetime.combine(event.actual_date, event.actual_end, tzinfo=IST)


def h05_deadline(event):
    """On time: the same day; an event ending after 18:00 has until 10:00 on the next working day
    (company calendar, Asia/Kolkata)."""
    if event.actual_end > AFTER_HOURS:
        return datetime.combine(
            calendar.next_working_day(event.actual_date), NEXT_DAY_DEADLINE, tzinfo=IST
        )
    return datetime.combine(event.actual_date, time.max, tzinfo=IST)


def h05_facts(event):
    """(eligible, credit, deadline) from the stored facts. Credit: on time 1.0; late but within 48 h
    of the event end 0.5; ineligible, missing or later evidence 0."""
    if event.status not in HELD_FAMILY or event.actual_date is None:
        return False, Decimal("0"), None
    deadline = h05_deadline(event)
    eligible = (
        event.min_attendees_snapshot is not None
        and event.actual_attendees is not None
        and event.actual_attendees >= event.min_attendees_snapshot
        and event.handed_over_at is not None
    )
    if not eligible:
        return False, Decimal("0"), deadline
    at = event.handed_over_at
    if at <= deadline:
        return True, FULL_CREDIT, deadline
    if at <= event_end_at(event) + LATE_WINDOW:
        return True, HALF_CREDIT, deadline
    return True, Decimal("0"), deadline


def recompute_month(employee, year, month):
    """Store the month ordering and the revenue-share reference flags for the HR owner's eligible
    events (the last two of the monthly target). No amount or payout is derived."""
    events = list(
        HrIapEvent.objects.select_for_update()
        .filter(
            hr_owner=employee,
            status__in=HELD_FAMILY,
            actual_date__year=year,
            actual_date__month=month,
        )
        .order_by("actual_date", "actual_start", "id")
    )
    params = kra.effective_h05(events[0].actual_date) if events else None
    order = 0
    for event in events:
        eligible, credit, deadline = h05_facts(event)
        new_order, flag = None, False
        if eligible and event.handed_over_at is not None:
            order += 1
            new_order = order
            target = params.monthly_target
            flag = target >= 2 and target - 1 <= order <= target
        fields = {
            "month_order": new_order,
            "revenue_share_reference": flag,
            "h05_eligible": eligible,
            "h05_credit": credit,
            "h05_deadline_at": deadline,
        }
        if any(getattr(event, k) != v for k, v in fields.items()):
            for k, v in fields.items():
                setattr(event, k, v)
            event.save(update_fields=[*fields, "updated_at"])


def submit_to_dm(*, actor, event_id, version=None):
    """Hand the evidence over to Digital Marketing. Both files are mandatory; the register is
    created from the stored lead list; the handover time is the server clock."""
    with transaction.atomic():
        event = _own_event(actor, event_id, lock=True)
        if event.status in HANDED_FAMILY:
            return event  # idempotent retry
        _version(event, version)
        if event.status != EventStatus.HELD:
            raise HrIapConflict("Record the held session before submitting.", code="bad_status")
        files = {e.kind: e for e in IapEvidence.objects.filter(event=event)}
        missing = [
            k for k in (EvidenceKind.ATTENDANCE_SHEET, EvidenceKind.LEAD_LIST) if k not in files
        ]
        if missing:
            raise FieldValidationError(
                fields={
                    "evidence": [
                        (
                            "Upload both the signed attendance sheet and the lead "
                            "list before submitting."
                        )
                    ]
                }
            )
        lead_file = files[EvidenceKind.LEAD_LIST]
        with lead_file.file.open("rb") as handle:
            rows = register.parse(lead_file.original_filename, handle.read())
        Participant.objects.bulk_create([Participant(event=event, **row) for row in rows])
        now = timezone.now()
        event.handed_over_at, event.handed_over_by = now, actor
        event.status = EventStatus.HANDED_OVER
        _bump(event, ["handed_over_at", "handed_over_by", "status"])
        _transition(
            event,
            "handed_over",
            actor,
            from_status=EventStatus.HELD,
            to_status=EventStatus.HANDED_OVER,
            detail={
                "participants": len(rows),
                "invalid_rows": sum(1 for r in rows if r["row_error"]),
            },
        )
        recompute_month(event.hr_owner, event.actual_date.year, event.actual_date.month)
        event.refresh_from_db()
        _audit(
            "hr_iap.handed_over",
            "hr_iap_event",
            event.pk,
            actor,
            new={"participants": len(rows), "credit": str(event.h05_credit)},
        )
    return event
