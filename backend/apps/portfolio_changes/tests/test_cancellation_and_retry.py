"""Package 3 final lifecycle corrections: cancellation (with Admin approval) and retry of Operations
tasks, strictly positive amounts, and reviews submitted before the baseline reference existed."""

from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.clients.errors import ClientNotAllowed
from apps.core.errors import FieldValidationError
from apps.portfolio_changes import operations, product_changes
from apps.portfolio_changes.errors import (
    ChangesNotAllowed,
    ChangesStale,
    ChangesStateError,
    ChangesVersionConflict,
)
from apps.portfolio_changes.models import (
    ProductChangeTask,
    TaskCancellationRequest,
    TaskEvent,
)
from apps.portfolio_changes.tests.p3_fixtures import *  # noqa: F401,F403
from apps.portfolio_changes.tests.p3_fixtures import (
    draft_and_submit,
    execute,
    open_review,
    run,
    section,
)
from apps.portfolio_changes.tests.test_sip_and_loan_corrections import (  # noqa: F401
    sip_client,
    sip_task,
)
from apps.portfolio_holdings import services as holdings_services
from apps.portfolio_holdings.models import LedgerEntry
from apps.portfolio_holdings.tests.conftest import move, settle

pytestmark = pytest.mark.django_db
API = "/api/v1"


def request_cancel(ops, task, reason="Client withdrew the instruction"):
    return operations.request_cancellation(actor=ops, task_id=task.pk, reason=reason)


def decide(actor, request, approve=True, note="Checked with the RM"):
    return operations.decide_cancellation(
        actor=actor, request_id=request.pk, version=request.version, approve=approve, note=note
    )


@pytest.fixture
def task(changes_on, rm_user, admin1, sip_client, category, product):  # noqa: F811
    return sip_task(rm_user, admin1, sip_client, category, product_id=product.pk)


# --- cancellation request: who, reason, state
# ---------------------------------------------------------------


def test_an_ops_employee_raises_a_cancellation_request_and_the_reason_is_mandatory(task, ops1):
    for blank in ("", "   ", None):
        with pytest.raises(FieldValidationError):
            request_cancel(ops1, task, reason=blank)
    assert not TaskCancellationRequest.objects.exists()
    request = request_cancel(ops1, task)
    task.refresh_from_db()
    assert request.status == "PENDING" and request.requested_by == ops1
    assert task.status == "PENDING"  # nothing changes until an Admin decides
    assert TaskEvent.objects.filter(task=task, action="CANCELLATION_REQUESTED").exists()
    with pytest.raises(ChangesStateError):  # one open request per task
        request_cancel(ops1, task)


def test_only_an_eligible_ops_employee_may_raise_a_request(
    task, rm_user, admin1, boss_admin, ops_admin
):
    for outsider in (rm_user, admin1, boss_admin, ops_admin):
        with pytest.raises(ChangesNotAllowed):
            request_cancel(outsider, task)
    assert not TaskCancellationRequest.objects.exists()


def test_a_pending_cancellation_request_blocks_execution(task, ops1, ops2):
    request_cancel(ops1, task)
    task.refresh_from_db()
    assert not operations.can_execute_task(ops2, task)
    with pytest.raises(ChangesStateError) as caught:
        execute(ops2, task, identifier_value="F-X", executed_amount="500.00")
    assert "cancellation request is pending" in str(caught.value)
    with pytest.raises(DatabaseError), transaction.atomic():  # the database refuses it too
        run("UPDATE portfolio_changes_task SET status = 'EXECUTED' WHERE id = %s", [task.pk])


# --- who may decide -------------------------------------------------------------------------------


def test_the_requester_cannot_approve_their_own_request_and_boss_and_ops_cannot_decide(
    task, ops1, ops2, boss_admin, ops_admin, admin1, admin2, rm_user
):
    request = request_cancel(ops1, task)
    for outsider in (ops1, ops2, boss_admin, rm_user):
        with pytest.raises(ChangesNotAllowed):
            decide(outsider, request)
    request.refresh_from_db()
    task.refresh_from_db()
    assert (request.status, task.status) == ("PENDING", "PENDING")
    assert not operations.can_decide_cancellation(boss_admin, request)
    assert not operations.can_decide_cancellation(admin1, request)  # decided the review: involved
    assert operations.can_decide_cancellation(admin2, request)
    assert operations.can_decide_cancellation(
        ops_admin, request
    )  # an uninvolved Admin, though in OPS


