"""HR Hiring services: every write lives here, each in one transaction with the requirement row
    locked,
and every rule is enforced here again whatever the API or UI did.

SLA: ONE end-to-end clock per requirement. due = Admin initiation (server time) + 7 working days by
the company calendar (apps.calendars via apps.sourcing.sla_services.add_working_days, the same
function the Loan P4 working-day stages use). An approved hold pauses the clock; ending it adds the
working time held to due_at, original_due_at never changes."""

from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.accounts import roles
from apps.audit.services import record
from apps.calendars import services as cal
from apps.core.errors import FieldValidationError
from apps.core.timeutils import to_ist
from apps.notifications.models import Notification, NotificationKind
from apps.org.models import Department, Employee
from apps.sourcing.sla_services import add_working_days
from apps.tasks.attachments import inspect_upload

from . import access
from .errors import HiringConflict, HiringNotAllowed, HiringNotFound
from .models import (
    H10_TOTAL,
    SLA_WORKING_DAYS,
    STAGE_ORDER,
    Closure,
    Event,
    Evidence,
    Hold,
    HoldStatus,
    MatrixVersion,
    OverdueReason,
    OverdueReview,
    OverdueReviewLog,
    Requirement,
    RequirementStatus,
    ReviewLogKind,
    ReviewStatus,
    Stage,
    StageRecord,
)

User = get_user_model()
MIN_TEXT = 5
MAX_TEXT = 2000
THREE = Decimal("0.001")


# --- helpers -------------------------------------------------------------------------------------


def _text(value, field, minimum=MIN_TEXT, required=True) -> str:
    text = (value or "").strip()
    if required and len(text) < minimum:
        raise FieldValidationError(fields={field: [f"Enter at least {minimum} characters."]})
    return text[:MAX_TEXT]


def _event(req, kind, actor, **detail):
    return Event.objects.create(requirement=req, kind=kind, actor=actor, detail=detail)


def _audit(action, req, actor, **new):
    record(
        actor=actor, action=action, entity_type="hr_hiring_requirement", entity_id=req.pk, new=new
    )


def _notify(users, req, kind, title, body, tag):
    Notification.objects.bulk_create(
        [
            Notification(
                recipient=u,
                kind=kind,
                title=title[:200],
                body=body,
                dedup_key=f"hr-hiring:{req.pk}:{tag}:{u.pk}",
            )
            for u in users
            if u is not None and u.is_active
        ],
        ignore_conflicts=True,
    )


def _admins():
    return list(
        User.objects.filter(groups__name=roles.ADMIN, is_active=True)
        .exclude(groups__name=roles.BOSS)
        .distinct()
    )


def _locked(req_id) -> Requirement:
    req = (
        Requirement.objects.select_for_update(of=("self",))
        .select_related("hr_owner", "matrix", "department")
        .filter(pk=req_id)
        .first()
    )
    if req is None:
        raise HiringNotFound()
    return req


def _my_employee(actor) -> Employee:
    emp = access.employee_of(actor)
    if emp is None:
        raise HiringNotAllowed()
    return emp


def _owner_only(actor, req) -> Employee:
    """HR works only the requirement assigned to them."""
    if not access.is_hr(actor):
        raise HiringNotAllowed()
    emp = _my_employee(actor)
    if emp.pk != req.hr_owner_id:
        raise HiringNotAllowed()
    return emp


def open_hold(req):
    return req.holds.filter(status=HoldStatus.APPROVED).first()


def stages_done(req) -> dict:
    return {s.stage: s for s in req.stages.select_related("completed_by")}


def next_stage(req):
    done = stages_done(req)
    return next((s for s in STAGE_ORDER if s not in done), None)


def _require_active(req, *, allow_held=False):
    if req.status != RequirementStatus.ACTIVE:
        raise HiringConflict("This requirement is no longer in progress.")
    if not allow_held and open_hold(req) is not None:
        raise HiringConflict("The SLA is on hold. Work resumes when the Admin ends the hold.")


# --- H10 matrix ---------------------------------------------------------------------------------


def current_matrix(on_date=None) -> MatrixVersion:
    day = on_date or to_ist(timezone.now()).date()
    row = (
        MatrixVersion.objects.filter(effective_from__lte=day)
        .order_by("-effective_from", "-version")
        .first()
    )
    if row is None:
        raise HiringConflict("No H10 matrix version is in force yet.")
    return row


