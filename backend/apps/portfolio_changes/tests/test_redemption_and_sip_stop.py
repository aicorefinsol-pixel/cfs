"""Package 3 follow-up: redemption / exit and SIP stop through Review -> Admin -> Operations."""

from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.core.errors import FieldValidationError
from apps.portfolio_changes import product_changes
from apps.portfolio_changes.errors import ChangesNotAllowed, ChangesStateError
from apps.portfolio_changes.models import ProductChangeTask
from apps.portfolio_changes.tests.p3_fixtures import *  # noqa: F401,F403
from apps.portfolio_changes.tests.p3_fixtures import (
    approved_review,
    execute,
    open_review,
    run,
    section,
)
from apps.portfolio_changes.tests.test_sip_and_loan_corrections import (  # noqa: F401
    sip_client,
    sip_task,
)
from apps.portfolio_holdings import selectors as holdings
from apps.portfolio_holdings.models import (
    HoldingPosition,
    LedgerEntry,
    SipMandate,
    SipMandateMovement,
)

pytestmark = pytest.mark.django_db


def rows(client):
    return {
        (r["identifier_value"], r["value_kind"]): r["value"]
        for r in holdings.holdings_for_client(client)["rows"] or []
    }


def redemption(rm_user, admin, client, category, identifier, action, **over):
    position = HoldingPosition.objects.get(client=client, identifier_value=identifier)
    spec = section(
        "LUMP_SUM", action=action, existing_position_id=position.pk, category_id=category.pk, **over
    )
    review = approved_review(rm_user, admin, client, [spec])
    return ProductChangeTask.objects.get(portfolio_review=review)


def run_redemption(ops, task, amount=None):
    return execute(
        ops, task, closure="", executed_amount=amount, identifier_kind="", identifier_value=""
    )


# --- redemption -----------------------------------------------------------------------------------


def test_submission_and_approval_alone_never_subtract_a_holding(
    changes_on,
    rm_user,
    admin1,
    sip_client,  # noqa: F811
    category,
):
    before = holdings.holdings_for_client(sip_client)
    task = redemption(
        rm_user, admin1, sip_client, category, "F-1001", "PARTIAL_REDEMPTION", amount="40000.00"
    )
    assert task.status == "PENDING"
    assert (
        holdings.holdings_for_client(sip_client) == before
    )  # recommended, submitted AND approved: untouched
    assert not LedgerEntry.objects.filter(source_task_id=task.pk).exists()


def test_a_partial_redemption_subtracts_the_actual_executed_amount_and_keeps_the_remainder(
    changes_on,
    rm_user,
    admin1,
    ops1,
    sip_client,  # noqa: F811
    category,
):
    task = redemption(
        rm_user, admin1, sip_client, category, "F-1001", "PARTIAL_REDEMPTION", amount="1.00"
    )
    run_redemption(
        ops1, task, "40000.00"
    )  # Operations records the ACTUAL amount, not the recommended one
    assert rows(sip_client)[("F-1001", "CURRENT_VALUE")] == Decimal("60000.00")
    (entry,) = LedgerEntry.objects.filter(source_task_id=task.pk)
    assert entry.entry_type == "EXECUTION" and entry.supersedes.entry_type == "OPENING"
    assert float(entry.evidence[0]["executed_amount"]) == 40000.0  # kept in the immutable history
    assert holdings.holdings_for_client(sip_client)["totals"]["investments"] == "60000.00"


def test_a_redemption_never_creates_a_negative_or_a_fabricated_zero_holding(
    changes_on,
    rm_user,
    admin1,
    ops1,
    sip_client,  # noqa: F811
    category,
):
    task = redemption(rm_user, admin1, sip_client, category, "F-1001", "PARTIAL_REDEMPTION")
    before = LedgerEntry.objects.count()
    for amount in ("100001.00", "100000.00"):  # more than held; and exactly all of it
        with pytest.raises(Exception) as caught, transaction.atomic():
            run_redemption(ops1, task, amount)
        assert "full replacement" in str(caught.value)
    with pytest.raises(FieldValidationError):  # a partial redemption must state its amount
        run_redemption(ops1, task, None)
    task.refresh_from_db()
    assert task.status == "PENDING" and LedgerEntry.objects.count() == before
    assert rows(sip_client)[("F-1001", "CURRENT_VALUE")] == Decimal("100000.00")


def test_a_partial_redemption_of_an_unavailable_holding_invents_no_remainder(
    changes_on, rm_user, admin1, ops1, holdings_client, category
):
    client, _ = holdings_client
    task = redemption(rm_user, admin1, client, category, "ACC-9", "PARTIAL_REDEMPTION")
    run_redemption(ops1, task, "250.00")
    assert (
        rows(client)[("ACC-9", "CURRENT_VALUE")] is None
    )  # still unavailable - never 0, never negative
    (entry,) = LedgerEntry.objects.filter(source_task_id=task.pk)
    assert (
        entry.value is None and float(entry.evidence[0]["executed_amount"]) == 250.0
    )  # amount retained


