"""Phase 4: independent verification, rejection and voiding of executions, and outflow."""

from decimal import Decimal

import pytest

from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.redemptions import executions, services
from apps.redemptions.errors import (
    RedemptionNotAllowed,
    RedemptionNotFound,
    RedemptionStateError,
    RedemptionVersionConflict,
)
from apps.redemptions.models import RedemptionExecutionEvent
from apps.redemptions.selectors import amounts, verified_outflow_total
from apps.redemptions.tests.exec_helpers import make_approved, rec, reject, verify, void

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("open_recording")]


@pytest.fixture
def approved(kyc_client, rm_emp, ops_a):
    """Approved by ops_a; executions are recorded by ops_b and decided by ops_c (three people)."""
    return make_approved(rm_emp, kyc_client, ops_a)


def _events(ex):
    return list(RedemptionExecutionEvent.objects.filter(execution=ex).order_by("id"))


def test_a_different_handler_verifies_one_execution_and_the_others_are_untouched(
    approved, ops_b, ops_c
):
    first, second = rec(ops_b, approved, "30000", "UTR V1"), rec(ops_b, approved, "20000", "UTR V2")
    done = verify(ops_c, first, note="Matches the statement", decision_ref="Stmt 9")
    assert (done.status, done.verified_by_id, done.version) == ("VERIFIED", ops_c.pk, 2)
    assert (done.decision_note, done.decision_ref) == ("Matches the statement", "Stmt 9")
    assert done.verified_at is not None
    second.refresh_from_db()
    assert (second.status, second.verified_by_id, second.version) == ("RECORDED", None, 1)
    approved.refresh_from_db()
    assert approved.status == "APPROVED"  # verification never changes the request
    event = _events(done)[-1]
    assert (event.action, event.from_status, event.to_status, event.exception_kind) == (
        "redemption.execution_verified",
        "RECORDED",
        "VERIFIED",
        "",
    )
    assert (
        AuditLog.objects.filter(
            action="redemption.execution_verified", entity_id=str(done.pk)
        ).count()
        == 1
    )
    assert not AuditLog.objects.filter(action="redemption.same_person_exception").exists()


def test_each_execution_is_verified_independently_by_its_own_decision(approved, ops_b, ops_c):
    first, second = rec(ops_b, approved, "30000", "UTR I1"), rec(ops_b, approved, "20000", "UTR I2")
    verify(ops_c, second)
    reject(ops_c, first)
    first.refresh_from_db()
    second.refresh_from_db()
    assert (first.status, second.status) == ("REJECTED", "VERIFIED")
    assert verified_outflow_total(approved) == Decimal("20000.00")


def test_rejection_needs_a_reason_and_releases_the_execution(approved, ops_b, ops_c):
    ex = rec(ops_b, approved, "30000", "UTR J1")
    for reason in ("", "   ", "no"):
        with pytest.raises(FieldValidationError):
            reject(ops_c, ex, reason=reason)
    done = reject(ops_c, ex, reason="Amount differs from the statement")
    assert (done.status, done.decision_note, done.verified_by_id) == (
        "REJECTED",
        "Amount differs from the statement",
        ops_c.pk,
    )
    assert _events(done)[-1].action == "redemption.execution_rejected"
    assert amounts(approved)["reserved"] == Decimal("0.00")


def test_voiding_corrects_a_verified_execution_and_it_stops_being_outflow(approved, ops_b, ops_c):
    ex = verify(ops_c, rec(ops_b, approved, "30000", "UTR K1"))
    assert verified_outflow_total(approved) == Decimal("30000.00")
    for reason in ("", "too short"):
        with pytest.raises(FieldValidationError):
            void(ops_b, ex, reason=reason)  # at least 10 characters
    done = void(ops_b, ex, reason="Verified against the wrong folio")
    assert (done.status, done.void_reason, done.voided_by_id) == (
        "VOIDED",
        "Verified against the wrong folio",
        ops_b.pk,
    )
    assert (done.verified_by_id, done.verified_at) == (ops_c.pk, ex.verified_at)  # history kept
    assert verified_outflow_total(approved) == Decimal("0.00")
    event = _events(done)[-1]
    assert (event.action, event.from_status, event.to_status) == (
        "redemption.execution_voided",
        "VERIFIED",
        "VOIDED",
    )


