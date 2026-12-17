"""Stage clocks of the unified Leads (Insurance, RM first contact, Operations).

ONE catalogue below holds every duration and which clock it runs on, so no module hard-codes its
own hours. WORKING clocks run on the company working calendar (apps.calendars: working days and
window, holidays, Saturday rules, Asia/Kolkata) exactly like the existing 2-working-hour lead
response metric (I04 / R10). WALL clocks (the 24-hour payment / purchase observation windows)
are plain elapsed hours: a client can pay on a Sunday. Moving a stage between the two is a
one-word change here; nothing else in the code depends on it.

The backend row is the only clock: the screen shows seconds_remaining computed from the server's
`now`, so a refresh never resets it. A stage occurrence is never reset or overwritten: a revised
quotation opens cycle 2 beside cycle 1. Overdue is detected by a scheduled job and is a fact on
the row that nothing can erase; the employee's reason is recorded beside it, never instead of it."""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.calendars.services import add_working_seconds
from apps.core.errors import FieldValidationError
from apps.notifications.models import Notification, NotificationKind

from . import access
from .errors import SourcingConflict, SourcingDenied
from .models import (
    EventKind,
    LeadStageSla,
    OverdueLogKind,
    OverdueReviewStatus,
    SlaOverdueReason,
    SlaOverdueReview,
    SlaOverdueReviewLog,
    SlaStage,
    SourcedProspectEvent,
)

HOUR = 3600
WORKING, WALL = "WORKING", "WALL"
WORKDAYS, SAMEDAY = "WORKDAYS", "SAMEDAY"

# stage -> (seconds, clock)
CATALOGUE = {
    SlaStage.INS_FIRST_TOUCH: (2 * HOUR, WORKING),
    SlaStage.INS_QUOTATION: (4 * HOUR, WORKING),
    SlaStage.INS_PAYMENT_LINK: (2 * HOUR, WORKING),
    SlaStage.INS_PAYMENT_CONFIRM: (24 * HOUR, WALL),
    SlaStage.RM_FIRST_CONTACT: (2 * HOUR, WORKING),
    # Dec 2026: Purpose / Product selection. Goal Planning restarts this clock; choosing the product
    # completes it.
    # No duration was specified: it uses the RM first-contact allowance (2 working hours) until the
    # owner sets another.
    SlaStage.RM_PRODUCT_SELECTION: (2 * HOUR, WORKING),
    SlaStage.OPS_DOC_COLLECTION: (3 * HOUR, WORKING),
    SlaStage.OPS_PURCHASE_LINK: (4 * HOUR, WORKING),
    SlaStage.OPS_PURCHASE_OUTCOME: (24 * HOUR, WALL),
    # Loan P4 (7 Dec 2026). WORKDAYS = N working days by the company calendar (never 24N hours);
    # SAMEDAY = the end of the working window of the same working day.
    SlaStage.LOAN_P4_2: (2 * HOUR, WORKING),
    SlaStage.LOAN_P4_3: (2, WORKDAYS),
    SlaStage.LOAN_P4_4: (0, SAMEDAY),
    SlaStage.LOAN_P4_5: (2, WORKDAYS),
    SlaStage.LOAN_P4_6: (0, SAMEDAY),
}


def add_working_days(start, days: int):
    """`days` working days after `start`, same IST time of day, kept inside the working window
    (a start outside the window is first moved to the next opening). Weekends/holidays/special
    days come from the company calendar."""
    from apps.calendars import services as cal
    from apps.core.timeutils import ist_datetime, to_ist

    window = cal.working_window()
    local = to_ist(start)
    day = local.date()
    if not cal.is_working_day(day):
        day = cal.next_working_day(day)
        local = ist_datetime(day, window[0])
    elif local.time() < window[0]:
        local = ist_datetime(day, window[0])
    elif local.time() >= window[1]:
        day = cal.next_working_day(day)
        local = ist_datetime(day, window[0])
    for _ in range(days):
        day = cal.next_working_day(day)
    clock = local.time()
    return ist_datetime(day, min(max(clock, window[0]), window[1]))


