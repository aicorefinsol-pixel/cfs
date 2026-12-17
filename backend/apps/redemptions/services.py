"""Redemption request services (owner decisions D1-D18, accepted defaults of 2 Nov 2026).

Every public function is ONE database transaction: the state change, its append-only event and its
audit row commit or roll back together. Permissions are decided here from the persisted rules (the
future API only admits callers); the database triggers of migration 0002 are the second line.

Lock order (always): the REDEMPTION verification-rule row (only when one person would act in two
roles, so the count of eligible handlers is exact), then the request row, then - when a client
check is needed - the client row. A request never locks its siblings.

Nothing here touches BusinessTransaction, the Flow Report, KRA metrics or incentives: a redemption
is never an inflow, and BusinessTransaction.REVERSED is never used.
"""

from django.db import transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.clients import confidentiality
from apps.clients.models import Client, ClientAssignment, KycStatus
from apps.core.errors import FieldValidationError
from apps.crm.models import ProductCategory

from . import access, lifecycle, validation
from .constants import REDEEMABLE_CATEGORIES
from .errors import (
    CancelBlocked,
    ClientInactive,
    ClientKycNotCompleted,
    CloseBlocked,
    RedemptionNotAllowed,
    RedemptionNotFound,
    RedemptionStateError,
    RedemptionVersionConflict,
)
from .independence import lock_rule as _lock_rule
from .independence import same_person as _same_person
from .models import (
    ExecutionStatus,
    RedemptionRequest,
    RedemptionRequestEvent,
    RequestSource,
    RequestStatus,
)

ENTITY = "redemption_request"
S = RequestStatus


# --- helpers ------------------------------------------------------------------------------------


def _jsonable(value):
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _snapshot(req: RedemptionRequest, fields) -> dict:
    return {f: _jsonable(getattr(req, f)) for f in fields}


def _write(
    req,
    actor,
    name,
    *,
    from_status="",
    to_status="",
    reason="",
    reference="",
    old=None,
    new=None,
    exception=None,
):
    """The event row and the audit row(s) of one transition (same transaction as the change)."""
    event = RedemptionRequestEvent.objects.create(
        request=req,
        action=f"redemption.{name}",
        from_status=from_status,
        to_status=to_status,
        actor=actor,
        reason=reason,
        reference=reference,
        snapshot_old=old,
        snapshot_new=new,
        exception_kind=exception["kind"] if exception else "",
        exception_reason=exception["reason"] if exception else "",
        exception_reference=exception["reference"] if exception else "",
        eligible_count=exception["eligible_count"] if exception else None,
    )
    extra = {"reason": reason, "reference": reference}
    if exception:
        extra["exception"] = exception
    audit.record(
        action=f"redemption.{name}",
        entity_type=ENTITY,
        entity_id=req.pk,
        actor=actor,
        old=old,
        new=new,
        extra=extra,
    )
    if exception:  # a loud, separately filterable audit record for every same-person use
        audit.record(
            action="redemption.same_person_exception",
            entity_type=ENTITY,
            entity_id=req.pk,
            actor=actor,
            new={"transition": name, **exception},
        )
    lifecycle.request_event(req, actor, name, event)  # notifications + realtime (same transaction)


def _peek(request_id):
    row = (
        RedemptionRequest.objects.filter(pk=request_id)
        .values("initiated_by_id", "rm_id", "client_id")
        .first()
    )
    if row is None:
        raise RedemptionNotFound()
    return row


def _visible(actor, peek) -> bool:
    if confidentiality.hidden_from(actor, peek["client_id"]):
        return False
    if access.is_handler(actor) or actor.pk == peek["initiated_by_id"]:
        return True
    employee = access.employee_of(actor)
    return employee is not None and employee.pk == peek["rm_id"]


