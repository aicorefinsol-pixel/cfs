"""Package 3, part 2: Operations execution, the independent post-execution review, the Admin
escalation and the separate mandate tasks.

Authority (nothing here creates a role, group or permission):
  * EXECUTE and REVIEW belong to eligible OPS employees: the existing PORTFOLIO verification rule
    (verification.rules.can_verify) - an active employee of the OPS department who is neither an
    Admin nor a Boss holder, not a business originator, honouring the configured rule mode. An
    Operations Manager group alone neither grants nor removes eligibility.
  * The executor never reviews their own execution; whoever proposed, submitted or decided the
  review
    never executes it (also enforced by the database).
  * An ESCALATION is a record and a signal only. Only an active, authorized, uninvolved Admin who is
    not a Boss holder may resolve it; it gives nobody execution or review authority.

Lock order (always): client advisory lock (pholdings_client:<id>, also taken by the database
posting)
-> task row -> review row -> escalation row. Every function is ONE transaction: state change, event
row and audit row. Successful execution posts the holdings in the SAME transaction (database
trigger),
and never waits for the review. Not modelled (owner decisions pending): failure, retry,
cancellation, reassignment, review deadline, correction/compensating entries."""

from datetime import date

from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.accounts import roles
from apps.audit import services as audit
from apps.clients import confidentiality
from apps.clients import perms as client_perms
from apps.clients import portfolio as cp
from apps.core.errors import FieldValidationError
from apps.portfolio_holdings import validation
from apps.verification import rules
from apps.verification.models import VerificationCategory

from . import product_changes
from .errors import (
    ChangesIntegrityError,
    ChangesNotAllowed,
    ChangesNotFound,
    ChangesStateError,
    ChangesVersionConflict,
)
from .models import (
    AREA_ASSET_CLASS,
    AREA_IDENTIFIER_KINDS,
    CLOSURE_OPTIONAL_AREAS,
    CLOSURE_REQUIRED_AREAS,
    REDEMPTION_ACTIONS,
    CancellationStatus,
    EscalationStatus,
    ExecutionReview,
    MandateTask,
    PortfolioEscalation,
    ProductChangeTask,
    ReviewOutcome,
    TaskCancellationRequest,
    TaskEvent,
    TaskStatus,
)

PORTFOLIO = VerificationCategory.PORTFOLIO


# --- authority ------------------------------------------------------------------------------------


def can_execute(user) -> bool:
    """An eligible OPS employee under the PORTFOLIO rule (Admin and Boss never are)."""
    return bool(user is not None and getattr(user, "is_authenticated", False)) and rules.can_verify(
        user, PORTFOLIO
    )