def _weight(value, field) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise FieldValidationError(fields={field: ["Enter a number."]}) from None
    if not d.is_finite():
        raise FieldValidationError(fields={field: ["Enter a number."]})
    if d < 0:
        raise FieldValidationError(fields={field: ["A weight cannot be negative."]})
    if d != d.quantize(THREE):
        raise FieldValidationError(fields={field: ["Use at most three decimals."]})
    return d.quantize(THREE)


@transaction.atomic
def create_matrix_version(*, actor, jd, interview, close, effective_from, note="") -> MatrixVersion:
    """A NEW version (never an edit): weights total exactly 0.75, effective today or later, so no
    requirement already initiated can be affected."""
    if not access.is_admin_writer(actor):
        raise HiringNotAllowed()
    w = {
        "jd_weight": _weight(jd, "jd_weight"),
        "interview_weight": _weight(interview, "interview_weight"),
        "close_weight": _weight(close, "close_weight"),
    }
    if sum(w.values()) != H10_TOTAL:
        raise FieldValidationError(
            fields={"total": [f"The three weights must total exactly {H10_TOTAL}."]}
        )
    if not hasattr(effective_from, "year"):
        raise FieldValidationError(fields={"effective_from": ["Choose a date."]})
    if effective_from < to_ist(timezone.now()).date():
        raise FieldValidationError(
            fields={"effective_from": ["The effective date cannot be in the past."]}
        )
    last = MatrixVersion.objects.select_for_update().aggregate(m=Max("version"))["m"] or 0
    row = MatrixVersion.objects.create(
        version=last + 1,
        effective_from=effective_from,
        note=(note or "")[:300],
        created_by=actor,
        **w,
    )
    record(
        actor=actor,
        action="hr_hiring.matrix_created",
        entity_type="hr_hiring_matrix",
        entity_id=row.pk,
        new={
            "version": row.version,
            "effective_from": str(effective_from),
            **{k: str(v) for k, v in w.items()},
        },
    )
    return row


# --- requirement lifecycle ----------------------------------------------------------------------


def _hr_employee(emp_id) -> Employee:
    emp = (
        Employee.objects.select_related("department", "user")
        .filter(pk=emp_id, is_active=True)
        .first()
    )
    if emp is None or emp.department.code != "HR" or emp.user is None or not emp.user.is_active:
        raise FieldValidationError(
            fields={"hr_owner": ["Choose an active HR employee with a login."]}
        )
    user = emp.user
    if (
        not user.groups.filter(name=roles.HR).exists()
        or user.groups.filter(name=roles.BOSS).exists()
    ):
        raise FieldValidationError(
            fields={"hr_owner": ["Choose an active HR employee with a login."]}
        )
    return emp


@transaction.atomic
def create_requirement(
    *, actor, title, department_id, vacancies, jd_details, hr_owner_id
) -> Requirement:
    if not access.is_admin_writer(actor):
        raise HiringNotAllowed()
    title = _text(title, "title", 3)
    dept = Department.objects.filter(pk=department_id).first()
    if dept is None:
        raise FieldValidationError(fields={"department": ["Choose a department."]})
    try:
        vacancies = int(vacancies)
    except (TypeError, ValueError):
        vacancies = 0
    if not 1 <= vacancies <= 500:
        raise FieldValidationError(
            fields={"vacancies": ["Enter the number of vacancies (1 or more)."]}
        )
    owner = _hr_employee(hr_owner_id)
    now = timezone.now()  # server time: a client timestamp is never accepted
    local = to_ist(now)
    matrix = current_matrix(local.date())
    due = add_working_days(now, SLA_WORKING_DAYS)
    req = Requirement.objects.create(
        title=title,
        department=dept,
        vacancies=vacancies,
        jd_details=(jd_details or "").strip()[:MAX_TEXT],
        hr_owner=owner,
        initiated_by=actor,
        initiated_at=now,
        period_year=local.year,
        period_month=local.month,
        matrix=matrix,
        sla_working_days=SLA_WORKING_DAYS,
        original_due_at=due,
        due_at=due,
    )
    _event(
        req,
        "INITIATED",
        actor,
        hr_owner=owner.pk,
        matrix_version=matrix.version,
        due_at=due.isoformat(),
    )
    _audit(
        "hr_hiring.initiated",
        req,
        actor,
        title=title,
        vacancies=vacancies,
        hr_owner=owner.pk,
        due_at=due.isoformat(),
    )
    _notify(
        [owner.user],
        req,
        NotificationKind.TASK_GENERATED,
        f"New hiring requirement {req.ref}",
        f"{title} ({vacancies} vacancy). Due {to_ist(due):%d %b %Y}.",
        "assigned",
    )
    return req