def _load(actor, request_id, version, *, handler_only=False, same_person_possible=False):
    """Peek (unlocked), check who may look, take the locks in the documented order, check the
    version. Returns the locked request."""
    peek = _peek(request_id)
    if not _visible(actor, peek):
        raise RedemptionNotFound()
    if handler_only and not access.is_handler(actor):
        raise RedemptionNotAllowed()
    if same_person_possible and peek["initiated_by_id"] == actor.pk:
        _lock_rule()
        if not access.is_handler(actor):  # re-read inside the lock
            raise RedemptionNotAllowed()
    req = RedemptionRequest.objects.select_for_update().get(pk=request_id)
    if req.version != version:
        raise RedemptionVersionConflict()
    return req


def _lock_eligible_client(client_id) -> Client:
    client = Client.objects.select_for_update().get(pk=client_id)
    if not client.is_active:
        raise ClientInactive()
    if client.kyc_status != KycStatus.COMPLETED:
        raise ClientKycNotCompleted()
    return client


def _category(code) -> ProductCategory:
    if code not in REDEEMABLE_CATEGORIES:
        raise FieldValidationError(
            fields={"product_category": ["Choose lumpsum mutual fund, PMS, AIF or bonds."]}
        )
    category = ProductCategory.objects.filter(code=code, is_active=True).first()
    if category is None:
        raise FieldValidationError(
            fields={"product_category": ["This product category is not available."]}
        )
    return category


def _prior_authorization(source, ref, auth_date):
    ref = validation.text(ref, "prior_auth_ref", 300)
    if source == RequestSource.OPS_RECORDED_EXECUTED:
        errors = {}
        if not ref:
            errors["prior_auth_ref"] = [
                "The reference of the prior external authorization is required."
            ]
        if auth_date is None:
            errors["prior_auth_date"] = ["The date of the prior authorization is required."]
        if errors:
            raise FieldValidationError(fields=errors)
        validation.not_future(auth_date, "prior_auth_date", "The authorization date")
    elif ref or auth_date is not None:
        raise FieldValidationError(
            fields={
                "prior_auth_ref": [
                    "Prior authorization applies only to a redemption that was already executed."
                ]
            }
        )
    return ref, auth_date


# --- creation -----------------------------------------------------------------------------------


@transaction.atomic
def create_request(
    *,
    actor,
    client_id,
    product_category,
    requested_amount,
    request_date=None,
    note="",
    source=None,
    prior_auth_ref="",
    prior_auth_date=None,
):
    """An RM requests for their own client; an Operations handler records a request on behalf of
    any client (OPS_ON_BEHALF) or a redemption that was ALREADY executed externally
    (OPS_RECORDED_EXECUTED, which requires the reference and date of the prior authorization -
    approval in CFS afterwards is not a substitute for it). The RM stored on the request is the
    client's RM now and never changes."""
    handler = access.is_handler(actor)
    if not handler and not access.is_rm(actor):
        raise RedemptionNotAllowed()
    if handler:
        source = source or RequestSource.OPS_ON_BEHALF
        if source not in (RequestSource.OPS_ON_BEHALF, RequestSource.OPS_RECORDED_EXECUTED):
            raise FieldValidationError(fields={"source": ["Choose how the request arrived."]})
        client = Client.objects.filter(pk=client_id).first()
    else:
        if source not in (None, RequestSource.RM_REQUEST):
            raise FieldValidationError(
                fields={
                    "source": [
                        "Only Operations can record a request for the client "
                        "or an executed redemption."
                    ]
                }
            )
        source = RequestSource.RM_REQUEST
        client = Client.objects.filter(pk=client_id, assigned_rm=access.employee_of(actor)).first()
    if client is None or confidentiality.hidden_from(actor, client.pk):
        raise RedemptionNotFound()
    category = _category(product_category)
    value = validation.amount(requested_amount, "requested_amount")
    asked_on = validation.not_future(
        request_date or timezone.localdate(), "request_date", "The request date"
    )
    note = validation.text(note, "note", 300)
    auth_ref, auth_date = _prior_authorization(source, prior_auth_ref, prior_auth_date)
    client = _lock_eligible_client(client.pk)
    req = RedemptionRequest.objects.create(
        client=client,
        rm=client.assigned_rm,
        rm_assignment=ClientAssignment.objects.filter(client=client, ended_at__isnull=True).first(),
        product_category=category,
        source=source,
        requested_amount=value,
        request_date=asked_on,
        note=note,
        prior_auth_ref=auth_ref,
        prior_auth_date=auth_date,
        initiated_by=actor,
    )
    new = _snapshot(
        req, ("source", "requested_amount", "request_date", "prior_auth_ref", "prior_auth_date")
    )
    new.update(client=client.client_code, product_category=category.code, rm=client.assigned_rm_id)
    _write(req, actor, "submitted", to_status=S.SUBMITTED, reference=auth_ref, new=new)
    return req