def involved_in_review(user, review_id) -> bool:
    """One source of truth: the database function (proposer, submitter, any revision author, the
    deciding Admin)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT portfolio_changes_involved(%s, %s)", [review_id, user.pk])
        return bool(cursor.fetchone()[0])


def has_pending_cancellation(task) -> bool:
    return task.cancellation_requests.filter(status=CancellationStatus.PENDING).exists()


def can_request_cancellation(user, task) -> bool:
    return (
        task.status == TaskStatus.PENDING
        and can_execute(user)
        and not involved_in_review(user, task.portfolio_review_id)
        and not has_pending_cancellation(task)
    )


def can_decide_cancellation(user, request) -> bool:
    """An active, authorized, UNINVOLVED Admin (never a Boss) who is not the requester."""
    return (
        request.status == CancellationStatus.PENDING
        and can_handle_escalations(user)
        and user.pk != request.requested_by_id
        and not involved_in_review(user, request.task.portfolio_review_id)
    )


def can_execute_task(user, task) -> bool:
    return (
        task.status == TaskStatus.PENDING
        and not has_pending_cancellation(task)
        and can_execute(user)
        and not involved_in_review(user, task.portfolio_review_id)
    )


def can_review_task(user, task) -> bool:
    return (
        task.status == TaskStatus.EXECUTED and can_execute(user) and user.pk != task.executed_by_id
    )


def can_handle_escalations(user) -> bool:
    """An active, authorized Admin (never a Boss holder)."""
    return (
        user.is_active
        and user.groups.filter(name=roles.ADMIN).exists()
        and cp.holds_final_authority(user, client_perms.APPROVE_PORTFOLIO_REVIEW)
    )


def eligible_executor_exists(task, verifiers=None) -> bool:
    """True when at least one eligible OPS employee could execute this task now (active OPS employee
    under the PORTFOLIO rule, not involved in the task's review). Admin and Boss are never counted.
    `verifiers` lets a caller that checks many tasks compute the current verifiers once."""
    if verifiers is None:
        verifiers = rules.current_verifiers(PORTFOLIO)
    return any(
        e.user is not None
        and e.user.is_active
        and not involved_in_review(e.user, task.portfolio_review_id)
        for e in verifiers
    )


def can_resolve_escalation(user, escalation) -> bool:
    task = escalation.target_task
    return (
        escalation.status == EscalationStatus.OPEN
        and can_handle_escalations(user)
        and user.pk != task.executed_by_id
        and not involved_in_review(user, task.portfolio_review_id)
    )


def eligible_admin_exists(escalation) -> bool:
    from django.contrib.auth import get_user_model

    task = escalation.target_task
    users = get_user_model().objects.filter(is_active=True, groups__name=roles.ADMIN).distinct()
    return any(
        can_handle_escalations(u)
        and u.pk != task.executed_by_id
        and not involved_in_review(u, task.portfolio_review_id)
        for u in users
    )


# --- helpers --------------------------------------------------------------------------------------


def _lock_client(client_id) -> None:
    product_changes.lock_client(client_id)  # one shared client-level lock, always taken first


def _map_database_error(error: DatabaseError):
    text = str(error).strip().splitlines()[0] if str(error).strip() else ""
    raise ChangesIntegrityError(text or None) from error


def _check_version(obj, version):
    if version is not None and obj.version != version:
        raise ChangesVersionConflict()


def _require_version(version) -> int:
    if version is None or isinstance(version, bool) or not isinstance(version, int):
        raise FieldValidationError(fields={"version": ["Give the version you are acting on."]})
    return version


def _text(value, field, message, limit):
    value = (value or "").strip()
    if not value:
        raise FieldValidationError(fields={field: [message]})
    if len(value) > limit:
        raise FieldValidationError(fields={field: [f"Keep it within {limit} characters."]})
    return value


def _event(task, actor, action, details=None, mandate_task=None):
    TaskEvent.objects.create(
        task=task, mandate_task=mandate_task, action=action, actor=actor, details=details or {}
    )
    audit.record(
        action=f"portfolio.{action.lower()}",
        entity_type="portfolio_task",
        entity_id=task.pk,
        actor=actor,
        new={"task": task.pk, **(details or {})},
    )


def _conceal(actor, client_id) -> None:
    """An RM-internal client's work does not exist for a Digital Marketing holder."""
    if confidentiality.hidden_from(actor, client_id):
        raise ChangesNotFound()


def _task_for_update(task_id) -> ProductChangeTask:
    task = (
        ProductChangeTask.objects.select_for_update()
        .select_related("line", "portfolio_review", "client")
        .filter(pk=task_id)
        .first()
    )
    if task is None:
        raise ChangesNotFound()
    return task


# --- execution ------------------------------------------------------------------------------------


@transaction.atomic
def execute_task(
    *,
    actor,
    task_id,
    version,
    execution_date,
    closure="",
    executed_amount=None,
    identifier_kind,
    identifier_value,
    evidence_reference,
    remarks="",
):
    """Record a SUCCESSFUL execution. In the same transaction (database trigger) the client's
    holdings are updated: an existing product is closed (full) or reduced by the executed amount
    (partial) and the recommended product is opened or increased; an amount that is not available
    stays unavailable. The independent review record opens (and an escalation if nobody can
    review)."""
    product_changes.require_enabled()
    version = _require_version(version)
    peek = ProductChangeTask.objects.select_related("line").filter(pk=task_id).first()
    if peek is None:
        raise ChangesNotFound()
    _conceal(actor, peek.client_id)
    _lock_client(peek.client_id)
    task = _task_for_update(task_id)
    if not can_execute(actor):
        raise ChangesNotAllowed("Only an eligible Operations employee may execute this task.")
    if involved_in_review(actor, task.portfolio_review_id):
        raise ChangesNotAllowed("You took part in this review and cannot execute its tasks.")
    if task.status != TaskStatus.PENDING:
        raise ChangesStateError(
            "This task has been cancelled."
            if task.status == TaskStatus.CANCELLED
            else "This task has already been executed."
        )
    if task.cancellation_requests.filter(status=CancellationStatus.PENDING).exists():
        raise ChangesStateError(
            "A cancellation request is pending for this task: the Admin decides it first."
        )
    _check_version(task, version)
    line = task.line
    asset = AREA_ASSET_CLASS[line.area]
    if not isinstance(execution_date, date) or execution_date > timezone.localdate():
        raise FieldValidationError(fields={"execution_date": ["Give the date it was executed."]})
    action = line.action
    if action:
        identifier_kind, identifier_value = "", ""  # a redemption / stop names no new holding
    elif identifier_kind not in AREA_IDENTIFIER_KINDS[asset]:
        raise FieldValidationError(
            fields={"identifier_kind": ["This kind does not fit the change area."]}
        )
    identifier_value = (identifier_value or "").strip(validation.ASCII_WS)  # the Package 2 key rule
    if not action and (not identifier_value or len(identifier_value) > 120):
        raise FieldValidationError(
            fields={"identifier_value": ["Give the folio, account, policy or loan number."]}
        )
    evidence = _text(evidence_reference, "evidence_reference", "Give the execution evidence.", 500)
    amount = None
    if executed_amount not in (None, ""):
        amount = validation.money(executed_amount, "executed_amount")  # refuses a negative amount
        if amount <= 0:  # a monetary execution is strictly positive; "not available" is NULL
            raise FieldValidationError(
                fields={
                    "executed_amount": [
                        "Enter an amount greater than zero, or leave it blank "
                        "if it is not available."
                    ]
                }
            )
    if action in REDEMPTION_ACTIONS:  # the closure follows the approved action
        closure = "PARTIAL" if action == "PARTIAL_REDEMPTION" else "FULL"
        if action == "PARTIAL_REDEMPTION" and amount is None:
            raise FieldValidationError(
                fields={"executed_amount": ["Record the actual redeemed amount."]}
            )
    elif action == "SIP_STOP":
        closure = ""
        if amount is not None:
            raise FieldValidationError(fields={"executed_amount": ["A SIP stop has no amount."]})
        from apps.portfolio_holdings import selectors as holdings

        active = {
            (c["source"], c["id"])
            for row in (holdings.current_sip_monthly(task.client) or [])
            for c in row["commitments"]
        }
        if (line.stop_source, line.stop_id) not in active:
            raise ChangesStateError("This SIP is no longer active.")
    replaces_value = line.existing_position_id is not None and line.area in CLOSURE_REQUIRED_AREAS
    optional = line.existing_position_id is not None and line.area in CLOSURE_OPTIONAL_AREAS
    if replaces_value and closure not in ("FULL", "PARTIAL"):
        raise FieldValidationError(
            fields={"closure": ["Say whether the existing product is replaced fully or partly."]}
        )
    if optional and closure not in ("", "FULL", "PARTIAL"):
        raise FieldValidationError(fields={"closure": ["Choose full, partial or leave it empty."]})
    if not replaces_value and not optional and closure:
        raise FieldValidationError(
            fields={
                "closure": ["A full or partial replacement applies only to an existing product."]
            }
        )
    task.status = TaskStatus.EXECUTED
    task.version += 1
    task.executed_by, task.executed_at = actor, timezone.now()
    task.execution_date, task.closure = execution_date, closure
    task.executed_amount = amount
    task.identifier_kind, task.identifier_value = identifier_kind, identifier_value
    task.identifier_key = identifier_value
    task.execution_evidence, task.execution_remarks = evidence, (remarks or "").strip()[:4000]
    try:
        task.save()  # guard + holdings posting + review check run in the database
        review = ExecutionReview.objects.create(task=task)
    except DatabaseError as error:
        _map_database_error(error)
    reviewers = [e for e in rules.current_verifiers(PORTFOLIO) if e.user_id != actor.pk]
    escalated = False
    if not reviewers:
        PortfolioEscalation.objects.create(exec_review=review)
        escalated = True
    _event(
        task,
        actor,
        "EXECUTED",
        {
            "closure": closure,
            "executed_amount": None if amount is None else str(amount),
            "identifier_kind": identifier_kind,
            "escalated": escalated,
        },
    )
    return task


# --- independent post-execution review
# --------------------------------------------------------------


@transaction.atomic
def decide_review(*, actor, review_id, version, outcome, remarks, evidence_reference=""):
    product_changes.require_enabled()
    version = _require_version(version)
    review = (
        ExecutionReview.objects.select_for_update()
        .select_related("task__line", "task__portfolio_review")
        .filter(pk=review_id)
        .first()
    )
    if review is None:
        raise ChangesNotFound()
    _conceal(actor, review.task.client_id)
    _lock_client(review.task.client_id)
    task = review.task
    if not can_review_task(actor, task):
        raise ChangesNotAllowed(
            "Only an eligible Operations employee other than the executor may review this."
        )
    if review.status != ReviewOutcome.PENDING:
        raise ChangesStateError("This review has already been decided.")
    _check_version(review, version)
    if outcome not in (ReviewOutcome.SATISFACTORY, ReviewOutcome.EXCEPTION_RAISED):
        raise FieldValidationError(fields={"outcome": ["Choose satisfactory or exception raised."]})
    remarks = _text(remarks, "remarks", "Give your remarks.", 4000)
    evidence = (evidence_reference or "").strip()[:500]
    if outcome == ReviewOutcome.EXCEPTION_RAISED and not evidence:
        raise FieldValidationError(
            fields={"evidence_reference": ["Give the evidence for the exception."]}
        )
    review.status, review.reviewer, review.reviewed_at = outcome, actor, timezone.now()
    review.remarks, review.evidence_reference = remarks, evidence
    review.version += 1
    try:
        review.save()
    except DatabaseError as error:
        _map_database_error(error)
    _event(task, actor, f"REVIEW_{outcome}", {"review": review.pk})
    return review


# --- escalation -----------------------------------------------------------------------------------


@transaction.atomic
def resolve_escalation(*, actor, escalation_id, version, note):
    """Close the escalation record. It changes no review, execution or holdings record and gives
    nobody any authority."""
    product_changes.require_enabled()
    version = _require_version(version)
    escalation = (
        PortfolioEscalation.objects.select_for_update(of=("self",))
        .select_related("exec_review__task__portfolio_review", "task__portfolio_review")
        .filter(pk=escalation_id)
        .first()
    )
    if escalation is None:
        raise ChangesNotFound()
    _conceal(actor, escalation.target_task.client_id)
    if not can_resolve_escalation(actor, escalation):
        raise ChangesNotAllowed("Only an active, uninvolved Admin may resolve this escalation.")
    _check_version(escalation, version)
    target = escalation.target_task
    if (
        escalation.task_id is not None
        and target.status == TaskStatus.PENDING
        and not eligible_executor_exists(target)
    ):
        raise ChangesStateError(
            "There is still no eligible Operations employee who can execute this task. The task "
            "stays "
            "pending and this escalation stays open until one is available."
        )
    note = _text(note, "note", "Say what was done.", 4000)
    escalation.status, escalation.resolved_by = EscalationStatus.RESOLVED, actor
    escalation.resolved_at, escalation.resolution_note = timezone.now(), note
    escalation.version += 1
    try:
        escalation.save()
    except DatabaseError as error:
        _map_database_error(error)
    _event(
        target,
        actor,
        "ESCALATION_RESOLVED",
        {"escalation": escalation.pk},
    )
    return escalation


def open_missing_escalations() -> int:
    """Idempotent: a pending independent review with no eligible reviewer left (staff left, moved or
    were unassigned after the execution) gets its Admin escalation. Called when the Operations
    and Admin lists are read. Returns the number opened."""
    opened = open_missing_task_escalations()
    reviewers = rules.current_verifiers(PORTFOLIO)
    pending = ExecutionReview.objects.filter(status=ReviewOutcome.PENDING).select_related("task")
    for review in pending:
        if review.escalations.filter(status=EscalationStatus.OPEN).exists():
            continue
        if any(e.user_id != review.task.executed_by_id for e in reviewers):
            continue
        try:
            with transaction.atomic():
                PortfolioEscalation.objects.create(exec_review=review)
                opened += 1
        except DatabaseError:
            continue  # another request opened it first (one open escalation per review)
    return opened


def open_missing_task_escalations(client_id=None) -> int:
    """Idempotent: an approved task that is still PENDING and has nobody eligible to execute it
    gets ONE
    Admin-visible NO_ELIGIBLE_EXECUTOR escalation. The task itself is never touched: it stays
    PENDING
    (not cancelled, not claimed, not assigned) until real Operations execution happens. Returns the
    number opened."""
    opened = 0
    pending = ProductChangeTask.objects.filter(status=TaskStatus.PENDING)
    if client_id is not None:
        pending = pending.filter(client_id=client_id)
    verifiers = rules.current_verifiers(PORTFOLIO)  # once, not once per task
    for task in pending.order_by("id"):
        if task.escalations.filter(status=EscalationStatus.OPEN).exists():
            continue
        if eligible_executor_exists(task, verifiers):
            continue
        try:
            with transaction.atomic():
                PortfolioEscalation.objects.create(task=task, reason_code="NO_ELIGIBLE_EXECUTOR")
                opened += 1
        except DatabaseError:
            continue  # another request opened it first (one open escalation per task)
    return opened


# --- cancellation of an Operations task
# ----------------------------------------------------------------


@transaction.atomic
def request_cancellation(*, actor, task_id, reason):
    """An eligible OPS employee asks to cancel a PENDING task. The reason is mandatory. Nothing
    changes until an Admin approves; meanwhile the task cannot be executed."""
    product_changes.require_enabled()
    peek = ProductChangeTask.objects.filter(pk=task_id).values_list("client_id", flat=True).first()
    if peek is None:
        raise ChangesNotFound()
    _conceal(actor, peek)
    _lock_client(peek)
    task = _task_for_update(task_id)
    if not can_execute(actor):
        raise ChangesNotAllowed("Only an eligible Operations employee may request a cancellation.")
    if involved_in_review(actor, task.portfolio_review_id):
        raise ChangesNotAllowed("You took part in this review and cannot act on its tasks.")
    if task.status != TaskStatus.PENDING:
        raise ChangesStateError("Only a pending task can be cancelled.")
    if has_pending_cancellation(task):
        raise ChangesStateError("A cancellation request is already pending for this task.")
    reason = _text(reason, "reason", "Give the reason for the cancellation.", 4000)
    try:
        request = TaskCancellationRequest.objects.create(
            task=task, reason=reason, requested_by=actor
        )
    except DatabaseError as error:
        _map_database_error(error)
    _event(task, actor, "CANCELLATION_REQUESTED", {"request": request.pk})
    return request


@transaction.atomic
def decide_cancellation(*, actor, request_id, version, approve, note):
    """Approve or reject a cancellation request. Approving cancels the task in the same transaction
    (it is kept, with its whole history); rejecting leaves the task pending."""
    product_changes.require_enabled()
    version = _require_version(version)
    peek = (
        TaskCancellationRequest.objects.filter(pk=request_id)
        .values_list("task__client_id", flat=True)
        .first()
    )
    if peek is None:
        raise ChangesNotFound()
    _conceal(actor, peek)
    _lock_client(peek)
    request = (
        TaskCancellationRequest.objects.select_for_update()
        .select_related("task__portfolio_review")
        .get(pk=request_id)
    )
    task = _task_for_update(request.task_id)
    if request.status != CancellationStatus.PENDING:
        raise ChangesStateError("This cancellation request has already been decided.")
    if not can_decide_cancellation(actor, request):
        raise ChangesNotAllowed(
            "Only an active, uninvolved Admin other than the requester may decide a cancellation."
        )
    _check_version(request, version)
    note = _text(note, "note", "Give the reason for your decision.", 4000)
    approve = bool(approve)
    if approve and task.status != TaskStatus.PENDING:
        raise ChangesStateError("The task is no longer pending, so it cannot be cancelled.")
    request.status = CancellationStatus.APPROVED if approve else CancellationStatus.REJECTED
    request.decided_by, request.decided_at, request.decision_note = actor, timezone.now(), note
    request.version += 1
    try:
        request.save()
        if approve:
            task.status = TaskStatus.CANCELLED
            task.version += 1
            task.save()
    except DatabaseError as error:
        _map_database_error(error)
    _event(
        task,
        actor,
        "CANCELLATION_APPROVED" if approve else "CANCELLATION_REJECTED",
        {"request": request.pk},
    )
    return request


# --- separate mandate tasks
# -------------------------------------------------------------------------


@transaction.atomic
def create_mandate_task(*, actor, task_id, requirement_note):
    """An eligible OPS employee records that THIS product change needs a mandate. Never created
    automatically."""
    product_changes.require_enabled()
    task = _task_for_update(task_id)
    _conceal(actor, task.client_id)
    if not can_execute(actor):
        raise ChangesNotAllowed("Only an eligible Operations employee may create a mandate task.")
    if task.status == TaskStatus.CANCELLED:
        raise ChangesStateError("This task was cancelled, so it has no mandate work.")
    note = _text(requirement_note, "requirement_note", "Say why this change needs a mandate.", 2000)
    try:
        mandate = MandateTask.objects.create(task=task, requirement_note=note, created_by=actor)
    except DatabaseError as error:
        _map_database_error(error)
    _event(task, actor, "MANDATE_TASK_CREATED", {"mandate_task": mandate.pk}, mandate)
    return mandate


STAGES = {
    "send": ("sent_by", "sent_at", "sent_reference"),
    "register": ("registered_by", "registered_at", "registered_reference"),
    "activate": ("activated_by", "activated_at", "activated_reference"),
}


@transaction.atomic
def record_mandate_stage(*, actor, mandate_task_id, version, stage, reference):
    """Record ONE stage (sending, verification/registration, execution/activation), in order, each
    by an eligible OPS employee with its own reference. Registration is by a different person than
    sending. The product-change execution status is never touched."""
    product_changes.require_enabled()
    version = _require_version(version)
    mandate = (
        MandateTask.objects.select_for_update()
        .select_related("task")
        .filter(pk=mandate_task_id)
        .first()
    )
    if mandate is None:
        raise ChangesNotFound()
    _conceal(actor, mandate.task.client_id)
    if stage not in STAGES:
        raise FieldValidationError(fields={"stage": ["Choose send, register or activate."]})
    if not can_execute(actor):
        raise ChangesNotAllowed("Only an eligible Operations employee may record a mandate stage.")
    _check_version(mandate, version)
    if mandate.task.status == TaskStatus.CANCELLED:
        raise ChangesStateError("This task was cancelled, so its mandate work is closed.")
    reference = _text(reference, "reference", "Give the reference for this stage.", 300)
    by_field, at_field, ref_field = STAGES[stage]
    if getattr(mandate, at_field) is not None:
        raise ChangesStateError("This stage is already recorded.")
    if stage == "register" and mandate.sent_at is None:
        raise ChangesStateError("The mandate has not been sent yet.")
    if stage == "register" and mandate.sent_by_id == actor.pk:
        raise ChangesNotAllowed("Registration is recorded by a different person than sending.")
    if stage == "activate" and mandate.registered_at is None:
        raise ChangesStateError("The mandate is not registered yet.")
    setattr(mandate, by_field, actor)
    setattr(mandate, at_field, timezone.now())
    setattr(mandate, ref_field, reference)
    mandate.version += 1
    try:
        mandate.save()
    except DatabaseError as error:
        _map_database_error(error)
    _event(mandate.task, actor, f"MANDATE_{stage.upper()}", {"mandate_task": mandate.pk}, mandate)
    return mandate