def test_a_full_redemption_removes_the_active_holding_but_preserves_every_record(
    changes_on,
    rm_user,
    admin1,
    ops1,
    sip_client,  # noqa: F811
    category,
):
    position = HoldingPosition.objects.get(client=sip_client, identifier_value="F-1001")
    opening = LedgerEntry.objects.get(position=position, entry_type="OPENING")
    task = redemption(rm_user, admin1, sip_client, category, "F-1001", "FULL_REDEMPTION")
    run_redemption(ops1, task, None)  # the amount is optional for a full exit
    assert ("F-1001", "CURRENT_VALUE") not in rows(sip_client)
    assert holdings.holdings_for_client(sip_client)["totals"]["investments"] == "0.00"
    assert HoldingPosition.objects.filter(pk=position.pk).exists()  # the product record is kept
    opening.refresh_from_db()  # the opening, the execution and the task all remain
    closed = LedgerEntry.objects.get(source_task_id=task.pk)
    assert closed.closed and closed.supersedes_id == opening.pk
    task.refresh_from_db()
    assert task.status == "EXECUTED" and task.closure == "FULL"


def test_a_replayed_or_repeated_redemption_cannot_post_twice(
    changes_on,
    rm_user,
    admin1,
    ops1,
    ops2,
    sip_client,  # noqa: F811
    category,
):
    task = redemption(rm_user, admin1, sip_client, category, "F-1001", "PARTIAL_REDEMPTION")
    run_redemption(ops1, task, "40000.00")
    entries = LedgerEntry.objects.count()
    with pytest.raises(ChangesStateError):
        run_redemption(ops2, task, "40000.00")
    with pytest.raises(DatabaseError), transaction.atomic():
        run("UPDATE portfolio_changes_task SET executed_amount = 1 WHERE id = %s", [task.pk])
    assert LedgerEntry.objects.count() == entries
    assert rows(sip_client)[("F-1001", "CURRENT_VALUE")] == Decimal(
        "60000.00"
    )  # subtracted exactly once


def test_only_eligible_ops_executes_a_redemption(
    changes_on,
    rm_user,
    admin1,
    boss_admin,
    ops_admin,
    ops1,
    sip_client,  # noqa: F811
    category,
):
    task = redemption(rm_user, admin1, sip_client, category, "F-1001", "PARTIAL_REDEMPTION")
    for outsider in (admin1, boss_admin, ops_admin, rm_user):
        with pytest.raises(ChangesNotAllowed):
            run_redemption(outsider, task, "10.00")
    run_redemption(ops1, task, "10.00")
    assert task.review is not None  # the independent review record opens, separately


def test_redemption_and_stop_sections_are_validated(  # noqa: F811
    changes_on,
    rm_user,
    sip_client,
    category,
):
    review = open_review(rm_user, sip_client)
    version = review.revisions.get().version
    position = HoldingPosition.objects.get(client=sip_client, identifier_value="F-1001")
    bad = [
        section("LUMP_SUM", action="FULL_REDEMPTION", category_id=category.pk),  # no holding named
        section(
            "SIP_MONTHLY",
            action="PARTIAL_REDEMPTION",
            existing_position_id=position.pk,
            category_id=category.pk,
        ),
        section("LOAN_SANCTIONED", action="FULL_REDEMPTION", category_id=category.pk),
        section(
            "SIP_MONTHLY",
            action="SIP_STOP",
            stop_source="BASELINE_MANDATE",
            stop_id=999999,
            category_id=category.pk,
        ),
    ]
    for spec in bad:
        with pytest.raises(FieldValidationError):
            product_changes.save_draft(
                actor=rm_user, review_id=review.pk, revision_version=version, sections=[spec]
            )


# --- SIP stop -------------------------------------------------------------------------------------


def stop_task(rm_user, admin, client, category, source, sid):
    spec = section(
        "SIP_MONTHLY", action="SIP_STOP", stop_source=source, stop_id=sid, category_id=category.pk
    )
    return ProductChangeTask.objects.get(
        portfolio_review=approved_review(rm_user, admin, client, [spec])
    )


def sip_total(client, product):
    return {
        r["product"]["id"]: r["monthly_amount"]
        for r in holdings.holdings_for_client(client)["sip_monthly"]
    }.get(product.pk)


def test_a_sip_stop_ends_the_contribution_but_never_reduces_the_accumulated_holding(
    changes_on,
    rm_user,
    admin1,
    ops1,
    sip_client,  # noqa: F811
    category,
    product,
):
    mandate = holdings.holdings_for_client(sip_client)["sip_mandates"][0]
    before_rows = rows(sip_client)
    before = holdings.holdings_for_client(sip_client)["totals"]
    entries, masters, movements = (
        LedgerEntry.objects.count(),
        SipMandate.objects.count(),
        SipMandateMovement.objects.count(),
    )
    task = stop_task(rm_user, admin1, sip_client, category, "BASELINE_MANDATE", mandate["id"])
    assert sip_total(sip_client, product) == Decimal(
        "5000.00"
    )  # approved, NOT executed: still counted
    execute(ops1, task, closure="", executed_amount=None, identifier_kind="", identifier_value="")
    assert sip_total(sip_client, product) is None  # stopped: excluded from the monthly contribution
    assert (
        rows(sip_client) == before_rows
        and holdings.holdings_for_client(sip_client)["totals"] == before
    )
    assert LedgerEntry.objects.count() == entries  # the stop posts nothing
    assert (SipMandate.objects.count(), SipMandateMovement.objects.count()) == (
        masters,
        movements,
    )  # history kept


