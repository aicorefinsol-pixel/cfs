"""Execution services (Phase 4, owner decisions D1-D18 and the approved audit defaults).

An execution is a redemption that was carried out OUTSIDE CFS (no NISM / NSE integration) and is
recorded here, in parts if need be, then verified independently:

    record_execution   (handler)  creates RECORDED on an APPROVED request
    verify_execution   (handler)  RECORDED -> VERIFIED
    reject_execution   (handler)  RECORDED -> REJECTED   (releases the amount and the reference)
    void_execution     (handler)  VERIFIED -> VOIDED     (releases both; also on a CLOSED request)

Verifying one execution never touches another. Only VERIFIED executions are outflow
(`selectors.verified_outflow_total`); RECORDED and VERIFIED ones reserve the approved amount.

Every function is ONE transaction: state change, event row(s), audit row(s). Lock order (always):
REDEMPTION rule row (only when a same-person exception can apply; always for a void) -> request
row -> execution row. An execution is never locked before its request, and siblings never.

Same-person exceptions (reason >= 10 characters, evidence reference, eligible-handler count, one
event row per kind): APPROVER_VERIFIER and RECORDER_VERIFIER when the person who approved the
request / recorded the execution also decides it (verify or reject); VERIFIER_VOIDER when the
person who verified it voids it. Migration 0003 enforces the evidence at COMMIT as well.

Nothing here touches BusinessTransaction (REVERSED keeps its meaning), the Flow Report, KRA
metrics or incentives.
"""

from datetime import date

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.clients import confidentiality
from apps.core.errors import FieldValidationError

from . import access, lifecycle, portfolio_updates, validation
from .constants import OUTFLOW_RECORDING_START_DEFAULT, VOID_REASON_MIN
from .errors import (
    AmountExceedsApproved,
    DuplicateReference,
    RedemptionNotAllowed,
    RedemptionNotFound,
    RedemptionStateError,
    RedemptionVersionConflict,
)
from .independence import applicable, exceptions_for, lock_rule
from .models import (
    ExecutionStatus,
    RedemptionExecution,
    RedemptionExecutionEvent,
    RedemptionRequest,
    RequestSource,
    RequestStatus,
)
from .references import InvalidReference, clean_reference, reference_key
from .selectors import reserved_total
from .transitions import RESERVING_EXECUTION_STATUSES

ENTITY = "redemption_execution"
E = ExecutionStatus


# --- helpers ------------------------------------------------------------------------------------


def recording_start() -> date:
    value = getattr(settings, "OUTFLOW_RECORDING_START", None)
    if value is None:
        return OUTFLOW_RECORDING_START_DEFAULT
    return date.fromisoformat(value) if isinstance(value, str) else value


def _jsonable(value):
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _snapshot(ex, fields) -> dict:
    return {f: _jsonable(getattr(ex, f)) for f in fields}


def _write(
    ex,
    actor,
    name,
    *,
    from_status="",
    to_status="",
    reason="",
    reference="",
    old=None,
    new=None,
    exceptions=(),
):
    """The event row(s) and audit row(s) of one transition. The first event carries the action
    and the first exception kind; every further kind gets its own `exception_noted` event."""
    exceptions = list(exceptions)
    first = None
    for position, exc in enumerate(exceptions or [None]):
        created = RedemptionExecutionEvent.objects.create(
            execution=ex,
            request_id=ex.request_id,
            action=f"redemption.{name}" if position == 0 else "redemption.exception_noted",
            from_status=from_status,
            to_status=to_status,
            actor=actor,
            reason=reason,
            reference=reference,
            snapshot_old=old if position == 0 else None,
            snapshot_new=new if position == 0 else None,
            exception_kind=exc["kind"] if exc else "",
            exception_reason=exc["reason"] if exc else "",
            exception_reference=exc["reference"] if exc else "",
            eligible_count=exc["eligible_count"] if exc else None,
        )
        first = first or created
    extra = {"reason": reason, "reference": reference, "request": ex.request_id}
    if exceptions:
        extra["exceptions"] = exceptions
    audit.record(
        action=f"redemption.{name}",
        entity_type=ENTITY,
        entity_id=ex.pk,
        actor=actor,
        old=old,
        new=new,
        extra=extra,
    )
    for exc in exceptions:  # a loud, separately filterable audit record for every kind used
        audit.record(
            action="redemption.same_person_exception",
            entity_type=ENTITY,
            entity_id=ex.pk,
            actor=actor,
            new={"transition": name, "request": ex.request_id, **exc},
        )
    lifecycle.execution_event(ex, actor, name, first)  # notifications + realtime (same transaction)


