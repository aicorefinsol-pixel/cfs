"""Phase 3: approval, return, rejection, resubmission, cancellation, closure and the same-person
exception. Services only - the database rules are covered by test_db_*.py."""

from decimal import Decimal

import pytest
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.clients.models import Client
from apps.core.errors import FieldValidationError
from apps.crm.models import BusinessTransaction
from apps.org.models import Employee
from apps.redemptions import services
from apps.redemptions.errors import (
    CancelBlocked,
    ClientInactive,
    ClientKycNotCompleted,
    CloseBlocked,
    RedemptionNotAllowed,
    RedemptionNotFound,
    RedemptionStateError,
    RedemptionVersionConflict,
)
from apps.redemptions.models import RedemptionRequest, RedemptionRequestEvent
from apps.redemptions.tests.support import execution_in, new_execution, refused

pytestmark = pytest.mark.django_db
BASE = {"product_category": "LUMPSUM_MF", "requested_amount": "100000"}
GOOD_EXCEPTION = {
    "exception_reason": "I am the only Operations member on duty today",
    "exception_reference": "Leave note 14 Nov",
}


def _by_rm(rm_emp, client, **extra):
    return services.create_request(actor=rm_emp.user, client_id=client.pk, **{**BASE, **extra})


def _by_ops(ops, client, **extra):
    return services.create_request(actor=ops, client_id=client.pk, **{**BASE, **extra})


def _approve(actor, req, amount="100000", **extra):
    return services.approve(
        actor=actor, request_id=req.pk, version=req.version, approved_amount=amount, **extra
    )


def _events(req):
    return list(RedemptionRequestEvent.objects.filter(request=req).order_by("id"))


# --- approval -----------------------------------------------------------------------------------


def test_a_handler_approves_up_to_the_requested_amount_and_the_amounts_stay_separate(
    kyc_client, rm_emp, ops_a
):
    req = _by_rm(rm_emp, kyc_client)
    done = _approve(ops_a, req, "80000.25", note="Documents checked", decision_ref="Mail 55")
    assert (done.status, done.approved_amount, done.requested_amount) == (
        "APPROVED",
        Decimal("80000.25"),
        Decimal("100000.00"),
    )
    assert (done.decided_by_id, done.decision_note, done.decision_ref, done.version) == (
        ops_a.pk,
        "Documents checked",
        "Mail 55",
        2,
    )
    assert done.decided_at is not None and done.rm_id == rm_emp.pk
    submitted, approved = _events(done)
    assert (approved.action, approved.from_status, approved.to_status) == (
        "redemption.approved",
        "SUBMITTED",
        "APPROVED",
    )
    assert approved.snapshot_old["approved_amount"] is None
    assert approved.snapshot_new["approved_amount"] == "80000.25"
    assert approved.exception_kind == "" and approved.eligible_count is None
    assert AuditLog.objects.filter(action="redemption.approved", entity_id=str(req.pk)).count() == 1
    assert submitted.action == "redemption.submitted"


@pytest.mark.parametrize("amount", ["100000.01", "0", "-5", "abc", None, "1.234"])
def test_the_approved_amount_cannot_exceed_the_requested_amount(kyc_client, rm_emp, ops_a, amount):
    req = _by_rm(rm_emp, kyc_client)
    with pytest.raises(FieldValidationError) as error:
        _approve(ops_a, req, amount)
    assert "approved_amount" in error.value.fields
    req.refresh_from_db()
    assert (req.status, req.approved_amount) == ("SUBMITTED", None)


def test_only_handlers_approve_and_strangers_do_not_even_see_the_request(
    kyc_client, rm_emp, rm2_emp, ops_a, make_handler
):
    req = _by_rm(rm_emp, kyc_client)
    with pytest.raises(RedemptionNotAllowed):
        _approve(rm_emp.user, req)  # the RM sees it but is not a handler
    with pytest.raises(RedemptionNotFound):
        _approve(rm2_emp.user, req)  # another RM: no existence leak
    insurance = make_handler("ins-l1@example.com", code="INS")
    with pytest.raises(RedemptionNotFound):
        _approve(insurance, req)
    with pytest.raises(RedemptionNotFound):
        services.approve(actor=ops_a, request_id=987654, version=1, approved_amount="1")
    req.refresh_from_db()
    assert req.status == "SUBMITTED"


