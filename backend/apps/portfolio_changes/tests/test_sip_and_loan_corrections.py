"""Package 3 follow-up: cumulative monthly SIP per product and the Loan Sanctioned / Loan
Outstanding
separation."""

from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.core.errors import FieldValidationError
from apps.portfolio_changes.errors import ChangesStateError
from apps.portfolio_changes.models import ProductChangeTask
from apps.portfolio_changes.tests.p3_fixtures import *  # noqa: F401,F403
from apps.portfolio_changes.tests.p3_fixtures import (
    TODAY,
    approved_review,
    draft_and_submit,
    execute,
    open_review,
    run,
    section,
    verify_baseline,
)
from apps.portfolio_holdings import selectors as holdings
from apps.portfolio_holdings.context import content_actor
from apps.portfolio_holdings.models import LedgerEntry
from apps.portfolio_holdings.tests.conftest import add_evidence, add_line, add_mandate, new_snapshot

pytestmark = pytest.mark.django_db


@pytest.fixture
def sip_client(rm_client, maker, verifier, product, product_b):
    """A verified baseline with: a fund holding of 1,00,000; a LIVE SIP mandate of 5,000/month on
    `product`; and a loan (outstanding 75,000)."""
    snapshot = new_snapshot(maker, rm_client)
    with content_actor(maker):
        line = add_line(
            snapshot,
            product,
            "F-1001",
            kind="FOLIO",
            basis="DISPLAY_VALUE",
            reported=Decimal("100000.00"),
        )
        loan = add_line(
            snapshot,
            product_b,
            "LOAN-1",
            kind="LOAN",
            basis="DISPLAY_VALUE",
            reported=Decimal("75000.00"),
        )
        mandate = add_mandate(snapshot, product, reference="UMRN-1", amount=Decimal("5000.00"))
    add_evidence(maker, line=line)
    add_evidence(maker, line=loan)
    add_evidence(maker, mandate_line=mandate)
    verify_baseline(maker, verifier, snapshot)
    return rm_client


def sips(client):
    return {r["product"]["name"]: r for r in holdings.holdings_for_client(client)["sip_monthly"]}


def sip_task(rm_user, admin, client, category, product_id=None, name="", amount="2000.00"):
    spec = section(
        "SIP_MONTHLY",
        product_id=product_id,
        manual_product_name=name,
        category_id=category.pk,
        amount=amount,
    )
    review = approved_review(rm_user, admin, client, [spec])
    return ProductChangeTask.objects.get(portfolio_review=review)


# --- SIP: one cumulative monthly amount per product
# ------------------------------------------------------


def test_an_existing_5000_sip_plus_a_newly_executed_2000_is_7000_a_month(
    changes_on, rm_user, admin1, ops1, sip_client, category, product
):
    assert sips(sip_client)[product.name]["monthly_amount"] == Decimal("5000.00")
    before = holdings.holdings_for_client(sip_client)
    rows_before = {r["entry_id"] for r in before["rows"]}
    task = sip_task(rm_user, admin1, sip_client, category, product_id=product.pk)
    entries = LedgerEntry.objects.count()
    execute(ops1, task, identifier_value="F-SIP-2", executed_amount="2000.00")
    payload = holdings.holdings_for_client(sip_client)
    (row,) = [r for r in payload["sip_monthly"] if r["product"]["id"] == product.pk]
    assert row["monthly_amount"] == Decimal("7000.00")
    assert sorted(c["source"] for c in row["commitments"]) == [
        "BASELINE_MANDATE",
        "EXECUTED_TASK",
    ]  # history kept
    assert LedgerEntry.objects.count() == entries  # a SIP posts no ledger entry
    assert {
        r["entry_id"] for r in payload["rows"]
    } == rows_before  # no holding row, no amount mixed in
    assert payload["totals"]["investments"] == before["totals"]["investments"]  # never in a total


def test_pending_unexecuted_and_unapproved_sips_do_not_count(
    changes_on, rm_user, admin1, sip_client, category, product
):
    task = sip_task(
        rm_user, admin1, sip_client, category, product_id=product.pk
    )  # approved, NOT executed
    assert task.status == "PENDING"
    assert sips(sip_client)[product.name]["monthly_amount"] == Decimal("5000.00")
    # a recommended-and-submitted (not yet decided) SIP counts neither
    review = draft_and_submit(
        rm_user,
        open_review(rm_user, sip_client),
        [section("SIP_MONTHLY", product_id=product.pk, category_id=category.pk, amount="9000.00")],
    )
    assert review.status == "SUBMITTED"
    assert sips(sip_client)[product.name]["monthly_amount"] == Decimal("5000.00")