@transaction.atomic
def reassign(*, actor, req_id, hr_owner_id, reason) -> Requirement:
    if not access.is_admin_writer(actor):
        raise HiringNotAllowed()
    req = _locked(req_id)
    _require_active(req, allow_held=True)
    new_owner = _hr_employee(hr_owner_id)
    why = _text(reason, "reason")
    if new_owner.pk == req.hr_owner_id:
        raise HiringConflict("That employee already owns this requirement.")
    old = req.hr_owner_id
    req.hr_owner = new_owner
    req.version += 1
    req.save(update_fields=["hr_owner", "version", "updated_at"])
    _event(req, "REASSIGNED", actor, old=old, new=new_owner.pk, reason=why)
    _audit("hr_hiring.reassigned", req, actor, old=old, new=new_owner.pk, reason=why)
    _notify(
        [new_owner.user],
        req,
        NotificationKind.TASK_GENERATED,
        f"Hiring requirement {req.ref} assigned to you",
        req.title,
        f"re{req.version}",
    )
    return req


@transaction.atomic
def cancel(*, actor, req_id, reason) -> Requirement:
    if not access.is_admin_writer(actor):
        raise HiringNotAllowed()
    req = _locked(req_id)
    if req.status != RequirementStatus.ACTIVE:
        raise HiringConflict("Only a requirement in progress can be cancelled.")
    why = _text(reason, "reason")
    now = timezone.now()
    hold = req.holds.filter(status__in=[HoldStatus.REQUESTED, HoldStatus.APPROVED]).first()
    if hold is not None:  # close the open hold row so history stays complete
        if hold.status == HoldStatus.APPROVED:
            hold.hold_end, hold.ended_by = now, actor
            hold.extended_by_seconds = 0
        hold.status = (
            HoldStatus.ENDED if hold.status == HoldStatus.APPROVED else HoldStatus.REJECTED
        )
        if hold.decided_at is None:
            hold.decided_at, hold.decided_by, hold.decision_reason = (
                now,
                actor,
                "Requirement cancelled",
            )
        hold.save()
    req.status, req.cancelled_at, req.cancelled_by, req.cancel_reason = (
        RequirementStatus.CANCELLED,
        now,
        actor,
        why[:500],
    )
    req.version += 1
    req.save(
        update_fields=[
            "status",
            "cancelled_at",
            "cancelled_by",
            "cancel_reason",
            "version",
            "updated_at",
        ]
    )
    _event(req, "CANCELLED", actor, reason=why)
    _audit("hr_hiring.cancelled", req, actor, reason=why)
    _notify(
        [req.hr_owner.user],
        req,
        NotificationKind.TASK_GENERATED,
        f"Hiring requirement {req.ref} cancelled",
        why[:200],
        "cancelled",
    )
    return req


# --- stages and evidence ------------------------------------------------------------------------


@transaction.atomic
def upload_evidence(*, actor, req_id, upload) -> Evidence:
    """Evidence always belongs to the stage currently in progress (the next one not yet
    completed)."""
    req = _locked(req_id)
    emp = _owner_only(actor, req)
    _require_active(req)
    stage = next_stage(req)
    if stage is None:
        raise HiringConflict("Every stage is already complete.")
    checked = inspect_upload(upload)
    dup = Evidence.objects.filter(requirement=req, stage=stage, sha256=checked.sha256).first()
    if dup is not None:
        return dup
    row = Evidence.objects.create(
        requirement=req,
        stage=stage,
        file=upload,
        original_filename=checked.original_filename,
        size_bytes=checked.size_bytes,
        sha256=checked.sha256,
        uploaded_by=emp,
    )
    _event(
        req, "EVIDENCE_FILED", actor, stage=stage, filename=row.original_filename, sha256=row.sha256
    )
    _audit("hr_hiring.evidence_filed", req, actor, stage=stage, sha256=row.sha256)
    return row