def test_a_stale_version_and_a_second_decision_are_refused(kyc_client, rm_emp, ops_a, ops_b):
    req = _by_rm(rm_emp, kyc_client)
    stale = req.version
    done = _approve(ops_a, req)
    with pytest.raises(RedemptionVersionConflict):
        services.approve(actor=ops_b, request_id=req.pk, version=stale, approved_amount="1")
    with pytest.raises(RedemptionStateError):  # fresh version, but it is no longer SUBMITTED
        _approve(ops_b, done)


def test_a_handler_who_loses_eligibility_can_no_longer_act(kyc_client, rm_emp, ops_a):
    req = _by_rm(rm_emp, kyc_client)
    Employee.objects.filter(user=ops_a).update(is_active=False)
    reloaded = type(ops_a).objects.get(pk=ops_a.pk)  # a new request loads the user afresh
    with pytest.raises((RedemptionNotAllowed, RedemptionNotFound)):
        _approve(reloaded, req)


# --- the same-person exception ------------------------------------------------------------------


def test_the_initiating_operations_member_can_approve_only_with_a_recorded_exception(
    kyc_client, ops_a
):
    req = _by_ops(ops_a, kyc_client)
    for bad in (
        {},
        {"exception_reason": "too short", "exception_reference": "Ref"},
        {"exception_reason": "A long enough reason here"},
        {"exception_reason": "A long enough reason here", "exception_reference": "  "},
        {"exception_reason": " " * 20, "exception_reference": "Ref"},
    ):
        with pytest.raises(FieldValidationError) as error:
            _approve(ops_a, req, **bad)
        assert error.value.code == "exception_required"
        assert set(error.value.fields) <= {"exception_reason", "exception_reference"}
    req.refresh_from_db()
    assert (req.status, len(_events(req))) == ("SUBMITTED", 1)  # nothing was written


def test_a_single_operations_member_is_recorded_as_a_single_member_exception(kyc_client, ops_a):
    req = _by_ops(ops_a, kyc_client)
    done = _approve(ops_a, req, **GOOD_EXCEPTION)
    assert done.status == "APPROVED"
    event = _events(done)[-1]
    assert (event.exception_kind, event.eligible_count) == ("INITIATOR_APPROVER", 1)
    assert event.exception_reason == GOOD_EXCEPTION["exception_reason"]
    assert event.exception_reference == GOOD_EXCEPTION["exception_reference"]
    loud = AuditLog.objects.filter(action="redemption.same_person_exception", entity_id=str(req.pk))
    assert loud.count() == 1 and loud.first().new_value["eligible_count"] == 1
    assert AuditLog.objects.filter(action="redemption.approved", entity_id=str(req.pk)).count() == 1


def test_with_two_handlers_the_same_person_is_still_allowed_but_flagged_as_avoidable(
    kyc_client, ops_a, ops_b
):
    req = _by_ops(ops_a, kyc_client)
    done = _approve(ops_a, req, **GOOD_EXCEPTION)
    event = _events(done)[-1]
    assert (event.exception_kind, event.eligible_count) == ("INITIATOR_APPROVER", 2)


def test_a_different_handler_needs_no_exception_and_any_text_supplied_is_not_stored(
    kyc_client, ops_a, ops_b
):
    req = _by_ops(ops_a, kyc_client)
    done = _approve(ops_b, req, **GOOD_EXCEPTION)
    event = _events(done)[-1]
    assert (
        event.exception_kind,
        event.exception_reason,
        event.exception_reference,
        event.eligible_count,
    ) == ("", "", "", None)
    assert not AuditLog.objects.filter(action="redemption.same_person_exception").exists()


def test_an_rm_initiated_request_never_needs_an_exception(kyc_client, rm_emp, ops_a):
    req = _by_rm(rm_emp, kyc_client)
    assert _events(_approve(ops_a, req))[-1].exception_kind == ""


# --- return, reject, resubmit -------------------------------------------------------------------