def test_a_stopped_sip_is_excluded_from_the_total_but_the_others_stay(
    changes_on,
    rm_user,
    admin1,
    ops1,
    sip_client,  # noqa: F811
    category,
    product,
):
    two = sip_task(rm_user, admin1, sip_client, category, product_id=product.pk)
    execute(ops1, two, identifier_value="F-SIP-2", executed_amount="2000.00")
    assert sip_total(sip_client, product) == Decimal("7000.00")
    stop = stop_task(rm_user, admin1, sip_client, category, "EXECUTED_TASK", two.pk)
    execute(ops1, stop, closure="", executed_amount=None, identifier_kind="", identifier_value="")
    assert sip_total(sip_client, product) == Decimal("5000.00")  # only the stopped 2,000 is gone


def test_a_stop_cannot_be_executed_twice_or_aimed_at_a_stopped_sip(
    changes_on,
    rm_user,
    admin1,
    ops1,
    ops2,
    sip_client,  # noqa: F811
    category,
):
    mandate = holdings.holdings_for_client(sip_client)["sip_mandates"][0]
    task = stop_task(rm_user, admin1, sip_client, category, "BASELINE_MANDATE", mandate["id"])
    execute(ops1, task, closure="", executed_amount=None, identifier_kind="", identifier_value="")
    with pytest.raises(ChangesStateError):
        execute(
            ops2,
            task,
            closure="",
            executed_amount=None,
            identifier_kind="",
            identifier_value="",
            version=task.version + 1,
        )
    review = open_review(rm_user, sip_client)
    with pytest.raises(FieldValidationError):  # the SIP is no longer active
        product_changes.save_draft(
            actor=rm_user,
            review_id=review.pk,
            revision_version=review.revisions.get().version,
            sections=[
                section(
                    "SIP_MONTHLY",
                    action="SIP_STOP",
                    stop_source="BASELINE_MANDATE",
                    stop_id=mandate["id"],
                    category_id=category.pk,
                )
            ],
        )


def test_redeeming_the_accumulated_investment_does_not_stop_the_sip(
    changes_on,
    rm_user,
    admin1,
    ops1,
    sip_client,  # noqa: F811
    category,
    product,
):
    task = redemption(rm_user, admin1, sip_client, category, "F-1001", "FULL_REDEMPTION")
    run_redemption(ops1, task, None)
    assert ("F-1001", "CURRENT_VALUE") not in rows(sip_client)  # the holding is redeemed ...
    assert sip_total(sip_client, product) == Decimal("5000.00")  # ... the SIP keeps running


def test_a_sip_with_a_pending_stop_cannot_be_named_again_by_another_review(
    changes_on,
    rm_user,
    admin1,
    sip_client,  # noqa: F811
    category,
):
    mandate = holdings.holdings_for_client(sip_client)["sip_mandates"][0]
    task = stop_task(rm_user, admin1, sip_client, category, "BASELINE_MANDATE", mandate["id"])
    assert task.status == "PENDING"
    review = open_review(
        rm_user, sip_client
    )  # one open review per client: this one starts after approval
    with pytest.raises(FieldValidationError) as caught:
        product_changes.save_draft(
            actor=rm_user,
            review_id=review.pk,
            revision_version=review.revisions.get().version,
            sections=[
                section(
                    "SIP_MONTHLY",
                    action="SIP_STOP",
                    stop_source="BASELINE_MANDATE",
                    stop_id=mandate["id"],
                    category_id=category.pk,
                )
            ],
        )
    assert (
        "sections.0.stop_id" in caught.value.fields
    )  # so no second, unexecutable stop task can exist


def test_a_sip_stop_carries_no_amount_and_nothing_changes_when_one_is_given(
    changes_on,
    rm_user,
    admin1,
    ops1,
    sip_client,  # noqa: F811
    category,
):
    mandate = holdings.holdings_for_client(sip_client)["sip_mandates"][0]
    task = stop_task(rm_user, admin1, sip_client, category, "BASELINE_MANDATE", mandate["id"])
    entries = LedgerEntry.objects.count()
    with pytest.raises(FieldValidationError) as caught:
        execute(
            ops1,
            task,
            closure="",
            executed_amount="100.00",
            identifier_kind="",
            identifier_value="",
        )
    assert "executed_amount" in caught.value.fields
    task.refresh_from_db()
    assert task.status == "PENDING"  # the stop was not executed
    assert LedgerEntry.objects.count() == entries
    assert holdings.holdings_for_client(sip_client)["sip_mandates"][0]["id"] == mandate["id"]