def test_different_products_are_never_combined(
    changes_on, rm_user, admin1, ops1, sip_client, category, product, product_b
):
    spec = [
        section("SIP_MONTHLY", product_id=product.pk, category_id=category.pk, amount="2000.00"),
        section("SIP_MONTHLY", product_id=product_b.pk, category_id=category.pk, amount="3000.00"),
        section(
            "SIP_MONTHLY",
            manual_product_name="Typed Fund",
            category_id=category.pk,
            amount="1000.00",
        ),
    ]
    review = approved_review(rm_user, admin1, sip_client, spec)
    for index, task in enumerate(
        ProductChangeTask.objects.filter(portfolio_review=review).order_by("id")
    ):
        execute(
            ops1,
            task,
            identifier_value=f"F-D-{index}",
            executed_amount=["2000.00", "3000.00", "1000.00"][index],
        )
    totals = {name: r["monthly_amount"] for name, r in sips(sip_client).items()}
    assert totals == {
        product.name: Decimal("7000.00"),
        product_b.name: Decimal("3000.00"),
        "Typed Fund": Decimal("1000.00"),
    }


def test_a_replayed_execution_cannot_count_a_sip_twice(
    changes_on, rm_user, admin1, ops1, ops2, sip_client, category, product
):
    task = sip_task(rm_user, admin1, sip_client, category, product_id=product.pk)
    execute(ops1, task, identifier_value="F-SIP-2", executed_amount="2000.00")
    with pytest.raises(ChangesStateError):  # the service refuses a second execution ...
        execute(
            ops2,
            task,
            identifier_value="F-SIP-2",
            executed_amount="2000.00",
            version=task.version + 1,
        )
    with pytest.raises(DatabaseError), transaction.atomic():  # ... and so does the database
        run("UPDATE portfolio_changes_task SET executed_amount = 9999 WHERE id = %s", [task.pk])
    # the same payload read twice is stable: one task is one commitment
    assert sips(sip_client)[product.name]["monthly_amount"] == Decimal("7000.00")
    assert sips(sip_client)[product.name]["monthly_amount"] == Decimal("7000.00")
    assert (
        len(
            [
                c
                for c in sips(sip_client)[product.name]["commitments"]
                if c["source"] == "EXECUTED_TASK"
            ]
        )
        == 1
    )


def test_a_later_baseline_that_lists_the_sip_does_not_double_count_the_executed_task(
    changes_on, rm_user, admin1, ops1, other_ops, maker, verifier, sip_client, category, product
):
    from apps.portfolio_holdings.models import BaselineSnapshot
    from apps.portfolio_holdings.tests.conftest import move, settle

    task = sip_task(rm_user, admin1, sip_client, category, product_id=product.pk)
    execute(ops1, task, identifier_value="F-SIP-2", executed_amount="2000.00")
    assert sips(sip_client)[product.name]["monthly_amount"] == Decimal("7000.00")
    base = BaselineSnapshot.objects.get(client=sip_client, status="VERIFIED")
    successor = new_snapshot(maker, sip_client, kind="REBASELINE", supersedes=base, as_of=TODAY)
    with content_actor(maker):
        first = add_mandate(successor, product, reference="UMRN-1", amount=Decimal("5000.00"))
        second = add_mandate(successor, product, reference="UMRN-2", amount=Decimal("2000.00"))
    add_evidence(maker, mandate_line=first)
    add_evidence(maker, mandate_line=second)
    successor = move(successor, maker, "PENDING", "Submitted")
    settle()
    successor.refresh_from_db()
    move(successor, verifier, "VERIFIED", "Checked", verified_digest=successor.content_digest)
    move(base, other_ops, "SUPERSEDED", "Replaced")
    settle()
    # a test runs in ONE transaction (database now() is frozen): place the new baseline's
    # verification
    # after the execution, as it is in real life
    run("SET LOCAL session_replication_role = replica")
    run(
        "UPDATE portfolio_holdings_snapshot SET verified_at = now() + interval '1 hour' WHERE "
        "id = %s",
        [successor.pk],
    )
    run("SET LOCAL session_replication_role = origin")
    row = sips(sip_client)[product.name]
    assert row["monthly_amount"] == Decimal("7000.00")  # the mandate master lists both; not 9000
    assert {c["source"] for c in row["commitments"]} == {"BASELINE_MANDATE"}


