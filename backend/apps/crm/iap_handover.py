"""Dec 2026: RM IAP -> Digital Marketing handover, following the HR IAP mechanism.

1. Scheduling a session confirms its date, so the Digital Marketing "Prepare IAP Pamphlet" task is
   created at once for the Admin-configured DM coordinator (same task type, category and
   coordinator as HR IAP). One task per scheduled session, never two (the link is one-to-one and a
   retry returns the existing task). When Digital Marketing is not configured yet the session is
   still scheduled and the task is created at handover, which is blocked until it is configured.
2. After the session the RM attaches the real attendance sheet and submits the handover. The sheet
   is stored privately (same inspection as HR IAP), the session is filed through the EXISTING
   filing (`record_iap_session`), and the R12 result is read from the EXISTING R12 rule and KRA
   preview right away: an eligible session counts immediately, an ineligible one is recorded with
   the reason and earns nothing. Nothing here is a second R12 formula.
"""

import logging

from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.core.errors import ConflictError, FieldValidationError
from apps.core.timeutils import to_ist

from .models import IapHandover, IapScheduledSession, IapScheduleStatus
from .schedule import CrmStateError, _guard_iap, own_scheduled_iap

logger = logging.getLogger(__name__)
EVIDENCE_PREFIX = "handover:"
# The lead list is not part of the RM handover (the attendance sheet is the requested evidence);
# the existing filing's column is never empty, so it carries this fixed marker.
LEAD_LIST_NOT_REQUIRED = "not required (RM handover)"


def _description(scheduled: IapScheduledSession) -> str:
    iap = scheduled.engagement
    local = to_ist(scheduled.starts_at)
    end = to_ist(scheduled.ends_at)
    return (
        "Prepare the IAP pamphlet for this RM-led Investor Awareness Programme.\n\n"
        f"Organisation: {iap.company}\n"
        f"Topic: {scheduled.topic or '-'}\n"
        f"Date: {local:%d %b %Y}\n"
        f"Time: {local:%H:%M} to {end:%H:%M}\n"
        f"Venue: {scheduled.venue or '-'} ({scheduled.get_mode_display()})\n"
        f"Expected attendees: "
        f"{scheduled.expected_attendees if scheduled.expected_attendees is not None else '-'}\n"
        f"Relationship manager: {iap.rm.full_name}\n"
        f"Notes: {scheduled.notes or '-'}"
    )


def ensure_dm_task(*, actor, scheduled: IapScheduledSession):
    """The pamphlet task of this scheduled session: the existing one, or a new one for the DM
    coordinator. Raises hr_iap's DmNotConfigured when Digital Marketing is not set up. Call inside
    a transaction with the scheduled session locked."""
    if scheduled.dm_task_id is not None:
        return scheduled.dm_task
    from apps.hr_iap import services as hr
    from apps.notifications.models import Notification, NotificationKind
    from apps.tasks import services as task_services
    from apps.tasks.models import TaskCategory, TaskTemplate

    dm, coordinator = hr._dm_target()  # same Admin-configured coordinator as HR IAP
    template = TaskTemplate.objects.filter(code=hr.PAMPHLET_TEMPLATE, is_active=True).first()
    category = TaskCategory.objects.filter(code=hr.PAMPHLET_CATEGORY, is_active=True).first()
    if template is None or category is None:
        raise hr.DmNotConfigured(
            "The 'Prepare IAP Pamphlet' task type or its category is missing or inactive. "
            "An Admin must activate it in Task configuration."
        )
    # The RM may not create tasks for another department, so the task is written through the same
    # single task-creation routine every task uses (SLA clocks, assignment, audit), with the RM as
    # the creator, exactly as HR's event owner is for an HR IAP.
    task = task_services._create_task_record(
        actor=actor,
        fields={
            "title": f"Prepare IAP Pamphlet — {scheduled.engagement.company}"[:200],
            "description": _description(scheduled),
            "task_type": "REGULAR",
            "priority": "MEDIUM",
            "department": dm,
            "category": category,
            "assigned_to": coordinator,
            "acknowledgment_required": bool(template.acknowledgment_required),
            "verification_required": bool(template.verification_required),
            "template": template,
        },
        audit_extra={"source": "rm_iap_schedule", "scheduled_session": scheduled.pk},
    )
    scheduled.dm_task = task
    scheduled.save(update_fields=["dm_task", "updated_at"])
    Notification.objects.bulk_create(
        [
            Notification(
                recipient=coordinator.user,
                task=task,
                kind=NotificationKind.TASK_GENERATED,
                title=f"{task.reference} assigned to you: {task.title}"[:200],
                body="An RM IAP date was confirmed. Please prepare the pamphlet before the event.",
                dedup_key=f"rmiap-pamphlet:{task.pk}:{coordinator.user_id}",
            )
        ],
        ignore_conflicts=True,
    )
    record(
        action="crm.iap_dm_task_created",
        entity_type="crm_iap",
        entity_id=scheduled.engagement_id,
        actor=actor,
        new={"scheduled": scheduled.pk, "task_id": task.pk, "assigned_to": coordinator.pk},
    )
    return task


