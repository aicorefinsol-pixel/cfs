"""Phase 4: the same-person exceptions on executions - APPROVER_VERIFIER, RECORDER_VERIFIER,
VERIFIER_VOIDER (and several at once). Evidence: reason >= 10 characters, a reference, the number
of eligible handlers; one event row per kind; a loud audit record per kind."""

import pytest
from django.db import connection, transaction

from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.org.models import Employee
from apps.redemptions import services
from apps.redemptions.models import RedemptionExecution, RedemptionExecutionEvent
from apps.redemptions.tests.exec_helpers import (
    GOOD_EXCEPTION,
    make_approved,
    rec,
    reject,
    verify,
    void,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("open_recording")]
BAD_EVIDENCE = [
    {},
    {"exception_reason": "too short", "exception_reference": "Ref"},
    {"exception_reason": "A long enough reason here"},
    {"exception_reason": "A long enough reason here", "exception_reference": "   "},
    {"exception_reason": " " * 20, "exception_reference": "Ref"},
]


@pytest.fixture
def approved(kyc_client, rm_emp, ops_a):
    return make_approved(rm_emp, kyc_client, ops_a)  # approver = ops_a


def _events(ex):
    return list(RedemptionExecutionEvent.objects.filter(execution=ex).order_by("id"))


def _kinds(ex):
    return [e.exception_kind for e in _events(ex) if e.exception_kind]


def _commit_check():
    """Run the deferred database rules now (they otherwise run at commit)."""
    with connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cur.execute("SET CONSTRAINTS ALL DEFERRED")


@pytest.mark.parametrize("decision", [verify, reject])
@pytest.mark.parametrize(
    "who, kind", [("approver", "APPROVER_VERIFIER"), ("recorder", "RECORDER_VERIFIER")]
)
def test_the_approver_or_the_recorder_deciding_needs_a_recorded_exception(
    approved, ops_a, ops_b, ops_c, decision, who, kind
):
    ex = rec(ops_b, approved, "30000", "UTR E1")
    actor = ops_a if who == "approver" else ops_b
    for bad in BAD_EVIDENCE:
        with pytest.raises(FieldValidationError) as error:
            decision(actor, ex, **bad)
        assert error.value.code == "exception_required"
    ex.refresh_from_db()
    assert (ex.status, len(_events(ex))) == ("RECORDED", 1)  # nothing was written
    done = decision(actor, ex, **GOOD_EXCEPTION)
    assert done.status in ("VERIFIED", "REJECTED") and done.verified_by_id == actor.pk
    last = _events(done)[-1]
    assert (last.exception_kind, last.eligible_count) == (kind, 3)  # ops_a, ops_b, ops_c
    assert last.exception_reason == GOOD_EXCEPTION["exception_reason"]
    assert last.exception_reference == GOOD_EXCEPTION["exception_reference"]
    loud = AuditLog.objects.filter(
        action="redemption.same_person_exception",
        entity_type="redemption_execution",
        entity_id=str(done.pk),
    )
    assert loud.count() == 1 and loud.first().new_value["kind"] == kind
    _commit_check()  # the database accepts it because the event exists


def test_the_verifier_voiding_their_own_verification_needs_a_recorded_exception(
    approved, ops_b, ops_c
):
    ex = verify(ops_c, rec(ops_b, approved, "30000", "UTR E2"))
    for bad in BAD_EVIDENCE:
        with pytest.raises(FieldValidationError) as error:
            void(ops_c, ex, **bad)
        assert error.value.code == "exception_required"
    ex.refresh_from_db()
    assert ex.status == "VERIFIED"
    done = void(ops_c, ex, **GOOD_EXCEPTION)
    assert done.status == "VOIDED"
    assert _events(done)[-1].exception_kind == "VERIFIER_VOIDER"
    _commit_check()


