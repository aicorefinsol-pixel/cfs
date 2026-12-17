"""CRM business can no longer be onboarded by hand (owner rule, Dec 2026: it reaches Insurance
only as a work item). Under real concurrency - two Insurance Managers submitting the same CRM
record at the same moment - both are refused and nothing is saved. Real PostgreSQL,
transaction=True, each worker on its own connection, a barrier to start together. The module
creates its own data (transactional tests flush seeded rows). Concurrent work DECISIONS are in
test_zz_work_concurrency.py."""

import threading

import pytest
from django.db import connection
from django.utils import timezone

from apps.core.errors import FieldValidationError
from apps.insurance import client_policy_services as svc
from apps.insurance.models import InsuranceBusinessReceipt, InsuranceClient

pytestmark = pytest.mark.django_db(transaction=True)


def _qualified_user(email, department):
    from django.contrib.auth.models import Group, Permission

    from apps.accounts import roles
    from apps.accounts.tests.factories import UserFactory
    from apps.org.tests.factories import EmployeeFactory

    group, _ = Group.objects.get_or_create(name=roles.INSURANCE)
    group.permissions.add(
        Permission.objects.get(content_type__app_label="insurance", codename="access_prospects")
    )
    # Onboarding a CRM business record is an Insurance Manager action (assigned-only model), so
    # both racing users hold the manager role beside the Insurance role.
    manager_group, _ = Group.objects.get_or_create(name=roles.INSURANCE_MANAGER)
    manager_group.permissions.add(
        Permission.objects.get(content_type__app_label="insurance", codename="manage_renewals")
    )
    user = UserFactory(email=email)
    user.groups.add(group, manager_group)
    EmployeeFactory(user=user, email=email, department=department)
    return user


def test_simultaneous_manual_onboardings_of_one_crm_record_are_both_refused():
    from apps.accounts.tests.factories import UserFactory
    from apps.clients.models import Client
    from apps.crm.models import BusinessTransaction, ProductCategory
    from apps.org.models import Department
    from apps.org.tests.factories import EmployeeFactory

    department, _ = Department.objects.get_or_create(code="INS", defaults={"name": "Insurance"})
    first = _qualified_user("rmc-1@example.com", department)
    second = _qualified_user("rmc-2@example.com", department)
    rm_user = UserFactory(email="rmc-rm@example.com")
    rm = EmployeeFactory(
        user=rm_user, email="rmc-rm@example.com", department=department, full_name="Race RM"
    )
    category = ProductCategory.objects.create(code="RACE_INS", name="Life", kpi_bucket="INSURANCE")
    cfs = Client.objects.create(
        client_code="C900001",
        name="Race Client",
        mobile_raw="9811122233",
        mobile_normalized="9811122233",
        assigned_rm=rm,
        onboarded_at=timezone.now(),
        created_by=rm_user,
    )
    txn = BusinessTransaction.objects.create(
        client=cfs,
        rm=rm,
        submitted_by=rm_user,
        product_category=category,
        transaction_date=timezone.localdate(),
        amount=1000,
        annualized_amount=1000,
        external_ref="RACE-1",
        # verified, set directly: no CRM hook here
        status="VERIFIED",
        verified_by=rm_user,
        verified_at=timezone.now(),
        evidence_ref="LOG",
    )
    barrier = threading.Barrier(2)
    outcomes = []

    def go(actor, mobile):
        try:
            barrier.wait(timeout=10)
            svc.onboard_business(
                actor=actor,
                data={
                    "source_transaction": txn.pk,
                    "new_client": {"name": f"Race Client {mobile[-1]}", "mobile": mobile},
                },
            )
            outcomes.append("created")
        except FieldValidationError as exc:
            outcomes.append(",".join(sorted(exc.fields)))
        except Exception as exc:  # noqa: BLE001 - surfaced in the assertion
            outcomes.append(repr(exc))
        finally:
            connection.close()

    threads = [
        threading.Thread(target=go, args=(u, m))
        for u, m in ((first, "9800000001"), (second, "9800000002"))
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert outcomes == ["source_transaction", "source_transaction"], outcomes
    assert not InsuranceBusinessReceipt.objects.exists()
    assert not InsuranceClient.objects.exists()


def test_an_ordinary_insurance_user_cannot_onboard_a_crm_business_record_either():
    from apps.accounts.tests.factories import UserFactory
    from apps.clients.models import Client
    from apps.crm.models import BusinessTransaction, ProductCategory
    from apps.org.models import Department
    from apps.org.tests.factories import EmployeeFactory

    department, _ = Department.objects.get_or_create(code="INS", defaults={"name": "Insurance"})
    ordinary = _qualified_user("rmc-3@example.com", department)
    ordinary.groups.remove(ordinary.groups.get(name="Insurance Manager"))
    rm_user = UserFactory(email="rmc-rm2@example.com")
    rm = EmployeeFactory(
        user=rm_user, email=rm_user.email, department=department, full_name="Race RM 2"
    )
    category = ProductCategory.objects.create(code="RACE_INS2", name="Life", kpi_bucket="INSURANCE")
    cfs = Client.objects.create(
        client_code="C900003",
        name="Race Client 2",
        mobile_raw="9811122244",
        mobile_normalized="9811122244",
        assigned_rm=rm,
        onboarded_at=timezone.now(),
        created_by=rm_user,
    )
    txn = BusinessTransaction.objects.create(
        client=cfs,
        rm=rm,
        submitted_by=rm_user,
        product_category=category,
        transaction_date=timezone.localdate(),
        amount=1000,
        annualized_amount=1000,
        external_ref="RACE-2",
        status="VERIFIED",
        verified_by=rm_user,
        verified_at=timezone.now(),
        evidence_ref="LOG",
    )
    with pytest.raises(FieldValidationError) as exc:
        svc.onboard_business(
            actor=ordinary,
            data={
                "source_transaction": txn.pk,
                "new_client": {"name": "Nobody", "mobile": "9800000009"},
            },
        )
    assert "source_transaction" in exc.value.fields
    assert not InsuranceBusinessReceipt.objects.filter(source_transaction=txn).exists()
    assert not InsuranceClient.objects.exists()
