"""Phase 3: creating redemption requests (RM, Operations on behalf, already executed)."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.clients.models import Client
from apps.core.errors import FieldValidationError
from apps.crm.models import BusinessTransaction
from apps.redemptions import services
from apps.redemptions.errors import (
    ClientInactive,
    ClientKycNotCompleted,
    RedemptionNotAllowed,
    RedemptionNotFound,
)
from apps.redemptions.models import RedemptionRequest, RedemptionRequestEvent

pytestmark = pytest.mark.django_db
BASE = {"product_category": "LUMPSUM_MF", "requested_amount": "250000.50"}


def _create(actor, client, **extra):
    return services.create_request(actor=actor, client_id=client.pk, **{**BASE, **extra})


def test_an_rm_requests_for_their_own_client_with_the_rm_frozen_on_the_request(kyc_client, rm_emp):
    req = _create(rm_emp.user, kyc_client, note="Client wants cash for a house")
    assert (req.status, req.source, req.version) == ("SUBMITTED", "RM_REQUEST", 1)
    assert (req.requested_amount, req.approved_amount) == (Decimal("250000.50"), None)
    assert req.rm_id == rm_emp.pk and req.initiated_by_id == rm_emp.user.pk
    assert req.rm_assignment_id is not None and req.rm_assignment.ended_at is None
    assert req.request_date == timezone.localdate()
    assert req.product_category.code == "LUMPSUM_MF"


def test_creation_writes_one_event_and_one_audit_row_in_the_same_transaction(kyc_client, rm_emp):
    before = AuditLog.objects.count()
    req = _create(rm_emp.user, kyc_client)
    event = RedemptionRequestEvent.objects.get(request=req)
    assert (event.action, event.from_status, event.to_status, event.actor_id) == (
        "redemption.submitted",
        "",
        "SUBMITTED",
        rm_emp.user.pk,
    )
    assert event.snapshot_new["requested_amount"] == "250000.50"
    assert event.exception_kind == "" and event.eligible_count is None
    rows = AuditLog.objects.filter(action="redemption.submitted", entity_id=str(req.pk))
    assert AuditLog.objects.count() == before + 1 and rows.count() == 1


def test_the_rm_stays_the_historical_rm_after_the_client_is_reassigned(kyc_client, rm_emp, rm2_emp):
    req = _create(rm_emp.user, kyc_client)
    Client.objects.filter(pk=kyc_client.pk).update(assigned_rm=rm2_emp)
    req.refresh_from_db()
    assert req.rm_id == rm_emp.pk
    # the new RM's own new request is attributed to the new RM
    again = _create(rm2_emp.user, Client.objects.get(pk=kyc_client.pk))
    assert again.rm_id == rm2_emp.pk


def test_an_rm_cannot_request_for_another_rms_client_or_pick_an_operations_source(
    kyc_client, rm2_emp, rm_emp
):
    with pytest.raises(RedemptionNotFound):
        _create(rm2_emp.user, kyc_client)
    with pytest.raises(FieldValidationError) as error:
        _create(rm_emp.user, kyc_client, source="OPS_ON_BEHALF")
    assert "source" in error.value.fields
    assert not RedemptionRequest.objects.exists()


def test_operations_records_a_request_on_behalf_of_any_active_client(kyc_client, ops_a, rm_emp):
    req = _create(ops_a, kyc_client)
    assert req.source == "OPS_ON_BEHALF" and req.initiated_by_id == ops_a.pk
    assert req.rm_id == rm_emp.pk  # the client's RM, not the Operations member
    with pytest.raises(FieldValidationError):
        _create(ops_a, kyc_client, source="RM_REQUEST")


def test_other_people_cannot_create_requests(kyc_client, make_user, make_handler):
    admin = make_user(roles.ADMIN, email="admin-c1@example.com")
    insurance = make_handler("ins-c1@example.com", code="INS")
    nobody = make_user(roles.EMPLOYEE, email="nobody-c1@example.com")  # no employee record
    for actor in (admin, insurance, nobody):
        with pytest.raises(RedemptionNotAllowed):
            _create(actor, kyc_client)


def test_kyc_must_be_completed_whatever_the_transaction_gate_setting(
    client_obj, rm_emp, ops_a, settings
):
    settings.KYC_GATE_STAGES = []  # the redemption rule is unconditional
    for status in ("UNKNOWN", "PENDING"):
        Client.objects.filter(pk=client_obj.pk).update(kyc_status=status)
        for actor in (rm_emp.user, ops_a):
            with pytest.raises(ClientKycNotCompleted) as error:
                _create(actor, client_obj)
            assert error.value.code == "kyc_not_verified"
    assert not RedemptionRequest.objects.exists()


def test_the_client_must_be_active(kyc_client, rm_emp, ops_a):
    Client.objects.filter(pk=kyc_client.pk).update(is_active=False)
    for actor in (rm_emp.user, ops_a):
        with pytest.raises(ClientInactive):
            _create(actor, kyc_client)


@pytest.mark.parametrize("category", ["LUMPSUM_MF", "PMS", "AIF", "BONDS"])
def test_the_four_investment_categories_are_accepted(kyc_client, rm_emp, category):
    req = _create(rm_emp.user, kyc_client, product_category=category)
    assert req.product_category.code == category


@pytest.mark.parametrize("category", ["SIP", "HEALTH_INS", "LOAN", "OTHER", "NOPE", "", None])
def test_other_categories_are_refused(kyc_client, rm_emp, category):
    with pytest.raises(FieldValidationError) as error:
        _create(rm_emp.user, kyc_client, product_category=category)
    assert "product_category" in error.value.fields


def test_an_inactive_category_is_refused(kyc_client, rm_emp):
    from apps.crm.models import ProductCategory

    ProductCategory.objects.filter(code="PMS").update(is_active=False)
    with pytest.raises(FieldValidationError):
        _create(rm_emp.user, kyc_client, product_category="PMS")


@pytest.mark.parametrize(
    "amount", ["0", "-1", "12.345", "abc", "", None, "1e30", "NaN", "99999999999999999.99"]
)
def test_the_requested_amount_must_be_a_positive_rupee_amount(kyc_client, rm_emp, amount):
    with pytest.raises(FieldValidationError) as error:
        _create(rm_emp.user, kyc_client, requested_amount=amount)
    assert "requested_amount" in error.value.fields


def test_dates_and_notes_are_validated(kyc_client, rm_emp):
    tomorrow = timezone.localdate() + timedelta(days=1)
    with pytest.raises(FieldValidationError) as error:
        _create(rm_emp.user, kyc_client, request_date=tomorrow)
    assert "request_date" in error.value.fields
    with pytest.raises(FieldValidationError):
        _create(rm_emp.user, kyc_client, request_date="2026-11-01")  # text is not a date
    with pytest.raises(FieldValidationError) as error:
        _create(rm_emp.user, kyc_client, note="x" * 301)
    assert "note" in error.value.fields
    assert not RedemptionRequest.objects.exists()


def test_an_already_executed_redemption_needs_its_prior_external_authorization(kyc_client, ops_a):
    executed = {"source": "OPS_RECORDED_EXECUTED"}
    with pytest.raises(FieldValidationError) as error:
        _create(ops_a, kyc_client, **executed)
    assert set(error.value.fields) == {"prior_auth_ref", "prior_auth_date"}
    with pytest.raises(FieldValidationError):
        _create(ops_a, kyc_client, prior_auth_ref="Signed form 12", **executed)
    with pytest.raises(FieldValidationError):
        _create(
            ops_a,
            kyc_client,
            prior_auth_ref="Signed form 12",
            prior_auth_date=date.today() + timedelta(days=2),
            **executed,
        )
    earlier = timezone.localdate() - timedelta(days=1)
    req = _create(
        ops_a, kyc_client, prior_auth_ref=" Signed form 12 ", prior_auth_date=earlier, **executed
    )
    assert req.prior_auth_ref == "Signed form 12" and req.prior_auth_date == earlier
    # CFS approval is still required: the request starts SUBMITTED, nothing is approved
    assert (req.status, req.approved_amount) == ("SUBMITTED", None)


def test_prior_authorization_is_refused_on_requests_that_were_not_executed(
    kyc_client, ops_a, rm_emp
):
    with pytest.raises(FieldValidationError):
        _create(ops_a, kyc_client, prior_auth_ref="Signed form 12")
    with pytest.raises(FieldValidationError):
        _create(rm_emp.user, kyc_client, prior_auth_date=timezone.localdate())


def test_creating_requests_never_touches_transactions_or_the_client(kyc_client, rm_emp, ops_a):
    version = Client.objects.get(pk=kyc_client.pk).version
    transactions = BusinessTransaction.objects.count()
    _create(rm_emp.user, kyc_client)
    _create(ops_a, kyc_client)
    assert BusinessTransaction.objects.count() == transactions == 0
    assert Client.objects.get(pk=kyc_client.pk).version == version