def test_several_kinds_at_once_give_one_event_row_and_one_audit_record_per_kind(approved, ops_a):
    ex = rec(ops_a, approved, "30000", "UTR E3")  # ops_a approved AND recorded ...
    done = verify(ops_a, ex, **GOOD_EXCEPTION)  # ... and now verifies: two kinds apply
    rows = _events(done)[-2:]
    assert [r.exception_kind for r in rows] == ["RECORDER_VERIFIER", "APPROVER_VERIFIER"]
    assert [r.action for r in rows] == [
        "redemption.execution_verified",
        "redemption.exception_noted",
    ]
    assert all(r.exception_reference == GOOD_EXCEPTION["exception_reference"] for r in rows)
    assert all(r.from_status == "RECORDED" and r.to_status == "VERIFIED" for r in rows)
    kinds = sorted(
        AuditLog.objects.filter(
            action="redemption.same_person_exception", entity_id=str(done.pk)
        ).values_list("new_value__kind", flat=True)
    )
    assert kinds == ["APPROVER_VERIFIER", "RECORDER_VERIFIER"]
    assert (
        AuditLog.objects.filter(
            action="redemption.execution_verified", entity_id=str(done.pk)
        ).count()
        == 1
    )
    _commit_check()  # both exception events are required, and both exist


def test_the_database_requires_every_applicable_kind(approved, ops_a):
    """Two kinds apply, only one event exists: the deferred rule refuses (raw SQL is covered)."""
    ex = rec(ops_a, approved, "30000", "UTR E4")

    def decide_with(*kinds):
        RedemptionExecution.objects.filter(pk=ex.pk).update(
            status="VERIFIED", verified_by=ops_a, verified_at="2026-11-02T10:00:00Z"
        )
        for kind in kinds:
            RedemptionExecutionEvent.objects.create(
                execution=ex,
                request=approved,
                action="redemption.execution_verified",
                actor=ops_a,
                exception_kind=kind,
                exception_reason="A long enough reason here",
                exception_reference="Ref",
                eligible_count=1,
            )
        _commit_check()

    with pytest.raises(Exception, match="approver decided an execution"):
        with transaction.atomic():
            decide_with("RECORDER_VERIFIER")
    with transaction.atomic():
        decide_with("RECORDER_VERIFIER", "APPROVER_VERIFIER")


def test_a_single_handler_does_everything_with_exceptions_on_every_step(kyc_client, ops_a):
    """Only one eligible Operations member exists: the same person initiates, approves, records,
    verifies and (if need be) voids - each repeated role recorded with evidence."""
    assert [e.pk for e in Employee.objects.filter(user=ops_a)] and True
    req = services.create_request(
        actor=ops_a, client_id=kyc_client.pk, product_category="BONDS", requested_amount="50000"
    )
    req = services.approve(
        actor=ops_a,
        request_id=req.pk,
        version=req.version,
        approved_amount="50000",
        **GOOD_EXCEPTION,
    )
    ex = rec(ops_a, req, "50000", "UTR E5")
    ex = verify(ops_a, ex, **GOOD_EXCEPTION)
    ex = void(ops_a, ex, **GOOD_EXCEPTION)
    assert ex.status == "VOIDED"
    kinds = _kinds(ex)
    assert kinds == ["RECORDER_VERIFIER", "APPROVER_VERIFIER", "VERIFIER_VOIDER"]
    counts = {e.eligible_count for e in _events(ex) if e.exception_kind}
    assert counts == {1}  # exactly one eligible handler at every step
    _commit_check()


def test_with_two_handlers_the_same_person_is_allowed_and_flagged_as_avoidable(
    approved, ops_a, ops_b
):
    ex = rec(ops_b, approved, "30000", "UTR E6")
    done = verify(ops_b, ex, **GOOD_EXCEPTION)
    assert _events(done)[-1].eligible_count == 2


def test_a_handler_who_lost_eligibility_cannot_use_an_exception(approved, ops_a, ops_b):
    ex = rec(ops_b, approved, "30000", "UTR E7")
    Employee.objects.filter(user=ops_b).update(is_active=False)
    reloaded = type(ops_b).objects.get(pk=ops_b.pk)
    with pytest.raises(Exception) as error:
        verify(reloaded, ex, **GOOD_EXCEPTION)
    assert type(error.value).__name__ in ("RedemptionNotAllowed", "RedemptionNotFound")
    ex.refresh_from_db()
    assert ex.status == "RECORDED"


def test_a_failed_exception_validation_after_a_valid_decision_writes_nothing(approved, ops_b):
    ex = rec(ops_b, approved, "30000", "UTR E8")
    with pytest.raises(FieldValidationError):
        verify(ops_b, ex, exception_reason="A long enough reason here")  # no reference
    ex.refresh_from_db()
    assert (ex.status, ex.verified_by_id) == ("RECORDED", None)
    assert not AuditLog.objects.filter(action="redemption.same_person_exception").exists()
