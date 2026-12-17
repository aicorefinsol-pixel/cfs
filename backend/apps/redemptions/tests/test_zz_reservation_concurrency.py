"""Real concurrency for the reservation trigger: simultaneous executions that each fit alone but
not together can never exceed the approved amount. Like crm/tests/test_zz_p2_p3_concurrency.py,
committed data is needed, so django_db(transaction=True, serialized_rollback=True) with a module
fixture that empties the database first and restores the seeded migration data afterwards.
Test-only."""

import threading
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import DatabaseError, connection

from apps.accounts.tests.factories import UserFactory
from apps.redemptions.models import RedemptionExecution, RedemptionRequest
from apps.redemptions.references import clean_reference, reference_key
from apps.redemptions.tests.support import approved_request

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)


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
        thread.join(60)
    return results


def _record(request_id, user_id, amount, ref):
    cleaned = clean_reference(ref)
    return RedemptionExecution.objects.create(
        request_id=request_id,
        amount=Decimal(amount),
        execution_date="2026-11-12",
        reference=cleaned,
        reference_key=reference_key(cleaned),
        submitted_by_id=user_id,
    ).pk


def test_two_executions_that_each_fit_alone_but_not_together_give_one(client_obj, rm_emp):
    ops = UserFactory()
    req = approved_request(client_obj, rm_emp, ops, amount="100000", approved="100000")
    results = _together(
        [
            lambda: _record(req.pk, ops.pk, "60000", "UTR C1"),
            lambda: _record(req.pk, ops.pk, "60000", "UTR C2"),
        ]
    )
    wins = [r for r in results if isinstance(r, int)]
    losses = [r for r in results if isinstance(r, DatabaseError)]
    assert len(wins) == 1 and len(losses) == 1, results
    reserved = sum(e.amount for e in RedemptionExecution.objects.filter(request=req))
    assert reserved == Decimal("60000.00") <= req.approved_amount


def test_many_parallel_executions_never_reserve_more_than_the_approved_amount(client_obj, rm_emp):
    ops = UserFactory()
    req = approved_request(client_obj, rm_emp, ops, amount="100000", approved="100000")
    results = _together(
        [(lambda n=n: _record(req.pk, ops.pk, "30000", f"UTR D{n}")) for n in range(6)]
    )
    wins = [r for r in results if isinstance(r, int)]
    assert len(wins) == 3, results  # 3 x 30000 fits in 100000, a fourth does not
    assert all(isinstance(r, DatabaseError) for r in results if not isinstance(r, int))
    total = sum(e.amount for e in RedemptionExecution.objects.filter(request=req))
    assert total == Decimal("90000.00")


def test_the_same_reference_in_parallel_gives_one_row(client_obj, rm_emp):
    ops = UserFactory()
    req = approved_request(client_obj, rm_emp, ops, amount="100000", approved="100000")
    results = _together(
        [
            lambda: _record(req.pk, ops.pk, "1000", "UTR E1"),
            lambda: _record(req.pk, ops.pk, "1000", "utr  e1"),
            lambda: _record(req.pk, ops.pk, "1000", " UTR E1 "),
        ]
    )
    assert len([r for r in results if isinstance(r, int)]) == 1, results
    assert RedemptionExecution.objects.filter(reference_key="utr e1").count() == 1


def test_closing_and_recording_together_never_leave_a_recorded_execution_on_a_closed_request(
    client_obj, rm_emp
):
    from django.utils import timezone

    ops = UserFactory()
    req = approved_request(client_obj, rm_emp, ops, amount="100000", approved="100000")

    def close():
        return RedemptionRequest.objects.filter(pk=req.pk).update(
            status="CLOSED", closed_by=ops, closed_at=timezone.now(), close_reason="Client done"
        )

    results = _together([close, lambda: _record(req.pk, ops.pk, "1000", "UTR F1")])
    req.refresh_from_db()
    recorded = RedemptionExecution.objects.filter(request=req, status="RECORDED").count()
    assert not (req.status == "CLOSED" and recorded), (req.status, recorded, results)
