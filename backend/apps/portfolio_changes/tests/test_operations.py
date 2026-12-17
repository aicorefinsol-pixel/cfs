"""Package 3, part 2: Operations execution, the holdings update, the independent review, the
escalation and the separate mandate tasks - service rules AND direct database guards."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.accounts import roles
from apps.core.errors import FieldValidationError
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.portfolio_changes import operations
from apps.portfolio_changes.errors import (
    ChangesNotAllowed,
    ChangesNotFound,
    ChangesStateError,
    ChangesVersionConflict,
)
from apps.portfolio_changes.models import (
    ExecutionReview,
    InvestmentProduct,
    MandateTask,
    PortfolioEscalation,
    ProductChangeTask,
)
from apps.portfolio_changes.tests.p3_fixtures import *  # noqa: F401,F403
from apps.portfolio_changes.tests.p3_fixtures import (
    TODAY,
    approved_review,
    execute,
    move,
    run,
    section,
    settle,
)
from apps.portfolio_holdings import selectors as holdings
from apps.portfolio_holdings.models import LedgerEntry

pytestmark = pytest.mark.django_db


def rows(client):
    payload = holdings.holdings_for_client(client)
    return {
        (r["product"]["name"], r["identifier_value"]): r["value"] for r in payload["rows"] or []
    }


def one_task(rm_user, admin1, holdings_client, category, **over):
    """An APPROVED lump-sum review with ONE section: existing ABC fund -> a new product."""
    client, positions = holdings_client
    spec = section(
        "LUMP_SUM",
        existing_position_id=positions["F-1001"].pk,
        manual_product_name="XYZ Fund",
        category_id=category.pk,
        amount="100000.00",
    )
    spec.update(over)
    review = approved_review(rm_user, admin1, client, [spec])
    return ProductChangeTask.objects.get(portfolio_review=review)


# --- replacement: full, partial, atomic
# -------------------------------------------------------------------


def test_full_replacement_closes_the_old_holding_and_opens_the_new_in_one_transaction(
    changes_on, rm_user, admin1, ops1, holdings_client, category
):
    client, positions = holdings_client
    task = one_task(rm_user, admin1, holdings_client, category)
    execute(ops1, task, closure="FULL", executed_amount="100000.00", identifier_value="F-NEW-1")
    task.refresh_from_db()
    assert task.status == "EXECUTED" and task.executed_by_id == ops1.pk
    current = rows(client)
    assert (
        "Example Fund A" if False else positions["F-1001"].product.name,
        "F-1001",
    ) not in current  # closed
    assert current[("XYZ Fund", "F-NEW-1")] == Decimal("100000.00")
    old, new = LedgerEntry.objects.filter(source_task_id=task.pk).order_by("id")
    assert (old.closed, old.value, old.entry_type) == (True, None, "EXECUTION")
    assert old.supersedes.entry_type == "OPENING" and new.value == Decimal("100000.00")
    assert (
        LedgerEntry.objects.filter(entry_type="OPENING").count() == 4
    )  # the baseline history is untouched


def test_partial_replacement_reduces_the_old_holding_and_keeps_its_remainder(
    changes_on, rm_user, admin1, ops1, holdings_client, category
):
    client, positions = holdings_client
    task = one_task(rm_user, admin1, holdings_client, category, amount="40000.00")
    execute(ops1, task, closure="PARTIAL", executed_amount="40000.00", identifier_value="F-NEW-2")
    current = rows(client)
    assert current[(positions["F-1001"].product.name, "F-1001")] == Decimal("60000.00")
    assert current[("XYZ Fund", "F-NEW-2")] == Decimal("40000.00")
    assert holdings.holdings_for_client(client)["totals"]["investments"] == "100000.00"


def test_an_execution_that_cannot_post_both_sides_changes_nothing(
    changes_on, rm_user, admin1, ops1, holdings_client, category
):
    client, positions = holdings_client
    task = one_task(rm_user, admin1, holdings_client, category)
    before = LedgerEntry.objects.count()
    with pytest.raises(Exception) as caught, transaction.atomic():
        execute(ops1, task, closure="PARTIAL", executed_amount="999999.00", identifier_value="F-X")
    assert "exceeds" in str(caught.value)
    task.refresh_from_db()
    assert task.status == "PENDING" and LedgerEntry.objects.count() == before
    assert not ExecutionReview.objects.exists()


def test_a_missing_amount_stays_unavailable_and_is_never_zero(
    changes_on, rm_user, admin1, ops1, holdings_client, category
):
    client, positions = holdings_client
    # the existing holding has NO amount (ACC-9) and the executed amount is not available either
    spec = section(
        "LUMP_SUM",
        existing_position_id=positions["ACC-9"].pk,
        manual_product_name="Fresh Fund",
        category_id=category.pk,
    )
    review = approved_review(rm_user, admin1, client, [spec])
    task = ProductChangeTask.objects.get(portfolio_review=review)
    execute(ops1, task, closure="PARTIAL", executed_amount=None, identifier_value="F-NEW-3")
    current = rows(client)
    assert current[(positions["ACC-9"].product.name, "ACC-9")] is None  # remainder unavailable
    assert current[("Fresh Fund", "F-NEW-3")] is None  # nothing fabricated
    assert holdings.holdings_for_client(client)["totals"]["investments_without_amount"] >= 2
    assert not [e for e in LedgerEntry.objects.filter(source_task_id=task.pk) if e.value == 0]


def test_a_new_investment_without_an_existing_product_and_a_manual_product_position(
    changes_on, rm_user, admin1, ops1, holdings_client, category
):
    client, _ = holdings_client
    masters = InvestmentProduct.objects.count()
    review = approved_review(
        rm_user,
        admin1,
        client,
        [
            section(
                "LUMP_SUM",
                manual_product_name="Brand New Fund",
                category_id=category.pk,
                amount="5000.00",
            )
        ],
    )
    task = ProductChangeTask.objects.get(portfolio_review=review)
    execute(ops1, task, executed_amount="5000.00", identifier_value="  F-777  ")
    row = next(
        r for r in holdings.holdings_for_client(client)["rows"] if r["identifier_value"] == "F-777"
    )
    assert row["product"]["id"] is None and row["product"]["name"] == "Brand New Fund"
    assert row["value"] == Decimal("5000.00") and row["entry_type"] == "EXECUTION"
    assert InvestmentProduct.objects.count() == masters  # still no Product Master record


def test_a_sip_or_loan_sanction_never_changes_a_holding_amount(
    changes_on, rm_user, admin1, ops1, holdings_client, category
):
    client, positions = holdings_client
    before = rows(client)
    spec = section(
        "SIP_MONTHLY",
        existing_position_id=positions["F-1001"].pk,
        manual_product_name="SIP Fund",
        category_id=category.pk,
        amount="5000.00",
    )
    review = approved_review(rm_user, admin1, client, [spec])
    task = ProductChangeTask.objects.get(portfolio_review=review)
    with pytest.raises(FieldValidationError):  # a closure applies only to a value-changing area
        execute(ops1, task, closure="FULL", identifier_value="F-SIP-1")
    execute(ops1, task, identifier_value="F-SIP-1", executed_amount="5000.00")
    after = rows(client)
    assert after == before  # a SIP contribution is not a holding value: no holding row, no change
    sip = holdings.holdings_for_client(client)["sip_monthly"]
    assert [(s["product"]["name"], s["monthly_amount"]) for s in sip] == [
        ("SIP Fund", Decimal("5000.00"))
    ]


# --- who may execute ------------------------------------------------------------------------------


def test_only_an_eligible_ops_employee_who_took_no_part_executes(
    changes_on, rm_user, admin1, boss_admin, ops1, ops_admin, make_user, holdings_client, category
):
    task = one_task(rm_user, admin1, holdings_client, category)
    manager = make_user(roles.OPERATIONS_MANAGER, email="p3-opsmgr@example.com")
    EmployeeFactory(user=manager, email=manager.email, department=Department.objects.get(code="HR"))
    for outsider in (admin1, boss_admin, rm_user, ops_admin, manager):
        with pytest.raises(ChangesNotAllowed):
            execute(outsider, task, closure="FULL", identifier_value="F-N")
    task.refresh_from_db()
    assert task.status == "PENDING"
    assert operations.can_execute(ops1) and not operations.can_execute(ops_admin)
    # ... also at the database: an ineligible executor named in raw SQL is refused
    with pytest.raises(DatabaseError), transaction.atomic():
        run(
            "UPDATE portfolio_changes_task SET status='EXECUTED', version=version+1, "
            "executed_by_id=%s, "
            "executed_at=now(), execution_date=current_date, closure='FULL', "
            "identifier_kind='FOLIO', "
            "identifier_value='F-1', identifier_key='F-1', execution_evidence='e' WHERE id=%s",
            [ops_admin.pk, task.pk],
        )


def test_an_execution_is_final_and_cannot_be_repeated_or_edited(
    changes_on, rm_user, admin1, ops1, ops2, holdings_client, category
):
    task = one_task(rm_user, admin1, holdings_client, category)
    execute(ops1, task, closure="FULL", executed_amount="100000.00", identifier_value="F-N1")
    with pytest.raises(ChangesStateError):
        execute(ops2, task, closure="FULL", identifier_value="F-N2", version=task.version + 1)
    for sql in (
        "UPDATE portfolio_changes_task SET execution_remarks = 'x' WHERE id = %s",
        "DELETE FROM portfolio_changes_task WHERE id = %s",
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            run(sql, [task.pk])
    entry = LedgerEntry.objects.filter(source_task_id=task.pk).first()
    with pytest.raises(DatabaseError), transaction.atomic():
        run("UPDATE portfolio_holdings_ledger_entry SET value = 1 WHERE id = %s", [entry.pk])
    with pytest.raises(ChangesVersionConflict):
        operations._check_version(task, task.version + 5)


def test_a_task_exists_only_for_an_approved_review(changes_on, rm_user, holdings_client, category):
    from apps.clients import portfolio as cp
    from apps.portfolio_changes.tests.p3_fixtures import draft_and_submit, open_review

    client, _ = holdings_client
    review = draft_and_submit(
        rm_user,
        open_review(rm_user, client),
        [section("SIP_MONTHLY", manual_product_name="A Fund", category_id=category.pk)],
    )
    line = review.revisions.get().product_lines.get()
    with pytest.raises(DatabaseError), transaction.atomic():
        ProductChangeTask.objects.create(line=line, portfolio_review=review, client=client)
    assert cp.latest_revision(review) is not None


# --- independent review
# -----------------------------------------------------------------------------------


def only(ops_user):
    """Make ops_user the ONLY eligible OPS employee (the baseline makers of the fixtures are OPS
    too)."""
    from apps.org.models import Employee

    Employee.objects.filter(department__code="OPS").exclude(user=ops_user).update(is_active=False)


def executed(rm_user, admin1, ops1, holdings_client, category, *, alone=False):
    if alone:
        only(ops1)
    task = one_task(rm_user, admin1, holdings_client, category)
    execute(ops1, task, closure="FULL", executed_amount="100000.00", identifier_value="F-N1")
    task.refresh_from_db()
    return task


def test_the_executor_never_reviews_and_a_different_ops_employee_does(
    changes_on, rm_user, admin1, boss_admin, ops1, ops2, holdings_client, category
):
    task = executed(rm_user, admin1, ops1, holdings_client, category)
    review = task.review
    assert task.status == "EXECUTED" and review.status == "PENDING"  # two separate indicators
    for outsider in (ops1, admin1, boss_admin, rm_user):
        with pytest.raises(ChangesNotAllowed):
            operations.decide_review(
                actor=outsider,
                review_id=review.pk,
                version=review.version,
                outcome="SATISFACTORY",
                remarks="ok",
            )
    with (
        pytest.raises(DatabaseError),
        transaction.atomic(),
    ):  # the database refuses the executor too
        run(
            "UPDATE portfolio_changes_exec_review SET status='SATISFACTORY', version=version+1, "
            "reviewer_id=%s, reviewed_at=now(), remarks='ok' WHERE id=%s",
            [ops1.pk, review.pk],
        )
    with pytest.raises(FieldValidationError):  # an exception needs evidence
        operations.decide_review(
            actor=ops2,
            review_id=review.pk,
            version=review.version,
            outcome="EXCEPTION_RAISED",
            remarks="wrong",
        )
    operations.decide_review(
        actor=ops2,
        review_id=review.pk,
        version=review.version,
        outcome="SATISFACTORY",
        remarks="Checked the note",
    )
    review.refresh_from_db()
    assert (review.status, review.reviewer_id) == ("SATISFACTORY", ops2.pk)
    with pytest.raises(ChangesStateError):  # a decision is frozen
        operations.decide_review(
            actor=ops2,
            review_id=review.pk,
            version=review.version,
            outcome="EXCEPTION_RAISED",
            remarks="again",
            evidence_reference="x",
        )
    task.refresh_from_db()
    assert task.status == "EXECUTED"  # the execution never depended on the review


def test_an_exception_is_recorded_without_touching_holdings(
    changes_on, rm_user, admin1, ops1, ops2, holdings_client, category
):
    client, _ = holdings_client
    task = executed(rm_user, admin1, ops1, holdings_client, category)
    before = holdings.holdings_for_client(client)
    review = task.review
    operations.decide_review(
        actor=ops2,
        review_id=review.pk,
        version=review.version,
        outcome="EXCEPTION_RAISED",
        remarks="Amount differs",
        evidence_reference="Statement p2",
    )
    review.refresh_from_db()
    assert review.status == "EXCEPTION_RAISED"
    assert holdings.holdings_for_client(client) == before  # no correction path is exposed


# --- escalation -----------------------------------------------------------------------------------


def test_no_eligible_reviewer_opens_an_escalation_that_grants_no_authority(
    changes_on, rm_user, admin1, admin2, boss_admin, ops1, holdings_client, category
):
    task = executed(rm_user, admin1, ops1, holdings_client, category, alone=True)
    review = task.review
    escalation = review.escalations.get()
    assert escalation.status == "OPEN" and review.status == "PENDING"
    assert task.status == "EXECUTED"  # execution complete although the review is pending
    # nobody gains authority through it
    for user in (admin1, admin2, boss_admin, ops1):
        with pytest.raises(ChangesNotAllowed):
            operations.decide_review(
                actor=user,
                review_id=review.pk,
                version=review.version,
                outcome="SATISFACTORY",
                remarks="x",
            )
    # the Admin who approved the review is involved; a Boss is never a fallback
    for user in (admin1, boss_admin):
        with pytest.raises(ChangesNotAllowed):
            operations.resolve_escalation(
                actor=user, escalation_id=escalation.pk, version=escalation.version, note="x"
            )
    with (
        pytest.raises(DatabaseError),
        transaction.atomic(),
    ):  # the database refuses a non-Admin resolver too
        run(
            "UPDATE portfolio_changes_escalation SET status='RESOLVED', version=version+1, "
            "resolved_by_id=%s, "
            "resolved_at=now(), resolution_note='x' WHERE id=%s",
            [ops1.pk, escalation.pk],
        )
    with pytest.raises(FieldValidationError):
        operations.resolve_escalation(
            actor=admin2, escalation_id=escalation.pk, version=escalation.version, note=" "
        )
    operations.resolve_escalation(
        actor=admin2,
        escalation_id=escalation.pk,
        version=escalation.version,
        note="Asked HR to add a reviewer",
    )
    escalation.refresh_from_db()
    review.refresh_from_db()
    assert escalation.status == "RESOLVED" and escalation.resolved_by_id == admin2.pk
    assert (
        review.status == "PENDING" and review.reviewer_id is None
    )  # resolving changes nothing else
    assert PortfolioEscalation.objects.count() == 1


def test_an_escalation_stays_open_when_no_eligible_admin_exists(
    changes_on, rm_user, admin1, ops1, holdings_client, category
):
    task = executed(rm_user, admin1, ops1, holdings_client, category, alone=True)
    escalation = task.review.escalations.get()
    from django.contrib.auth import get_user_model

    get_user_model().objects.filter(groups__name="Admin").exclude(pk=admin1.pk).update(
        is_active=False
    )
    from apps.portfolio_changes.api import presenters

    item = presenters.escalation_item(escalation, admin1)
    assert (
        item["status"] == "OPEN"
        and item["eligible_admin_exists"] is False
        and item["can_resolve"] is False
    )


def test_with_a_second_ops_employee_no_escalation_opens(
    changes_on, rm_user, admin1, ops1, ops2, holdings_client, category
):
    task = executed(rm_user, admin1, ops1, holdings_client, category)
    assert not task.review.escalations.exists()
    assert operations.can_review_task(ops2, task)


# --- separate mandate tasks
# -------------------------------------------------------------------------------


def test_mandate_tasks_are_explicit_staged_and_separate_from_the_execution_status(
    changes_on, rm_user, admin1, ops1, ops2, holdings_client, category
):
    task = one_task(rm_user, admin1, holdings_client, category)
    assert not MandateTask.objects.exists()  # never created automatically
    with pytest.raises(ChangesNotAllowed):
        operations.create_mandate_task(actor=admin1, task_id=task.pk, requirement_note="needs one")
    mandate = operations.create_mandate_task(
        actor=ops1, task_id=task.pk, requirement_note="New SIP needs a mandate"
    )
    with pytest.raises(ChangesStateError):  # not registered before sent
        operations.record_mandate_stage(
            actor=ops2,
            mandate_task_id=mandate.pk,
            version=mandate.version,
            stage="register",
            reference="R1",
        )
    mandate = operations.record_mandate_stage(
        actor=ops1,
        mandate_task_id=mandate.pk,
        version=mandate.version,
        stage="send",
        reference="Sent 11/11",
    )
    with pytest.raises(ChangesNotAllowed):  # a different person registers
        operations.record_mandate_stage(
            actor=ops1,
            mandate_task_id=mandate.pk,
            version=mandate.version,
            stage="register",
            reference="R1",
        )
    mandate = operations.record_mandate_stage(
        actor=ops2,
        mandate_task_id=mandate.pk,
        version=mandate.version,
        stage="register",
        reference="UMRN-9",
    )
    with pytest.raises(ChangesStateError):
        operations.record_mandate_stage(
            actor=ops2,
            mandate_task_id=mandate.pk,
            version=mandate.version,
            stage="register",
            reference="again",
        )
    mandate = operations.record_mandate_stage(
        actor=ops1,
        mandate_task_id=mandate.pk,
        version=mandate.version,
        stage="activate",
        reference="Live",
    )
    assert (mandate.sent_by_id, mandate.registered_by_id, mandate.activated_by_id) == (
        ops1.pk,
        ops2.pk,
        ops1.pk,
    )
    task.refresh_from_db()
    assert (
        task.status == "PENDING"
    )  # the product-change status is independent of the mandate stages
    with pytest.raises(DatabaseError), transaction.atomic():
        run(
            "UPDATE portfolio_changes_mandate_task SET sent_reference = 'x' WHERE id = %s",
            [mandate.pk],
        )
    from apps.portfolio_holdings.models import MandateReferenceOwner, SipMandate

    assert (
        not MandateReferenceOwner.objects.exists() and not SipMandate.objects.exists()
    )  # baseline ownership untouched


# --- a rebaseline replaces executed history too
# ---------------------------------------------------------------


def test_a_rebaseline_reverses_every_current_entry_including_executions(
    changes_on, rm_user, admin1, ops1, other_ops, maker, verifier, holdings_client, category
):
    from apps.portfolio_holdings.models import BaselineSnapshot
    from apps.portfolio_holdings.tests.conftest import add_evidence as ev
    from apps.portfolio_holdings.tests.conftest import add_line as al
    from apps.portfolio_holdings.tests.conftest import new_snapshot as ns

    client, _ = holdings_client
    task = one_task(rm_user, admin1, holdings_client, category)
    execute(ops1, task, closure="FULL", executed_amount="100000.00", identifier_value="F-N1")
    base = BaselineSnapshot.objects.get(client=client, status="VERIFIED")
    successor = ns(maker, client, kind="REBASELINE", supersedes=base, as_of=TODAY)
    from apps.portfolio_holdings.context import content_actor

    with content_actor(maker):
        line = al(
            successor,
            InvestmentProduct.objects.first(),
            "NEW-1",
            kind="FOLIO",
            basis="DISPLAY_VALUE",
            reported=Decimal("10.00"),
        )
    ev(maker, line=line)
    successor = move(successor, maker, "PENDING", "Submitted")
    settle()
    successor.refresh_from_db()
    move(successor, verifier, "VERIFIED", "Checked", verified_digest=successor.content_digest)
    move(base, other_ops, "SUPERSEDED", "Replaced")
    settle()
    current = rows(client)
    assert list(current.values()) == [Decimal("10.00")]  # only the new baseline is current
    assert LedgerEntry.objects.filter(entry_type="REVERSAL").count() >= 2


# --- audit fixes ----------------------------------------------------------------------------------


def test_a_partial_replacement_that_equals_the_holding_must_be_recorded_as_full(
    changes_on, rm_user, admin1, ops1, holdings_client, category
):
    task = one_task(rm_user, admin1, holdings_client, category)
    with pytest.raises(Exception) as caught, transaction.atomic():
        execute(ops1, task, closure="PARTIAL", executed_amount="100000.00", identifier_value="F-Z")
    assert "full replacement" in str(caught.value)  # never an invented zero remainder
    task.refresh_from_db()
    assert task.status == "PENDING"


def test_a_holding_with_a_pending_task_cannot_be_proposed_again_elsewhere(
    changes_on, rm_user, admin1, holdings_client, category
):
    from apps.portfolio_changes import product_changes
    from apps.portfolio_changes.tests.p3_fixtures import open_review

    client, positions = holdings_client
    one_task(rm_user, admin1, holdings_client, category)  # review 1 approved, task pending
    review = open_review(rm_user, client)
    with pytest.raises(FieldValidationError) as caught:
        product_changes.save_draft(
            actor=rm_user,
            review_id=review.pk,
            revision_version=review.revisions.get().version,
            sections=[
                section(
                    "LUMP_SUM",
                    existing_position_id=positions["F-1001"].pk,
                    manual_product_name="Other Fund",
                    category_id=category.pk,
                )
            ],
        )
    assert "sections.0.existing_position_id" in caught.value.fields


def test_an_escalation_opens_later_when_the_only_other_reviewer_disappears(
    changes_on, rm_user, admin1, ops1, ops2, holdings_client, category
):
    task = executed(rm_user, admin1, ops1, holdings_client, category)
    assert not task.review.escalations.exists()  # ops2 could review
    from apps.org.models import Employee

    Employee.objects.filter(department__code="OPS").exclude(user=ops1).update(is_active=False)
    assert operations.open_missing_escalations() == 1
    assert operations.open_missing_escalations() == 0  # idempotent
    assert task.review.escalations.filter(status="OPEN").count() == 1


def test_a_metric_line_review_stays_in_the_legacy_workflow(changes_on, rm_user, admin1, rm_client):
    from apps.clients import portfolio as cp
    from apps.clients.models import PortfolioProposalLine
    from apps.portfolio_changes.api import presenters

    review = cp.create_review(actor=rm_user, client_id=rm_client.pk, review_date=cp.date.today())
    PortfolioProposalLine.objects.create(
        revision=review.revisions.get(),
        metric="SIP",
        new_state="KNOWN",
        new_amount=Decimal("5000.00"),
        new_as_of_date=cp.date.today(),
        reason="r",
    )
    payload = presenters.changes_payload(admin1, review)
    assert payload["uses_metric_lines"] is True
    assert not any(payload["capabilities"].values())


# --- an unknown id and invalid execution inputs ----------------------------------------

UNKNOWN = 10**9
NOT_FOUND_CALLS = {
    "execute_task": lambda ops, admin: operations.execute_task(
        actor=ops,
        task_id=UNKNOWN,
        version=1,
        execution_date=TODAY,
        closure="",
        executed_amount=None,
        identifier_kind="FOLIO",
        identifier_value="F-1",
        evidence_reference="Contract note",
    ),
    "decide_review": lambda ops, admin: operations.decide_review(
        actor=ops, review_id=UNKNOWN, version=1, outcome="SATISFACTORY", remarks="Checked"
    ),
    "resolve_escalation": lambda ops, admin: operations.resolve_escalation(
        actor=admin, escalation_id=UNKNOWN, version=1, note="Raised with HR"
    ),
    "request_cancellation": lambda ops, admin: operations.request_cancellation(
        actor=ops, task_id=UNKNOWN, reason="Client withdrew"
    ),
    "decide_cancellation": lambda ops, admin: operations.decide_cancellation(
        actor=admin, request_id=UNKNOWN, version=1, approve=True, note="Agreed"
    ),
    "create_mandate_task": lambda ops, admin: operations.create_mandate_task(
        actor=ops, task_id=UNKNOWN, requirement_note="Needs a mandate"
    ),
    "record_mandate_stage": lambda ops, admin: operations.record_mandate_stage(
        actor=ops, mandate_task_id=UNKNOWN, version=1, stage="send", reference="Sent"
    ),
}


@pytest.mark.parametrize("name", sorted(NOT_FOUND_CALLS))
def test_every_operations_service_answers_not_found_for_an_unknown_id(
    changes_on, ops1, admin1, name
):
    with pytest.raises(ChangesNotFound):
        NOT_FOUND_CALLS[name](ops1, admin1)
    assert not MandateTask.objects.exists() and not PortfolioEscalation.objects.exists()
    assert not ProductChangeTask.objects.exists() and not ExecutionReview.objects.exists()


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"version": None}, "version"),
        ({"version": True}, "version"),
        ({"version": "1"}, "version"),
        ({"execution_date": TODAY + timedelta(days=2)}, "execution_date"),
        ({"execution_date": None}, "execution_date"),
        ({"identifier_kind": "LOAN"}, "identifier_kind"),  # a loan number for an investment
        ({"identifier_value": ""}, "identifier_value"),
        ({"identifier_value": "x" * 121}, "identifier_value"),
        ({"evidence_reference": "  "}, "evidence_reference"),
        ({"evidence_reference": "e" * 501}, "evidence_reference"),
        ({"closure": ""}, "closure"),  # replacing an existing holding must say full or partial
    ],
)
def test_execution_inputs_are_validated_and_nothing_is_saved(
    changes_on, rm_user, admin1, ops1, holdings_client, category, overrides, field
):
    task = one_task(rm_user, admin1, holdings_client, category)
    version, entries = task.version, LedgerEntry.objects.count()
    good = {"closure": "FULL", "executed_amount": "100000.00", "identifier_value": "F-NEW-1"}
    with pytest.raises(FieldValidationError) as caught:
        execute(ops1, task, **{**good, **overrides})
    assert field in caught.value.fields
    task.refresh_from_db()
    assert (task.status, task.version) == ("PENDING", version)  # nothing was recorded
    assert LedgerEntry.objects.count() == entries and not ExecutionReview.objects.exists()