def test_an_executed_sip_with_an_unknown_amount_makes_the_total_unavailable(
    changes_on, rm_user, admin1, ops1, sip_client, category, product
):
    task = sip_task(rm_user, admin1, sip_client, category, product_id=product.pk)
    execute(ops1, task, identifier_value="F-SIP-2", executed_amount=None)
    row = sips(sip_client)[product.name]
    assert row["monthly_amount"] is None  # never the incomplete 5,000, never 0
    assert [c["amount"] for c in row["commitments"] if c["source"] == "EXECUTED_TASK"] == [None]


# --- loans ----------------------------------------------------------------------------------------


def loan_rows(client):
    return [
        (r["identifier_value"], r["value_kind"], r["value"])
        for r in holdings.holdings_for_client(client)["rows"]
        if r["asset_class"] == "LIABILITY"
    ]


def test_a_loan_sanction_updates_only_the_sanctioned_amount(
    changes_on, rm_user, admin1, ops1, sip_client, category, product_b
):
    spec = section(
        "LOAN_SANCTIONED",
        manual_product_name="Home Loan Co",
        category_id=category.pk,
        amount="500000.00",
    )
    review = approved_review(rm_user, admin1, sip_client, [spec])
    task = ProductChangeTask.objects.get(portfolio_review=review)
    execute(ops1, task, identifier_kind="LOAN", identifier_value="L-9", executed_amount="500000.00")
    assert ("L-9", "LOAN_SANCTIONED", Decimal("500000.00")) in loan_rows(sip_client)
    assert not [
        r for r in loan_rows(sip_client) if r[0] == "L-9" and r[1] == "LOAN_OUTSTANDING"
    ]  # not invented
    assert ("LOAN-1", "LOAN_OUTSTANDING", Decimal("75000.00")) in loan_rows(sip_client)  # untouched
    totals = holdings.holdings_for_client(sip_client)["totals"]
    assert (totals["liabilities"], totals["loans_sanctioned"]) == ("75000.00", "500000.00")
    assert totals["investments"] == "100000.00"  # loans are never investment assets


def test_a_sanction_on_an_existing_loan_keeps_its_outstanding_amount_and_adds_a_separate_row(
    changes_on, rm_user, admin1, ops1, sip_client, category, product_b
):
    from apps.portfolio_holdings.models import HoldingPosition

    loan = HoldingPosition.objects.get(client=sip_client, identifier_value="LOAN-1")
    spec = section(
        "LOAN_SANCTIONED",
        existing_position_id=loan.pk,
        product_id=product_b.pk,
        category_id=product_b.category_id,
        amount="400000.00",
    )
    review = approved_review(rm_user, admin1, sip_client, [spec])
    task = ProductChangeTask.objects.get(portfolio_review=review)
    execute(
        ops1, task, identifier_kind="LOAN", identifier_value="LOAN-1", executed_amount="400000.00"
    )
    rows = {(i, k): v for i, k, v in loan_rows(sip_client)}
    assert rows[("LOAN-1", "LOAN_OUTSTANDING")] == Decimal("75000.00")
    assert rows[("LOAN-1", "LOAN_SANCTIONED")] == Decimal("400000.00")
    assert (
        len(
            {
                r["position_id"]
                for r in holdings.holdings_for_client(sip_client)["rows"]
                if r["asset_class"] == "LIABILITY"
            }
        )
        == 1
    )


