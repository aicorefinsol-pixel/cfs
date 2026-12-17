"""Phase 5, step 2: a failure in any portfolio-update hook (or in the business step around it) rolls
the WHOLE enclosing transaction back. Real committed transactions (django_db(transaction=True)),
so the state compared after the failure is what the database actually persisted, not in-memory
objects. Every test takes a full snapshot of the affected tables before the failing call and
asserts it is identical afterwards. Like the other concurrency tests, a module fixture empties the
database first and restores the seeded data afterwards."""

import pytest
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.clients import services as client_services
from apps.clients.errors import PortfolioStale
from apps.clients.models import (
    Client,
    ClientAssignment,
    ClientEvent,
    PortfolioChange,
    PortfolioReview,
    PortfolioReviewRevision,
    PortfolioValue,
)
from apps.clients.tests.workflow import final_admin, set_official
from apps.redemptions import portfolio_updates
from apps.redemptions.models import (
    PortfolioUpdateEvent,
    PortfolioUpdateItem,
    PortfolioUpdateItemDeclaration,
    PortfolioUpdateObligation,
    RedemptionExecution,
    RedemptionExecutionEvent,
)
from apps.redemptions.tests.exec_helpers import void
from apps.redemptions.tests.pu_helpers import (
    approve,
    at,
    draft_review,
    item_of,
    line,
    submit,
    verified_execution,
)

pytestmark = [
    pytest.mark.django_db(transaction=True, serialized_rollback=True),
    pytest.mark.usefixtures("open_recording"),
]
EVIDENCE = "Client call note"


class Boom(RuntimeError):
    pass


