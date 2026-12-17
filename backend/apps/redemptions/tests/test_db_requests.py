"""Database guards of redemptions_request (CHECK constraints and triggers of migrations 0001-0002).
Everything here goes straight to the database, so only the database can be what refuses."""

from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.utils import timezone

from apps.accounts import roles
from apps.redemptions.models import RedemptionRequest
from apps.redemptions.tests.support import (
    PATHS,
    approved_request,
    execution_in,
    move_execution,
    move_request,
    new_execution,
    new_request,
    refused,
    request_in,
)
from apps.redemptions.transitions import REQUEST_TRANSITIONS, request_can_move

pytestmark = pytest.mark.django_db


@pytest.fixture
def ops(make_user):
    return make_user(roles.EMPLOYEE, email="ops-db@example.com")


def _update(req, **fields):
    return lambda: RedemptionRequest.objects.filter(pk=req.pk).update(**fields)


def test_a_new_request_starts_submitted_with_separate_amounts(client_obj, rm_emp, ops):
    req = new_request(client_obj, rm_emp, ops, amount="250000.50")
    assert (req.status, req.requested_amount, req.approved_amount) == (
        "SUBMITTED",
        Decimal("250000.50"),
        None,
    )
    assert refused(lambda: new_request(client_obj, rm_emp, ops, status="APPROVED"))


@pytest.mark.parametrize("amount", ["0", "-5"])
def test_the_requested_amount_must_be_positive(client_obj, rm_emp, ops, amount):
    assert refused(lambda: new_request(client_obj, rm_emp, ops, amount=amount))


def test_the_approved_amount_is_positive_not_above_requested_and_write_once(
    client_obj, rm_emp, ops
):
    req = new_request(client_obj, rm_emp, ops, amount="1000")
    assert refused(lambda: move_request(req, "APPROVED", ops, approved="1000.01"))
    assert refused(lambda: move_request(req, "APPROVED", ops, approved="0"))
    req.refresh_from_db()
    assert req.status == "SUBMITTED"
    move_request(req, "APPROVED", ops, approved="800")
    assert req.approved_amount == Decimal("800.00")
    assert refused(_update(req, approved_amount=Decimal("900")))
    assert refused(_update(req, approved_amount=None))


def test_unapproved_statuses_cannot_carry_an_approved_amount(client_obj, rm_emp, ops):
    req = new_request(client_obj, rm_emp, ops)
    assert refused(_update(req, approved_amount=Decimal("5")))


def test_decisions_need_their_reasons_and_closing_needs_who_when_and_why(client_obj, rm_emp, ops):
    req = new_request(client_obj, rm_emp, ops)
    for status in ("RETURNED", "REJECTED"):
        assert refused(
            _update(req, status=status, decided_by=ops, decided_at=timezone.now(), decision_note="")
        )
    assert refused(
        _update(req, status="CANCELLED", close_reason="", closed_by=ops, closed_at=timezone.now())
    )
    assert refused(_update(req, status="CANCELLED", close_reason="Client changed mind"))
    assert refused(_update(req, status="APPROVED", approved_amount=Decimal("5")))


def test_an_already_executed_request_needs_its_prior_authorization(client_obj, rm_emp, ops):
    assert refused(lambda: new_request(client_obj, rm_emp, ops, source="OPS_RECORDED_EXECUTED"))
    assert refused(
        lambda: new_request(
            client_obj, rm_emp, ops, source="OPS_RECORDED_EXECUTED", prior_auth_ref="Signed form 12"
        )
    )
    ok = new_request(
        client_obj,
        rm_emp,
        ops,
        source="OPS_RECORDED_EXECUTED",
        prior_auth_ref="Signed form 12",
        prior_auth_date=date(2026, 11, 8),
    )
    assert ok.pk


