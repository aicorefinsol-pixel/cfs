"""Package 3: two REAL database connections race for the same Operations task / review record.
Written for a PostgreSQL database; needs committed data (transaction=True), so the file name starts
with test_zz_ like the other concurrency tests."""

import threading
import time
from datetime import date
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import connection, connections, transaction

from apps.clients import portfolio as cp
from apps.portfolio_changes import operations, product_changes
from apps.portfolio_changes.errors import ChangesStale
from apps.portfolio_changes.models import (
    ExecutionReview,
    ProductChangeTask,
    TaskCancellationRequest,
)
from apps.portfolio_changes.tests.p3_fixtures import (  # noqa: F401 (fixtures)
    admin1,
    admin2,
    approver,
    category,
    changes_on,
    make_ops,
    maker,
    manager,
    ops1,
    ops2,
    other_ops,
    product,
    product_b,
    rm_client,
    rm_user,
    section,
    verifier,
)
from apps.portfolio_holdings import services as holdings_services
from apps.portfolio_holdings.errors import BaselineStateError
from apps.portfolio_holdings.models import BaselineSnapshot, HoldingsPosting, LedgerEntry
from apps.portfolio_holdings.tests.conftest import YESTERDAY

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)


def baseline(maker, verifier, client, product):  # noqa: F811
    snapshot = holdings_services.create_draft(
        actor=maker, client_id=client.pk, source_as_of_date=YESTERDAY, reason="Opened"
    )
    line = holdings_services.add_line(
        actor=maker,
        snapshot_id=snapshot.pk,
        product_id=product.pk,
        identifier_kind="FOLIO",
        identifier_value="F-1001",
        holding_basis="DISPLAY_VALUE",
        reported_value=Decimal("100000.00"),
    )
    holdings_services.add_evidence(
        actor=maker,
        snapshot_id=snapshot.pk,
        kind="STATEMENT",
        reference="Statement",
        line_id=line.pk,
    )
    snapshot = holdings_services.submit(
        actor=maker, snapshot_id=snapshot.pk, version=1, reason="Ready"
    )
    return holdings_services.verify(
        actor=verifier,
        snapshot_id=snapshot.pk,
        version=snapshot.version,
        seen_digest=snapshot.content_digest,
        reason="Checked",
    )


def executed_task(  # noqa: F811
    changes_on,
    maker,
    verifier,
    rm_user,
    admin1,
    rm_client,
    product,
    category,
):
    baseline(maker, verifier, rm_client, product)
    review = cp.create_review(actor=rm_user, client_id=rm_client.pk, review_date=date.today())
    draft = review.revisions.get()
    product_changes.save_draft(
        actor=rm_user,
        review_id=review.pk,
        revision_version=draft.version,
        sections=[section("SIP_MONTHLY", manual_product_name="Race Fund", category_id=category.pk)],
    )
    review.refresh_from_db()
    product_changes.submit(actor=rm_user, review_id=review.pk, review_version=review.version)
    review.refresh_from_db()
    product_changes.accept_all(
        actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
    )
    return ProductChangeTask.objects.get(portfolio_review=review)


