"""Service-level builders for the Phase 4 tests (real services, no ORM shortcuts)."""

from django.utils import timezone

from apps.redemptions import executions, services


def today():
    return timezone.localdate()


def make_approved(rm_emp, client, approver, *, amount="100000", approved=None, **extra):
    """An RM request approved by `approver` (a different person, so no exception is needed)."""
    req = services.create_request(
        actor=rm_emp.user,
        client_id=client.pk,
        product_category="LUMPSUM_MF",
        requested_amount=amount,
        **extra,
    )
    return services.approve(
        actor=approver, request_id=req.pk, version=req.version, approved_amount=approved or amount
    )


def rec(actor, req, amount="40000", ref="UTR 1", **extra):
    return executions.record_execution(
        actor=actor,
        request_id=req.pk,
        amount=amount,
        execution_date=extra.pop("execution_date", today()),
        reference=ref,
        **extra,
    )


def verify(actor, ex, **extra):
    return executions.verify_execution(actor=actor, execution_id=ex.pk, version=ex.version, **extra)


def reject(actor, ex, reason="Statement does not match", **extra):
    return executions.reject_execution(
        actor=actor, execution_id=ex.pk, version=ex.version, reason=reason, **extra
    )


def void(actor, ex, reason="Verified against the wrong folio", **extra):
    return executions.void_execution(
        actor=actor, execution_id=ex.pk, version=ex.version, reason=reason, **extra
    )


GOOD_EXCEPTION = {
    "exception_reason": "Only one Operations member is on duty today",
    "exception_reference": "Leave note 14 Nov",
}
