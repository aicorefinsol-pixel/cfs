"""Phase 5, step 2: the execution hooks - a VERIFIED execution creates or attaches the obligation
and its item; a voided one voids a PENDING item or opens a CORRECTION; idempotency; frozen RM;
responsible RM on reassignment; atomicity. Real services, no ORM shortcuts."""

import pytest

from apps.audit.models import AuditLog
from apps.clients import services as client_services
from apps.clients.models import PortfolioChange, PortfolioReview, PortfolioValue
from apps.redemptions import portfolio_updates
from apps.redemptions.models import (
    PortfolioUpdateEvent,
    PortfolioUpdateItem,
    PortfolioUpdateObligation,
    RedemptionRequest,
)
from apps.redemptions.tests.exec_helpers import rec, reject, verify, void
from apps.redemptions.tests.pu_helpers import (
    approved_request_for,
    at,
    item_of,
    open_obligation,
    verified_execution,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("open_recording")]


@pytest.fixture
def handlers(ops_a, ops_b, ops_c):
    return ops_a, ops_b, ops_c


def _counts():
    return (
        PortfolioUpdateObligation.objects.count(),
        PortfolioUpdateItem.objects.count(),
        PortfolioUpdateEvent.objects.count(),
    )


def test_a_verified_execution_creates_the_obligation_and_its_item(kyc_client, rm_emp, handlers):
    with at(0):
        ex = verified_execution(rm_emp, kyc_client, handlers, "UTR PU1", amount="40000")
    ob, item = open_obligation(kyc_client), item_of(ex)
    assert (ob.kind, ob.status, ob.responsible_rm_id) == (
        "REDEMPTION_UPDATE",
        "OPEN",
        kyc_client.assigned_rm_id,
    )
    assert item.obligation_id == ob.pk and item.status == "PENDING"
    request = RedemptionRequest.objects.get(pk=ex.request_id)
    assert (item.amount, item.reference, item.execution_date) == (
        ex.amount,
        ex.reference,
        ex.execution_date,
    )
    assert item.request_id == request.pk and item.frozen_rm_id == request.rm_id
    assert item.product_category_id == request.product_category_id
    assert item.verified_at == ex.verified_at and item.basis_at == ex.verified_at
    actions = list(ob.events.values_list("action", flat=True))
    assert actions == ["pu.opened", "pu.item_added"]
    assert AuditLog.objects.filter(action="redemption.portfolio_update_item_added").count() == 1


def test_a_verified_redemption_changes_no_portfolio_value_and_no_review(
    kyc_client, rm_emp, handlers
):
    before = (
        PortfolioValue.objects.count(),
        PortfolioChange.objects.count(),
        PortfolioReview.objects.count(),
    )
    with at(0):
        verified_execution(rm_emp, kyc_client, handlers, "UTR PU2")
    assert (
        PortfolioValue.objects.count(),
        PortfolioChange.objects.count(),
        PortfolioReview.objects.count(),
    ) == before


def test_several_verified_executions_share_one_obligation_with_separate_items(
    kyc_client, rm_emp, handlers
):
    with at(0):
        first = verified_execution(rm_emp, kyc_client, handlers, "UTR PU3", amount="40000")
        req = RedemptionRequest.objects.get(pk=first.request_id)
        second = verify(handlers[2], rec(handlers[1], req, "30000", "UTR PU4"))
        other_request = verified_execution(rm_emp, kyc_client, handlers, "UTR PU5", amount="20000")
    assert PortfolioUpdateObligation.objects.count() == 1
    items = PortfolioUpdateItem.objects.order_by("pk")
    assert [(i.reference, str(i.amount)) for i in items] == [
        ("UTR PU3", "40000.00"),
        ("UTR PU4", "30000.00"),
        ("UTR PU5", "20000.00"),
    ]
    assert {i.obligation_id for i in items} == {open_obligation(kyc_client).pk}
    assert items[0].request_id == items[1].request_id != items[2].request_id
    assert second.pk != other_request.pk


def test_recorded_and_rejected_executions_create_nothing(kyc_client, rm_emp, handlers):
    with at(0):
        req = approved_request_for(rm_emp, kyc_client, handlers[0])
        rec(handlers[1], req, "10000", "UTR PU6")  # RECORDED
        reject(handlers[2], rec(handlers[1], req, "10000", "UTR PU7"))  # REJECTED
    assert _counts() == (0, 0, 0)


def test_the_eligible_categories_are_configurable(kyc_client, rm_emp, handlers, settings):
    settings.REDEMPTION_PORTFOLIO_UPDATE_CATEGORIES = ["PMS"]
    with at(0):
        verified_execution(rm_emp, kyc_client, handlers, "UTR PU8", category="LUMPSUM_MF")
        assert _counts() == (0, 0, 0)  # verified outflow only: not an eligible product
        pms = verified_execution(rm_emp, kyc_client, handlers, "UTR PU9", category="PMS")
    assert item_of(pms).obligation.client_id == kyc_client.pk
    assert PortfolioUpdateItem.objects.count() == 1
    assert portfolio_updates.eligible_categories() == ("PMS",)