@pytest.fixture(scope="module", autouse=True)
def _start_from_an_empty_database(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        call_command(
            "flush",
            interactive=False,
            inhibit_post_migrate=True,
            reset_sequences=False,
            verbosity=0,
        )
    yield
    with django_db_blocker.unblock():
        call_command(
            "flush",
            interactive=False,
            inhibit_post_migrate=True,
            reset_sequences=False,
            verbosity=0,
        )
        seeded = getattr(connection, "_test_serialized_contents", None)
        if seeded:
            connection.creation.deserialize_db_from_string(seeded)
        else:
            call_command("flush", interactive=False, reset_sequences=False, verbosity=0)


@pytest.fixture
def handlers(ops_a, ops_b, ops_c):
    return ops_a, ops_b, ops_c


@pytest.fixture
def rm(rm_emp):
    return rm_emp.user


def snapshot():
    """Everything the hooks and the business steps around them can write, as the DB holds it."""

    def rows(model, *fields):
        return list(model.objects.order_by("pk").values_list("pk", *fields))

    return {
        "portfolio_values": rows(PortfolioValue, "metric", "amount"),
        "portfolio_changes": PortfolioChange.objects.count(),
        "reviews": rows(PortfolioReview, "status", "version"),
        "revisions": rows(PortfolioReviewRevision, "status", "version"),
        "obligations": rows(
            PortfolioUpdateObligation, "kind", "status", "responsible_rm_id", "version", "closed_at"
        ),
        "items": rows(PortfolioUpdateItem, "kind", "status", "version", "covered_by_review_id"),
        "declarations": rows(PortfolioUpdateItemDeclaration, "evidence_reference"),
        "pu_events": PortfolioUpdateEvent.objects.count(),
        "executions": rows(RedemptionExecution, "status", "version", "voided_at"),
        "execution_events": RedemptionExecutionEvent.objects.count(),
        "clients": rows(Client, "assigned_rm_id", "version"),
        "assignments": ClientAssignment.objects.count(),
        "client_events": ClientEvent.objects.count(),
        "audit": AuditLog.objects.count(),
    }


def _fail_after(monkeypatch, module, name):
    """Run the real function (so it has WRITTEN), then fail: the rollback must undo its writes.
    Returns the snapshots taken inside the doomed transaction (to prove something was written)."""
    real, seen = getattr(module, name), []

    def failing(*args, **kwargs):
        real(*args, **kwargs)
        seen.append(snapshot())  # what the function had written inside the doomed transaction
        raise Boom(name)

    monkeypatch.setattr(module, name, failing)
    return seen


def _linked_submitted_review(rm_emp, rm, kyc_client, handlers, ref, *, count=1):
    with at(0):
        executions = [
            verified_execution(rm_emp, kyc_client, handlers, f"{ref} {n}") for n in range(count)
        ]
        items = [item_of(ex) for ex in executions]
    with at(1):
        review = draft_review(rm, kyc_client, [(item, EVIDENCE) for item in items], lines=[line()])
        submit(rm, review)
    return executions, items, review


def _assert_untouched_obligation(items, review=None):
    for item in items:
        assert PortfolioUpdateItem.objects.get(pk=item.pk).status == "PENDING"
    assert PortfolioUpdateObligation.objects.get(pk=items[0].obligation_id).status == "OPEN"
    if review is not None:
        assert PortfolioReview.objects.get(pk=review.pk).status == "SUBMITTED"


# --- 1. stale portfolio refusal ---------------------------------------------------------------


def test_a_stale_portfolio_refusal_on_a_linked_review_changes_nothing(
    kyc_client, rm_emp, rm, handlers
):
    _, items, review = _linked_submitted_review(rm_emp, rm, kyc_client, handlers, "UTR RB1")
    with at(1.5):  # the official portfolio moves after the submission
        set_official(
            kyc_client,
            "SIP",
            actor=final_admin(),
            amount="1000.00",
            as_of_date=timezone.localdate(),
        )
    before = snapshot()
    with at(2), pytest.raises(PortfolioStale):
        approve(review)
    assert snapshot() == before
    _assert_untouched_obligation(items, review)
    assert PortfolioValue.objects.filter(metric="AUM").count() == 0  # the proposal was not applied


# --- 2. failure inside on_review_approved, and later in decide_review -------------------------


def test_a_failure_inside_on_review_approved_rolls_the_approval_back(
    kyc_client, rm_emp, rm, handlers, monkeypatch
):
    _, items, review = _linked_submitted_review(rm_emp, rm, kyc_client, handlers, "UTR RB2")
    before = snapshot()
    seen = _fail_after(monkeypatch, portfolio_updates, "on_review_approved")
    with at(2), pytest.raises(Boom):
        approve(review)
    assert seen and seen[0] != before  # the items had been covered, then it failed
    assert snapshot() == before
    _assert_untouched_obligation(items, review)
    assert PortfolioValue.objects.count() == 0 and PortfolioChange.objects.count() == 0


def test_a_failure_while_settling_after_the_items_were_covered_rolls_back_the_covers(
    kyc_client, rm_emp, rm, handlers, monkeypatch
):
    _, items, review = _linked_submitted_review(
        rm_emp, rm, kyc_client, handlers, "UTR RB3", count=2
    )
    before = snapshot()
    seen = _fail_after(monkeypatch, portfolio_updates, "_settle")
    with at(2), pytest.raises(Boom):
        approve(review)
    assert seen and seen[0]["items"] != before["items"]  # both covers were written
    assert snapshot() == before
    _assert_untouched_obligation(items, review)


def test_a_failure_later_in_decide_review_rolls_back_the_hook_and_the_applied_values(
    kyc_client, rm_emp, rm, handlers, monkeypatch
):
    _, items, review = _linked_submitted_review(rm_emp, rm, kyc_client, handlers, "UTR RB4")
    before = snapshot()
    from apps.audit import services as audit

    real = audit.record

    def failing(**kwargs):
        if kwargs.get("action") == "client.review_approved":  # the very last write of the approval
            raise Boom("late failure")
        return real(**kwargs)

    monkeypatch.setattr(audit, "record", failing)
    with at(2), pytest.raises(Boom):
        approve(review)
    monkeypatch.undo()
    assert snapshot() == before
    _assert_untouched_obligation(items, review)
    assert PortfolioValue.objects.count() == 0 and PortfolioChange.objects.count() == 0


# --- 3. failure inside on_execution_voided ----------------------------------------------------


def test_a_failure_inside_on_execution_voided_leaves_a_pending_item_and_the_execution(
    kyc_client, rm_emp, handlers, monkeypatch
):
    with at(0):
        ex = verified_execution(rm_emp, kyc_client, handlers, "UTR RB5")
    before = snapshot()
    seen = _fail_after(monkeypatch, portfolio_updates, "on_execution_voided")
    with at(1), pytest.raises(Boom):
        void(handlers[1], ex)
    assert seen and seen[0]["items"] != before["items"]  # the item had been voided
    assert snapshot() == before
    assert RedemptionExecution.objects.get(pk=ex.pk).status == "VERIFIED"
    assert PortfolioUpdateItem.objects.get(pk=item_of(ex).pk).status == "PENDING"


def test_a_failure_inside_on_execution_voided_opens_no_partial_correction(
    kyc_client, rm_emp, rm, handlers, monkeypatch
):
    executions, items, review = _linked_submitted_review(
        rm_emp, rm, kyc_client, handlers, "UTR RB6"
    )
    with at(2):
        approve(review)  # the item is COVERED
    before = snapshot()
    seen = _fail_after(monkeypatch, portfolio_updates, "on_execution_voided")
    with at(3), pytest.raises(Boom):
        void(handlers[1], executions[0])
    assert seen and seen[0]["obligations"] != before["obligations"]  # a correction was opened
    assert snapshot() == before
    assert RedemptionExecution.objects.get(pk=executions[0].pk).status == "VERIFIED"
    assert not PortfolioUpdateItem.objects.filter(kind="CORRECTION").exists()
    assert not PortfolioUpdateObligation.objects.filter(kind="CORRECTION").exists()
    assert PortfolioUpdateItem.objects.get(pk=items[0].pk).status == "COVERED"


# --- 4. failure inside on_client_reassigned ---------------------------------------------------


def test_a_failure_inside_on_client_reassigned_leaves_the_client_and_obligation_unchanged(
    kyc_client, rm_emp, rm2_emp, handlers, admin_user, monkeypatch
):
    with at(0):
        verified_execution(rm_emp, kyc_client, handlers, "UTR RB7")
    before = snapshot()
    seen = _fail_after(monkeypatch, portfolio_updates, "on_client_reassigned")
    with at(1), pytest.raises(Boom):
        client_services.reassign(
            actor=admin_user, client_id=kyc_client.pk, rm_id=rm2_emp.pk, reason="Territory change"
        )
    assert seen and seen[0]["clients"] != before["clients"]  # the RM had been moved
    assert seen[0]["obligations"] != before["obligations"]  # and so had the obligation
    assert snapshot() == before
    assert Client.objects.get(pk=kyc_client.pk).assigned_rm_id == rm_emp.pk
    assert PortfolioUpdateObligation.objects.get().responsible_rm_id == rm_emp.pk
    assert ClientAssignment.objects.filter(
        client=kyc_client, ended_at__isnull=True, rm=rm_emp
    ).exists()


# --- 5. failure inside validate_linked_submission or declare_items ----------------------------


def test_a_failure_inside_validate_linked_submission_leaves_the_draft_unsubmitted(
    kyc_client, rm_emp, rm, handlers, monkeypatch
):
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RB8"))
    with at(1):
        review = draft_review(rm, kyc_client, [(item, EVIDENCE)], lines=[line()])
    before = snapshot()
    _fail_after(monkeypatch, portfolio_updates, "validate_linked_submission")
    with at(1.5), pytest.raises(Boom):
        submit(rm, review)
    assert snapshot() == before
    review = PortfolioReview.objects.get(pk=review.pk)
    assert review.status == "DRAFT"
    revision = review.revisions.get()
    assert revision.status == "DRAFT" and revision.submitted_at is None
    assert PortfolioUpdateItemDeclaration.objects.filter(revision=revision).count() == 1


def test_a_failure_inside_declare_items_leaves_no_partial_declaration_or_event(
    kyc_client, rm_emp, rm, handlers, monkeypatch
):
    with at(0):
        items = [
            item_of(verified_execution(rm_emp, kyc_client, handlers, f"UTR RB9 {n}"))
            for n in range(2)
        ]
    with at(1):
        review = draft_review(rm, kyc_client)
    draft_version = review.revisions.get().version
    before = snapshot()
    real_log, calls = portfolio_updates._log, []

    def failing_log(*args, **kwargs):
        calls.append(args[1])
        if len(calls) == 2:  # the second item: the first declaration is already written
            raise Boom("second declaration")
        return real_log(*args, **kwargs)

    monkeypatch.setattr(portfolio_updates, "_log", failing_log)
    with at(1.5), pytest.raises(Boom):
        portfolio_updates.declare_items(
            actor=rm,
            review_id=review.pk,
            declarations=[{"item": item.pk, "evidence_reference": EVIDENCE} for item in items],
        )
    monkeypatch.undo()
    assert len(calls) == 2
    assert snapshot() == before
    assert PortfolioUpdateItemDeclaration.objects.count() == 0
    draft = PortfolioReview.objects.get(pk=review.pk).revisions.get()
    assert draft.status == "DRAFT" and draft.version == draft_version


def test_a_failure_inside_withdraw_declaration_keeps_the_declaration(
    kyc_client, rm_emp, rm, handlers, monkeypatch
):
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RB10"))
    with at(1):
        review = draft_review(rm, kyc_client, [(item, EVIDENCE)])
    before = snapshot()
    monkeypatch.setattr(
        portfolio_updates, "_log", lambda *a, **k: (_ for _ in ()).throw(Boom("log"))
    )
    with at(1.5), pytest.raises(Boom):
        portfolio_updates.withdraw_declaration(actor=rm, review_id=review.pk, item_id=item.pk)
    monkeypatch.undo()
    assert snapshot() == before
    assert PortfolioUpdateItemDeclaration.objects.count() == 1
