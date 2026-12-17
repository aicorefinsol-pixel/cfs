"""Phase 5, step 2: real concurrency of the lifecycle hooks (client -> obligation -> items lock
order, no duplicate obligation, no deadlock, no half-covered item). Like the other concurrency
tests, committed data is needed, so django_db(transaction=True, serialized_rollback=True) with a
module fixture that empties the database first and restores the seeded data afterwards."""

import threading
import time

import pytest
from django.core.management import call_command
from django.db import connection

from apps.clients import services as client_services
from apps.clients.tests.workflow import final_admin
from apps.redemptions.models import PortfolioUpdateItem, PortfolioUpdateObligation
from apps.redemptions.tests.exec_helpers import rec, verify, void
from apps.redemptions.tests.pu_helpers import (
    approve,
    approved_request_for,
    draft_review,
    item_of,
    submit,
    verified_execution,
)

pytestmark = [
    pytest.mark.django_db(transaction=True, serialized_rollback=True),
    pytest.mark.usefixtures("open_recording"),
]
EVIDENCE = "Client call note"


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


def _together(jobs):
    barrier = threading.Barrier(len(jobs), timeout=20)
    results = []

    def run(job):
        try:
            barrier.wait()
            results.append(job())
        except Exception as error:  # noqa: BLE001 - reported by the assertions
            results.append(error)
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(job,)) for job in jobs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(90)
    return results


def _errors(results):
    return [r for r in results if isinstance(r, Exception)]


def test_simultaneous_verifications_for_one_client_create_one_obligation(
    kyc_client, rm_emp, ops_a, ops_b, ops_c, make_handler
):
    ops_d = make_handler("ops-d@example.com")
    first = rec(ops_b, approved_request_for(rm_emp, kyc_client, ops_a), "30000", "UTR CP1")
    second = rec(ops_b, approved_request_for(rm_emp, kyc_client, ops_a), "30000", "UTR CP2")
    results = _together([lambda: verify(ops_c, first), lambda: verify(ops_d, second)])
    assert not _errors(results), results
    assert PortfolioUpdateObligation.objects.count() == 1
    assert PortfolioUpdateItem.objects.count() == 2
    assert {i.obligation_id for i in PortfolioUpdateItem.objects.all()} == {
        PortfolioUpdateObligation.objects.get().pk
    }


def test_a_verification_and_a_reassignment_together_end_with_the_new_responsible_rm(
    kyc_client, rm_emp, rm2_emp, ops_a, ops_b, ops_c, admin_user
):
    ex = rec(ops_b, approved_request_for(rm_emp, kyc_client, ops_a), "30000", "UTR CP3")
    results = _together(
        [
            lambda: verify(ops_c, ex),
            lambda: client_services.reassign(
                actor=admin_user,
                client_id=kyc_client.pk,
                rm_id=rm2_emp.pk,
                reason="Territory change",
            ),
        ]
    )
    assert not _errors(results), results
    ob, item = PortfolioUpdateObligation.objects.get(), PortfolioUpdateItem.objects.get()
    assert ob.responsible_rm_id == rm2_emp.pk  # whichever came first, the current RM is the new one
    assert item.frozen_rm_id == rm_emp.pk  # and the history is not rewritten


def test_an_approval_and_a_void_together_leave_a_consistent_item(
    kyc_client, rm_emp, ops_a, ops_b, ops_c
):
    ex = verified_execution(rm_emp, kyc_client, (ops_a, ops_b, ops_c), "UTR CP4")
    time.sleep(0.1)  # a real-clock gap far above the 15.6 ms tick: submitted_at > verified_at
    review = draft_review(rm_emp.user, kyc_client, [(item_of(ex), EVIDENCE)], no_change=True)
    submit(rm_emp.user, review)
    admin = final_admin()
    results = _together([lambda: approve(review, admin), lambda: void(ops_b, ex)])
    assert not _errors(results), results
    original = item_of(ex)
    corrections = PortfolioUpdateItem.objects.filter(kind="CORRECTION")
    if original.status == "COVERED":  # approved first: the void became a correction
        assert corrections.count() == 1 and corrections.get().original_item_id == original.pk
    else:  # voided first: never silently covered, no correction
        assert original.status == "VOIDED" and not corrections.exists()
    review.refresh_from_db()
    assert review.status == "APPROVED"  # the Admin's decision is never lost to the void
