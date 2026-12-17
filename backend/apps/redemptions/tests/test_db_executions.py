"""Database guards of redemptions_execution and the two event tables."""

from decimal import Decimal

import pytest
from django.db import connection

from apps.accounts import roles
from apps.redemptions.models import (
    RedemptionExecution,
    RedemptionExecutionEvent,
    RedemptionRequestEvent,
)
from apps.redemptions.tests.support import (
    approved_request,
    execution_in,
    move_execution,
    new_execution,
    new_request,
    refused,
)
from apps.redemptions.transitions import EXECUTION_TRANSITIONS, execution_can_move

pytestmark = pytest.mark.django_db
STATUSES = list(EXECUTION_TRANSITIONS)


@pytest.fixture
def ops(make_user):
    return make_user(roles.EMPLOYEE, email="ops-ex@example.com")


@pytest.fixture
def req(client_obj, rm_emp, ops):
    return approved_request(client_obj, rm_emp, ops, amount="100000")


def _insert_raw(request, ops, reference, key, status="RECORDED"):
    return lambda: RedemptionExecution.objects.create(
        request=request,
        amount=Decimal("1"),
        execution_date="2026-11-12",
        reference=reference,
        reference_key=key,
        submitted_by=ops,
        status=status,
    )


def test_an_execution_can_only_be_recorded_on_an_approved_request(client_obj, rm_emp, ops, req):
    submitted = new_request(client_obj, rm_emp, ops)
    assert refused(lambda: new_execution(submitted, ops))
    assert new_execution(req, ops).status == "RECORDED"
    assert refused(_insert_raw(req, ops, "UTR 9", "utr 9", status="VERIFIED"))


@pytest.mark.parametrize("amount", ["0", "-1"])
def test_the_execution_amount_must_be_positive(req, ops, amount):
    assert refused(lambda: new_execution(req, ops, amount=amount))


@pytest.mark.parametrize(
    "reference", ["", " UTR", "UTR ", "UTR  1", "UTR;1", "UTR\t1", "UTR\n", "café", "A" * 61]
)
def test_the_database_refuses_an_unclean_reference_even_when_the_key_matches(req, ops, reference):
    assert refused(_insert_raw(req, ops, reference, reference.lower()))


def test_the_key_must_be_the_lower_case_reference(req, ops):
    assert refused(_insert_raw(req, ops, "UTR 5", "UTR 5"))
    assert refused(_insert_raw(req, ops, "UTR 5", "utr 6"))
    assert _insert_raw(req, ops, "UTR 5", "utr 5")().pk


def test_a_reference_is_unique_while_recorded_or_verified_across_clients_and_requests(
    client_obj, rm_emp, ops, req
):
    new_execution(req, ops, amount="10", ref="NEFT/ABC 1")
    other = approved_request(client_obj, rm_emp, ops)  # another request, same reference
    assert refused(lambda: new_execution(other, ops, amount="10", ref="neft/abc 1"))
    assert refused(lambda: new_execution(req, ops, amount="10", ref="NEFT/ABC 1"))
    assert new_execution(other, ops, amount="10", ref="NEFT/ABC 2").pk


@pytest.mark.parametrize("final", ["REJECTED", "VOIDED"])
def test_a_rejected_or_voided_execution_releases_its_reference(req, ops, final):
    first = execution_in(final, req, ops, amount="10", ref="UTR 77")
    assert first.status == final
    assert new_execution(req, ops, amount="10", ref="utr 77").pk


def test_a_verified_execution_keeps_its_reference(req, ops):
    execution_in("VERIFIED", req, ops, amount="10", ref="UTR 78")
    assert refused(lambda: new_execution(req, ops, amount="10", ref="UTR 78"))


def test_the_reserved_amount_never_exceeds_the_approved_amount(client_obj, rm_emp, ops):
    req = approved_request(client_obj, rm_emp, ops, amount="100000", approved="70000")
    first = new_execution(req, ops, amount="40000", ref="UTR A1")
    assert refused(lambda: new_execution(req, ops, amount="30000.01", ref="UTR A2"))
    second = new_execution(req, ops, amount="30000", ref="UTR A3")  # exactly the remainder
    assert refused(lambda: new_execution(req, ops, amount="0.01", ref="UTR A4"))
    move_execution(first, "VERIFIED", ops)  # verifying keeps the reservation
    assert refused(lambda: new_execution(req, ops, amount="0.01", ref="UTR A4"))
    move_execution(second, "REJECTED", ops)  # a rejection releases it
    assert new_execution(req, ops, amount="30000", ref="UTR A5").pk
    move_execution(first, "VOIDED", ops)  # so does a void
    assert new_execution(req, ops, amount="40000", ref="UTR A6").pk


