"""Phase 5, step 2: the documented lock order, observed in the SQL the real services run.

    execution paths   rule row (when applicable) -> request -> execution -> client -> obligation
                      -> item
    review paths      review -> client -> obligation -> item
    reassignment      client -> obligation

Each test records the `SELECT ... FOR UPDATE` statements of one real service call and checks the
order in which the tables were locked. (The PortfolioValue rows of an approval are locked after
the client, as before.)"""

import re
from types import SimpleNamespace

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.clients import services as client_services
from apps.redemptions import portfolio_updates
from apps.redemptions.models import PortfolioUpdateItem
from apps.redemptions.tests.exec_helpers import rec, verify, void
from apps.redemptions.tests.pu_helpers import (
    approve,
    approved_request_for,
    at,
    draft_review,
    item_of,
    line,
    submit,
    verified_execution,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("open_recording")]
EVIDENCE = "Client call note"
CLIENT, OBLIGATION, ITEM = "clients_client", "redemptions_pu_obligation", "redemptions_pu_item"
REQUEST, EXECUTION = "redemptions_request", "redemptions_execution"
REVIEW = "clients_portfolio_review"


@pytest.fixture
def handlers(ops_a, ops_b, ops_c):
    return ops_a, ops_b, ops_c


def locked_tables(queries):
    """The tables of every `SELECT ... FOR UPDATE`, in execution order."""
    tables = []
    for query in queries:
        sql = query["sql"]
        if " FOR UPDATE" in sql and sql.lstrip().upper().startswith("SELECT"):
            match = re.search(r'FROM "(\w+)"', sql)
            tables.append(match.group(1) if match else "?")
    return tables


def assert_client_before_obligations_and_items(tables):
    """The gate: no obligation / item lock without the client row locked earlier."""
    assert CLIENT in tables, tables
    first_client = tables.index(CLIENT)
    for position, table in enumerate(tables):
        if table in (OBLIGATION, ITEM):
            assert position > first_client, tables


def assert_in_order(tables, *expected):
    positions = [tables.index(name) for name in expected]
    assert positions == sorted(positions), (expected, tables)


def test_verification_locks_request_then_execution_then_client_then_obligation(
    kyc_client, rm_emp, handlers
):
    with at(0):
        req = approved_request_for(rm_emp, kyc_client, handlers[0])
        ex = rec(handlers[1], req, "30000", "UTR LO1")
        with CaptureQueriesContext(connection) as captured:
            verify(handlers[2], ex)
    tables = locked_tables(captured.captured_queries)
    assert_client_before_obligations_and_items(tables)
    assert_in_order(tables, REQUEST, EXECUTION, CLIENT, OBLIGATION)


@pytest.mark.parametrize("covered", [False, True])
def test_a_void_locks_rule_request_execution_client_then_obligations_and_item(
    kyc_client, rm_emp, handlers, covered
):
    with at(0):
        ex = verified_execution(rm_emp, kyc_client, handlers, f"UTR LO2 {covered}")
    if covered:
        with at(1):
            review = draft_review(
                rm_emp.user, kyc_client, [(item_of(ex), EVIDENCE)], no_change=True
            )
            submit(rm_emp.user, review)
        with at(2):
            approve(review)
    with at(3), CaptureQueriesContext(connection) as captured:
        void(handlers[1], ex)
    tables = locked_tables(captured.captured_queries)
    assert_client_before_obligations_and_items(tables)
    assert_in_order(tables, REQUEST, EXECUTION, CLIENT, OBLIGATION, ITEM)
    obligation_statements = [
        q["sql"]
        for q in captured.captured_queries
        if " FOR UPDATE" in q["sql"] and f'FROM "{OBLIGATION}"' in q["sql"]
    ]
    # the original and the open CORRECTION obligation are locked together, in id order
    assert any(
        "ORDER BY" in sql and '"id" ASC' in sql and " OR " in sql for sql in obligation_statements
    ), obligation_statements