def race(*jobs):
    start = threading.Barrier(len(jobs))
    outcome = {}

    def attempt(name, job):
        try:
            start.wait(timeout=20)
            outcome[name] = job()
        except Exception as error:  # noqa: BLE001 - the test reports whatever happened
            outcome[name] = error
        finally:
            connections.close_all()

    threads = [threading.Thread(target=attempt, args=(i, job)) for i, job in enumerate(jobs)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
        assert not thread.is_alive(), "a transaction hung (a deadlock would look like this)"
    return list(outcome.values())


def test_two_executors_racing_for_one_task_give_exactly_one_execution(
    changes_on,  # noqa: F811
    maker,  # noqa: F811
    verifier,  # noqa: F811
    rm_user,  # noqa: F811
    admin1,  # noqa: F811
    ops1,  # noqa: F811
    ops2,  # noqa: F811
    rm_client,  # noqa: F811
    product,  # noqa: F811
    category,  # noqa: F811
):
    task = executed_task(changes_on, maker, verifier, rm_user, admin1, rm_client, product, category)

    def execute_as(user, value):
        return lambda: operations.execute_task(
            actor=user,
            task_id=task.pk,
            version=task.version,
            execution_date=date.today(),
            closure="",
            executed_amount=None,
            identifier_kind="FOLIO",
            identifier_value=value,
            evidence_reference="Note",
            remarks="",
        )

    results = race(execute_as(ops1, "F-RACE-1"), execute_as(ops2, "F-RACE-2"))
    winners = [r for r in results if isinstance(r, ProductChangeTask)]
    assert len(winners) == 1, results
    assert len([r for r in results if isinstance(r, Exception)]) == 1
    task.refresh_from_db()
    assert task.status == "EXECUTED"
    assert LedgerEntry.objects.filter(source_task_id=task.pk).count() == 0  # a SIP posts no holding
    assert ProductChangeTask.objects.filter(status="EXECUTED").count() == 1  # executed exactly once
    assert ExecutionReview.objects.filter(task=task).count() == 1
    assert (
        HoldingsPosting.objects.filter(client=rm_client).count() == 1
    )  # the baseline is untouched


def test_two_reviewers_racing_for_one_review_give_exactly_one_decision(
    changes_on,  # noqa: F811
    maker,  # noqa: F811
    verifier,  # noqa: F811
    rm_user,  # noqa: F811
    admin1,  # noqa: F811
    ops1,  # noqa: F811
    ops2,  # noqa: F811
    other_ops,  # noqa: F811
    rm_client,  # noqa: F811
    product,  # noqa: F811
    category,  # noqa: F811
):
    task = executed_task(changes_on, maker, verifier, rm_user, admin1, rm_client, product, category)
    operations.execute_task(
        actor=ops1,
        task_id=task.pk,
        version=task.version,
        execution_date=date.today(),
        closure="",
        executed_amount=None,
        identifier_kind="FOLIO",
        identifier_value="F-RACE-3",
        evidence_reference="Note",
        remarks="",
    )
    review = ExecutionReview.objects.get(task=task)

    def decide_as(user):
        return lambda: operations.decide_review(
            actor=user,
            review_id=review.pk,
            version=review.version,
            outcome="SATISFACTORY",
            remarks="ok",
        )

    results = race(decide_as(ops2), decide_as(other_ops))
    assert len([r for r in results if isinstance(r, ExecutionReview)]) == 1, results
    review.refresh_from_db()
    assert review.status == "SATISFACTORY" and review.reviewer_id in (ops2.pk, other_ops.pk)


def test_two_executors_racing_for_one_redemption_post_it_exactly_once(
    changes_on,  # noqa: F811
    maker,  # noqa: F811
    verifier,  # noqa: F811
    rm_user,  # noqa: F811
    admin1,  # noqa: F811
    ops1,  # noqa: F811
    ops2,  # noqa: F811
    rm_client,  # noqa: F811
    product,  # noqa: F811
    category,  # noqa: F811
):
    baseline(maker, verifier, rm_client, product)
    from apps.portfolio_holdings.models import HoldingPosition

    position = HoldingPosition.objects.get(client=rm_client, identifier_value="F-1001")
    review = cp.create_review(actor=rm_user, client_id=rm_client.pk, review_date=date.today())
    product_changes.save_draft(
        actor=rm_user,
        review_id=review.pk,
        revision_version=review.revisions.get().version,
        sections=[
            section(
                "LUMP_SUM",
                action="PARTIAL_REDEMPTION",
                existing_position_id=position.pk,
                category_id=category.pk,
            )
        ],
    )
    review.refresh_from_db()
    product_changes.submit(actor=rm_user, review_id=review.pk, review_version=review.version)
    review.refresh_from_db()
    product_changes.accept_all(
        actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
    )
    task = ProductChangeTask.objects.get(portfolio_review=review)

    def redeem_as(user):
        return lambda: operations.execute_task(
            actor=user,
            task_id=task.pk,
            version=task.version,
            execution_date=date.today(),
            closure="",
            executed_amount="40000.00",
            identifier_kind="",
            identifier_value="",
            evidence_reference="Redemption note",
            remarks="",
        )

    results = race(redeem_as(ops1), redeem_as(ops2))
    assert len([r for r in results if isinstance(r, ProductChangeTask)]) == 1, results
    entries = LedgerEntry.objects.filter(source_task_id=task.pk)
    assert entries.count() == 1 and entries.get().value == Decimal("60000.00")  # subtracted once
    assert ExecutionReview.objects.filter(task=task).count() == 1


def _submitted_review_and_rebaseline(  # noqa: F811
    maker,
    verifier,
    rm_user,
    rm_client,
    product,
    category,
):
    """A SUBMITTED SIP review (frozen against the current baseline) and a PENDING rebaseline."""
    base = baseline(maker, verifier, rm_client, product)
    review = cp.create_review(actor=rm_user, client_id=rm_client.pk, review_date=date.today())
    product_changes.save_draft(
        actor=rm_user,
        review_id=review.pk,
        revision_version=review.revisions.get().version,
        sections=[section("SIP_MONTHLY", manual_product_name="Race Fund", category_id=category.pk)],
    )
    review.refresh_from_db()
    product_changes.submit(actor=rm_user, review_id=review.pk, review_version=review.version)
    review.refresh_from_db()
    draft = holdings_services.create_draft(
        actor=maker,
        client_id=rm_client.pk,
        source_as_of_date=YESTERDAY,
        reason="Rebase",
        kind="REBASELINE",
        supersedes_id=base.pk,
    )
    line = holdings_services.add_line(
        actor=maker,
        snapshot_id=draft.pk,
        product_id=product.pk,
        identifier_kind="FOLIO",
        identifier_value="F-NEW",
        holding_basis="DISPLAY_VALUE",
        reported_value=Decimal("10.00"),
    )
    holdings_services.add_evidence(
        actor=maker, snapshot_id=draft.pk, kind="STATEMENT", reference="Statement", line_id=line.pk
    )
    successor = holdings_services.submit(
        actor=maker, snapshot_id=draft.pk, version=1, reason="Ready"
    )
    return base, successor, review


def _hold_then(first, second, hold_seconds=1.5):
    """`first` takes the client lock inside its transaction and works while `second` (another real
    connection) starts and must wait for it."""
    held, outcome = threading.Event(), {}

    def job1():
        try:
            with transaction.atomic():
                product_changes.lock_client(first["client"])
                held.set()
                time.sleep(hold_seconds)
                outcome["first"] = first["work"]()
        except Exception as error:  # noqa: BLE001
            outcome["first"] = error
        finally:
            connections.close_all()

    def job2():
        try:
            held.wait(timeout=20)
            outcome["second"] = second()
        except Exception as error:  # noqa: BLE001
            outcome["second"] = error
        finally:
            connections.close_all()

    threads = [threading.Thread(target=job1), threading.Thread(target=job2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=90)
        assert not thread.is_alive(), "a transaction hung (a deadlock would look like this)"
    return outcome["first"], outcome["second"]


def test_accept_all_that_holds_the_client_lock_makes_a_rebaseline_wait_and_then_refuse(
    changes_on,  # noqa: F811
    maker,  # noqa: F811
    verifier,  # noqa: F811
    rm_user,  # noqa: F811
    admin1,  # noqa: F811
    rm_client,  # noqa: F811
    product,  # noqa: F811
    category,  # noqa: F811
):
    base, successor, review = _submitted_review_and_rebaseline(
        maker, verifier, rm_user, rm_client, product, category
    )
    accept = {
        "client": rm_client.pk,
        "work": lambda: product_changes.accept_all(
            actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
        ),
    }
    rebaseline = lambda: holdings_services.verify(  # noqa: E731
        actor=verifier,
        snapshot_id=successor.pk,
        version=successor.version,
        seen_digest=successor.content_digest,
        reason="Checked",
    )
    first, second = _hold_then(accept, rebaseline)
    assert not isinstance(first, Exception), first
    assert isinstance(second, BaselineStateError), second  # waited, then saw the pending task
    assert ProductChangeTask.objects.filter(portfolio_review=review, status="PENDING").count() == 1
    assert (
        BaselineSnapshot.objects.get(pk=base.pk).status,
        BaselineSnapshot.objects.get(pk=successor.pk).status,
    ) == ("VERIFIED", "PENDING")


def test_a_rebaseline_that_holds_the_client_lock_makes_accept_all_wait_and_then_refuse(
    changes_on,  # noqa: F811
    maker,  # noqa: F811
    verifier,  # noqa: F811
    rm_user,  # noqa: F811
    admin1,  # noqa: F811
    rm_client,  # noqa: F811
    product,  # noqa: F811
    category,  # noqa: F811
):
    base, successor, review = _submitted_review_and_rebaseline(
        maker, verifier, rm_user, rm_client, product, category
    )
    rebaseline = {
        "client": rm_client.pk,
        "work": lambda: holdings_services.verify(
            actor=verifier,
            snapshot_id=successor.pk,
            version=successor.version,
            seen_digest=successor.content_digest,
            reason="Checked",
        ),
    }
    accept = lambda: product_changes.accept_all(  # noqa: E731
        actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
    )
    first, second = _hold_then(rebaseline, accept)
    assert not isinstance(first, Exception), first
    assert isinstance(second, ChangesStale), second  # waited, then saw the replaced baseline
    review.refresh_from_db()
    assert (
        review.status == "SUBMITTED" and not review.decisions.exists()
    )  # nothing partially approved
    assert not ProductChangeTask.objects.exists()  # and no task was created
    assert BaselineSnapshot.objects.get(pk=successor.pk).status == "VERIFIED"
    assert BaselineSnapshot.objects.get(pk=base.pk).status == "SUPERSEDED"


@pytest.fixture(scope="module", autouse=True)
def _start_from_an_empty_database(django_db_setup, django_db_blocker):
    """Committed-data tests empty the database first and restore the seeded migration data
    afterwards (the same module fixture as the other concurrency tests)."""
    flush = dict(interactive=False, inhibit_post_migrate=True, reset_sequences=False, verbosity=0)
    with django_db_blocker.unblock():
        call_command("flush", **flush)
    yield
    with django_db_blocker.unblock():
        call_command("flush", **flush)
        seeded = getattr(connection, "_test_serialized_contents", None)
        if seeded:
            connection.creation.deserialize_db_from_string(seeded)
        else:
            call_command("flush", interactive=False, reset_sequences=False, verbosity=0)


def test_a_cancellation_request_and_an_execution_racing_end_in_exactly_one_consistent_state(
    changes_on,  # noqa: F811
    maker,  # noqa: F811
    verifier,  # noqa: F811
    rm_user,  # noqa: F811
    admin1,  # noqa: F811
    ops1,  # noqa: F811
    ops2,  # noqa: F811
    rm_client,  # noqa: F811
    product,  # noqa: F811
    category,  # noqa: F811
):
    task = executed_task(changes_on, maker, verifier, rm_user, admin1, rm_client, product, category)

    def execute_job():
        return operations.execute_task(
            actor=ops2,
            task_id=task.pk,
            version=task.version,
            execution_date=date.today(),
            closure="",
            executed_amount=None,
            identifier_kind="FOLIO",
            identifier_value="F-RACE-C",
            evidence_reference="Note",
            remarks="",
        )

    def cancel_job():
        return operations.request_cancellation(
            actor=ops1, task_id=task.pk, reason="Client withdrew"
        )

    results = race(execute_job, cancel_job)
    task.refresh_from_db()
    requests = TaskCancellationRequest.objects.filter(task=task)
    if task.status == "EXECUTED":  # execution won: the request is refused, nothing is pending
        assert not requests.exists(), results
    else:  # the request won: it stays pending and the execution was refused
        assert task.status == "PENDING" and requests.filter(status="PENDING").count() == 1, results
    assert len([r for r in results if isinstance(r, Exception)]) == 1, results  # exactly one lost


def test_an_approval_and_an_execution_racing_never_both_win(
    changes_on,  # noqa: F811
    maker,  # noqa: F811
    verifier,  # noqa: F811
    rm_user,  # noqa: F811
    admin1,  # noqa: F811
    admin2,  # noqa: F811
    ops1,  # noqa: F811
    ops2,  # noqa: F811
    rm_client,  # noqa: F811
    product,  # noqa: F811
    category,  # noqa: F811
):
    task = executed_task(changes_on, maker, verifier, rm_user, admin1, rm_client, product, category)
    request = operations.request_cancellation(actor=ops1, task_id=task.pk, reason="Client withdrew")

    def approve_job():
        return operations.decide_cancellation(
            actor=admin2,
            request_id=request.pk,
            version=request.version,
            approve=True,
            note="Agreed",
        )

    def execute_job():
        return operations.execute_task(
            actor=ops2,
            task_id=task.pk,
            version=task.version,
            execution_date=date.today(),
            closure="",
            executed_amount=None,
            identifier_kind="FOLIO",
            identifier_value="F-RACE-D",
            evidence_reference="Note",
            remarks="",
        )

    results = race(approve_job, execute_job)
    task.refresh_from_db()
    assert task.status == "CANCELLED", results  # a pending request always blocks the execution
    assert ExecutionReview.objects.filter(task=task).count() == 0
    assert len([r for r in results if isinstance(r, TaskCancellationRequest)]) == 1
    assert len([r for r in results if isinstance(r, Exception)]) == 1