def _require_handler(actor, visible_to_others: bool):
    """Handlers act; anyone else who may see the request is refused, anyone else gets 404."""
    if access.is_handler(actor):
        return
    raise RedemptionNotAllowed() if visible_to_others else RedemptionNotFound()


def _visible_to_non_handler(actor, initiated_by_id, rm_id) -> bool:
    employee = access.employee_of(actor)
    return actor.pk == initiated_by_id or (employee is not None and employee.pk == rm_id)


def _reference(raw) -> str:
    try:
        return clean_reference(raw)
    except InvalidReference as error:
        raise FieldValidationError(fields={"reference": [str(error)]}) from None


def _execution_date(req, value) -> date:
    when = validation.not_future(value, "execution_date", "The execution date")
    start = recording_start()
    if when < start:
        raise FieldValidationError(
            fields={
                "execution_date": [
                    f"Executions before {start.strftime('%d %b %Y')} are not recorded in CFS."
                ]
            }
        )
    if req.source == RequestSource.OPS_RECORDED_EXECUTED:
        if req.prior_auth_date and when < req.prior_auth_date:
            raise FieldValidationError(
                fields={
                    "execution_date": [
                        "The execution cannot be earlier than the prior external authorization."
                    ]
                }
            )
    elif when < req.request_date:
        raise FieldValidationError(
            fields={
                "execution_date": ["The execution cannot be earlier than the date of the request."]
            }
        )
    return when


def _map_integrity(error: IntegrityError):
    """The database is the backstop; its refusals become the stable service errors."""
    text = str(error)
    if "redemptions_exec_ref_active_unique" in text:
        raise DuplicateReference() from None
    if "exceed the approved amount" in text:
        raise AmountExceedsApproved() from None
    raise error


# --- record -------------------------------------------------------------------------------------


@transaction.atomic
def record_execution(*, actor, request_id, amount, execution_date, reference, evidence_note=""):
    """Record one (partial) execution of an APPROVED request. The reference is global: no other
    RECORDED or VERIFIED execution may carry it (a rejected or voided one has released it)."""
    # The supplied reference is checked against every execution: refused before any lookup.
    confidentiality.require_unrestricted(actor)
    peek = (
        RedemptionRequest.objects.filter(pk=request_id)
        .values("initiated_by_id", "rm_id", "client_id")
        .first()
    )
    if peek is None or confidentiality.hidden_from(actor, peek["client_id"]):
        raise RedemptionNotFound()
    _require_handler(actor, _visible_to_non_handler(actor, peek["initiated_by_id"], peek["rm_id"]))
    req = RedemptionRequest.objects.select_for_update().get(pk=request_id)
    if req.status != RequestStatus.APPROVED:
        raise RedemptionStateError()
    value = validation.amount(amount, "amount")
    cleaned = _reference(reference)
    when = _execution_date(req, execution_date)
    note = validation.text(evidence_note, "evidence_note", 300)
    key = reference_key(cleaned)
    reserved = reserved_total(req)
    if reserved + value > req.approved_amount:
        raise AmountExceedsApproved(
            f"The executions would exceed the approved amount. Remaining: "
            f"{req.approved_amount - reserved}."
        )
    if RedemptionExecution.objects.filter(
        reference_key=key, status__in=RESERVING_EXECUTION_STATUSES
    ).exists():
        raise DuplicateReference()
    try:
        with transaction.atomic():  # a savepoint: a lost race must not poison the transaction
            ex = RedemptionExecution.objects.create(
                request=req,
                amount=value,
                execution_date=when,
                reference=cleaned,
                reference_key=key,
                evidence_note=note,
                submitted_by=actor,
            )
    except IntegrityError as error:
        _map_integrity(error)
    _write(
        ex,
        actor,
        "execution_recorded",
        to_status=E.RECORDED,
        reference=cleaned,
        new=_snapshot(ex, ("status", "amount", "execution_date", "reference")),
    )
    return ex


# --- decisions ----------------------------------------------------------------------------------


def _load_execution(actor, execution_id, version, *, void: bool):
    """Peek (unlocked), check who may look, lock rule -> request -> execution in that order,
    check the version. Returns (request, execution, locked_rule)."""
    peek = (
        RedemptionExecution.objects.filter(pk=execution_id)
        .values(
            "request_id",
            "submitted_by_id",
            "request__decided_by_id",
            "request__initiated_by_id",
            "request__rm_id",
            "request__client_id",
        )
        .first()
    )
    if peek is None or confidentiality.hidden_from(actor, peek["request__client_id"]):
        raise RedemptionNotFound()
    _require_handler(
        actor,
        _visible_to_non_handler(actor, peek["request__initiated_by_id"], peek["request__rm_id"]),
    )
    pairs = (
        []
        if void
        else [
            ("RECORDER_VERIFIER", peek["submitted_by_id"]),
            ("APPROVER_VERIFIER", peek["request__decided_by_id"]),
        ]
    )
    locked = void or bool(applicable(actor, pairs))
    if locked:  # the count of eligible handlers must be exact (a void always locks: rare)
        lock_rule()
        if not access.is_handler(actor):  # re-read inside the lock
            raise RedemptionNotAllowed()
    req = RedemptionRequest.objects.select_for_update().get(pk=peek["request_id"])
    ex = RedemptionExecution.objects.select_for_update().get(pk=execution_id)
    if ex.version != version:
        raise RedemptionVersionConflict()
    return req, ex, pairs


