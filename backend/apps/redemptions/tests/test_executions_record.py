"""Phase 4: recording partial executions - amounts, reservation, references, dates, permissions."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.redemptions import executions, services
from apps.redemptions.errors import (
    AmountExceedsApproved,
    DuplicateReference,
    RedemptionNotAllowed,
    RedemptionNotFound,
    RedemptionStateError,
)
from apps.redemptions.models import RedemptionExecution, RedemptionExecutionEvent
from apps.redemptions.selectors import amounts
from apps.redemptions.tests.exec_helpers import (
    make_approved,
    rec,
    reject,
    today,
    verify,
    void,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("open_recording")]


@pytest.fixture
def approved(kyc_client, rm_emp, ops_a):
    return make_approved(rm_emp, kyc_client, ops_a)


def test_an_execution_is_recorded_with_a_cleaned_reference_and_its_own_event_and_audit(
    approved, ops_b
):
    before = AuditLog.objects.count()
    ex = rec(ops_b, approved, amount="40000.50", ref="  utr   77 ", evidence_note="NEFT receipt")
    assert (ex.status, ex.amount, ex.reference, ex.reference_key, ex.version) == (
        "RECORDED",
        Decimal("40000.50"),
        "utr 77",
        "utr 77",
        1,
    )
    assert (ex.submitted_by_id, ex.verified_by_id, ex.evidence_note) == (
        ops_b.pk,
        None,
        "NEFT receipt",
    )
    event = RedemptionExecutionEvent.objects.get(execution=ex)
    assert (event.action, event.to_status, event.request_id, event.actor_id) == (
        "redemption.execution_recorded",
        "RECORDED",
        approved.pk,
        ops_b.pk,
    )
    assert event.exception_kind == ""
    assert AuditLog.objects.count() == before + 1
    row = AuditLog.objects.get(action="redemption.execution_recorded")
    assert (row.entity_type, row.entity_id) == ("redemption_execution", str(ex.pk))
    approved.refresh_from_db()
    assert approved.status == "APPROVED"  # recording never changes the request


def test_partial_executions_add_up_to_the_approved_amount_and_not_a_paisa_more(approved, ops_b):
    for amount, ref in (("40000", "UTR A"), ("40000", "UTR B"), ("19999.99", "UTR C")):
        rec(ops_b, approved, amount=amount, ref=ref)
    with pytest.raises(AmountExceedsApproved) as error:
        rec(ops_b, approved, amount="0.02", ref="UTR D")
    assert error.value.code == "amount_exceeds_approved" and "0.01" in error.value.message
    last = rec(ops_b, approved, amount="0.01", ref="UTR E")  # exactly the remainder
    assert last.pk and amounts(approved)["remaining"] == Decimal("0.00")
    assert RedemptionExecution.objects.filter(request=approved).count() == 4


def test_the_approved_amount_not_the_requested_one_is_the_limit(kyc_client, rm_emp, ops_a, ops_b):
    req = make_approved(rm_emp, kyc_client, ops_a, amount="100000", approved="30000")
    with pytest.raises(AmountExceedsApproved):
        rec(ops_b, req, amount="30000.01")
    assert rec(ops_b, req, amount="30000").pk


@pytest.mark.parametrize("final", ["reject", "void"])
def test_rejected_and_voided_executions_release_their_amount_and_their_reference(
    approved, ops_b, ops_c, final
):
    ex = rec(ops_b, approved, amount="100000", ref="UTR R1")
    with pytest.raises(AmountExceedsApproved):
        rec(ops_b, approved, amount="1", ref="UTR R2")
    if final == "reject":
        reject(ops_c, ex)
    else:
        void(ops_b, verify(ops_c, ex))
    again = rec(ops_b, approved, amount="100000", ref="utr  r1")  # same reference, new execution
    assert again.pk != ex.pk and again.status == "RECORDED"


def test_the_reference_is_global_and_a_verified_execution_keeps_it(
    kyc_client, rm_emp, ops_a, ops_b, ops_c
):
    first = make_approved(rm_emp, kyc_client, ops_a)
    second = make_approved(rm_emp, kyc_client, ops_a)  # another request of the same client
    ex = rec(ops_b, first, ref="NEFT/ABC 1")
    for variant in ("NEFT/ABC 1", "neft/abc 1", " NEFT/ABC  1 "):
        with pytest.raises(DuplicateReference) as error:
            rec(ops_b, second, ref=variant)
        assert error.value.code == "duplicate_reference"
        assert "client" not in error.value.message.lower()  # nothing about whose it is
    verify(ops_c, ex)
    with pytest.raises(DuplicateReference):
        rec(ops_b, second, ref="NEFT/ABC 1")
    assert rec(ops_b, second, ref="NEFT/ABC 2").pk


def test_the_database_backstops_are_mapped_to_the_same_stable_errors(approved, ops_b, monkeypatch):
    rec(ops_b, approved, amount="60000", ref="UTR B1")
    # skip the service pre-checks: the trigger / unique index must still give the same errors
    monkeypatch.setattr(executions, "reserved_total", lambda request: Decimal("0"))
    with pytest.raises(AmountExceedsApproved):
        rec(ops_b, approved, amount="60000", ref="UTR B2")
    monkeypatch.setattr(executions, "RESERVING_EXECUTION_STATUSES", ("NONE",))
    with pytest.raises(DuplicateReference):
        rec(ops_b, approved, amount="1", ref="utr b1")


def test_only_handlers_record_and_strangers_do_not_see_the_request(
    approved, rm_emp, rm2_emp, make_handler, make_user
):
    with pytest.raises(RedemptionNotAllowed):
        rec(rm_emp.user, approved)  # the RM sees the request but is not a handler
    with pytest.raises(RedemptionNotFound):
        rec(rm2_emp.user, approved)
    with pytest.raises(RedemptionNotFound):
        rec(make_handler("ins-x1@example.com", code="INS"), approved)
    with pytest.raises(RedemptionNotFound):
        executions.record_execution(
            actor=rm_emp.user,
            request_id=424242,
            amount="1",
            execution_date=today(),
            reference="UTR 1",
        )
    assert not RedemptionExecution.objects.exists()


@pytest.mark.parametrize("path", ["submitted", "returned", "rejected", "cancelled", "closed"])
def test_an_execution_is_recorded_only_on_an_approved_request(
    kyc_client, rm_emp, ops_a, ops_b, path
):
    req = services.create_request(
        actor=rm_emp.user,
        client_id=kyc_client.pk,
        product_category="LUMPSUM_MF",
        requested_amount="1000",
    )
    if path == "returned":
        req = services.return_for_correction(
            actor=ops_a, request_id=req.pk, version=1, reason="Please correct"
        )
    elif path == "rejected":
        req = services.reject(actor=ops_a, request_id=req.pk, version=1, reason="Not eligible")
    elif path == "cancelled":
        req = services.cancel(actor=ops_a, request_id=req.pk, version=1, reason="Withdrawn")
    elif path == "closed":
        req = services.approve(actor=ops_a, request_id=req.pk, version=1, approved_amount="1000")
        req = services.close(
            actor=ops_a, request_id=req.pk, version=req.version, reason="Nothing executed"
        )
    with pytest.raises(RedemptionStateError):
        rec(ops_b, req, amount="100")


@pytest.mark.parametrize("amount", ["0", "-1", "12.345", "abc", "", None, "NaN"])
def test_the_execution_amount_must_be_a_positive_rupee_amount(approved, ops_b, amount):
    with pytest.raises(FieldValidationError) as error:
        rec(ops_b, approved, amount=amount)
    assert "amount" in error.value.fields


@pytest.mark.parametrize(
    "reference", ["", "   ", "UTR;1", "UTR\t1", "UTR\n1", "café", "A" * 61, None, 123]
)
def test_the_reference_is_mandatory_and_ascii_only(approved, ops_b, reference):
    with pytest.raises(FieldValidationError) as error:
        rec(ops_b, approved, ref=reference)
    assert "reference" in error.value.fields
    assert not RedemptionExecution.objects.exists()


def test_the_evidence_note_is_limited(approved, ops_b):
    with pytest.raises(FieldValidationError) as error:
        rec(ops_b, approved, evidence_note="x" * 301)
    assert "evidence_note" in error.value.fields


def test_the_execution_date_rules(approved, ops_b, settings):
    with pytest.raises(FieldValidationError) as error:
        rec(ops_b, approved, execution_date=today() + timedelta(days=1))
    assert "execution_date" in error.value.fields
    with pytest.raises(FieldValidationError):
        rec(ops_b, approved, execution_date=today() - timedelta(days=1))  # before the request
    with pytest.raises(FieldValidationError):
        rec(ops_b, approved, execution_date="2026-11-01")  # text is not a date
    settings.OUTFLOW_RECORDING_START = today() + timedelta(days=1)  # go-live not reached
    with pytest.raises(FieldValidationError) as error:
        rec(ops_b, approved)
    assert "not recorded in CFS" in error.value.fields["execution_date"][0]
    settings.OUTFLOW_RECORDING_START = today().isoformat()  # an ISO string works as well
    assert rec(ops_b, approved).pk


def test_the_default_go_live_date_is_6_november_2026(settings):
    del settings.OUTFLOW_RECORDING_START
    assert executions.recording_start() == date(2026, 11, 6)


def test_an_already_executed_request_cannot_be_executed_before_its_prior_authorization(
    kyc_client, ops_a, ops_b
):
    authorised = today() - timedelta(days=3)
    req = services.create_request(
        actor=ops_a,
        client_id=kyc_client.pk,
        product_category="PMS",
        requested_amount="5000",
        source="OPS_RECORDED_EXECUTED",
        prior_auth_ref="Signed form 12",
        prior_auth_date=authorised,
        request_date=today() - timedelta(days=1),
    )
    req = services.approve(actor=ops_b, request_id=req.pk, version=1, approved_amount="5000")
    with pytest.raises(FieldValidationError) as error:
        rec(ops_b, req, amount="5000", execution_date=authorised - timedelta(days=1))
    assert "prior external authorization" in error.value.fields["execution_date"][0]
    # the execution may even pre-date the request itself, but never its authorization
    assert rec(ops_b, req, amount="5000", execution_date=authorised).pk


def test_the_four_amounts_stay_separate(kyc_client, rm_emp, ops_a, ops_b, ops_c):
    req = make_approved(rm_emp, kyc_client, ops_a, amount="100000", approved="80000")
    first, second = rec(ops_b, req, "30000", "UTR S1"), rec(ops_b, req, "20000", "UTR S2")
    verify(ops_c, first)
    values = amounts(req)
    assert values == {
        "requested": Decimal("100000.00"),
        "approved": Decimal("80000.00"),
        "reserved": Decimal("50000.00"),
        "verified": Decimal("30000.00"),
        "pending": Decimal("20000.00"),
        "remaining": Decimal("30000.00"),
    }
    assert second.status == "RECORDED"