# --- decisions by Operations --------------------------------------------------------------------


@transaction.atomic
def approve(
    *,
    actor,
    request_id,
    version,
    approved_amount,
    note="",
    decision_ref="",
    exception_reason="",
    exception_reference="",
):
    """Approve at most the requested amount. If the same Operations member initiated the request
    (OPS_ON_BEHALF / OPS_RECORDED_EXECUTED) the approval is allowed only as a recorded exception."""
    req = _load(actor, request_id, version, handler_only=True, same_person_possible=True)
    if req.status != S.SUBMITTED:
        raise RedemptionStateError()
    value = validation.amount(approved_amount, "approved_amount")
    if value > req.requested_amount:
        raise FieldValidationError(
            fields={
                "approved_amount": [
                    "The approved amount cannot be higher than the requested amount."
                ]
            }
        )
    note = validation.text(note, "note", 2000)
    ref = validation.text(decision_ref, "decision_ref", 300)
    exception = _same_person(
        "INITIATOR_APPROVER", actor, req.initiated_by_id, exception_reason, exception_reference
    )
    old = _snapshot(req, ("status", "approved_amount"))
    req.status, req.approved_amount = S.APPROVED, value
    req.decided_by, req.decided_at = actor, timezone.now()
    req.decision_note, req.decision_ref = note, ref
    req.version += 1
    req.save(
        update_fields=[
            "status",
            "approved_amount",
            "decided_by",
            "decided_at",
            "decision_note",
            "decision_ref",
            "version",
        ]
    )
    _write(
        req,
        actor,
        "approved",
        from_status=S.SUBMITTED,
        to_status=S.APPROVED,
        reason=note,
        reference=ref,
        old=old,
        new=_snapshot(req, ("status", "approved_amount")),
        exception=exception,
    )
    return req


def _decide_negatively(actor, request_id, version, reason, *, to, name):
    req = _load(actor, request_id, version, handler_only=True)
    if req.status != S.SUBMITTED:
        raise RedemptionStateError()
    reason = validation.reason(reason)
    req.status, req.decided_by, req.decided_at = to, actor, timezone.now()
    req.decision_note, req.decision_ref = reason, ""
    req.version += 1
    req.save(
        update_fields=[
            "status",
            "decided_by",
            "decided_at",
            "decision_note",
            "decision_ref",
            "version",
        ]
    )
    _write(
        req,
        actor,
        name,
        from_status=S.SUBMITTED,
        to_status=to,
        reason=reason,
        old={"status": S.SUBMITTED},
        new={"status": to},
    )
    return req


@transaction.atomic
def return_for_correction(*, actor, request_id, version, reason):
    """Send the request back to its initiator, who corrects and resubmits it."""
    return _decide_negatively(actor, request_id, version, reason, to=S.RETURNED, name="returned")


@transaction.atomic
def reject(*, actor, request_id, version, reason):
    """Final: a rejected request is never reopened."""
    return _decide_negatively(actor, request_id, version, reason, to=S.REJECTED, name="rejected")


# --- initiator actions --------------------------------------------------------------------------