def test_returning_needs_a_reason_and_the_initiator_can_correct_and_resubmit(
    kyc_client, rm_emp, ops_a
):
    req = _by_rm(rm_emp, kyc_client)
    for reason in ("", "   ", "no"):
        with pytest.raises(FieldValidationError):
            services.return_for_correction(
                actor=ops_a, request_id=req.pk, version=req.version, reason=reason
            )
    returned = services.return_for_correction(
        actor=ops_a, request_id=req.pk, version=req.version, reason="Amount does not match form"
    )
    assert (returned.status, returned.decision_note, returned.decided_by_id) == (
        "RETURNED",
        "Amount does not match form",
        ops_a.pk,
    )
    again = services.resubmit(
        actor=rm_emp.user,
        request_id=req.pk,
        version=returned.version,
        requested_amount="90000",
        product_category="PMS",
        note="Corrected as the form says",
    )
    assert (again.status, again.requested_amount, again.product_category.code) == (
        "SUBMITTED",
        Decimal("90000.00"),
        "PMS",
    )
    assert (again.rm_id, again.initiated_by_id, again.version) == (rm_emp.pk, rm_emp.user.pk, 3)
    last = _events(again)[-1]
    assert (last.action, last.from_status, last.to_status) == (
        "redemption.resubmitted",
        "RETURNED",
        "SUBMITTED",
    )
    assert last.snapshot_old["requested_amount"] == "100000.00"
    assert last.snapshot_old["product_category"] == "LUMPSUM_MF"
    assert last.snapshot_new["requested_amount"] == "90000.00"
    assert last.snapshot_new["product_category"] == "PMS"
    approved = _approve(ops_a, again, "90000")
    assert approved.status == "APPROVED"  # the cycle can complete


def test_rejection_is_final(kyc_client, rm_emp, ops_a):
    req = _by_rm(rm_emp, kyc_client)
    rejected = services.reject(
        actor=ops_a, request_id=req.pk, version=req.version, reason="Client is not eligible"
    )
    assert rejected.status == "REJECTED"
    for call in (
        lambda: _approve(ops_a, rejected),
        lambda: services.return_for_correction(
            actor=ops_a, request_id=req.pk, version=rejected.version, reason="again"
        ),
        lambda: services.resubmit(actor=rm_emp.user, request_id=req.pk, version=rejected.version),
        lambda: services.cancel(
            actor=ops_a, request_id=req.pk, version=rejected.version, reason="again"
        ),
    ):
        with pytest.raises(RedemptionStateError):
            call()
    with pytest.raises(FieldValidationError):
        services.reject(actor=ops_a, request_id=_by_rm(rm_emp, kyc_client).pk, version=1, reason="")


def test_only_handlers_return_or_reject(kyc_client, rm_emp):
    req = _by_rm(rm_emp, kyc_client)
    for action in (services.return_for_correction, services.reject):
        with pytest.raises(RedemptionNotAllowed):
            action(actor=rm_emp.user, request_id=req.pk, version=req.version, reason="Not me")


def test_only_the_initiator_resubmits_and_only_a_returned_request(
    kyc_client, rm_emp, rm2_emp, ops_a, ops_b
):
    req = _by_rm(rm_emp, kyc_client)
    with pytest.raises(RedemptionStateError):  # not returned yet
        services.resubmit(actor=rm_emp.user, request_id=req.pk, version=req.version)
    returned = services.return_for_correction(
        actor=ops_a, request_id=req.pk, version=req.version, reason="Please correct"
    )
    with pytest.raises(RedemptionNotAllowed):  # a handler who is not the initiator
        services.resubmit(actor=ops_b, request_id=req.pk, version=returned.version)
    with pytest.raises(RedemptionNotFound):  # an unrelated RM
        services.resubmit(actor=rm2_emp.user, request_id=req.pk, version=returned.version)
    with pytest.raises(RedemptionVersionConflict):
        services.resubmit(actor=rm_emp.user, request_id=req.pk, version=returned.version - 1)


def test_the_initiating_rm_keeps_authority_after_the_client_is_reassigned(
    kyc_client, rm_emp, rm2_emp, ops_a
):
    req = _by_rm(rm_emp, kyc_client)
    returned = services.return_for_correction(
        actor=ops_a, request_id=req.pk, version=req.version, reason="Please correct"
    )
    Client.objects.filter(pk=kyc_client.pk).update(assigned_rm=rm2_emp)
    again = services.resubmit(actor=rm_emp.user, request_id=req.pk, version=returned.version)
    assert (again.status, again.rm_id) == ("SUBMITTED", rm_emp.pk)


