"""Phase 3: real concurrency for the request services. Like crm/tests/test_zz_p2_p3_concurrency.py,
committed data is needed, so django_db(transaction=True, serialized_rollback=True) with a module
fixture that empties the database first and restores the seeded migration data afterwards.
Test-only."""

import threading

import pytest
from django.core.management import call_command
from django.db import connection

from apps.accounts import roles
from apps.org.models import Department, Employee
from apps.org.tests.factories import EmployeeFactory
from apps.redemptions import services
from apps.redemptions.errors import RedemptionStateError, RedemptionVersionConflict
from apps.redemptions.models import RedemptionRequest, RedemptionRequestEvent

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)
BASE = {"product_category": "LUMPSUM_MF", "requested_amount": "100000"}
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


def _wins(results):
    return [r for r in results if isinstance(r, RedemptionRequest)]


def _losses(results):
    return [r for r in results if isinstance(r, LOSER)]


def test_two_handlers_approving_together_give_one_approval(kyc_client, rm_emp, ops_a, ops_b):
    req = services.create_request(actor=rm_emp.user, client_id=kyc_client.pk, **BASE)

    def approve(actor):
        return lambda: services.approve(
            actor=actor, request_id=req.pk, version=req.version, approved_amount="100000"
        )

    results = _together([approve(ops_a), approve(ops_b)])
    assert len(_wins(results)) == 1 and len(_losses(results)) == 1, results
    assert (
        RedemptionRequestEvent.objects.filter(request=req, action="redemption.approved").count()
        == 1
    )
    assert RedemptionRequest.objects.get(pk=req.pk).status == "APPROVED"


def test_approving_and_rejecting_together_give_one_decision(kyc_client, rm_emp, ops_a, ops_b):
    req = services.create_request(actor=rm_emp.user, client_id=kyc_client.pk, **BASE)
    results = _together(
        [
            lambda: services.approve(
                actor=ops_a, request_id=req.pk, version=req.version, approved_amount="100000"
            ),
            lambda: services.reject(
                actor=ops_b, request_id=req.pk, version=req.version, reason="Not eligible"
            ),
        ]
    )
    assert len(_wins(results)) == 1 and len(_losses(results)) == 1, results
    final = RedemptionRequest.objects.get(pk=req.pk)
    assert final.status in ("APPROVED", "REJECTED")
    decisions = RedemptionRequestEvent.objects.filter(
        request=req, action__in=["redemption.approved", "redemption.rejected"]
    )
    assert decisions.count() == 1


def test_resubmitting_and_cancelling_together_give_one_outcome(kyc_client, rm_emp, ops_a):
    req = services.create_request(actor=rm_emp.user, client_id=kyc_client.pk, **BASE)
    returned = services.return_for_correction(
        actor=ops_a, request_id=req.pk, version=req.version, reason="Please correct"
    )
    results = _together(
        [
            lambda: services.resubmit(
                actor=rm_emp.user, request_id=req.pk, version=returned.version
            ),
            lambda: services.cancel(
                actor=ops_a,
                request_id=req.pk,
                version=returned.version,
                reason="Withdrawn by Operations",
            ),
        ]
    )
    assert len(_wins(results)) == 1 and len(_losses(results)) == 1, results
    final = RedemptionRequest.objects.get(pk=req.pk)
    assert final.status in ("SUBMITTED", "CANCELLED")
    outcomes = RedemptionRequestEvent.objects.filter(
        request=req, action__in=["redemption.resubmitted", "redemption.cancelled"]
    )
    assert outcomes.count() == 1


def test_linking_a_second_handler_while_the_exception_is_used_never_deadlocks_or_miscounts(
    kyc_client, ops_a, make_user
):
    """The exception records how many handlers were eligible. link_login takes the verification
    rule lock first, so the approval sees either 1 (before the link) or 2 (after) - never an
    error, never a deadlock."""
    from apps.org import services as org_services

    req = services.create_request(actor=ops_a, client_id=kyc_client.pk, **BASE)
    admin = make_user(roles.ADMIN, email="admin-conc@example.com")
    newcomer = make_user(roles.EMPLOYEE, email="newcomer-conc@example.com")
    employee = EmployeeFactory(
        email="newcomer-conc@example.com", user=None, department=Department.objects.get(code="OPS")
    )
    results = _together(
        [
            lambda: services.approve(
                actor=ops_a,
                request_id=req.pk,
                version=req.version,
                approved_amount="100000",
                exception_reason="Only handler on duty today",
                exception_reference="Leave note 14",
            ),
            lambda: org_services.link_login(
                actor=admin, employee=employee, user=newcomer, version=employee.version
            ),
        ]
    )
    assert not [r for r in results if isinstance(r, Exception)], results
    event = RedemptionRequestEvent.objects.get(request=req, action="redemption.approved")
    assert event.exception_kind == "INITIATOR_APPROVER" and event.eligible_count in (1, 2)
    assert Employee.objects.get(pk=employee.pk).user_id == newcomer.pk
