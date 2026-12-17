"""Phase 5, step 1: real concurrency of obligation closure against item insertion. Like the other
concurrency tests, committed data is needed, so django_db(transaction=True,
serialized_rollback=True) with a module fixture that empties the database first and restores the
seeded migration data afterwards. Test-only; only the throwaway test database is used."""

import threading
import time

import pytest
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction

from apps.redemptions.models import PortfolioUpdateItem, PortfolioUpdateObligation
from apps.redemptions.tests.test_db_integrity_0004 import (
    make_item,
    make_obligation,
    ops,  # noqa: F401  (fixture)
    target_fields,
    verified,
)

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)
BLOCKED_FOR = 1.5  # seconds the second transaction is expected to wait for the first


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


def _run(job, outcome, key):
    try:
        outcome[key] = job()
    except Exception as error:  # noqa: BLE001 - reported by the assertions
        outcome[key] = error
    finally:
        connection.close()


def _cancel(ob):
    with transaction.atomic():
        PortfolioUpdateObligation.objects.filter(pk=ob.pk).update(**target_fields("CANCELLED"))
    return "closed"


def test_closing_waits_for_a_concurrent_item_insert_and_then_sees_the_item(kyc_client, rm_emp, ops):  # noqa: F811
    ob = make_obligation(kyc_client, rm_emp)
    ex = verified(kyc_client, rm_emp, ops, "UTR CC1")
    inserted, release, outcome = threading.Event(), threading.Event(), {}

    def inserter():
        with transaction.atomic():
            make_item(ob, ex)  # locks the obligation row; not committed yet
            inserted.set()
            release.wait(30)
        return "inserted"

    def closer():
        inserted.wait(30)
        return _cancel(ob)

    threads = [
        threading.Thread(target=_run, args=(inserter, outcome, "insert")),
        threading.Thread(target=_run, args=(closer, outcome, "close")),
    ]
    for thread in threads:
        thread.start()
    inserted.wait(30)
    time.sleep(BLOCKED_FOR)
    assert "close" not in outcome  # the closure is waiting for the insert, not racing it
    release.set()
    for thread in threads:
        thread.join(60)
    assert outcome["insert"] == "inserted"
    assert isinstance(outcome["close"], DatabaseError), outcome  # it saw the pending item
    assert "pending or covered item" in str(outcome["close"])
    assert PortfolioUpdateObligation.objects.get(pk=ob.pk).status == "OPEN"
    assert PortfolioUpdateItem.objects.filter(obligation=ob, status="PENDING").count() == 1


def test_an_item_insert_waits_for_a_concurrent_closure_and_is_then_refused(kyc_client, rm_emp, ops):  # noqa: F811
    ob = make_obligation(kyc_client, rm_emp)
    ex = verified(kyc_client, rm_emp, ops, "UTR CC2")
    closing, release, outcome = threading.Event(), threading.Event(), {}

    def closer():
        with transaction.atomic():
            PortfolioUpdateObligation.objects.filter(pk=ob.pk).update(
                **target_fields("CANCELLED")
            )  # holds the row; not committed yet
            closing.set()
            release.wait(30)
        return "closed"

    def inserter():
        closing.wait(30)
        with transaction.atomic():
            make_item(ob, ex)
        return "inserted"

    threads = [
        threading.Thread(target=_run, args=(closer, outcome, "close")),
        threading.Thread(target=_run, args=(inserter, outcome, "insert")),
    ]
    for thread in threads:
        thread.start()
    closing.wait(30)
    time.sleep(BLOCKED_FOR)
    assert "insert" not in outcome  # the insert is waiting for the closure
    release.set()
    for thread in threads:
        thread.join(60)
    assert outcome["close"] == "closed"
    assert isinstance(outcome["insert"], DatabaseError), outcome
    assert "OPEN or UNABLE obligation" in str(outcome["insert"])
    assert PortfolioUpdateObligation.objects.get(pk=ob.pk).status == "CANCELLED"
    assert not PortfolioUpdateItem.objects.filter(obligation=ob).exists()


def test_two_simultaneous_inserts_into_one_obligation_neither_deadlock_nor_lose_one(
    kyc_client,
    rm_emp,
    ops,  # noqa: F811
):
    ob = make_obligation(kyc_client, rm_emp)
    executions = [verified(kyc_client, rm_emp, ops, f"UTR CC{n}") for n in (3, 4)]
    barrier, outcome = threading.Barrier(2, timeout=20), {}

    def insert(ex):
        def job():
            barrier.wait()
            with transaction.atomic():
                make_item(ob, ex)
                PortfolioUpdateObligation.objects.filter(pk=ob.pk).update(version=2)
            return "inserted"

        return job

    threads = [
        threading.Thread(target=_run, args=(insert(ex), outcome, n))
        for n, ex in enumerate(executions)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert outcome == {0: "inserted", 1: "inserted"}, outcome  # no deadlock, no lost insert
    assert PortfolioUpdateItem.objects.filter(obligation=ob).count() == 2