def test_outstanding_stays_unavailable_until_it_is_supplied_never_derived_from_the_sanction(
    changes_on, rm_user, admin1, ops1, sip_client, category
):
    sanction = section(
        "LOAN_SANCTIONED",
        manual_product_name="Home Loan Co",
        category_id=category.pk,
        amount="500000.00",
    )
    task = ProductChangeTask.objects.get(
        portfolio_review=approved_review(rm_user, admin1, sip_client, [sanction])
    )
    execute(ops1, task, identifier_kind="LOAN", identifier_value="L-9", executed_amount="500000.00")
    outstanding = section(
        "LOAN_OUTSTANDING", manual_product_name="Home Loan Co", category_id=category.pk, amount=None
    )
    task2 = ProductChangeTask.objects.get(
        portfolio_review=approved_review(rm_user, admin1, sip_client, [outstanding])
    )
    execute(ops1, task2, identifier_kind="LOAN", identifier_value="L-9", executed_amount=None)
    rows = {(i, k): v for i, k, v in loan_rows(sip_client)}
    assert rows[("L-9", "LOAN_SANCTIONED")] == Decimal("500000.00")
    assert rows[("L-9", "LOAN_OUTSTANDING")] is None  # unavailable - not 500000, not 0
    totals = holdings.holdings_for_client(sip_client)["totals"]
    assert totals["liabilities"] == "75000.00" and totals["liabilities_without_amount"] == 1


def test_the_database_keeps_the_two_loan_kinds_in_the_liability_class_only(sip_client):
    entry = LedgerEntry.objects.filter(asset_class="LIABILITY").first()
    for asset_class, kind in (("INVESTMENT", "LOAN_SANCTIONED"), ("INSURANCE", "LOAN_SANCTIONED")):
        with pytest.raises(DatabaseError), transaction.atomic():
            run("SET LOCAL session_replication_role = replica")
            run(
                "INSERT INTO portfolio_holdings_ledger_entry (client_id, position_id, "
                "snapshot_id, entry_type, "
                "reversal_reason, asset_class, value_kind, value, closed, provenance, evidence, "
                "created_at) "
                "SELECT client_id, position_id, snapshot_id, 'OPENING', '', %s, %s, 1, false, "
                "provenance, "
                "'[]'::jsonb, now() FROM portfolio_holdings_ledger_entry WHERE id = %s",
                [asset_class, kind, entry.pk],
            )


# --- reverse safeguards of the two new migrations
# ---------------------------------------------------------


def test_the_new_migrations_refuse_to_reverse_over_executed_sip_and_sanction_data(
    changes_on, rm_user, admin1, ops1, sip_client, category, product
):
    import importlib

    from django.apps import apps as django_apps

    m7 = importlib.import_module("apps.portfolio_changes.migrations.0007_sip_and_sanction_posting")
    m10 = importlib.import_module(
        "apps.portfolio_holdings.migrations.0010_loan_sanctioned_value_kind"
    )
    m7.refuse_reverse_with_data(django_apps, None)  # nothing executed yet: allowed
    m10.refuse_reverse_with_data(django_apps, None)
    execute(
        ops1,
        sip_task(rm_user, admin1, sip_client, category, product_id=product.pk),
        identifier_value="F-S",
        executed_amount="1.00",
    )
    with pytest.raises(RuntimeError, match="cannot be reversed"):
        m7.refuse_reverse_with_data(django_apps, None)
    sanction = section(
        "LOAN_SANCTIONED", manual_product_name="Loan Co", category_id=category.pk, amount="9.00"
    )
    task = ProductChangeTask.objects.get(
        portfolio_review=approved_review(rm_user, admin1, sip_client, [sanction])
    )
    execute(ops1, task, identifier_kind="LOAN", identifier_value="L-1", executed_amount="9.00")
    with pytest.raises(RuntimeError, match="cannot be reversed"):
        m10.refuse_reverse_with_data(django_apps, None)


def test_a_loan_sanction_refuses_an_unknown_closure_value_and_stays_pending(
    changes_on, rm_user, admin1, ops1, sip_client, category, product_b
):
    from apps.portfolio_holdings.models import HoldingPosition

    loan = HoldingPosition.objects.get(client=sip_client, identifier_value="LOAN-1")
    spec = section(
        "LOAN_SANCTIONED",
        existing_position_id=loan.pk,
        product_id=product_b.pk,
        category_id=product_b.category_id,
        amount="400000.00",
    )
    task = ProductChangeTask.objects.get(
        portfolio_review=approved_review(rm_user, admin1, sip_client, [spec])
    )
    entries = LedgerEntry.objects.count()
    with pytest.raises(FieldValidationError) as caught:
        execute(
            ops1,
            task,
            identifier_kind="LOAN",
            identifier_value="LOAN-1",
            executed_amount="400000.00",
            closure="BOGUS",  # only full, partial or empty
        )
    assert "closure" in caught.value.fields
    task.refresh_from_db()
    assert task.status == "PENDING" and LedgerEntry.objects.count() == entries
