"""Request Completion Review (approved D-32).

An assignee who did the work but did not mark the task complete asks for a correction: the
actual completion date and time, a reason, the three work-response fields (D-31) and, if they
wish, one of the task's attachments as evidence. The employee never edits a completion time.

Who decides (D-32): the manager of the task's scope - the department's Operations Manager
(tasks.manage_team_tasks for the task's department) or Admin (tasks.manage_all_tasks). HR
(tasks.edit_all_tasks) is the fallback ONLY when the task's department has no active
Operations Manager. Never the requester or the assignee (no self-approval).

On approval the task is completed AT THE CLAIMED TIME (completion_source COMPLETION_REVIEW,
completion_recorded_at = now), the work response is recorded as usual and the SLA clock is
stopped at the claimed time. KRA: the KRA engine reads completed_at, so the correction counts
only when a NON-finalized month is (re)calculated; a FINALIZED month never changes by itself.
"""

from django.contrib.auth.models import Group
from django.db import transaction
from django.utils import timezone

from apps.accounts import roles
from apps.audit.services import record
from apps.core.errors import ConflictError, FieldValidationError
from apps.org.models import Employee
from apps.sla import services as sla

from . import dependencies, perms, policy
from .errors import InvalidTransition, TaskPermissionDenied, TaskVersionConflict
from .models import (
    CommentKind,
    CompletionReviewRequest,
    CompletionReviewStatus,
    CompletionSource,
    DependencyState,
    Task,
    TaskComment,
    TaskStatus,
    TaskWorkReport,
    VerificationStatus,
)

REVIEWABLE_STATUSES = (TaskStatus.PENDING, TaskStatus.IN_PROGRESS)


class ReviewAlreadyPending(ConflictError):
    code = "completion_review_pending"
    message = "A completion review is already waiting for a decision on this task."


class ReviewAlreadyDecided(ConflictError):
    code = "completion_review_decided"
    message = "This completion review has already been decided."


def _text(value, field, label):
    value = (value or "").strip()
    if not value:
        raise FieldValidationError(fields={field: [f"{label} is required."]})
    if len(value) > 2000:
        raise FieldValidationError(
            fields={field: ["Ensure this field has no more than 2000 characters."]}
        )
    return value


def department_has_operations_manager(department_id) -> bool:
    group = Group.objects.filter(name=roles.OPERATIONS_MANAGER).first()
    if group is None:
        return False
    return Employee.objects.filter(
        department_id=department_id,
        is_active=True,
        user__is_active=True,
        user__groups=group,
    ).exists()


def can_decide(user, task: Task, review: CompletionReviewRequest | None = None) -> bool:
    if review is not None and review.requested_by_id == getattr(user, "pk", None):
        return False
    if policy.is_own_work(user, task):
        return False
    if policy.manages(user, task):
        return True
    return user.has_perm(perms.EDIT_ALL_TASKS) and not department_has_operations_manager(
        task.department_id
    )


def request_review(
    *,
    actor,
    task: Task,
    version: int,
    claimed_completed_at,
    reason: str,
    work_completed: str,
    outcome: str,
    remarks: str,
    evidence_id: int | None = None,
) -> CompletionReviewRequest:
    from .services import require_work_report  # local: services imports this module's users

    with transaction.atomic():
        task = Task.objects.select_for_update().get(pk=task.pk)
        if task.version != version:
            raise TaskVersionConflict()
        if not policy.is_assignee(actor, task):
            raise TaskPermissionDenied("Only the assignee can ask for a completion review.")
        if task.status not in REVIEWABLE_STATUSES:
            raise InvalidTransition(
                "A completion review is only possible for a pending or in-progress task."
            )
        if task.completion_reviews.filter(status=CompletionReviewStatus.PENDING).exists():
            raise ReviewAlreadyPending()
        reason = _text(reason, "reason", "A reason")
        report = require_work_report(
            {"work_completed": work_completed, "outcome": outcome, "remarks": remarks}
        )
        now = timezone.now()
        if claimed_completed_at is None:
            raise FieldValidationError(fields={"claimed_completed_at": ["This field is required."]})
        if claimed_completed_at > now:
            raise FieldValidationError(
                fields={"claimed_completed_at": ["The completion time cannot be in the future."]}
            )
        earliest = max(t for t in (task.created_at, task.assigned_at, task.started_at) if t)
        if claimed_completed_at < earliest:
            raise FieldValidationError(
                fields={
                    "claimed_completed_at": [
                        "The completion time cannot be before the task was assigned or started."
                    ]
                }
            )
        evidence = None
        if evidence_id is not None:
            evidence = task.attachments.filter(pk=evidence_id).first()
            if evidence is None:
                raise FieldValidationError(
                    fields={"evidence_id": ["Choose one of this task's attachments."]}
                )
        review = CompletionReviewRequest.objects.create(
            task=task,
            requested_by=actor,
            claimed_completed_at=claimed_completed_at,
            reason=reason,
            evidence=evidence,
            **report,
        )
        record(
            action="task.completion_review_requested",
            entity_type="task",
            entity_id=task.pk,
            actor=actor,
            new={
                "review_id": review.pk,
                "claimed_completed_at": claimed_completed_at.isoformat(),
                "reason": reason,
                "evidence_id": evidence.pk if evidence else None,
            },
        )
    return review