def _credit(req, stage, emp, now, note) -> StageRecord:
    rec = StageRecord.objects.create(
        requirement=req,
        stage=stage,
        completed_at=now,
        completed_by=emp,
        note=note,
        credit=req.matrix.weight_of(stage),
    )
    _event(
        req, "STAGE_COMPLETED", emp.user, stage=stage, completed_by=emp.pk, credit=str(rec.credit)
    )
    _audit("hr_hiring.stage_completed", req, emp.user, stage=stage, credit=str(rec.credit))
    return rec


@transaction.atomic
def complete_stage(*, actor, req_id, stage, note="") -> Requirement:
    """Prepare JD and Conduct Interview. Close Position goes through close_positions()."""
    req = _locked(req_id)
    emp = _owner_only(actor, req)
    _require_active(req)
    if stage not in (Stage.JD, Stage.INTERVIEW):
        raise FieldValidationError(fields={"stage": ["Choose Prepare JD or Conduct Interview."]})
    expected = next_stage(req)
    if expected != stage:
        raise HiringConflict(
            "Complete the stages in order: Prepare JD, Conduct Interview, Close Position."
        )
    if not Evidence.objects.filter(requirement=req, stage=stage).exists():
        raise HiringConflict(
            "Upload the evidence for this stage before completing "
            "it. A status change alone earns nothing."
        )
    _credit(req, stage, emp, timezone.now(), (note or "").strip()[:MAX_TEXT])
    req.version += 1
    req.save(update_fields=["version", "updated_at"])
    return req


@transaction.atomic
def record_progress(*, actor, req_id, note) -> Requirement:
    req = _locked(req_id)
    _owner_only(actor, req)
    _require_active(req)
    if next_stage(req) != Stage.INTERVIEW:
        raise HiringConflict(
            "Interview progress is recorded while the interview stage is in progress."
        )
    _event(req, "INTERVIEW_PROGRESS", actor, note=_text(note, "note"))
    return req


@transaction.atomic
def close_positions(*, actor, req_id, count, note="") -> Requirement:
    req = _locked(req_id)
    emp = _owner_only(actor, req)
    _require_active(req)
    if next_stage(req) != Stage.CLOSE:
        raise HiringConflict("Complete Prepare JD and Conduct Interview before closing positions.")
    if not Evidence.objects.filter(requirement=req, stage=Stage.CLOSE).exists():
        raise HiringConflict("Upload the closure evidence (for example the signed offer) first.")
    closed = sum(c.count for c in req.closures.all())
    try:
        count = int(count)
    except (TypeError, ValueError):
        count = 0
    if not 1 <= count <= req.vacancies - closed:
        raise FieldValidationError(
            fields={"count": [f"Enter 1 to {req.vacancies - closed} positions."]}
        )
    now = timezone.now()
    Closure.objects.create(
        requirement=req,
        count=count,
        note=(note or "").strip()[:MAX_TEXT],
        recorded_by=emp,
        recorded_at=now,
    )
    _event(
        req, "POSITIONS_CLOSED", actor, count=count, total=closed + count, vacancies=req.vacancies
    )
    if closed + count == req.vacancies:
        _credit(req, Stage.CLOSE, emp, now, (note or "").strip()[:MAX_TEXT])
        req.status, req.completed_at = RequirementStatus.COMPLETED, now
        if now > req.due_at and req.overdue_at is None:
            req.overdue_at = now  # finished late: a reason is required, as for any late stage
        _event(req, "COMPLETED", actor, late=now > req.due_at)
    req.version += 1
    req.save(update_fields=["status", "completed_at", "overdue_at", "version", "updated_at"])
    return req


# --- SLA hold ------------------------------------------------------------------------------------


@transaction.atomic
def request_hold(*, actor, req_id, reason) -> Hold:
    req = _locked(req_id)
    emp = _owner_only(actor, req)
    _require_active(req)
    if req.overdue_at is not None or timezone.now() > req.due_at:
        raise HiringConflict(
            "The deadline has passed. Submit the overdue reason instead of a hold."
        )
    if req.holds.filter(status__in=[HoldStatus.REQUESTED, HoldStatus.APPROVED]).exists():
        raise HiringConflict("A hold is already requested or active for this requirement.")
    hold = Hold.objects.create(
        requirement=req,
        requested_by=emp,
        requested_by_user=actor,
        request_reason=_text(reason, "reason"),
        requested_at=timezone.now(),
    )
    _event(req, "HOLD_REQUESTED", actor, hold=hold.pk, reason=hold.request_reason)
    _audit("hr_hiring.hold_requested", req, actor, hold=hold.pk)
    _notify(
        _admins(),
        req,
        NotificationKind.OVERDUE_REVIEW,
        f"SLA hold requested ({req.ref})",
        hold.request_reason[:200],
        f"hold{hold.pk}",
    )
    return hold