def test_declaring_locks_review_then_client_then_obligations_then_items(
    kyc_client, rm_emp, handlers
):
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR LO3"))
    with at(1):
        review = draft_review(rm_emp.user, kyc_client)
        with CaptureQueriesContext(connection) as captured:
            portfolio_updates.declare_items(
                actor=rm_emp.user,
                review_id=review.pk,
                declarations=[{"item": item.pk, "evidence_reference": EVIDENCE}],
            )
    tables = locked_tables(captured.captured_queries)
    assert_client_before_obligations_and_items(tables)
    assert_in_order(tables, REVIEW, CLIENT, OBLIGATION, ITEM)


def test_submitting_a_linked_review_locks_review_then_client_then_obligations_then_items(
    kyc_client, rm_emp, handlers
):
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR LO4"))
    with at(1):
        review = draft_review(rm_emp.user, kyc_client, [(item, EVIDENCE)], lines=[line()])
        with CaptureQueriesContext(connection) as captured:
            submit(rm_emp.user, review)
    tables = locked_tables(captured.captured_queries)
    assert_client_before_obligations_and_items(tables)
    assert_in_order(tables, REVIEW, CLIENT, OBLIGATION, ITEM)


def test_approving_a_linked_review_locks_review_then_client_then_obligations_then_items(
    kyc_client, rm_emp, handlers
):
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR LO5"))
    with at(1):
        review = draft_review(rm_emp.user, kyc_client, [(item, EVIDENCE)], no_change=True)
        submit(rm_emp.user, review)
    with at(2), CaptureQueriesContext(connection) as captured:
        approve(review)
    tables = locked_tables(captured.captured_queries)
    assert_client_before_obligations_and_items(tables)
    assert_in_order(tables, REVIEW, CLIENT, OBLIGATION, ITEM)
    assert PortfolioUpdateItem.objects.get(pk=item.pk).status == "COVERED"


def test_reassignment_locks_the_client_then_the_obligation(
    kyc_client, rm_emp, rm2_emp, handlers, admin_user
):
    with at(0):
        verified_execution(rm_emp, kyc_client, handlers, "UTR LO6")
    with at(1), CaptureQueriesContext(connection) as captured:
        client_services.reassign(
            actor=admin_user, client_id=kyc_client.pk, rm_id=rm2_emp.pk, reason="Territory change"
        )
    tables = locked_tables(captured.captured_queries)
    assert_client_before_obligations_and_items(tables)
    assert_in_order(tables, CLIENT, OBLIGATION)
    assert REQUEST not in tables and EXECUTION not in tables and REVIEW not in tables


def test_a_client_lock_holder_never_locks_a_request_or_an_execution(
    kyc_client, rm_emp, rm2_emp, handlers, admin_user
):
    """The other half of the no-cycle argument: the paths that take the client first (review and
    reassignment paths) never lock a request or execution row afterwards."""
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR LO7"))
    with at(1):
        review = draft_review(rm_emp.user, kyc_client, [(item, EVIDENCE)], no_change=True)
        submit(rm_emp.user, review)
    with at(2), CaptureQueriesContext(connection) as captured:
        approve(review)
        client_services.reassign(
            actor=admin_user, client_id=kyc_client.pk, rm_id=rm2_emp.pk, reason="Territory change"
        )
    tables = locked_tables(captured.captured_queries)
    assert REQUEST not in tables and EXECUTION not in tables


def test_the_lock_helpers_refuse_to_run_outside_a_transaction(monkeypatch):
    """A row lock outside a transaction is released at once, so it would protect nothing. (The
    test itself runs inside a transaction: the flag is switched off to simulate the caller.)"""
    monkeypatch.setattr(portfolio_updates, "connection", SimpleNamespace(in_atomic_block=False))
    with pytest.raises(RuntimeError, match="enclosing transaction"):
        portfolio_updates._hold_client(1)