def end_of_working_day(start):
    """The close of the working window of the working day `start` falls on (the next working day
    when `start` is on an off day or after closing)."""
    from apps.calendars import services as cal
    from apps.core.timeutils import ist_datetime, to_ist

    window = cal.working_window()
    local = to_ist(start)
    day = local.date()
    if not cal.is_working_day(day) or local.time() >= window[1]:
        day = cal.next_working_day(day)
    return ist_datetime(day, window[1])


def due_for(stage: str, start):
    seconds, clock = CATALOGUE[stage]
    if clock == WALL:
        return start + timedelta(seconds=seconds)
    if clock == WORKDAYS:
        return add_working_days(start, seconds)
    if clock == SAMEDAY:
        return end_of_working_day(start)
    return add_working_seconds(start, seconds)


def start(prospect, stage: str, employee, *, at=None, actor=None) -> LeadStageSla:
    """Open the next occurrence (cycle) of a stage. Caller holds the prospect lock."""
    at = at or timezone.now()
    seconds, clock = CATALOGUE[stage]
    cycle = LeadStageSla.objects.filter(prospect=prospect, stage=stage).count() + 1
    row = LeadStageSla.objects.create(
        prospect=prospect,
        stage=stage,
        cycle=cycle,
        started_at=at,
        due_at=due_for(stage, at),
        seconds=seconds,
        clock=clock,
        employee=employee,
    )
    SourcedProspectEvent.objects.create(
        prospect=prospect,
        kind=EventKind.SLA_STARTED,
        new_status=stage,
        actor=actor,
        note=(
            f"{SlaStage(stage).label} clock started (cycle {cycle}), "
            f"due {row.due_at:%d %b %Y %H:%M} UTC"
        ),
        meta={"sla": row.pk, "stage": stage, "cycle": cycle, "due_at": row.due_at.isoformat()},
    )
    return row


def hold(prospect, employee) -> int:
    """The lead was taken by `employee`: every open clock still waiting in the queue is now held
    by them (once). Clocks already held by someone keep that person."""
    return LeadStageSla.objects.filter(
        prospect=prospect, completed_at__isnull=True, employee__isnull=True
    ).update(employee=employee)


def stop_open_clocks(prospect, actor, reason: str, *, now=None) -> int:
    """The lead was closed as Not Interested: every clock still running stops at once. A stopped
    clock is neither completed nor overdue-flagged any more and is no longer an obligation. Nothing
    is deleted and an overdue fact that already exists stays (the trigger forbids erasing it).
    Caller holds the prospect lock; the reason has already been validated."""
    now = now or timezone.now()
    rows = list(
        LeadStageSla.objects.select_for_update(of=("self",)).filter(
            prospect=prospect, completed_at__isnull=True, stopped_at__isnull=True
        )
    )
    for row in rows:
        row.stopped_at, row.stop_reason, row.stopped_by = now, (reason or "")[:500], actor
        row.save(update_fields=["stopped_at", "stop_reason", "stopped_by"])
        SourcedProspectEvent.objects.create(
            prospect=prospect,
            kind=EventKind.SLA_STOPPED,
            new_status=row.stage,
            actor=actor,
            note=f"{SlaStage(row.stage).label} clock stopped: lead closed as Not Interested",
            meta={
                "sla": row.pk,
                "stage": row.stage,
                "cycle": row.cycle,
                "reason": (reason or "")[:500],
                "was_overdue": row.overdue_at is not None,
                "due_at": row.due_at.isoformat(),
            },
        )
    return len(rows)