def _hold_locked(hold_id) -> Hold:
    hold = (
        Hold.objects.select_for_update(of=("self",))
        .select_related("requirement")
        .filter(pk=hold_id)
        .first()
    )
    if hold is None:
        raise HiringNotFound()
    return hold


@transaction.atomic
def decide_hold(*, actor, hold_id, decision, reason="") -> Hold:
    if not access.is_admin_writer(actor):
        raise HiringNotAllowed()
    hold = _hold_locked(hold_id)
    req = _locked(hold.requirement_id)
    if decision not in ("APPROVE", "REJECT"):
        raise FieldValidationError(fields={"decision": ["Choose APPROVE or REJECT."]})
    if hold.requested_by_user_id == actor.pk:
        raise HiringNotAllowed("You cannot decide your own request.")
    if hold.status != HoldStatus.REQUESTED:
        raise HiringConflict(
            "This hold request was already decided."
        )  # duplicate approval prevented
    _require_active(req, allow_held=True)
    why = (reason or "").strip()
    if decision == "REJECT" and len(why) < 3:
        raise FieldValidationError(fields={"reason": ["Tell HR why the hold was rejected."]})
    now = timezone.now()
    hold.decided_by, hold.decided_at, hold.decision_reason = actor, now, why[:MAX_TEXT]
    if decision == "APPROVE":
        hold.status, hold.hold_start = HoldStatus.APPROVED, now
    else:
        hold.status = HoldStatus.REJECTED
    hold.save()
    _event(
        req,
        "HOLD_APPROVED" if decision == "APPROVE" else "HOLD_REJECTED",
        actor,
        hold=hold.pk,
        reason=why,
    )
    _audit("hr_hiring.hold_decided", req, actor, hold=hold.pk, decision=decision)
    _notify(
        [req.hr_owner.user],
        req,
        NotificationKind.OVERDUE_REVIEW,
        f"SLA hold {'approved' if decision == 'APPROVE' else 'rejected'} ({req.ref})",
        why[:200] or "Approved",
        f"holddec{hold.pk}",
    )
    return hold


@transaction.atomic
def end_hold(*, actor, hold_id) -> Hold:
    """Admin ends an approved hold: the WORKING time held is added to the deadline."""
    if not access.is_admin_writer(actor):
        raise HiringNotAllowed()
    hold = _hold_locked(hold_id)
    req = _locked(hold.requirement_id)
    if hold.status != HoldStatus.APPROVED:
        raise HiringConflict("Only an active hold can be ended.")
    now = timezone.now()
    seconds = cal.working_seconds_between(hold.hold_start, now)
    new_due = cal.add_working_seconds(req.due_at, seconds) if seconds else req.due_at
    hold.due_before, hold.due_after = req.due_at, new_due
    hold.status, hold.hold_end, hold.ended_by, hold.extended_by_seconds = (
        HoldStatus.ENDED,
        now,
        actor,
        seconds,
    )
    hold.save()
    req.due_at = new_due
    req.version += 1
    req.save(update_fields=["due_at", "version", "updated_at"])
    _event(
        req,
        "HOLD_ENDED",
        actor,
        hold=hold.pk,
        extended_by_seconds=seconds,
        due_before=hold.due_before.isoformat(),
        due_after=new_due.isoformat(),
    )
    _audit("hr_hiring.hold_ended", req, actor, hold=hold.pk, extended_by_seconds=seconds)
    return hold


# --- overdue --------------------------------------------------------------------------------------