def try_ensure_dm_task(*, actor, scheduled: IapScheduledSession) -> bool:
    """Scheduling never fails because Digital Marketing is not configured: the task is retried at
    handover. Returns whether the task exists afterwards."""
    from apps.hr_iap.services import DmNotConfigured

    try:
        with transaction.atomic():  # a failed attempt leaves nothing behind
            ensure_dm_task(actor=actor, scheduled=scheduled)
    except DmNotConfigured as error:
        record(
            action="crm.iap_dm_task_pending",
            entity_type="crm_iap",
            entity_id=scheduled.engagement_id,
            actor=actor,
            new={"scheduled": scheduled.pk},
            extra={"reason": str(error)},
        )
        return False
    return True


def comment_on_dm_task(*, actor, scheduled: IapScheduledSession, text: str) -> None:
    """Best effort (like HR IAP): tell the coordinator about a change on the linked task."""
    if scheduled.dm_task_id is None:
        return
    try:
        from apps.tasks import services as task_services

        with transaction.atomic():
            task_services.add_comment(actor=actor, task=scheduled.dm_task, body=text)
    except Exception:  # noqa: BLE001 - the schedule is the record; the comment is a courtesy
        logger.info("Could not comment on DM task %s", scheduled.dm_task_id)


# --- the R12 result at submission ------------------------------------------------------------


def _r12_reason(session) -> str:
    from .services import iap_filing_hours, iap_min_attendees

    if session.attendee_count < iap_min_attendees():
        return (
            f"{session.attendee_count} attendees is below the minimum of "
            f"{iap_min_attendees()}: no R12 credit."
        )
    return f"Filed later than {iap_filing_hours()} hours after the session day: no R12 credit."


def _r12_points(employee, held_on) -> dict:
    """The R12 line of the live KRA preview (computed by the KRA engine itself; read-only)."""
    try:
        from apps.performance import kra_preview

        body = kra_preview.month_preview(employee, held_on.year, held_on.month)
        line = next((ln for ln in body["lines"] if ln.get("metric_code") == "RM_R12"), None)
        if line is None:
            return {"available": False, "reason": "R12 is not a line of your KRA plan."}
        return {
            "available": line.get("points") is not None,
            "actual": line.get("actual"),
            "weight": line.get("weight"),
            "points": line.get("points"),
            "status": line.get("status"),
            "official": False,
            "month": f"{held_on.year}-{held_on.month:02d}",
            "note": "Provisional: the official score is finalised in the monthly review.",
        }
    except Exception:  # noqa: BLE001 - the credit is the counted session; the preview is display
        logger.exception("R12 preview unavailable for employee %s", employee.pk)
        return {"available": False, "reason": "The live KRA preview is not available."}


# --- submit ----------------------------------------------------------------------------------


