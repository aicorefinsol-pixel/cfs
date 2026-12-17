"""Operational API read side (Package 7): who may read requests / executions, and the action hints.

Reads follow the services' own visibility rule (`services._visible`): the Operations handlers, the
person who initiated the request, and the request's frozen RM; plus, read-only, the holders of the
existing `clients.view_all_clients` permission (Admin, Boss, MIS). The `can_*` flags are hints for
the screens (all False for those read-only roles); every service re-decides permission, state and
version when the action is posted, and the views turn the services' 404 for a record the caller
may read into a 403.
"""

from django.db.models import Q

from apps.clients import confidentiality
from apps.clients import perms as client_perms

from . import access
from .models import ExecutionStatus, RedemptionExecution, RedemptionRequest, RequestStatus
from .privacy import person_name
from .selectors import amounts, reserved_total

S = RequestStatus


def _reader_filter(user, prefix=""):
    """None for a handler (reads all), a Q for everyone else, False for nobody."""
    if user is None or not user.is_authenticated or not user.is_active:
        return False
    if access.is_handler(user) or user.has_perm(client_perms.VIEW_ALL_CLIENTS):
        return None  # read-only for the view-all roles: the action hints below stay False
    employee = access.employee_of(user)
    found = Q(**{f"{prefix}initiated_by": user})
    if employee is not None:
        found |= Q(**{f"{prefix}rm": employee})
    return found


def visible_requests(user):
    qs = RedemptionRequest.objects.select_related(
        "client",
        "product_category",
        "rm",
        "initiated_by__employee",
        "decided_by__employee",
        "closed_by__employee",
    )
    qs = confidentiality.hide(qs, user)
    scope = _reader_filter(user)
    if scope is False:
        return qs.none()
    return qs if scope is None else qs.filter(scope)


def visible_executions(user):
    qs = RedemptionExecution.objects.select_related(
        "request",
        "request__client",
        "request__product_category",
        "submitted_by__employee",
        "verified_by__employee",
        "voided_by__employee",
    )
    qs = confidentiality.hide(qs, user, "request__client_id")
    scope = _reader_filter(user, "request__")
    if scope is False:
        return qs.none()
    return qs if scope is None else qs.filter(scope)


def capabilities(user) -> dict:
    handler = bool(user and user.is_authenticated and access.is_handler(user))
    rm = bool(user and user.is_authenticated and access.is_rm(user))
    viewer = bool(
        user
        and user.is_authenticated
        and user.is_active
        and user.has_perm(client_perms.VIEW_ALL_CLIENTS)
    )
    return {
        "can_handle": handler,
        "is_rm": rm,
        "can_create": handler or rm,
        "can_view": handler or rm or viewer,
    }


def request_flags(req, user) -> dict:
    handler = access.is_handler(user)
    initiator = req.initiated_by_id == user.pk
    executions = req.executions.all()
    recorded = executions.filter(status=ExecutionStatus.RECORDED).exists()
    reserved = executions.filter(
        status__in=(ExecutionStatus.RECORDED, ExecutionStatus.VERIFIED)
    ).exists()
    submitted = req.status == S.SUBMITTED
    approved = req.status == S.APPROVED
    return {
        "can_approve": handler and submitted,
        "can_return": handler and submitted,
        "can_reject": handler and submitted,
        "can_resubmit": initiator and access.can_initiate(user) and req.status == S.RETURNED,
        "can_cancel": bool(
            ((handler or initiator) and req.status in (S.SUBMITTED, S.RETURNED))
            or (handler and approved and not reserved)
        ),
        "can_close": handler and approved and not recorded,
        "can_record_execution": bool(
            handler and approved and reserved_total(req) < (req.approved_amount or 0)
        ),
    }


def execution_flags(ex, user) -> dict:
    handler = access.is_handler(user)
    return {
        "can_verify": handler and ex.status == ExecutionStatus.RECORDED,
        "can_reject": handler and ex.status == ExecutionStatus.RECORDED,
        "can_void": handler and ex.status == ExecutionStatus.VERIFIED,
    }


def request_row(req, user) -> dict:
    return {
        "id": req.pk,
        "status": req.status,
        "source": req.source,
        "client": {"id": req.client_id, "code": req.client.client_code, "name": req.client.name},
        "product_category": req.product_category.code,
        "request_date": req.request_date,
        "note": req.note,
        "prior_auth_ref": req.prior_auth_ref,
        "prior_auth_date": req.prior_auth_date,
        "rm": {"name": req.rm.full_name},
        "initiated_by_name": person_name(req.initiated_by),
        "initiated_at": req.initiated_at,
        "decided_by_name": person_name(req.decided_by) if req.decided_by_id else None,
        "decided_at": req.decided_at,
        "decision_note": req.decision_note,
        "decision_ref": req.decision_ref,
        "closed_by_name": person_name(req.closed_by) if req.closed_by_id else None,
        "closed_at": req.closed_at,
        "close_reason": req.close_reason,
        "version": req.version,
        "amounts": amounts(req),
        **request_flags(req, user),
    }


def execution_row(ex, user) -> dict:
    req = ex.request
    return {
        "id": ex.pk,
        "request": ex.request_id,
        "status": ex.status,
        "amount": ex.amount,
        "execution_date": ex.execution_date,
        "reference": ex.reference,
        "evidence_note": ex.evidence_note,
        "submitted_by_name": person_name(ex.submitted_by),
        "submitted_at": ex.submitted_at,
        "verified_by_name": person_name(ex.verified_by) if ex.verified_by_id else None,
        "verified_at": ex.verified_at,
        "decision_note": ex.decision_note,
        "decision_ref": ex.decision_ref,
        "voided_by_name": person_name(ex.voided_by) if ex.voided_by_id else None,
        "voided_at": ex.voided_at,
        "void_reason": ex.void_reason,
        "version": ex.version,
        "client": {"id": req.client_id, "code": req.client.client_code, "name": req.client.name},
        "product_category": req.product_category.code,
        **execution_flags(ex, user),
    }