def flag_overdue(now=None) -> dict:
    """Idempotent sweep: a requirement in progress past its deadline (and not on hold) is marked
    overdue once; its status is untouched."""
    now = now or timezone.now()
    flagged = 0
    ids = list(
        Requirement.objects.filter(
            status=RequirementStatus.ACTIVE, overdue_at__isnull=True, due_at__lt=now
        ).values_list("pk", flat=True)
    )
    for pk in ids:
        with transaction.atomic():
            req = _locked(pk)
            if (
                req.status != RequirementStatus.ACTIVE
                or req.overdue_at is not None
                or req.due_at >= now
                or open_hold(req)
            ):
                continue
            req.overdue_at = now
            req.save(update_fields=["overdue_at", "updated_at"])
            _event(req, "OVERDUE", None, due_at=req.due_at.isoformat())
            _notify(
                [req.hr_owner.user] + _admins(),
                req,
                NotificationKind.SLA_OVERDUE,
                f"Hiring overdue: {req.ref}",
                f"{req.title} passed its deadline. HR must submit the reason.",
                "overdue",
            )
            flagged += 1
    return {"flagged": flagged}


def reason_required(req) -> bool:
    late = req.completed_at is not None and req.completed_at > req.due_at
    return (
        (req.overdue_at is not None or late)
        and not hasattr(req, "reason")
        and req.status != RequirementStatus.CANCELLED
    )


@transaction.atomic
def submit_overdue_reason(*, actor, req_id, reason) -> OverdueReason:
    req = _locked(req_id)
    if not access.is_hr(actor):
        raise HiringNotAllowed()
    emp = _my_employee(actor)
    performed = req.stages.filter(completed_by=emp).exists()
    if emp.pk != req.hr_owner_id and not performed:
        raise HiringNotAllowed()
    late = req.completed_at is not None and req.completed_at > req.due_at
    if req.status == RequirementStatus.CANCELLED or not (req.overdue_at is not None or late):
        raise HiringConflict("This requirement is not overdue, so it needs no reason.")
    if OverdueReason.objects.filter(requirement=req).exists():
        raise HiringConflict("A reason has already been submitted for this requirement.")
    text = _text(reason, "reason")
    obj = OverdueReason.objects.create(requirement=req, reason=text, submitted_by=actor)
    review = OverdueReview.objects.create(requirement=req)
    OverdueReviewLog.objects.create(
        review=review,
        kind=ReviewLogKind.SUBMITTED,
        status_after=ReviewStatus.PENDING,
        comment=text,
        actor=actor,
    )
    _event(req, "OVERDUE_REASON", actor, reason=text[:500])
    _audit("hr_hiring.overdue_reason", req, actor, reason=text[:500])
    _notify(
        _admins(),
        req,
        NotificationKind.OVERDUE_REVIEW,
        f"Hiring overdue reason submitted ({req.ref})",
        text[:200],
        "reason",
    )
    return obj


REVIEW_DECISIONS = {
    "ACCEPT": (ReviewStatus.ACCEPTED, ReviewLogKind.ACCEPTED, False),
    "REJECT": (ReviewStatus.REJECTED, ReviewLogKind.REJECTED, True),
    "REQUEST_CLARIFICATION": (ReviewStatus.CLARIFICATION, ReviewLogKind.CLARIFICATION, True),
}


def _review_locked(req_id) -> OverdueReview:
    rv = (
        OverdueReview.objects.select_for_update(of=("self",))
        .select_related("requirement__reason")
        .filter(requirement_id=req_id)
        .first()
    )
    if rv is None:
        raise HiringConflict("No overdue reason has been submitted for this requirement yet.")
    return rv