def test_an_operations_initiator_resubmits_their_own_returned_request(kyc_client, ops_a, ops_b):
    req = _by_ops(ops_a, kyc_client)
    returned = services.return_for_correction(
        actor=ops_b, request_id=req.pk, version=req.version, reason="Please correct"
    )
    assert (
        services.resubmit(actor=ops_a, request_id=req.pk, version=returned.version).status
        == "SUBMITTED"
    )


def test_resubmission_rechecks_kyc_and_the_active_client_and_rolls_back(kyc_client, rm_emp, ops_a):
    req = _by_rm(rm_emp, kyc_client)
    returned = services.return_for_correction(
        actor=ops_a, request_id=req.pk, version=req.version, reason="Please correct"
    )
    Client.objects.filter(pk=kyc_client.pk).update(kyc_status="PENDING", kyc_completed_on=None)
    with pytest.raises(ClientKycNotCompleted):
        services.resubmit(
            actor=rm_emp.user, request_id=req.pk, version=returned.version, requested_amount="5000"
        )
    Client.objects.filter(pk=kyc_client.pk).update(kyc_status="COMPLETED", is_active=False)
    with pytest.raises(ClientInactive):
        services.resubmit(actor=rm_emp.user, request_id=req.pk, version=returned.version)
    req.refresh_from_db()
    assert (req.status, req.requested_amount, len(_events(req))) == (
        "RETURNED",
        Decimal("100000.00"),
        2,
    )


def test_resubmission_validates_like_creation(kyc_client, rm_emp, ops_a):
    req = _by_rm(rm_emp, kyc_client)
    returned = services.return_for_correction(
        actor=ops_a, request_id=req.pk, version=req.version, reason="Please correct"
    )
    for bad in (
        {"requested_amount": "0"},
        {"product_category": "SIP"},
        {"note": "x" * 301},
        {"prior_auth_ref": "Signed form"},
    ):
        with pytest.raises(FieldValidationError):
            services.resubmit(actor=rm_emp.user, request_id=req.pk, version=returned.version, **bad)


def test_resubmitting_an_executed_request_keeps_its_prior_authorization(kyc_client, ops_a, ops_b):
    earlier = timezone.localdate()
    req = _by_ops(
        ops_a,
        kyc_client,
        source="OPS_RECORDED_EXECUTED",
        prior_auth_ref="Signed form 12",
        prior_auth_date=earlier,
    )
    returned = services.return_for_correction(
        actor=ops_b, request_id=req.pk, version=req.version, reason="Date is unclear"
    )
    again = services.resubmit(
        actor=ops_a, request_id=req.pk, version=returned.version, note="Date clarified"
    )
    assert (again.prior_auth_ref, again.prior_auth_date, again.source) == (
        "Signed form 12",
        earlier,
        "OPS_RECORDED_EXECUTED",
    )


# --- cancel and close ---------------------------------------------------------------------------


def test_the_initiator_or_a_handler_cancels_before_approval(kyc_client, rm_emp, rm2_emp, ops_a):
    mine = _by_rm(rm_emp, kyc_client)
    done = services.cancel(
        actor=rm_emp.user,
        request_id=mine.pk,
        version=mine.version,
        reason="Client changed their mind",
    )
    assert (done.status, done.close_reason, done.closed_by_id) == (
        "CANCELLED",
        "Client changed their mind",
        rm_emp.user.pk,
    )
    assert _events(done)[-1].action == "redemption.cancelled"
    other = _by_rm(rm_emp, kyc_client)
    with pytest.raises(RedemptionNotFound):
        services.cancel(
            actor=rm2_emp.user,
            request_id=other.pk,
            version=other.version,
            reason="Not mine to cancel",
        )
    assert (
        services.cancel(
            actor=ops_a, request_id=other.pk, version=other.version, reason="Duplicate request"
        ).status
        == "CANCELLED"
    )
    returned = _by_rm(rm_emp, kyc_client)
    returned = services.return_for_correction(
        actor=ops_a, request_id=returned.pk, version=returned.version, reason="Please correct"
    )
    assert (
        services.cancel(
            actor=rm_emp.user,
            request_id=returned.pk,
            version=returned.version,
            reason="No longer needed",
        ).status
        == "CANCELLED"
    )
    with pytest.raises(FieldValidationError):
        fresh = _by_rm(rm_emp, kyc_client)
        services.cancel(actor=rm_emp.user, request_id=fresh.pk, version=fresh.version, reason="")