def test_an_involved_admin_cannot_decide_and_an_uninvolved_one_can(
    task, ops1, admin1, admin2, rm_user
):
    request = request_cancel(ops1, task)
    review_decider = task.portfolio_review.decided_by  # accepted the review: involved
    assert review_decider == admin1
    with pytest.raises(ChangesNotAllowed):
        decide(admin1, request)
    # the database refuses it as well, whatever the service does
    with pytest.raises(DatabaseError), transaction.atomic():
        run(
            "UPDATE portfolio_changes_cancellation SET status='APPROVED', decided_by_id=%s, "
            "decided_at=now(), decision_note='x', version=2 WHERE id=%s",
            [admin1.pk, request.pk],
        )
    with pytest.raises(DatabaseError), transaction.atomic():  # the requester neither
        run(
            "UPDATE portfolio_changes_cancellation SET status='APPROVED', decided_by_id=%s, "
            "decided_at=now(), decision_note='x', version=2 WHERE id=%s",
            [ops1.pk, request.pk],
        )
    decided = decide(admin2, request)
    assert decided.status == "APPROVED" and decided.decided_by == admin2


def test_the_decision_note_is_mandatory_and_a_stale_version_is_refused(task, ops1, admin2):
    request = request_cancel(ops1, task)
    with pytest.raises(FieldValidationError):
        decide(admin2, request, note="  ")
    with pytest.raises(ChangesVersionConflict):
        operations.decide_cancellation(
            actor=admin2,
            request_id=request.pk,
            version=request.version + 5,
            approve=True,
            note="ok",
        )
    task.refresh_from_db()
    assert task.status == "PENDING"


# --- the outcome ----------------------------------------------------------------------------------