@transaction.atomic
def review_reason(*, actor, req_id, decision, comment="") -> OverdueReview:
    """Accountability only: never changes the clock, the status, the completion or any score."""
    if not access.is_admin_writer(actor):
        raise HiringNotAllowed()
    if decision not in REVIEW_DECISIONS:
        raise FieldValidationError(
            fields={"decision": ["Choose ACCEPT, REJECT or REQUEST_CLARIFICATION."]}
        )
    status, kind, needs = REVIEW_DECISIONS[decision]
    text = (comment or "").strip()
    if needs and len(text) < 3:
        raise FieldValidationError(
            fields={"comment": ["Tell the employee what is wrong or what is needed."]}
        )
    rv = _review_locked(req_id)
    if rv.requirement.reason.submitted_by_id == actor.pk:
        raise HiringNotAllowed("You cannot review your own reason.")
    if rv.status == ReviewStatus.ACCEPTED:
        raise HiringConflict("This explanation was already accepted.")
    if rv.status != ReviewStatus.PENDING:
        raise HiringConflict("Waiting for the employee's response before the next decision.")
    now = timezone.now()
    old = rv.status
    rv.status, rv.reviewed_by, rv.reviewed_at, rv.admin_comment = (
        status,
        actor,
        now,
        text[:MAX_TEXT],
    )
    rv.save(update_fields=["status", "reviewed_by", "reviewed_at", "admin_comment"])
    OverdueReviewLog.objects.create(
        review=rv, kind=kind, status_after=status, comment=text[:MAX_TEXT], actor=actor
    )
    req = rv.requirement
    _event(req, "OVERDUE_REVIEW", actor, decision=decision, comment=text[:500])
    record(
        actor=actor,
        action="hr_hiring.overdue_review",
        entity_type="hr_hiring_requirement",
        entity_id=req.pk,
        old={"status": old},
        new={
            "status": status,
            "comment": text[:500],
            "original_due_at": req.original_due_at.isoformat(),
        },
    )
    if status != ReviewStatus.ACCEPTED:
        _notify(
            [req.hr_owner.user],
            req,
            NotificationKind.OVERDUE_REASON,
            f"Admin needs more on your overdue reason ({req.ref})",
            text[:300],
            f"review{rv.log.count()}",
        )
    return rv


@transaction.atomic
def respond_to_review(*, actor, req_id, response) -> OverdueReview:
    rv = _review_locked(req_id)
    req = rv.requirement
    if not access.is_hr(actor):
        raise HiringNotAllowed()
    emp = _my_employee(actor)
    if emp.pk != req.hr_owner_id and not req.stages.filter(completed_by=emp).exists():
        raise HiringNotAllowed()
    if rv.status not in (ReviewStatus.REJECTED, ReviewStatus.CLARIFICATION):
        raise HiringConflict("Nothing is waiting for your response on this requirement.")
    text = _text(response, "response")
    rv.status = ReviewStatus.PENDING
    rv.save(update_fields=["status"])
    OverdueReviewLog.objects.create(
        review=rv,
        kind=ReviewLogKind.EMPLOYEE_RESPONSE,
        status_after=rv.status,
        comment=text,
        actor=actor,
    )
    _event(req, "OVERDUE_RESPONSE", actor, response=text[:500])
    _audit("hr_hiring.overdue_review_response", req, actor, response=text[:500])
    return rv


# --- reads for the screens ------------------------------------------------------------------------


def sla_view(req, now=None) -> dict:
    """Everything the countdown needs, computed on the server. The browser only ticks the
    display."""
    now = now or timezone.now()
    hold = open_hold(req)
    pending_hold = req.holds.filter(status=HoldStatus.REQUESTED).first()
    if req.status == RequirementStatus.CANCELLED:
        state = "CANCELLED"
    elif req.status == RequirementStatus.COMPLETED:
        state = "DONE_LATE" if req.completed_at > req.due_at else "DONE"
    elif hold is not None:
        state = "ON_HOLD"
    elif req.overdue_at is not None or now > req.due_at:
        state = "OVERDUE"
    else:
        state = "RUNNING"
    anchor = hold.hold_start if hold is not None else now
    remaining = (
        cal.working_seconds_between(anchor, req.due_at) if state in ("RUNNING", "ON_HOLD") else 0
    )
    end = req.completed_at or now
    overdue_seconds = (
        max(0, int((end - req.due_at).total_seconds())) if state in ("OVERDUE", "DONE_LATE") else 0
    )
    window = cal.working_window()
    day_seconds = 0
    if window:
        day_seconds = (
            datetime.combine(datetime.min, window[1]) - datetime.combine(datetime.min, window[0])
        ).seconds
    return {
        "state": state,
        "initiated_at": req.initiated_at,
        "original_due_at": req.original_due_at,
        "due_at": req.due_at,
        "sla_working_days": req.sla_working_days,
        "seconds_remaining": remaining,
        "working_days_remaining": round(remaining / day_seconds, 1) if day_seconds else None,
        "overdue_seconds": overdue_seconds,
        "server_now": now,
        "on_hold_since": hold.hold_start if hold else None,
        "hold_request_pending": pending_hold.pk if pending_hold else None,
        "reason_required": reason_required(req),
    }