def test_an_approved_request_is_cancelled_only_by_a_handler_and_only_without_executions(
    kyc_client, rm_emp, ops_a, ops_b
):
    approved = _approve(ops_a, _by_rm(rm_emp, kyc_client))
    with pytest.raises(RedemptionNotAllowed):
        services.cancel(
            actor=rm_emp.user,
            request_id=approved.pk,
            version=approved.version,
            reason="RM cannot cancel approved",
        )
    execution = new_execution(approved, ops_a)
    with pytest.raises(CancelBlocked):  # recorded
        services.cancel(
            actor=ops_b,
            request_id=approved.pk,
            version=approved.version,
            reason="Still has an execution",
        )
    from apps.redemptions.tests.support import move_execution

    move_execution(execution, "VERIFIED", ops_b)
    with pytest.raises(CancelBlocked):  # verified
        services.cancel(
            actor=ops_b,
            request_id=approved.pk,
            version=approved.version,
            reason="Still has an execution",
        )
    clean = _approve(ops_a, _by_rm(rm_emp, kyc_client))
    execution_in("REJECTED", clean, ops_a, ref="UTR L9")
    assert (
        services.cancel(
            actor=ops_b, request_id=clean.pk, version=clean.version, reason="Nothing was executed"
        ).status
        == "CANCELLED"
    )


def test_closing_is_for_handlers_blocked_by_recorded_executions_and_final(
    kyc_client, rm_emp, ops_a, ops_b
):
    req = _by_rm(rm_emp, kyc_client)
    with pytest.raises(RedemptionStateError):  # not approved yet
        services.close(actor=ops_a, request_id=req.pk, version=req.version, reason="Too early")
    approved = _approve(ops_a, req, "60000")
    with pytest.raises(RedemptionNotAllowed):
        services.close(
            actor=rm_emp.user,
            request_id=approved.pk,
            version=approved.version,
            reason="RM cannot close",
        )
    execution = new_execution(approved, ops_a, amount="20000")
    with pytest.raises(CloseBlocked) as error:
        services.close(
            actor=ops_b,
            request_id=approved.pk,
            version=approved.version,
            reason="Waiting execution",
        )
    assert error.value.code == "close_blocked_pending_executions"
    from apps.redemptions.tests.support import move_execution

    move_execution(execution, "VERIFIED", ops_b)
    with pytest.raises(FieldValidationError):
        services.close(actor=ops_b, request_id=approved.pk, version=approved.version, reason="")
    closed = services.close(
        actor=ops_b,
        request_id=approved.pk,
        version=approved.version,
        reason="Client has what they need",
    )
    assert (closed.status, closed.approved_amount) == ("CLOSED", Decimal("60000.00"))
    assert _events(closed)[-1].action == "redemption.closed"
    assert refused(lambda: new_execution(closed, ops_a, ref="UTR L10"))  # no new executions
    with pytest.raises(RedemptionStateError):
        services.close(actor=ops_b, request_id=closed.pk, version=closed.version, reason="again")


def test_the_full_lifecycle_never_touches_transactions_or_the_client(kyc_client, rm_emp, ops_a):
    version = Client.objects.get(pk=kyc_client.pk).version
    req = _approve(ops_a, _by_rm(rm_emp, kyc_client), "70000")
    services.close(actor=ops_a, request_id=req.pk, version=req.version, reason="Done with it")
    assert BusinessTransaction.objects.count() == 0
    client = Client.objects.get(pk=kyc_client.pk)
    assert (client.version, client.assigned_rm_id) == (version, rm_emp.pk)
    assert RedemptionRequest.objects.get(pk=req.pk).requested_amount == Decimal("100000.00")