@transaction.atomic
def submit_handover(
    *,
    actor,
    scheduled_id: int,
    version: int,
    held_on,
    attendee_count,
    upload,
    notes: str = "",
    confirm_distinct: bool = False,
) -> IapHandover:
    """Attach the attendance sheet and hand the held session over to Digital Marketing; the
    session is filed and its R12 result recorded in the same transaction."""
    from apps.hr_iap.evidence import inspect_attendance_sheet

    from .models import IapEngagement
    from .services import (
        duplicate_iap_session,
        duplicate_session_error,
        iap_session_counts,
        live_iap_sessions_on,
        record_iap_session,
    )

    if upload is None:
        raise FieldValidationError(fields={"file": ["Attach the signed attendance sheet."]})
    checked = inspect_attendance_sheet(upload)
    scheduled = own_scheduled_iap(actor, scheduled_id, lock=True)
    existing = IapHandover.objects.filter(scheduled_session=scheduled).first()
    if existing is not None:  # a retry or a double click: the same handover, nothing new
        return existing
    _guard_iap(scheduled, version)
    if scheduled.starts_at > timezone.now():
        raise CrmStateError(
            "The handover is possible once the session's scheduled start has passed."
        )
    if held_on is None:
        raise FieldValidationError(fields={"held_on": ["Enter the date the session was held."]})
    if held_on < to_ist(scheduled.created_at).date():
        raise FieldValidationError(
            fields={"held_on": ["The session cannot have been held before it was scheduled."]}
        )
    if attendee_count is None or attendee_count < 0:
        raise FieldValidationError(fields={"attendee_count": ["Enter the number of attendees."]})
    IapEngagement.objects.select_for_update().filter(pk=scheduled.engagement_id).first()
    ensure_dm_task(
        actor=actor, scheduled=scheduled
    )  # raises DmNotConfigured: nothing is handed over
    ref = f"{EVIDENCE_PREFIX}{checked.sha256}"
    duplicate = duplicate_iap_session(scheduled.engagement_id, held_on, ref)
    if duplicate is not None:
        raise duplicate_session_error(duplicate)
    same_day = [
        s
        for s in live_iap_sessions_on(scheduled.engagement_id, held_on)
        if not IapScheduledSession.objects.filter(filed_session=s).exists()
    ]
    if same_day and not confirm_distinct:
        raise ConflictError(
            f"Session(s) {', '.join(str(s.pk) for s in same_day)} of this IAP held on "
            f"{held_on.isoformat()} were already filed without a plan. If this was a different "
            f"session (another batch), confirm that and submit.",
            code="iap_same_day_session_filed",
            fields={"same_day_sessions": [str(s.pk) for s in same_day]},
        )
    session = record_iap_session(
        actor=actor,
        iap_id=scheduled.engagement_id,
        held_on=held_on,
        attendee_count=attendee_count,
        attendance_evidence_ref=ref,
        lead_list_evidence_ref=LEAD_LIST_NOT_REQUIRED,
        notes=notes,
    )
    scheduled.status = IapScheduleStatus.FILED
    scheduled.filed_session = session
    scheduled.version += 1
    scheduled.save(update_fields=["status", "filed_session", "version", "updated_at"])
    counts = iap_session_counts(session)
    upload.seek(0)
    handover = IapHandover.objects.create(
        scheduled_session=scheduled,
        session=session,
        file=upload,
        original_filename=checked.original_filename,
        size_bytes=checked.size_bytes,
        sha256=checked.sha256,
        submitted_by=actor,
        r12_counts=counts,
        r12_reason="" if counts else _r12_reason(session),
        r12_snapshot=_r12_points(scheduled.engagement.rm, held_on),
    )
    record(
        action="crm.iap_handover_submitted",
        entity_type="crm_iap",
        entity_id=scheduled.engagement_id,
        actor=actor,
        new={
            "scheduled": scheduled.pk,
            "session": session.pk,
            "handover": handover.pk,
            "sha256": checked.sha256,
            "attendees": attendee_count,
            "r12_counts": counts,
            "r12_reason": handover.r12_reason,
            "task_id": scheduled.dm_task_id,
        },
    )
    record(
        action="crm.iap_r12_credit" if counts else "crm.iap_r12_no_credit",
        entity_type="crm_iap_session",
        entity_id=session.pk,
        actor=actor,
        new={"counts": counts, "reason": handover.r12_reason},
    )
    notify_dm_of_submission(scheduled=scheduled, handover=handover)
    comment_on_dm_task(
        actor=actor,
        scheduled=scheduled,
        text=(
            f"The session was held on {held_on:%d %b %Y} with {attendee_count} attendees. "
            f"The signed attendance sheet was submitted ({checked.original_filename}). "
            "Open this task to download it."
        ),
    )
    return handover


def can_download(user, handover: IapHandover) -> bool:
    """The RM who owns the IAP, the Digital Marketing user once it was handed over (the sheet only
    exists once it was), and Admin / Boss."""
    from apps.hr_iap import access as hr_access

    if not user or not user.is_authenticated or not user.is_active:
        return False
    if hr_access.can_read_all(user) or hr_access.is_dm(user):
        return True
    employee = getattr(user, "employee", None)
    rm = handover.scheduled_session.engagement.rm
    return employee is not None and rm.pk == employee.pk


def notify_dm_of_submission(*, scheduled: IapScheduledSession, handover: IapHandover) -> None:
    """In-app notification to whoever the pamphlet task is assigned to now (the DM coordinator,
    or the person it was reassigned to). One per handover and recipient (dedup key), so a retry
    never notifies twice."""
    from apps.notifications.models import Notification, NotificationKind

    task = scheduled.dm_task
    if task is None or task.assigned_to_id is None:
        return
    recipient = task.assigned_to.user
    Notification.objects.bulk_create(
        [
            Notification(
                recipient=recipient,
                task=task,
                kind=NotificationKind.TASK_GENERATED,
                title=f"IAP attendance sheet submitted: {scheduled.engagement.company}"[:200],
                body=(
                    f"{scheduled.engagement.rm.full_name} submitted the attendance sheet for "
                    f"{task.reference}. Open the task to download it."
                ),
                dedup_key=f"rmiap-sheet:{handover.pk}:{recipient.pk}",
            )
        ],
        ignore_conflicts=True,
    )


def handover_for_task(user, task_id: int) -> IapHandover | None:
    """The handover linked to a pamphlet task, if this user may see it: the task's assignee, a
    Digital Marketing user, or Admin / Boss. None for everyone else (the view answers 404)."""
    from apps.hr_iap import access as hr_access

    row = (
        IapHandover.objects.select_related("scheduled_session__dm_task__assigned_to")
        .filter(scheduled_session__dm_task_id=task_id)
        .first()
    )
    if row is None or not user or not user.is_authenticated or not user.is_active:
        return None
    task = row.scheduled_session.dm_task
    employee = getattr(user, "employee", None)
    assignee = employee is not None and task.assigned_to_id == employee.pk
    if assignee or hr_access.can_read_all(user) or hr_access.is_dm(user):
        return row
    return None


def record_download(user, handover: IapHandover, *, via_task=None) -> None:
    """Audit who opened the private attendance sheet."""
    record(
        action="crm.iap_attendance_sheet_downloaded",
        entity_type="crm_iap_handover",
        entity_id=handover.pk,
        actor=user,
        new={"via_task": via_task},
    )