def test_identity_columns_and_the_decision_are_frozen_and_rows_are_never_deleted(req, ops):
    ex = execution_in("VERIFIED", req, ops, amount="10", ref="UTR 90")
    for change in (
        {"amount": Decimal("11")},
        {"execution_date": "2026-11-13"},
        {"reference": "UTR 91", "reference_key": "utr 91"},
        {"evidence_note": "x"},
        {"submitted_by": req.initiated_by},
        {"decision_note": "edited"},
        {"decision_ref": "x"},
    ):
        assert refused(lambda c=change: RedemptionExecution.objects.filter(pk=ex.pk).update(**c)), (
            change
        )
    assert refused(lambda: RedemptionExecution.objects.filter(pk=ex.pk).delete())


@pytest.mark.parametrize("old", STATUSES)
@pytest.mark.parametrize("new", STATUSES)
def test_every_execution_status_pair_follows_the_transition_table(req, ops, old, new):
    if old == new:
        pytest.skip("not a transition")
    ex = execution_in(old, req, ops, amount="10", ref="UTR T1")
    blocked = refused(lambda: move_execution(ex, new, ops))
    assert blocked is (not execution_can_move(old, new)), (old, new)


def test_a_status_change_needs_its_own_evidence_columns(req, ops):
    ex = new_execution(req, ops)
    for fields in (
        {"status": "VERIFIED"},
        {"status": "REJECTED", "verified_by": ops, "verified_at": "2026-11-13T10:00:00Z"},
    ):
        assert refused(lambda f=fields: RedemptionExecution.objects.filter(pk=ex.pk).update(**f)), (
            fields
        )
    verified = execution_in("VERIFIED", req, ops, amount="10", ref="UTR 92")
    assert refused(
        lambda: RedemptionExecution.objects.filter(pk=verified.pk).update(status="VOIDED")
    )  # no voided_by / voided_at / void_reason


def test_execution_truncate_is_refused(req, ops):
    new_execution(req, ops)
    with connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")  # no pending foreign-key checks
        cur.execute(
            "ALTER TABLE redemptions_execution ENABLE TRIGGER redemptions_execution_no_truncate"
        )
        try:
            assert refused(lambda: cur.execute("TRUNCATE redemptions_execution CASCADE"))
        finally:
            cur.execute(
                "ALTER TABLE redemptions_execution DISABLE TRIGGER "
                "redemptions_execution_no_truncate"
            )


# --- event tables -------------------------------------------------------------------------------


def _event(req, ops, **extra):
    return RedemptionRequestEvent.objects.create(
        request=req, action="redemption.submitted", to_status="SUBMITTED", actor=ops, **extra
    )


def test_events_are_append_only(req, ops):
    event = _event(req, ops)
    ex = new_execution(req, ops)
    ex_event = RedemptionExecutionEvent.objects.create(
        execution=ex, request=req, action="redemption.execution_recorded", actor=ops
    )
    for model, row in ((RedemptionRequestEvent, event), (RedemptionExecutionEvent, ex_event)):
        assert refused(lambda m=model, r=row: m.objects.filter(pk=r.pk).update(reason="edited"))
        assert refused(lambda m=model, r=row: m.objects.filter(pk=r.pk).delete())


@pytest.mark.parametrize(
    "kind", ["INITIATOR_APPROVER", "APPROVER_VERIFIER", "RECORDER_VERIFIER", "VERIFIER_VOIDER"]
)
def test_an_exception_needs_a_long_enough_reason_a_reference_and_the_handler_count(req, ops, kind):
    good = {
        "exception_kind": kind,
        "exception_reason": "Only one handler is on duty today",
        "exception_reference": "Leave note 14",
        "eligible_count": 1,
    }
    assert _event(req, ops, **good).pk
    for bad in (
        {"exception_reason": "too short"},
        {"exception_reason": " " * 12},
        {"exception_reference": ""},
        {"eligible_count": None},
    ):
        assert refused(lambda b=bad: _event(req, ops, **{**good, **b})), bad


def test_an_unknown_exception_kind_is_refused(req, ops):
    assert refused(
        lambda: _event(
            req,
            ops,
            exception_kind="SOMEONE_ELSE",
            exception_reason="A long enough reason",
            exception_reference="Ref",
            eligible_count=1,
        )
    )
    assert _event(req, ops).pk  # no exception at all is fine