def test_identity_columns_never_change_and_the_row_is_never_deleted(
    client_obj, rm_emp, rm2_emp, ops
):
    req = new_request(client_obj, rm_emp, ops)
    for change in ({"rm": rm2_emp}, {"source": "OPS_ON_BEHALF"}, {"initiated_by": rm2_emp.user}):
        assert refused(_update(req, **change)), change
    assert refused(lambda: RedemptionRequest.objects.filter(pk=req.pk).delete())
    req.refresh_from_db()
    assert req.rm_id == rm_emp.pk  # the historical RM stays


def test_a_reassignment_of_the_client_does_not_touch_the_request(client_obj, rm_emp, rm2_emp, ops):
    from apps.clients.models import Client

    req = new_request(client_obj, rm_emp, ops)
    Client.objects.filter(pk=client_obj.pk).update(assigned_rm=rm2_emp)
    req.refresh_from_db()
    assert req.rm_id == rm_emp.pk


def test_the_request_content_is_frozen_once_it_leaves_submitted_or_returned(
    client_obj, rm_emp, ops
):
    returned = request_in("RETURNED", client_obj, rm_emp, ops)
    RedemptionRequest.objects.filter(pk=returned.pk).update(requested_amount=Decimal("5"))
    approved = approved_request(client_obj, rm_emp, ops)
    for change in (
        {"requested_amount": Decimal("90000")},
        {"request_date": date(2026, 11, 1)},
        {"prior_auth_ref": "x"},
        {"decision_note": "edited"},
        {"decision_ref": "x"},
    ):
        assert refused(_update(approved, **change)), change


def test_a_request_can_not_be_closed_with_a_recorded_execution_nor_cancelled_after_one(
    client_obj, rm_emp, ops
):
    req = approved_request(client_obj, rm_emp, ops)
    ex = new_execution(req, ops)
    assert refused(lambda: move_request(req, "CLOSED", ops))
    assert refused(lambda: move_request(req, "CANCELLED", ops))
    move_execution(ex, "VERIFIED", ops)  # a verified execution still blocks cancelling ...
    assert refused(lambda: move_request(req, "CANCELLED", ops))
    move_request(req, "CLOSED", ops)  # ... but not closing
    assert req.status == "CLOSED"


def test_a_request_whose_executions_were_all_rejected_can_be_cancelled_or_closed(
    client_obj, rm_emp, ops
):
    req = approved_request(client_obj, rm_emp, ops)
    execution_in("REJECTED", req, ops)
    move_request(req, "CANCELLED", ops)
    assert req.status == "CANCELLED"
    other = approved_request(client_obj, rm_emp, ops)
    execution_in("REJECTED", other, ops, ref="UTR 2002")
    move_request(other, "CLOSED", ops)
    assert other.status == "CLOSED"


@pytest.mark.parametrize("old", list(PATHS))
@pytest.mark.parametrize("new", list(PATHS))
def test_every_status_pair_follows_the_transition_table(client_obj, rm_emp, ops, old, new):
    if old == new:
        pytest.skip("not a transition")
    req = request_in(old, client_obj, rm_emp, ops)
    if new == "SUBMITTED":  # no reasons or decisions are needed to go back to SUBMITTED
        blocked = refused(_update(req, status="SUBMITTED"))
    else:
        blocked = refused(lambda: move_request(req, new, ops))
    assert blocked is (not request_can_move(old, new)), (old, new)


def test_the_transition_table_covers_every_status():
    assert set(REQUEST_TRANSITIONS) == set(PATHS)


def test_truncate_is_refused(client_obj, rm_emp, ops):
    new_request(client_obj, rm_emp, ops)
    with connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")  # no pending foreign-key checks
        cur.execute(
            "ALTER TABLE redemptions_request ENABLE TRIGGER redemptions_request_no_truncate"
        )
        try:
            assert refused(lambda: cur.execute("TRUNCATE redemptions_request CASCADE"))
        finally:
            cur.execute(
                "ALTER TABLE redemptions_request DISABLE TRIGGER redemptions_request_no_truncate"
            )