def test_the_hook_is_idempotent(kyc_client, rm_emp, handlers):
    with at(0):
        ex = verified_execution(rm_emp, kyc_client, handlers, "UTR PU10")
    before = _counts()
    again = portfolio_updates.on_execution_verified(actor=handlers[2], execution=ex)
    assert again.pk == item_of(ex).pk
    assert _counts() == before


def test_a_failed_hook_rolls_the_verification_back(kyc_client, rm_emp, handlers, monkeypatch):
    with at(0):
        req = approved_request_for(rm_emp, kyc_client, handlers[0])
        ex = rec(handlers[1], req, "10000", "UTR PU11")

    def boom(**kwargs):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(portfolio_updates, "on_execution_verified", boom)
    with pytest.raises(RuntimeError):
        verify(handlers[2], ex)
    ex.refresh_from_db()
    assert ex.status == "RECORDED" and _counts() == (0, 0, 0)


# --- void ------------------------------------------------------------------------------------


def test_voiding_the_only_pending_item_cancels_the_obligation_with_a_reason(
    kyc_client, rm_emp, handlers
):
    with at(0):
        ex = verified_execution(rm_emp, kyc_client, handlers, "UTR PV1")
    with at(1):
        voided = void(handlers[1], ex)
    item, ob = item_of(ex), PortfolioUpdateObligation.objects.get()
    assert item.status == "VOIDED" and item.voided_at == voided.voided_at
    assert item.void_reason == voided.void_reason
    assert ob.status == "CANCELLED" and ob.cancel_reason and ob.closed_at is not None
    assert open_obligation(kyc_client) is None
    assert "pu.item_voided" in list(ob.events.values_list("action", flat=True))


def test_voiding_one_of_two_pending_items_leaves_the_other_pending(kyc_client, rm_emp, handlers):
    with at(0):
        first = verified_execution(rm_emp, kyc_client, handlers, "UTR PV2")
        second = verified_execution(rm_emp, kyc_client, handlers, "UTR PV3")
    with at(1):
        void(handlers[1], first)
    ob = open_obligation(kyc_client)
    assert ob is not None and ob.status == "OPEN"
    assert (item_of(first).status, item_of(second).status) == ("VOIDED", "PENDING")


def test_voiding_an_execution_without_an_item_does_nothing(kyc_client, rm_emp, handlers, settings):
    settings.REDEMPTION_PORTFOLIO_UPDATE_CATEGORIES = ["PMS"]
    with at(0):
        ex = verified_execution(rm_emp, kyc_client, handlers, "UTR PV4")
    with at(1):
        void(handlers[1], ex)
    assert _counts() == (0, 0, 0)


# --- frozen RM and responsible RM ------------------------------------------------------------


def test_reassignment_moves_the_responsible_rm_but_never_the_frozen_rm(
    kyc_client, rm_emp, rm2_emp, handlers, admin_user
):
    with at(0):
        ex = verified_execution(rm_emp, kyc_client, handlers, "UTR PR1")
        client_services.reassign(
            actor=admin_user, client_id=kyc_client.pk, rm_id=rm2_emp.pk, reason="Territory change"
        )
    ob, item = open_obligation(kyc_client), item_of(ex)
    request = RedemptionRequest.objects.get(pk=ex.request_id)
    assert ob.responsible_rm_id == rm2_emp.pk
    assert item.frozen_rm_id == rm_emp.pk == request.rm_id  # the history is not rewritten
    event = ob.events.get(action="pu.responsibility_transferred")
    assert event.details["from_rm"] == rm_emp.pk and event.details["to_rm"] == rm2_emp.pk
    with at(1):  # a later redemption of the OLD request: frozen RM stays the old RM
        second = verify(handlers[2], rec(handlers[1], request, "10000", "UTR PR2"))
    assert item_of(second).frozen_rm_id == rm_emp.pk
    assert open_obligation(kyc_client).responsible_rm_id == rm2_emp.pk


def test_a_request_made_after_reassignment_freezes_the_new_rm(
    kyc_client, rm_emp, rm2_emp, handlers, admin_user
):
    with at(0):
        client_services.reassign(
            actor=admin_user, client_id=kyc_client.pk, rm_id=rm2_emp.pk, reason="Territory change"
        )
    with at(1):
        req = approved_request_for(rm2_emp, kyc_client, handlers[0])
        ex = verify(handlers[2], rec(handlers[1], req, "10000", "UTR PR3"))
    assert item_of(ex).frozen_rm_id == rm2_emp.pk
    assert open_obligation(kyc_client).responsible_rm_id == rm2_emp.pk


def test_reassignment_with_no_open_obligation_changes_nothing(kyc_client, rm2_emp, admin_user):
    client_services.reassign(
        actor=admin_user, client_id=kyc_client.pk, rm_id=rm2_emp.pk, reason="Territory change"
    )
    assert _counts() == (0, 0, 0)
