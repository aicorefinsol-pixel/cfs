"""Phase 4: real concurrency for the execution services. Like the CRM concurrency tests,
committed data is needed, so django_db(transaction=True, serialized_rollback=True) with a module
fixture that empties the database first and restores the seeded migration data afterwards.
Test-only."""

import threading

import pytest
from django.core.management import call_command
from django.db import connection

from apps.accounts import roles
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.redemptions import executions, services
from apps.redemptions.errors import (
    AmountExceedsApproved,
    DuplicateReference,
    RedemptionStateError,
    RedemptionVersionConflict,
)
from apps.redemptions.models import (
    RedemptionExecution,
    RedemptionExecutionEvent,
    RedemptionRequest,
)
from apps.redemptions.tests.exec_helpers import (
    GOOD_EXCEPTION,
    make_approved,
    rec,
    reject,
    verify,
    void,
)

pytestmark = [
    pytest.mark.django_db(transaction=True, serialized_rollback=True),
    pytest.mark.usefixtures("open_recording"),
]
LOSER = (RedemptionVersionConflict, RedemptionStateError)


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


def _wins(results, kind=RedemptionExecution):
    return [r for r in results if isinstance(r, kind)]


def test_two_records_that_each_fit_alone_but_not_together_give_one(
    kyc_client, rm_emp, ops_a, ops_b, ops_c
):
    req = make_approved(rm_emp, kyc_client, ops_a)
    results = _together(
        [lambda: rec(ops_b, req, "60000", "UTR Z1"), lambda: rec(ops_c, req, "60000", "UTR Z2")]
    )
    assert len(_wins(results)) == 1, results
    assert [type(r) for r in results if not isinstance(r, RedemptionExecution)] == [
        AmountExceedsApproved
    ]
    reserved = sum(e.amount for e in RedemptionExecution.objects.filter(request=req))
    assert reserved <= req.approved_amount


def test_many_parallel_records_never_reserve_more_than_the_approved_amount(
    kyc_client, rm_emp, ops_a, ops_b
):
    req = make_approved(rm_emp, kyc_client, ops_a)
    results = _together([(lambda n=n: rec(ops_b, req, "30000", f"UTR Y{n}")) for n in range(6)])
    assert len(_wins(results)) == 3, results  # 3 x 30000 fit, a fourth does not
    assert all(
        isinstance(r, AmountExceedsApproved)
        for r in results
        if not isinstance(r, RedemptionExecution)
    )


def test_the_same_reference_in_parallel_across_requests_gives_one_row(
    kyc_client, rm_emp, ops_a, ops_b
):
    first = make_approved(rm_emp, kyc_client, ops_a)
    second = make_approved(rm_emp, kyc_client, ops_a)
    results = _together(
        [
            lambda: rec(ops_b, first, "1000", "UTR X1"),
            lambda: rec(ops_b, second, "1000", "utr  x1"),
            lambda: rec(ops_b, first, "1000", " UTR X1 "),
        ]
    )
    assert len(_wins(results)) == 1, results
    assert all(
        isinstance(r, DuplicateReference) for r in results if not isinstance(r, RedemptionExecution)
    )
    assert RedemptionExecution.objects.filter(reference_key="utr x1").count() == 1


def test_verifying_and_rejecting_one_execution_together_give_one_decision(
    kyc_client, rm_emp, ops_a, ops_b, ops_c, make_handler
):
    ops_d = make_handler("ops-d@example.com")
    req = make_approved(rm_emp, kyc_client, ops_a)
    ex = rec(ops_b, req, "30000", "UTR W1")
    results = _together([lambda: verify(ops_c, ex), lambda: reject(ops_d, ex)])
    assert len(_wins(results)) == 1 and len([r for r in results if isinstance(r, LOSER)]) == 1, (
        results
    )
    assert (
        RedemptionExecutionEvent.objects.filter(
            execution=ex,
            action__in=["redemption.execution_verified", "redemption.execution_rejected"],
        ).count()
        == 1
    )