@transaction.atomic
def resubmit(
    *,
    actor,
    request_id,
    version,
    requested_amount=None,
    product_category=None,
    note=None,
    prior_auth_ref=None,
    prior_auth_date=None,
):
    """The initiator corrects a RETURNED request and submits it again. The client must still be
    active with KYC COMPLETED. The earlier values stay in the event's old snapshot."""
    peek = _peek(request_id)
    if not _visible(actor, peek):
        raise RedemptionNotFound()
    if peek["initiated_by_id"] != actor.pk or not access.can_initiate(actor):
        raise RedemptionNotAllowed()
    req = RedemptionRequest.objects.select_for_update().get(pk=request_id)
    if req.version != version:
        raise RedemptionVersionConflict()
    if req.status != S.RETURNED:
        raise RedemptionStateError()
    category = _category(product_category) if product_category is not None else req.product_category
    value = (
        validation.amount(requested_amount, "requested_amount")
        if requested_amount is not None
        else req.requested_amount
    )
    new_note = validation.text(note, "note", 300) if note is not None else req.note
    auth_ref, auth_date = _prior_authorization(
        req.source,
        req.prior_auth_ref if prior_auth_ref is None else prior_auth_ref,
        req.prior_auth_date if prior_auth_date is None else prior_auth_date,
    )
    _lock_eligible_client(req.client_id)
    fields = (
        "status",
        "requested_amount",
        "product_category",
        "note",
        "prior_auth_ref",
        "prior_auth_date",
    )
    old = _snapshot(req, fields)
    old["product_category"] = req.product_category.code
    req.status, req.requested_amount, req.product_category = S.SUBMITTED, value, category
    req.note, req.prior_auth_ref, req.prior_auth_date = new_note, auth_ref, auth_date
    req.version += 1
    req.save(update_fields=[*fields, "version"])
    new = _snapshot(req, fields)
    new["product_category"] = category.code
    _write(
        req, actor, "resubmitted", from_status=S.RETURNED, to_status=S.SUBMITTED, old=old, new=new
    )
    return req


def _finish(req, actor, to, reason, name, from_status):
    req.status, req.closed_by, req.closed_at, req.close_reason = to, actor, timezone.now(), reason
    req.version += 1
    req.save(update_fields=["status", "closed_by", "closed_at", "close_reason", "version"])
    _write(
        req,
        actor,
        name,
        from_status=from_status,
        to_status=to,
        reason=reason,
        old={"status": from_status},
        new={"status": to},
    )
    return req


def _active_executions(req, statuses) -> bool:
    return req.executions.filter(status__in=statuses).exists()


@transaction.atomic
def cancel(*, actor, request_id, version, reason):
    """Before approval the initiator or any handler may cancel. An approved request is cancelled
    only by a handler and only while no execution is recorded or verified (then it is closed)."""
    peek = _peek(request_id)
    if not _visible(actor, peek):
        raise RedemptionNotFound()
    handler = access.is_handler(actor)
    if not handler and peek["initiated_by_id"] != actor.pk:
        raise RedemptionNotAllowed()
    req = RedemptionRequest.objects.select_for_update().get(pk=request_id)
    if req.version != version:
        raise RedemptionVersionConflict()
    if req.status in (S.SUBMITTED, S.RETURNED):
        pass
    elif req.status == S.APPROVED:
        if not handler:
            raise RedemptionNotAllowed()
        if _active_executions(req, (ExecutionStatus.RECORDED, ExecutionStatus.VERIFIED)):
            raise CancelBlocked()
    else:
        raise RedemptionStateError()
    reason = validation.reason(reason)
    return _finish(req, actor, S.CANCELLED, reason, "cancelled", req.status)


@transaction.atomic
def close(*, actor, request_id, version, reason):
    """A handler ends an APPROVED request: whatever part of the approved amount was not executed
    is abandoned. Blocked while any execution is still RECORDED (awaiting verification)."""
    req = _load(actor, request_id, version, handler_only=True)
    if req.status != S.APPROVED:
        raise RedemptionStateError()
    if _active_executions(req, (ExecutionStatus.RECORDED,)):
        raise CloseBlocked()
    reason = validation.reason(reason)
    return _finish(req, actor, S.CLOSED, reason, "closed", S.APPROVED)