def test_an_approved_cancellation_keeps_the_task_and_its_history_and_it_is_never_reactivated(
    task, ops1, ops2, admin2
):
    request = request_cancel(ops1, task)
    events_before = TaskEvent.objects.filter(task=task).count()
    decide(admin2, request)
    task.refresh_from_db()
    assert task.status == "CANCELLED" and ProductChangeTask.objects.filter(pk=task.pk).exists()
    assert TaskEvent.objects.filter(task=task).count() > events_before  # events are only added
    assert {e.action for e in TaskEvent.objects.filter(task=task)} >= {
        "CANCELLATION_REQUESTED",
        "CANCELLATION_APPROVED",
    }
    assert TaskCancellationRequest.objects.get(pk=request.pk).reason  # the request stays
    with pytest.raises(ChangesStateError):  # cannot be executed or cancelled again
        execute(ops2, task, identifier_value="F-X", executed_amount="500.00")
    with pytest.raises(ChangesStateError):
        request_cancel(ops1, task)
    for sql in (  # no silent reactivation, deletion or direct cancellation, even in SQL
        "UPDATE portfolio_changes_task SET status = 'PENDING', version = version + 1 WHERE id = %s",
        "UPDATE portfolio_changes_task SET status = 'EXECUTED', version = version + 1 WHERE "
        "id = %s",
        "DELETE FROM portfolio_changes_task WHERE id = %s",
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            run(sql, [task.pk])
    with pytest.raises(DatabaseError), transaction.atomic():
        run("DELETE FROM portfolio_changes_cancellation WHERE task_id = %s", [task.pk])
    with pytest.raises(DatabaseError), transaction.atomic():
        run(
            "UPDATE portfolio_changes_cancellation SET reason = 'edited' WHERE task_id = %s",
            [task.pk],
        )


def test_the_database_cancels_a_task_only_through_an_approved_request(task, ops1):
    with pytest.raises(DatabaseError), transaction.atomic():
        run(
            "UPDATE portfolio_changes_task SET status = 'CANCELLED', version = version + 1 WHERE "
            "id = %s",
            [task.pk],
        )
    request_cancel(ops1, task)  # a pending request is not enough either
    with pytest.raises(DatabaseError), transaction.atomic():
        run(
            "UPDATE portfolio_changes_task SET status = 'CANCELLED', version = version + 1 WHERE "
            "id = %s",
            [task.pk],
        )


def test_a_rejected_cancellation_leaves_the_task_pending_and_executable(task, ops1, ops2, admin2):
    request = request_cancel(ops1, task)
    decide(admin2, request, approve=False, note="Still wanted")
    task.refresh_from_db()
    assert task.status == "PENDING" and operations.can_execute_task(ops2, task)
    execute(ops2, task, identifier_value="F-SIP-3", executed_amount="500.00")
    task.refresh_from_db()
    assert task.status == "EXECUTED"
    request_again = TaskCancellationRequest.objects.filter(task=task).count()
    assert request_again == 1
    with pytest.raises(ChangesStateError):  # an executed task is not cancelled
        request_cancel(ops1, task)


def test_a_cancelled_task_does_not_block_a_rebaseline(
    task,
    ops1,
    admin2,
    maker,
    verifier,
    sip_client,  # noqa: F811
    product,
):
    from apps.portfolio_changes.tests.test_rebaseline_safeguard import pending_rebaseline

    _, successor = pending_rebaseline(maker, sip_client, product)
    from apps.portfolio_holdings.errors import BaselineStateError

    with pytest.raises(BaselineStateError):  # pending: blocked
        holdings_services.verify(
            actor=verifier,
            snapshot_id=successor.pk,
            version=successor.version,
            seen_digest=successor.content_digest,
            reason="Checked",
        )
    decide(admin2, request_cancel(ops1, task))
    holdings_services.verify(  # cancelled: resolved
        actor=verifier,
        snapshot_id=successor.pk,
        version=successor.version,
        seen_digest=successor.content_digest,
        reason="Checked",
    )
    successor.refresh_from_db()
    assert successor.status == "VERIFIED"


# --- retry ----------------------------------------------------------------------------------------


def cancelled(task, ops1, admin2):
    decide(admin2, request_cancel(ops1, task))
    task.refresh_from_db()
    return task


def test_a_retry_is_a_fresh_linked_task_that_needs_a_new_review_and_approval(
    task,
    ops1,
    ops2,
    admin1,
    admin2,
    rm_user,
    sip_client,  # noqa: F811
):
    original = cancelled(task, ops1, admin2)
    assert not ProductChangeTask.objects.filter(retry_of=original).exists()
    review = open_review(rm_user, sip_client)
    product_changes.add_retry_section(actor=rm_user, review_id=review.pk, task_id=original.pk)
    draft = review.revisions.get(status="DRAFT")
    line = draft.product_lines.get()
    assert line.retry_of_task_id == original.pk and line.amount == original.line.amount
    with pytest.raises(FieldValidationError):  # not twice in one draft
        product_changes.add_retry_section(actor=rm_user, review_id=review.pk, task_id=original.pk)
    review.refresh_from_db()
    product_changes.submit(actor=rm_user, review_id=review.pk, review_version=review.version)
    review.refresh_from_db()
    assert not ProductChangeTask.objects.filter(
        retry_of=original
    ).exists()  # nothing before Accept All
    product_changes.accept_all(
        actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
    )
    fresh = ProductChangeTask.objects.get(retry_of=original)
    assert (
        fresh.pk != original.pk
        and fresh.status == "PENDING"
        and fresh.portfolio_review_id == review.pk
    )
    original.refresh_from_db()
    assert original.status == "CANCELLED"  # the original stays exactly as it was
    assert TaskCancellationRequest.objects.filter(task=original).count() == 1
    execute(ops2, fresh, identifier_value="F-SIP-R", executed_amount="500.00")
    fresh.refresh_from_db()
    assert fresh.status == "EXECUTED"
    for sql in ("UPDATE portfolio_changes_task SET retry_of_id = NULL WHERE id = %s",):
        with pytest.raises(DatabaseError), transaction.atomic():
            run(sql, [fresh.pk])


def test_only_a_cancelled_task_can_be_retried_and_not_twice(
    task,
    ops1,
    admin1,
    admin2,
    rm_user,
    sip_client,  # noqa: F811
):
    review = open_review(rm_user, sip_client)
    with pytest.raises(FieldValidationError):  # still pending
        product_changes.add_retry_section(actor=rm_user, review_id=review.pk, task_id=task.pk)
    original = cancelled(task, ops1, admin2)
    product_changes.add_retry_section(actor=rm_user, review_id=review.pk, task_id=original.pk)
    review.refresh_from_db()
    product_changes.submit(actor=rm_user, review_id=review.pk, review_version=review.version)
    review.refresh_from_db()
    product_changes.accept_all(
        actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
    )
    second = open_review(rm_user, sip_client)
    with pytest.raises(FieldValidationError):  # already retried by a live task
        product_changes.add_retry_section(actor=rm_user, review_id=second.pk, task_id=original.pk)
    with (
        pytest.raises(DatabaseError),
        transaction.atomic(),
    ):  # the database refuses a retry of a non-cancelled task
        run(
            "INSERT INTO portfolio_changes_task (line_id, portfolio_review_id, client_id, status, "
            "version, "
            "created_at, retry_of_id) SELECT line_id, portfolio_review_id, client_id, 'PENDING', "
            "1, now(), "
            "(SELECT id FROM portfolio_changes_task WHERE status = 'PENDING' LIMIT 1) "
            "FROM portfolio_changes_task LIMIT 1"
        )


def test_boss_and_admin_cannot_start_a_retry(task, ops1, admin2, boss_admin, sip_client, rm_user):  # noqa: F811
    original = cancelled(task, ops1, admin2)
    review = open_review(rm_user, sip_client)
    for outsider in (boss_admin, admin2):
        with pytest.raises(ClientNotAllowed):
            product_changes.add_retry_section(
                actor=outsider, review_id=review.pk, task_id=original.pk
            )


# --- strictly positive amounts
# --------------------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["0", "0.00", "-1.00", "-0.01"])
def test_a_zero_or_negative_sip_execution_amount_is_refused(task, ops1, bad):
    with pytest.raises(FieldValidationError):
        execute(ops1, task, identifier_value="F-SIP-Z", executed_amount=bad)
    task.refresh_from_db()
    assert task.status == "PENDING"


def test_a_missing_sip_amount_stays_unavailable_and_never_becomes_zero(task, ops1):
    execute(ops1, task, identifier_value="F-SIP-N", executed_amount=None)
    task.refresh_from_db()
    assert task.status == "EXECUTED" and task.executed_amount is None


def test_the_database_refuses_a_zero_or_negative_executed_amount(task):
    for bad in ("0", "0.00", "-5.00"):
        with pytest.raises(DatabaseError), transaction.atomic():
            run(
                "UPDATE portfolio_changes_task SET executed_amount = %s WHERE id = %s",
                [bad, task.pk],
            )


def test_a_zero_partial_redemption_is_refused_and_posts_nothing(
    changes_on,
    rm_user,
    admin1,
    ops1,
    sip_client,  # noqa: F811
    category,
):
    from apps.portfolio_changes.tests.test_redemption_and_sip_stop import redemption, run_redemption

    task = redemption(
        rm_user, admin1, sip_client, category, "F-1001", "PARTIAL_REDEMPTION", amount="1.00"
    )
    entries = LedgerEntry.objects.count()
    for bad in ("0", "0.00", "-10.00"):
        with pytest.raises(FieldValidationError):
            run_redemption(ops1, task, bad)
    task.refresh_from_db()
    assert (
        task.status == "PENDING" and LedgerEntry.objects.count() == entries
    )  # no artificial zero holding
    with pytest.raises(DatabaseError), transaction.atomic():
        run("UPDATE portfolio_changes_task SET executed_amount = 0 WHERE id = %s", [task.pk])
    run_redemption(ops1, task, "1.00")  # a strictly positive amount is accepted
    task.refresh_from_db()
    assert task.status == "EXECUTED" and task.executed_amount == Decimal("1.00")


def test_a_verified_zero_baseline_is_still_valid_and_is_not_a_missing_amount(
    changes_on, maker, verifier, rm_client
):
    from apps.portfolio_holdings import selectors
    from apps.portfolio_holdings.tests.conftest import YESTERDAY

    snapshot = holdings_services.create_draft(
        actor=maker, client_id=rm_client.pk, source_as_of_date=YESTERDAY, reason="Opened"
    )
    holdings_services.declare_no_holdings(
        actor=maker, snapshot_id=snapshot.pk, reference="Nil statement"
    )
    snapshot = holdings_services.submit(
        actor=maker, snapshot_id=snapshot.pk, version=1, reason="Ready"
    )
    settle()
    holdings_services.verify(
        actor=verifier,
        snapshot_id=snapshot.pk,
        version=snapshot.version,
        seen_digest=snapshot.content_digest,
        reason="Confirmed",
    )
    settle()
    payload = selectors.holdings_for_client(rm_client)
    assert payload["state"] == "VERIFIED_ZERO" and payload["rows"] == []


# --- reviews submitted before the baseline reference existed
# ----------------------------------------------------


def blank_baseline(review):
    run("SET LOCAL session_replication_role = replica")
    try:
        run(
            "UPDATE portfolio_changes_line SET baseline_snapshot_id = NULL WHERE revision_id IN "
            "(SELECT id FROM clients_portfolio_review_revision WHERE review_id = %s)",
            [review.pk],
        )
    finally:
        run("SET LOCAL session_replication_role = origin")


def sip_review(rm_user, client, category, product):
    return draft_and_submit(
        rm_user,
        open_review(rm_user, client),
        [section("SIP_MONTHLY", product_id=product.pk, category_id=category.pk, amount="2000.00")],
    )


def test_a_review_without_a_baseline_reference_cannot_be_accepted_and_creates_no_task(
    changes_on,
    rm_user,
    admin1,
    sip_client,  # noqa: F811
    category,
    product,
):
    review = sip_review(rm_user, sip_client, category, product)
    assert product_changes.baseline_status(review) == "CURRENT"
    assert product_changes.review_capabilities(admin1, review)["can_accept_all"]
    blank_baseline(review)
    assert product_changes.baseline_status(review) == "MISSING"
    caps = product_changes.review_capabilities(admin1, review)
    assert not caps["can_accept_all"] and caps["can_reject_all"]  # only Reject All is offered
    with pytest.raises(ChangesStale) as caught:
        product_changes.accept_all(
            actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
        )
    assert "Reject All" in str(caught.value) and "baseline reference" in str(caught.value)
    review.refresh_from_db()
    assert review.status == "SUBMITTED" and not review.decisions.exists()
    assert not ProductChangeTask.objects.exists()


def test_reject_all_then_a_resubmission_records_the_current_baseline_and_can_be_accepted(
    changes_on,
    rm_user,
    admin1,
    ops1,
    sip_client,  # noqa: F811
    category,
    product,
):
    review = sip_review(rm_user, sip_client, category, product)
    blank_baseline(review)
    rejected_revision = review.revisions.get(status="SUBMITTED")
    with pytest.raises(FieldValidationError):  # the reason is mandatory
        product_changes.reject_all(
            actor=admin1, review_id=review.pk, review_version=review.version, reason=""
        )
    product_changes.reject_all(
        actor=admin1,
        review_id=review.pk,
        review_version=review.version,
        reason="Refresh against the client's current holdings and resubmit",
    )
    review.refresh_from_db()
    assert review.status == "RETURNED" and not ProductChangeTask.objects.exists()
    assert review.decisions.count() == 1  # the decision history is kept
    rejected_revision.refresh_from_db()
    assert rejected_revision.status == "SUBMITTED"  # the rejected revision itself is untouched
    assert rejected_revision.product_lines.get().baseline_snapshot_id is None
    draft = product_changes.revise(
        actor=rm_user, review_id=review.pk, review_version=review.version
    )
    assert (
        draft.status == "DRAFT"
        and draft.review_id == review.pk
        and draft.number == rejected_revision.number + 1
    )
    review.refresh_from_db()
    product_changes.submit(actor=rm_user, review_id=review.pk, review_version=review.version)
    review.refresh_from_db()
    assert product_changes.baseline_status(review) == "CURRENT"
    assert product_changes.review_capabilities(admin1, review)["can_accept_all"]
    product_changes.accept_all(
        actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
    )
    assert ProductChangeTask.objects.filter(portfolio_review=review).count() == 1
    assert review.revisions.filter(status="SUBMITTED").count() == 2  # both revisions kept


def test_a_review_against_a_replaced_baseline_is_reported_stale_and_follows_the_same_path(
    changes_on,
    rm_user,
    admin1,
    maker,
    verifier,
    other_ops,
    sip_client,  # noqa: F811
    category,
    product,
):
    from apps.portfolio_changes.tests.test_rebaseline_safeguard import pending_rebaseline

    review = sip_review(rm_user, sip_client, category, product)
    base, successor = pending_rebaseline(maker, sip_client, product)
    move(successor, verifier, "VERIFIED", "Checked", verified_digest=successor.content_digest)
    move(base, other_ops, "SUPERSEDED", "Replaced")
    settle()
    assert product_changes.baseline_status(review) == "STALE"
    assert not product_changes.review_capabilities(admin1, review)["can_accept_all"]
    with pytest.raises(ChangesStale):
        product_changes.accept_all(
            actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
        )
    assert not ProductChangeTask.objects.exists()
    product_changes.reject_all(
        actor=admin1,
        review_id=review.pk,
        review_version=review.version,
        reason="Baseline replaced; resubmit",
    )
    review.refresh_from_db()
    product_changes.revise(actor=rm_user, review_id=review.pk, review_version=review.version)
    review.refresh_from_db()
    product_changes.submit(actor=rm_user, review_id=review.pk, review_version=review.version)
    review.refresh_from_db()
    assert product_changes.baseline_status(review) == "CURRENT"
    product_changes.accept_all(
        actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
    )
    assert ProductChangeTask.objects.filter(portfolio_review=review).count() == 1


# --- migration 0010 safeguards (the functions the migration runs, against the live models)
# ----------------------


def _migration():
    import importlib

    return importlib.import_module(
        "apps.portfolio_changes.migrations.0010_cancellation_retry_and_positive_amounts"
    )


def test_the_reverse_of_0010_is_refused_while_cancellation_data_exists(task, ops1, admin2):
    from django.apps import apps as live

    migration = _migration()
    migration.refuse_reverse_with_data(live, None)  # nothing yet: allowed
    request_cancel(ops1, task)
    with pytest.raises(RuntimeError) as caught:
        migration.refuse_reverse_with_data(live, None)
    assert "Nothing was changed" in str(caught.value)


def test_the_forward_of_0010_is_refused_over_a_zero_executed_amount():
    class Rows:
        def __init__(self, n):
            self.n = n

        def order_by(self):
            return self

        def filter(self, **kwargs):
            assert kwargs == {"executed_amount__lte": 0}
            return self

        def count(self):
            return self.n

    class Model:
        def __init__(self, n):
            self.objects = Rows(n)

    class FakeApps:
        def __init__(self, n):
            self.n = n

        def get_model(self, app, name):
            return Model(self.n)

    migration = _migration()
    migration.refuse_forward_with_zero_amounts(FakeApps(0), None)
    with pytest.raises(RuntimeError) as caught:
        migration.refuse_forward_with_zero_amounts(FakeApps(2), None)
    assert "Nothing was changed" in str(caught.value)


# --- audit follow-ups
# ------------------------------------------------------------------------------------------


def test_the_same_cancelled_task_cannot_be_retried_twice_in_one_review_or_in_the_database(
    task,
    ops1,
    admin1,
    admin2,
    rm_user,
    sip_client,  # noqa: F811
):
    original = cancelled(task, ops1, admin2)
    review = open_review(rm_user, sip_client)
    draft = review.revisions.get(status="DRAFT")
    twice = []
    for _ in range(2):
        raw = {
            "area": "SIP_MONTHLY",
            "product_id": original.line.product_id,
            "category_id": original.line.category_id,
            "amount": "2000.00",
            "reason": "Retry",
            "evidence_reference": "Note",
            "retry_of_task_id": original.pk,
        }
        twice.append(raw)
    with pytest.raises(FieldValidationError):
        product_changes.save_draft(
            actor=rm_user, review_id=review.pk, revision_version=draft.version, sections=twice
        )
    product_changes.add_retry_section(actor=rm_user, review_id=review.pk, task_id=original.pk)
    review.refresh_from_db()
    product_changes.submit(actor=rm_user, review_id=review.pk, review_version=review.version)
    review.refresh_from_db()
    product_changes.accept_all(
        actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
    )
    live = ProductChangeTask.objects.get(retry_of=original)
    with (
        pytest.raises(DatabaseError),
        transaction.atomic(),
    ):  # the database refuses a second live retry
        run(
            "INSERT INTO portfolio_changes_task (line_id, portfolio_review_id, client_id, status, "
            "version, "
            "created_at, retry_of_id) SELECT line_id, portfolio_review_id, client_id, 'PENDING', "
            "1, now(), %s "
            "FROM portfolio_changes_task WHERE id = %s",
            [original.pk, live.pk],
        )


def test_a_cancelled_task_has_no_mandate_work(task, ops1, admin2):
    mandate = operations.create_mandate_task(
        actor=ops1, task_id=task.pk, requirement_note="Needs a mandate"
    )
    decide(admin2, request_cancel(ops1, task))
    with pytest.raises(ChangesStateError):
        operations.record_mandate_stage(
            actor=ops1,
            mandate_task_id=mandate.pk,
            version=mandate.version,
            stage="send",
            reference="R-1",
        )
    with pytest.raises(ChangesStateError):
        operations.create_mandate_task(actor=ops1, task_id=task.pk, requirement_note="Another")


def test_a_decided_request_cannot_be_decided_again_and_approve_must_be_a_boolean(
    task, ops1, admin2, boss_admin
):
    request = request_cancel(ops1, task)
    decide(admin2, request, approve=False, note="Still wanted")
    request.refresh_from_db()
    with pytest.raises(ChangesStateError):
        decide(admin2, request)
    from apps.portfolio_changes.api import workflow_views

    for bad in ("true", 1, None):
        with pytest.raises(FieldValidationError):
            workflow_views._flag(bad)
    assert workflow_views._flag(True) is True and workflow_views._flag(False) is False


# --- the cancellation API: request -> Admin list -> decide, and the Operations task pages ---------


def test_the_cancellation_api_end_to_end_and_its_role_matrix(
    task,
    ops1,
    ops2,
    admin1,
    admin2,
    boss_admin,
    rm_user,
    client_for,  # noqa: F811
):
    request_url = f"{API}/portfolio-tasks/{task.pk}/cancellation-requests/"
    # only an eligible Operations employee may raise a request; nothing is created for anybody else
    for outsider in (rm_user, admin1, admin2, boss_admin):
        denied = client_for(outsider).post(request_url, {"reason": "x"}, format="json")
        assert denied.status_code == 403
    ops = client_for(ops1)
    blank = ops.post(request_url, {"reason": "  "}, format="json")
    assert blank.status_code == 400 and "reason" in blank.json()["fields"]
    missing = f"{API}/portfolio-tasks/999999/cancellation-requests/"
    assert ops.post(missing, {"reason": "x"}, format="json").status_code == 404
    assert not TaskCancellationRequest.objects.exists()

    created = ops.post(request_url, {"reason": "Client withdrew the instruction"}, format="json")
    assert created.status_code == 200, created.content
    shown = created.json()
    assert shown["status"] == "PENDING"  # nothing changes until an Admin decides
    assert shown["cancellation"]["status"] == "PENDING"
    assert shown["cancellation"]["can_decide"] is False  # the requester never decides
    assert shown["can_request_cancellation"] is False  # one open request per task
    assert ops.post(request_url, {"reason": "again"}, format="json").status_code == 409

    # the Admin list: authorized Admins only, with the client and the task
    listing = f"{API}/portfolio-cancellations/"
    for denied_user in (ops1, ops2, rm_user, boss_admin):
        assert client_for(denied_user).get(listing).status_code == 403
    admin = client_for(admin2)
    (item,) = admin.get(listing).json()["results"]
    assert item["status"] == "PENDING" and item["reason"] == "Client withdrew the instruction"
    assert item["task"]["id"] == task.pk and item["task"]["status"] == "PENDING"
    assert item["task"]["client"]["client_code"] == task.client.client_code
    assert item["can_decide"] is True
    assert client_for(admin1).get(listing).json()["results"][0]["can_decide"] is False  # involved
    assert len(admin.get(listing + "?status=PENDING").json()["results"]) == 1
    assert admin.get(listing + "?status=APPROVED").json()["results"] == []
    assert len(admin.get(listing + "?status=NOT-A-STATUS").json()["results"]) == 1  # ignored

    decide_url = f"{API}/portfolio-cancellations/{item['id']}/decide/"
    good = {"version": item["version"], "approve": True, "note": "Agreed"}

    def decide_as(user, **over):
        return client_for(user).post(decide_url, {**good, **over}, format="json")

    assert decide_as(admin2, approve="yes").status_code == 400  # a real true or false is required
    assert decide_as(admin2, version="1").status_code == 400  # the version is a whole number
    assert decide_as(admin2, note="").status_code == 400  # the reason for the decision is mandatory
    assert decide_as(admin2, version=item["version"] + 5).status_code == 409  # stale
    for refused in (admin1, boss_admin, ops1, rm_user):  # involved Admin, Boss, Operations, RM
        assert decide_as(refused).status_code == 403
    assert TaskCancellationRequest.objects.get(pk=item["id"]).status == "PENDING"

    # a rejection leaves the task open and is final for that request
    rejected = decide_as(admin2, approve=False, note="Keep it for now")
    assert rejected.status_code == 200, rejected.content
    assert (
        rejected.json()["status"] == "REJECTED" and rejected.json()["task"]["status"] == "PENDING"
    )
    assert admin.get(listing + "?status=REJECTED").json()["results"][0]["id"] == item["id"]
    assert decide_as(admin2).status_code == 409  # already decided

    # a new request is raised and this time approved: the task is cancelled, never deleted
    assert ops.post(request_url, {"reason": "Still wrong"}, format="json").status_code == 200
    (second,) = admin.get(listing + "?status=PENDING").json()["results"]
    approved = admin.post(
        f"{API}/portfolio-cancellations/{second['id']}/decide/",
        {"version": second["version"], "approve": True, "note": "Agreed"},
        format="json",
    )
    assert approved.status_code == 200, approved.content
    body = approved.json()
    assert body["status"] == "APPROVED" and body["task"]["status"] == "CANCELLED"
    assert body["decided_by_name"] and body["decision_note"] == "Agreed"
    assert TaskCancellationRequest.objects.filter(task=task).count() == 2  # the history is kept

    # the Operations task pages: filters, an unfiltered list, the detail with its history, 404
    assert [
        t["id"] for t in ops.get(f"{API}/portfolio-tasks/?status=CANCELLED").json()["results"]
    ] == [task.pk]
    assert ops.get(f"{API}/portfolio-tasks/?status=PENDING").json()["results"] == []
    unfiltered = ops.get(f"{API}/portfolio-tasks/").json()["results"]
    assert task.pk in {row["id"] for row in unfiltered}
    detail = ops.get(f"{API}/portfolio-tasks/{task.pk}/")
    assert detail.status_code == 200
    data = detail.json()
    assert data["status"] == "CANCELLED" and data["cancellation"]["status"] == "APPROVED"
    assert [e["action"] for e in data["events"] if e["action"].startswith("CANCELLATION")] == [
        "CANCELLATION_REQUESTED",
        "CANCELLATION_REJECTED",
        "CANCELLATION_REQUESTED",
        "CANCELLATION_APPROVED",
    ]
    assert ops.get(f"{API}/portfolio-tasks/999999/").status_code == 404
    for denied_user in (rm_user, admin2, boss_admin):  # the task pages are Operations-only
        assert client_for(denied_user).get(f"{API}/portfolio-tasks/{task.pk}/").status_code == 403