def stop_stage(prospect, stage: str, actor, reason: str, *, now=None, why: str = "") -> int:
    """Stop the running occurrence of ONE stage because it no longer applies (e.g. KYC already done
        skips Document
    Collection) or is being restarted. Never completed, never overdue-flagged afterwards, nothing
    deleted; the row,
    its start, due time and any overdue fact stay on record. Caller holds the prospect lock."""
    now = now or timezone.now()
    rows = list(
        LeadStageSla.objects.select_for_update(of=("self",)).filter(
            prospect=prospect, stage=stage, completed_at__isnull=True, stopped_at__isnull=True
        )
    )
    for row in rows:
        row.stopped_at, row.stop_reason, row.stopped_by = now, (reason or "")[:500], actor
        row.save(update_fields=["stopped_at", "stop_reason", "stopped_by"])
        SourcedProspectEvent.objects.create(
            prospect=prospect,
            kind=EventKind.SLA_STOPPED,
            new_status=row.stage,
            actor=actor,
            note=f"{SlaStage(row.stage).label} clock stopped: {why or reason}",
            meta={
                "sla": row.pk,
                "stage": row.stage,
                "cycle": row.cycle,
                "reason": (reason or "")[:500],
                "was_overdue": row.overdue_at is not None,
                "due_at": row.due_at.isoformat(),
            },
        )
    return len(rows)


def restart(prospect, stage: str, employee, *, actor=None, reason: str, at=None) -> LeadStageSla:
    """Restart a stage clock: the running occurrence (if any) is stopped and kept on record, and
        the NEXT cycle
    starts now. Earlier cycles, overdue facts and history are never erased or rewritten."""
    at = at or timezone.now()
    stop_stage(prospect, stage, actor, reason, now=at, why=f"restarted ({reason})")
    return start(prospect, stage, employee, at=at, actor=actor)


def open_clock(prospect, stage: str) -> LeadStageSla | None:
    qs = LeadStageSla.objects.filter(
        prospect=prospect,
        stage=stage,
        completed_at__isnull=True,
        stopped_at__isnull=True,  # a clock stopped by Not Interested is not an active obligation
    ).order_by("-cycle")

    # Workflow actions run inside transaction.atomic(), so preserve row locking there.
    if transaction.get_connection().in_atomic_block:
        qs = qs.select_for_update(of=("self",))

    return qs.first()


def complete(
    prospect, stage: str, by_employee, *, at=None, actor=None, required=False
) -> LeadStageSla | None:
    """Close the open occurrence of a stage. `met` is decided here, from the stored due time;
    a late completion does not clear the overdue fact. required=True raises when none is open."""
    at = at or timezone.now()
    row = open_clock(prospect, stage)
    if row is None:
        if required:
            raise SourcingConflict(f"{SlaStage(stage).label} is not running for this lead.")
        return None
    row.completed_at = at
    row.completed_by = by_employee
    row.met = at <= row.due_at
    if not row.met and row.overdue_at is None:
        row.overdue_at = at  # completed late before the scheduled job saw it: the fact still stands
    row.save(update_fields=["completed_at", "completed_by", "met", "overdue_at"])
    SourcedProspectEvent.objects.create(
        prospect=prospect,
        kind=EventKind.SLA_DONE,
        new_status=stage,
        actor=actor,
        note=f"{SlaStage(stage).label} completed {'on time' if row.met else 'LATE'}",
        meta={
            "sla": row.pk,
            "stage": stage,
            "cycle": row.cycle,
            "met": row.met,
            "overdue_seconds": 0 if row.met else int((at - row.due_at).total_seconds()),
        },
    )
    return row


def responsible(row: LeadStageSla):
    """Who answers for the stage NOW: the person who finished it, else the lead's current
    processor (so a reassignment moves the accountability of an open clock without rewriting who
    held it when it started), else the person who held it, else nobody (queue)."""
    if row.completed_at and row.completed_by_id:
        return row.completed_by
    if row.stage == SlaStage.LOAN_P4_5:  # the RM's own stage: the Loan Manager never answers for it
        case = getattr(row.prospect, "loan_case", None)
        return case.referring_rm if case is not None and case.referring_rm_id else row.employee
    return row.prospect.processing_employee or row.employee


def _review_of(row: LeadStageSla):
    try:
        rv = row.review
    except SlaOverdueReview.DoesNotExist:
        return None
    return {
        "id": rv.pk,
        "status": rv.status,
        "reviewed_at": rv.reviewed_at,
        "admin_comment": rv.admin_comment,
    }