def test_two_voids_of_one_verified_execution_give_one_void(kyc_client, rm_emp, ops_a, ops_b, ops_c):
    req = make_approved(rm_emp, kyc_client, ops_a)
    ex = verify(ops_c, rec(ops_b, req, "30000", "UTR V1"))
    results = _together([lambda: void(ops_b, ex), lambda: void(ops_a, ex)])
    assert len(_wins(results)) == 1 and len([r for r in results if isinstance(r, LOSER)]) == 1, (
        results
    )
    assert (
        RedemptionExecutionEvent.objects.filter(
            execution=ex, action="redemption.execution_voided"
        ).count()
        == 1
    )


def test_recording_and_closing_together_never_leave_a_recorded_execution_on_a_closed_request(
    kyc_client, rm_emp, ops_a, ops_b
):
    req = make_approved(rm_emp, kyc_client, ops_a)
    results = _together(
        [
            lambda: rec(ops_b, req, "1000", "UTR U1"),
            lambda: services.close(
                actor=ops_a,
                request_id=req.pk,
                version=req.version,
                reason="Client has what they need",
            ),
        ]
    )
    req.refresh_from_db()
    recorded = RedemptionExecution.objects.filter(request=req, status="RECORDED").count()
    assert not (req.status == "CLOSED" and recorded), (req.status, recorded, results)


def test_recording_and_cancelling_together_never_leave_an_execution_on_a_cancelled_request(
    kyc_client, rm_emp, ops_a, ops_b
):
    req = make_approved(rm_emp, kyc_client, ops_a)
    results = _together(
        [
            lambda: rec(ops_b, req, "1000", "UTR T1"),
            lambda: services.cancel(
                actor=ops_a,
                request_id=req.pk,
                version=req.version,
                reason="Withdrawn by Operations",
            ),
        ]
    )
    req.refresh_from_db()
    count = RedemptionExecution.objects.filter(request=req).count()
    assert not (req.status == "CANCELLED" and count), (req.status, count, results)


def test_using_an_exception_while_a_handler_is_linked_never_deadlocks_or_miscounts(
    kyc_client, rm_emp, ops_a, ops_b, ops_c, make_user
):
    from apps.org import services as org_services

    req = make_approved(rm_emp, kyc_client, ops_a)
    ex = rec(ops_b, req, "30000", "UTR S1")
    admin = make_user(roles.ADMIN, email="admin-xc@example.com")
    newcomer = make_user(roles.EMPLOYEE, email="newcomer-xc@example.com")
    employee = EmployeeFactory(
        email="newcomer-xc@example.com", user=None, department=Department.objects.get(code="OPS")
    )
    results = _together(
        [
            lambda: verify(ops_a, ex, **GOOD_EXCEPTION),  # the approver verifies: APPROVER_VERIFIER
            lambda: org_services.link_login(
                actor=admin, employee=employee, user=newcomer, version=employee.version
            ),
        ]
    )
    assert not [r for r in results if isinstance(r, Exception)], results
    event = RedemptionExecutionEvent.objects.get(execution=ex, exception_kind="APPROVER_VERIFIER")
    assert event.eligible_count in (3, 4)  # ops_a, ops_b, ops_c, and the newcomer if linked first


def test_the_rule_lock_is_taken_for_a_void_and_for_exceptions_but_not_for_plain_decisions(
    kyc_client, rm_emp, ops_a, ops_b, ops_c, monkeypatch
):
    req = make_approved(rm_emp, kyc_client, ops_a)
    calls = []
    real = executions.lock_rule
    monkeypatch.setattr(executions, "lock_rule", lambda: calls.append("locked") or real())
    first = verify(ops_c, rec(ops_b, req, "10000", "UTR R1"))  # three different people
    assert calls == []
    void(ops_b, first)  # a void always locks (the verifier is read inside the lock)
    assert calls == ["locked"]
    own = rec(ops_b, req, "10000", "UTR R2")
    verify(ops_b, own, **GOOD_EXCEPTION)  # the recorder verifies: the exception path locks
    assert calls == ["locked", "locked"]
    assert RedemptionRequest.objects.get(pk=req.pk).status == "APPROVED"