def _decide(
    actor,
    execution_id,
    version,
    *,
    to,
    name,
    note,
    decision_ref,
    reason,
    exception_reason,
    exception_reference,
):
    req, ex, pairs = _load_execution(actor, execution_id, version, void=False)
    if ex.status != E.RECORDED:
        raise RedemptionStateError()
    if to == E.REJECTED:
        reason = validation.reason(reason)
        note, decision_ref = reason, ""
    else:
        note = validation.text(note, "note", 2000)
        decision_ref = validation.text(decision_ref, "decision_ref", 300)
    exceptions = exceptions_for(actor, pairs, exception_reason, exception_reference)
    ex.status, ex.verified_by, ex.verified_at = to, actor, timezone.now()
    ex.decision_note, ex.decision_ref = note, decision_ref
    ex.version += 1
    ex.save(
        update_fields=[
            "status",
            "verified_by",
            "verified_at",
            "decision_note",
            "decision_ref",
            "version",
        ]
    )
    _write(
        ex,
        actor,
        name,
        from_status=E.RECORDED,
        to_status=to,
        reason=note,
        reference=decision_ref,
        old={"status": E.RECORDED},
        new={"status": to},
        exceptions=exceptions,
    )
    if to == E.VERIFIED:  # Phase 5: the verified outflow obliges the RM to refresh the portfolio
        portfolio_updates.on_execution_verified(actor=actor, execution=ex)
    return ex


@transaction.atomic
def verify_execution(
    *,
    actor,
    execution_id,
    version,
    note="",
    decision_ref="",
    exception_reason="",
    exception_reference="",
):
    """Independent verification of ONE execution (siblings are untouched). If the same person
    recorded it, or approved the request, it is allowed only as a recorded exception."""
    return _decide(
        actor,
        execution_id,
        version,
        to=E.VERIFIED,
        name="execution_verified",
        note=note,
        decision_ref=decision_ref,
        reason="",
        exception_reason=exception_reason,
        exception_reference=exception_reference,
    )


@transaction.atomic
def reject_execution(
    *, actor, execution_id, version, reason, exception_reason="", exception_reference=""
):
    """A rejected execution releases its amount and its reference; it never counts as outflow.
    The same independence rules as verification apply to the person who decides."""
    return _decide(
        actor,
        execution_id,
        version,
        to=E.REJECTED,
        name="execution_rejected",
        note="",
        decision_ref="",
        reason=reason,
        exception_reason=exception_reason,
        exception_reference=exception_reference,
    )


@transaction.atomic
def void_execution(
    *, actor, execution_id, version, reason, exception_reason="", exception_reference=""
):
    """Correct a VERIFIED execution by voiding it (never REVERSED): it stops being outflow from
    this moment and releases its amount and reference. The verifier voiding their own
    verification is allowed only as a recorded exception."""
    req, ex, _ = _load_execution(actor, execution_id, version, void=True)
    if ex.status != E.VERIFIED:
        raise RedemptionStateError()
    reason = validation.text(reason, "reason", 2000, required=True, label="The reason")
    if len(reason) < VOID_REASON_MIN:
        raise FieldValidationError(
            fields={"reason": [f"The reason must have at least {VOID_REASON_MIN} characters."]}
        )
    exceptions = exceptions_for(
        actor, [("VERIFIER_VOIDER", ex.verified_by_id)], exception_reason, exception_reference
    )
    ex.status, ex.voided_by, ex.voided_at, ex.void_reason = E.VOIDED, actor, timezone.now(), reason
    ex.version += 1
    ex.save(update_fields=["status", "voided_by", "voided_at", "void_reason", "version"])
    _write(
        ex,
        actor,
        "execution_voided",
        from_status=E.VERIFIED,
        to_status=E.VOIDED,
        reason=reason,
        old={"status": E.VERIFIED},
        new={"status": E.VOIDED},
        exceptions=exceptions,
    )
    portfolio_updates.on_execution_voided(actor=actor, execution=ex)
    return ex