def describe(row: LeadStageSla, now=None) -> dict:
    """What the screen shows. All numbers come from stored timestamps and the server's `now`."""
    now = now or timezone.now()
    end = row.completed_at or now
    late = max(0, int((end - row.due_at).total_seconds()))
    if row.completed_at:
        state = "DONE_LATE" if not row.met else "DONE"
    elif row.stopped_at:
        state = "STOPPED_OVERDUE" if row.overdue_at is not None else "STOPPED"
    elif row.overdue_at is not None or now > row.due_at:
        state = "OVERDUE"
    else:
        state = "RUNNING"
    reason = getattr(row, "reason", None) if hasattr(row, "reason") else None
    try:
        reason = row.reason
    except SlaOverdueReason.DoesNotExist:
        reason = None
    return {
        "id": row.pk,
        "stage": row.stage,
        "label": SlaStage(row.stage).label,
        "cycle": row.cycle,
        "started_at": row.started_at,
        "due_at": row.due_at,
        "completed_at": row.completed_at,
        "clock": row.clock,
        "hours": (row.seconds // HOUR) if row.clock in (WORKING, WALL) else None,
        "working_days": row.seconds if row.clock == WORKDAYS else None,
        "state": state,
        "seconds_remaining": max(0, int((row.due_at - now).total_seconds()))
        if not row.completed_at
        else 0,
        "overdue_seconds": late,
        "server_now": now,
        "employee": (
            {"id": row.employee_id, "full_name": row.employee.full_name}
            if row.employee_id
            else None
        ),
        "responsible": (lambda e: {"id": e.pk, "full_name": e.full_name} if e else None)(
            responsible(row)
        ),
        "completed_by": row.completed_by.full_name if row.completed_by_id else None,
        "overdue_flagged_at": row.overdue_at,
        "reason": (
            {"text": reason.reason, "submitted_at": reason.submitted_at} if reason else None
        ),
        "reason_required": state in ("OVERDUE", "DONE_LATE", "STOPPED_OVERDUE") and reason is None,
        "stopped_at": row.stopped_at,
        "stop_reason": row.stop_reason,
        "review": _review_of(row),
    }


def slas_of(prospect, now=None) -> list[dict]:
    now = now or timezone.now()
    rows = prospect.slas.select_related("employee", "completed_by").order_by("id")
    return [describe(r, now) for r in rows]


# --- overdue detection (scheduled; idempotent) -------------------------------------------------


def _managers_of(prospect):
    """Users to tell: Admins, and the manager of the department that owns the stage."""
    from django.contrib.auth import get_user_model

    from apps.accounts import roles

    User = get_user_model()
    users = list(User.objects.filter(groups__name=roles.ADMIN, is_active=True))
    return users


def flag_overdue(now=None) -> dict:
    """Mark every open stage clock past its due time (once), record the event and tell the
    responsible employee (reason needed) and Admin. Safe to run any number of times."""
    now = now or timezone.now()
    flagged = 0
    rows = LeadStageSla.objects.filter(
        completed_at__isnull=True, overdue_at__isnull=True, stopped_at__isnull=True, due_at__lt=now
    )
    for pk in list(rows.values_list("pk", flat=True)[:500]):
        with transaction.atomic():
            row = (
                LeadStageSla.objects.select_for_update(of=("self",))
                .select_related("prospect__processing_employee__user", "employee__user")
                .get(pk=pk)
            )
            if row.completed_at or row.overdue_at or row.stopped_at:
                continue
            row.overdue_at = now
            row.save(update_fields=["overdue_at"])
            p = row.prospect
            SourcedProspectEvent.objects.create(
                prospect=p,
                kind=EventKind.SLA_OVERDUE,
                new_status=row.stage,
                actor=None,
                note=(
                    f"{SlaStage(row.stage).label} is overdue "
                    f"(was due {row.due_at:%d %b %Y %H:%M} UTC)"
                ),
                meta={
                    "sla": row.pk,
                    "stage": row.stage,
                    "cycle": row.cycle,
                    "due_at": row.due_at.isoformat(),
                },
            )
            holder = responsible(row)
            who = holder.user if holder and holder.user_id else None
            notes = []
            if who and who.is_active:
                notes.append(
                    Notification(
                        recipient=who,
                        kind=NotificationKind.OVERDUE_REASON,
                        title=f"Overdue: {SlaStage(row.stage).label} for {p.lead_no}",
                        body=f"{p.name}: the {SlaStage(row.stage).label} deadline has passed. "
                        "Submit your reason on the lead.",
                        dedup_key=f"lead-sla:{row.pk}:owner",
                    )
                )
            for u in _managers_of(p):
                notes.append(
                    Notification(
                        recipient=u,
                        kind=NotificationKind.SLA_OVERDUE,
                        title=f"Lead overdue: {SlaStage(row.stage).label} ({p.lead_no})",
                        body=(
                            f"{holder.full_name if holder else 'The queue'} missed "
                            f"{SlaStage(row.stage).label} for {p.name}."
                        ),
                        dedup_key=f"lead-sla:{row.pk}:admin:{u.pk}",
                    )
                )
            Notification.objects.bulk_create(notes, ignore_conflicts=True)
            flagged += 1
    return {"flagged": flagged}


# --- the overdue reason ------------------------------------------------------------------------


@transaction.atomic
def submit_overdue_reason(*, actor, sla_id: int, reason: str, now=None) -> SlaOverdueReason:
    """The employee who held the stage (or Admin on their behalf) says why it was late. One
    reason per occurrence, never edited. It does not clear the overdue fact or any KPI effect;
    only an audited Admin review can."""
    row = (
        LeadStageSla.objects.select_for_update(of=("self",))
        .select_related("prospect", "employee")
        .filter(pk=sla_id)
        .first()
    )
    if row is None:
        raise SourcingDenied()
    from . import services

    services.get_visible(actor, row.prospect_id)  # 404 for anyone who cannot see the lead
    emp = access.employee_of(actor)
    holder = emp and (emp.pk == row.employee_id or emp.pk == row.prospect.processing_employee_id)
    if not (access.is_admin(actor) or holder):
        raise SourcingDenied()
    late = row.completed_at and row.completed_at > row.due_at
    if row.stopped_at and row.overdue_at is None:
        overdue = False  # stopped by Not Interested before it was ever late: nothing to explain
    else:
        overdue = (not row.completed_at) and (
            row.overdue_at is not None or (now or timezone.now()) > row.due_at
        )
    if not (late or overdue):
        raise SourcingConflict("This stage is not overdue, so it needs no reason.")
    text = (reason or "").strip()
    if len(text) < 5:
        raise FieldValidationError(fields={"reason": ["Explain why the deadline was missed."]})
    if SlaOverdueReason.objects.filter(sla=row).exists():
        raise SourcingConflict("A reason has already been submitted for this stage.")
    obj = SlaOverdueReason.objects.create(sla=row, reason=text[:2000], submitted_by=actor)
    review, made = SlaOverdueReview.objects.get_or_create(
        sla=row
    )  # one review per overdue event, ever
    if made:
        SlaOverdueReviewLog.objects.create(
            review=review,
            kind=OverdueLogKind.SUBMITTED,
            status_after=OverdueReviewStatus.PENDING,
            comment=text[:2000],
            actor=actor,
        )
    SourcedProspectEvent.objects.create(
        prospect=row.prospect,
        kind=EventKind.OVERDUE_REASON,
        new_status=row.stage,
        actor=actor,
        note=text[:500],
        meta={"sla": row.pk, "stage": row.stage, "cycle": row.cycle},
    )
    record(
        actor=actor,
        action="sourcing.overdue_reason",
        entity_type="sourcing_prospect",
        entity_id=row.prospect_id,
        new={"sla": row.pk, "stage": row.stage, "reason": text[:500]},
    )
    from django.contrib.auth import get_user_model

    from apps.accounts import roles

    admins = get_user_model().objects.filter(groups__name=roles.ADMIN, is_active=True)
    Notification.objects.bulk_create(
        [
            Notification(
                recipient=u,
                kind=NotificationKind.OVERDUE_REVIEW,
                title=f"Overdue reason submitted ({row.prospect.lead_no})",
                body=(
                    f"{(row.employee or row.prospect.processing_employee).full_name}: {text[:200]}"
                ),
                dedup_key=f"lead-sla-reason:{row.pk}:{u.pk}",
            )
            for u in admins
        ],
        ignore_conflicts=True,
    )
    return obj


def overdue_report(user, *, only_without_reason=False) -> list[dict]:
    """Admin / manager view of missed stages (all occurrences flagged late), newest first."""
    if not access.is_admin(user):
        raise SourcingDenied()
    qs = (
        LeadStageSla.objects.filter(overdue_at__isnull=False)
        .select_related("prospect", "employee", "completed_by")
        .order_by("-overdue_at")[:500]
    )
    out = []
    for r in qs:
        d = describe(r)
        if only_without_reason and d["reason"]:
            continue
        d.update(
            lead_id=r.prospect_id,
            lead_no=r.prospect.lead_no,
            lead_name=r.prospect.name,
            product=r.prospect.product,
            review_status=(
                d["review"]["status"]
                if d.get("review")
                else ("NO_REASON" if not d["reason"] else "PENDING_REVIEW")
            ),
        )
        out.append(d)
    return out


# --- Admin review of the overdue reasons (Dec 2026) --------------------------------------------
# Accountability only: a decision here never touches the stage clock, the overdue fact, the
# completion time or any KPI. Every step is appended to SlaOverdueReviewLog and audited.

DECISIONS = {
    "ACCEPT": (OverdueReviewStatus.ACCEPTED, OverdueLogKind.ACCEPTED, False),
    "REJECT": (OverdueReviewStatus.REJECTED, OverdueLogKind.REJECTED, True),
    "REQUEST_CLARIFICATION": (
        OverdueReviewStatus.CLARIFICATION,
        OverdueLogKind.CLARIFICATION,
        True,
    ),
}


def _review_row(sla_id: int) -> SlaOverdueReview:
    rv = (
        SlaOverdueReview.objects.select_for_update(of=("self",))
        .select_related("sla__prospect", "sla__employee", "sla__reason")
        .filter(sla_id=sla_id)
        .first()
    )
    if rv is None:
        raise SourcingConflict("No overdue reason has been submitted for this stage yet.")
    return rv


@transaction.atomic
def review_overdue_reason(
    *, actor, sla_id: int, decision: str, comment: str = ""
) -> SlaOverdueReview:
    """Admin accepts the explanation, rejects it, or asks for clarification. A rejection and a
    clarification request need a comment. An accepted review is final."""
    if not access.is_admin(actor):
        raise SourcingDenied()
    if decision not in DECISIONS:
        raise FieldValidationError(
            fields={"decision": ["Choose ACCEPT, REJECT or REQUEST_CLARIFICATION."]}
        )
    status, kind, needs_comment = DECISIONS[decision]
    text = (comment or "").strip()
    if needs_comment and len(text) < 3:
        raise FieldValidationError(
            fields={"comment": ["Tell the employee what is wrong or what is needed."]}
        )
    rv = _review_row(sla_id)
    if rv.status == OverdueReviewStatus.ACCEPTED:
        raise SourcingConflict("This explanation was already accepted.")
    if rv.status != OverdueReviewStatus.PENDING:
        raise SourcingConflict("Waiting for the employee's response before the next decision.")
    now = timezone.now()
    old = rv.status
    rv.status, rv.reviewed_by, rv.reviewed_at, rv.admin_comment = status, actor, now, text[:2000]
    rv.save(update_fields=["status", "reviewed_by", "reviewed_at", "admin_comment"])
    SlaOverdueReviewLog.objects.create(
        review=rv, kind=kind, status_after=status, comment=text[:2000], actor=actor
    )
    sla = rv.sla
    SourcedProspectEvent.objects.create(
        prospect=sla.prospect,
        kind=EventKind.OVERDUE_REVIEW,
        new_status=sla.stage,
        actor=actor,
        note=f"Overdue reason {status.lower().replace('_', ' ')}: {text[:200]}",
        meta={"sla": sla.pk, "decision": decision, "due_at": sla.due_at.isoformat()},
    )
    record(
        actor=actor,
        action="sourcing.overdue_review",
        entity_type="sourcing_prospect",
        entity_id=sla.prospect_id,
        old={"status": old},
        new={
            "sla": sla.pk,
            "status": status,
            "comment": text[:500],
            "original_deadline": sla.due_at.isoformat(),
            "completed_at": sla.completed_at.isoformat() if sla.completed_at else None,
        },
    )
    if status != OverdueReviewStatus.ACCEPTED:
        holder = responsible(sla)
        if holder and holder.user_id and holder.user.is_active:
            Notification.objects.get_or_create(
                recipient=holder.user,
                dedup_key=f"lead-sla-review:{rv.pk}:{rv.log.count()}",
                defaults=dict(
                    kind=NotificationKind.OVERDUE_REASON,
                    title=f"Admin needs more on your overdue reason ({sla.prospect.lead_no})",
                    body=text[:300],
                ),
            )
    return rv


@transaction.atomic
def respond_to_review(*, actor, sla_id: int, response: str) -> SlaOverdueReview:
    """The employee answers a rejection or clarification request; the case goes back to Pending
    Review."""
    rv = _review_row(sla_id)
    sla = rv.sla
    from . import services

    services.get_visible(actor, sla.prospect_id)
    emp = access.employee_of(actor)
    holder = emp and (
        emp.pk == sla.employee_id
        or emp.pk == sla.prospect.processing_employee_id
        or (sla.completed_by_id and emp.pk == sla.completed_by_id)
    )
    if not (access.is_admin(actor) or holder):
        raise SourcingDenied()
    if rv.status not in (OverdueReviewStatus.REJECTED, OverdueReviewStatus.CLARIFICATION):
        raise SourcingConflict("Nothing is waiting for your response on this stage.")
    text = (response or "").strip()
    if len(text) < 5:
        raise FieldValidationError(fields={"response": ["Write your clarification."]})
    rv.status = OverdueReviewStatus.PENDING
    rv.save(update_fields=["status"])
    SlaOverdueReviewLog.objects.create(
        review=rv,
        kind=OverdueLogKind.EMPLOYEE_RESPONSE,
        status_after=rv.status,
        comment=text[:2000],
        actor=actor,
    )
    record(
        actor=actor,
        action="sourcing.overdue_review_response",
        entity_type="sourcing_prospect",
        entity_id=sla.prospect_id,
        new={"sla": sla.pk, "response": text[:500]},
    )
    return rv


def review_case(user, sla_id: int) -> dict:
    """One case for the Admin: lead, employee, source, department, deadline, overdue duration,
    explanation, review status, comments and the full trail."""
    if not access.is_admin(user):
        raise SourcingDenied()
    sla = (
        LeadStageSla.objects.select_related(
            "prospect__processing_department",
            "prospect__source_employee",
            "employee",
            "completed_by",
        )
        .filter(pk=sla_id)
        .first()
    )
    if (
        sla is None
        or sla.overdue_at is None
        and not (sla.completed_at and sla.completed_at > sla.due_at)
    ):
        raise SourcingDenied()
    d = describe(sla)
    p = sla.prospect
    rv = SlaOverdueReview.objects.filter(sla=sla).first()
    trail = [
        {
            "kind": e.kind,
            "status_after": e.status_after,
            "comment": e.comment,
            "by": e.actor.get_username(),
            "at": e.created_at,
        }
        for e in (rv.log.select_related("actor") if rv else [])
    ]
    d.update(
        lead_id=p.pk,
        lead_no=p.lead_no,
        lead_name=p.name,
        product=p.product,
        source=p.source_employee.full_name if p.source_employee_id else "Admin-created",
        department=p.processing_department.name if p.processing_department_id else "",
        assigned_employee=(d["responsible"] or {}).get("full_name"),
        review_status=rv.status if rv else "NO_REASON",
        reviewed_by=rv.reviewed_by.get_username() if rv and rv.reviewed_by_id else None,
        reviewed_at=rv.reviewed_at if rv else None,
        admin_comment=rv.admin_comment if rv else "",
        trail=trail,
    )
    return d