def test_a_verified_execution_can_be_voided_even_after_the_request_is_closed(
    approved, ops_b, ops_c, ops_a
):
    ex = verify(ops_c, rec(ops_b, approved, "30000", "UTR L1"))
    closed = services.close(
        actor=ops_a,
        request_id=approved.pk,
        version=approved.version,
        reason="Client has what they need",
    )
    assert closed.status == "CLOSED"
    assert void(ops_b, ex).status == "VOIDED"
    assert verified_outflow_total(closed) == Decimal("0.00")


def test_only_the_allowed_transitions_are_possible(approved, ops_b, ops_c):
    ex = rec(ops_b, approved, "30000", "UTR M1")
    with pytest.raises(RedemptionStateError):
        void(ops_c, ex)  # not verified yet
    verified = verify(ops_c, ex)
    with pytest.raises(RedemptionStateError):
        verify(ops_c, verified)
    with pytest.raises(RedemptionStateError):
        reject(ops_c, verified)
    voided = void(ops_b, verified)
    for call in (
        lambda: verify(ops_c, voided),
        lambda: reject(ops_c, voided),
        lambda: void(ops_b, voided),
    ):
        with pytest.raises(RedemptionStateError):
            call()
    rejected = reject(ops_c, rec(ops_b, approved, "10000", "UTR M2"))
    for call in (lambda: verify(ops_c, rejected), lambda: void(ops_b, rejected)):
        with pytest.raises(RedemptionStateError):
            call()


def test_a_stale_version_is_refused(approved, ops_b, ops_c):
    ex = rec(ops_b, approved, "30000", "UTR N1")
    verify(ops_c, ex)
    with pytest.raises(RedemptionVersionConflict):
        executions.reject_execution(
            actor=ops_c,
            execution_id=ex.pk,
            version=ex.version,
            reason="A decision was already taken",
        )


def test_only_handlers_decide_and_strangers_do_not_see_the_execution(
    approved, ops_b, ops_c, rm_emp, rm2_emp, make_handler
):
    ex = rec(ops_b, approved, "30000", "UTR O1")
    verified = verify(ops_c, rec(ops_b, approved, "10000", "UTR O2"))
    insurance = make_handler("ins-o1@example.com", code="INS")
    for call in (lambda a: verify(a, ex), lambda a: reject(a, ex), lambda a: void(a, verified)):
        with pytest.raises(RedemptionNotAllowed):
            call(rm_emp.user)  # the RM sees the request, but is not a handler
        with pytest.raises(RedemptionNotFound):
            call(rm2_emp.user)
        with pytest.raises(RedemptionNotFound):
            call(insurance)
    with pytest.raises(RedemptionNotFound):
        executions.verify_execution(actor=ops_c, execution_id=424242, version=1)
    ex.refresh_from_db()
    assert ex.status == "RECORDED"


def test_a_decision_by_different_people_needs_no_exception_and_stores_none(approved, ops_b, ops_c):
    ex = rec(ops_b, approved, "30000", "UTR P1")
    done = verify(
        ops_c,
        ex,
        exception_reason="This text must be ignored here",
        exception_reference="Ignored reference",
    )
    last = _events(done)[-1]
    assert (
        last.exception_kind,
        last.exception_reason,
        last.exception_reference,
        last.eligible_count,
    ) == ("", "", "", None)
    assert not AuditLog.objects.filter(action="redemption.same_person_exception").exists()


def test_the_approver_voiding_someone_elses_verification_needs_no_exception(
    approved, ops_a, ops_b, ops_c
):
    ex = verify(ops_c, rec(ops_b, approved, "30000", "UTR Q1"))
    assert void(ops_a, ex).status == "VOIDED"  # not one of the four same-person cases
    assert _events(ex)[-1].exception_kind == ""