def decide_review(
    *, actor, review_id: int, decision: str, note: str = ""
) -> CompletionReviewRequest:
    if decision not in (CompletionReviewStatus.APPROVED, CompletionReviewStatus.REJECTED):
        raise FieldValidationError(fields={"decision": ["Choose APPROVED or REJECTED."]})
    with transaction.atomic():
        review = CompletionReviewRequest.objects.select_for_update().filter(pk=review_id).first()
        if review is None:
            raise TaskPermissionDenied()
        task = Task.objects.select_for_update().get(pk=review.task_id)
        if not can_decide(actor, task, review):
            raise TaskPermissionDenied("You may not decide this completion review.")
        if review.status != CompletionReviewStatus.PENDING:
            raise ReviewAlreadyDecided()
        note = (note or "").strip()
        now = timezone.now()
        if decision == CompletionReviewStatus.REJECTED:
            if not note:
                raise FieldValidationError(fields={"note": ["Give the reason for rejecting."]})
        else:
            if task.status not in REVIEWABLE_STATUSES:
                raise InvalidTransition(
                    "The task is no longer pending or in progress; reject this review instead."
                )
            _complete_from_review(task, review, now)
        review.status = decision
        review.decided_by = actor
        review.decided_at = now
        review.decision_note = note
        review.save(update_fields=["status", "decided_by", "decided_at", "decision_note"])
        record(
            action=(
                "task.completion_review_approved"
                if decision == "APPROVED"
                else "task.completion_review_rejected"
            ),
            entity_type="task",
            entity_id=task.pk,
            actor=actor,
            old={"status": CompletionReviewStatus.PENDING},
            new={
                "review_id": review.pk,
                "status": decision,
                "note": note,
                "completed_at": review.claimed_completed_at.isoformat()
                if decision == "APPROVED"
                else None,
            },
        )
    return review


def _complete_from_review(task: Task, review: CompletionReviewRequest, now) -> None:
    from .services import WORK_REPORT_FIELDS, work_report_text  # local import

    report = {name: getattr(review, name) for name, _ in WORK_REPORT_FIELDS}
    response = TaskComment.objects.create(
        task=task,
        author=review.requested_by,
        body=work_report_text(report),
        kind=CommentKind.WORK_RESPONSE,
    )
    TaskComment.objects.filter(pk=response.pk).update(created_at=review.claimed_completed_at)
    TaskWorkReport.objects.create(task=task, comment=response, **report)
    old_status = task.status
    task.status = TaskStatus.COMPLETED
    task.completed_at = review.claimed_completed_at
    task.completed_by = review.requested_by
    task.completion_recorded_at = now
    task.completion_source = CompletionSource.COMPLETION_REVIEW
    task.verification_status = (
        VerificationStatus.PENDING
        if task.verification_required
        else VerificationStatus.NOT_REQUIRED
    )
    if task.started_at is None:
        task.started_at = review.claimed_completed_at
    task.version += 1
    task.save(
        update_fields=[
            "status",
            "completed_at",
            "completed_by",
            "completion_recorded_at",
            "completion_source",
            "verification_status",
            "started_at",
            "version",
            "updated_at",
        ]
    )
    sla.on_completed(task)  # stops RESOLUTION at the claimed (approved) completion time
    record(
        action="task.completed",
        entity_type="task",
        entity_id=task.pk,
        actor=review.requested_by,
        use_request_user=False,
        old={"status": old_status},
        new={
            "status": task.status,
            "completed_at": task.completed_at.isoformat(),
            "verification_status": task.verification_status,
            "work_response_id": response.pk,
            "completion_source": CompletionSource.COMPLETION_REVIEW,
            "completion_review_id": review.pk,
        },
    )
    dependencies.on_prerequisite_reached(task, DependencyState.COMPLETED, now, review.requested_by)
