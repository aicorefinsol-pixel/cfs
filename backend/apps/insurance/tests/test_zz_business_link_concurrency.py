"""Real concurrency for the CRM verification hook: it runs twice at the same moment for ONE
transaction (a retried request), and for two transactions of the SAME CFS client. Real
PostgreSQL, transaction=True, one connection per worker, a barrier to start together. Exactly one
work item per transaction (unique business_transaction) and no automatic record or receipt."""

import threading

import pytest
from django.db import connection, transaction
from django.utils import timezone

from apps.insurance import work
from apps.insurance.models import InsuranceBusinessReceipt, InsuranceClient, InsuranceWorkItem

pytestmark = pytest.mark.django_db(transaction=True)


def _setup(refs):
    from apps.accounts.tests.factories import UserFactory
    from apps.clients.models import Client
    from apps.crm.models import BusinessTransaction, ProductCategory
    from apps.org.models import Department
    from apps.org.tests.factories import EmployeeFactory

    department, _ = Department.objects.get_or_create(code="INS", defaults={"name": "Insurance"})
    user = UserFactory(email="link-rm@example.com")
    rm = EmployeeFactory(user=user, email=user.email, department=department, full_name="Link RM")
    category = ProductCategory.objects.create(code="LINK_INS", name="Life", kpi_bucket="INSURANCE")
    cfs = Client.objects.create(
        client_code="C900002",
        name="Link Client",
        mobile_raw="9811100099",
        mobile_normalized="9811100099",
        assigned_rm=rm,
        onboarded_at=timezone.now(),
        created_by=user,
    )
    return [
        BusinessTransaction.objects.create(
            client=cfs,
            rm=rm,
            submitted_by=user,
            product_category=category,
            transaction_date=timezone.localdate(),
            amount=1000,
            annualized_amount=1000,
            external_ref=ref,
            status="VERIFIED",
            verified_by=user,
            verified_at=timezone.now(),
            evidence_ref="LOG",
        )
        for ref in refs
    ]


def _race(txns):
    barrier = threading.Barrier(len(txns))
    errors = []

    def go(txn):
        try:
            barrier.wait(timeout=10)
            with transaction.atomic():
                work.on_transaction_verified(txn)
        except Exception as exc:  # noqa: BLE001 - surfaced in the assertion
            errors.append(repr(exc))
        finally:
            connection.close()

    threads = [threading.Thread(target=go, args=(t,)) for t in txns]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    return errors


def test_a_retried_hook_for_one_transaction_stores_exactly_one_work_item():
    (txn,) = _setup(["LINK-1"])
    assert _race([txn, txn]) == []
    assert InsuranceWorkItem.objects.filter(business_transaction=txn).count() == 1
    assert not InsuranceBusinessReceipt.objects.exists()
    assert not InsuranceClient.objects.exists()


def test_two_transactions_of_one_cfs_client_get_one_work_item_each_and_no_record():
    txns = _setup(["LINK-A", "LINK-B"])
    assert _race(txns) == []
    assert InsuranceWorkItem.objects.count() == 2
    assert not InsuranceBusinessReceipt.objects.exists()
    assert not InsuranceClient.objects.exists()
