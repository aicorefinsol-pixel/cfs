"""CRM verification and the Insurance Client List (owner rule, Dec 2026). Verification stores
only a work item; a record and receipt appear only after a reviewer's decision. The old catch-up
command is read only. Also: odd mobile numbers, non-Insurance buckets and the type mapping."""

from datetime import date
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.accounts import roles
from apps.clients.models import Client
from apps.crm import services as crm_services
from apps.crm.models import BusinessTransaction, ProductCategory, TransactionStatus
from apps.insurance import work
from apps.insurance.models import (
    InsuranceBusinessReceipt,
    InsuranceClient,
    InsuranceClientEvent,
    InsuranceCrmLink,
    InsurancePolicy,
    InsuranceWorkItem,
)
from apps.org.models import Employee
from apps.verification.tests.support import complete_kyc, department_verifier

from .crm_link_support import link_through_work

pytestmark = pytest.mark.django_db
COMMAND = "link_verified_insurance_business"


@pytest.fixture
def business_rm(make_member, ops_department):
    user = make_member(
        "rm.dev@example.com", held=(roles.EMPLOYEE,), department=ops_department, full_name="Dev RM"
    )
    return Employee.objects.get(user=user)


@pytest.fixture
def verifier(db):
    """Verifies the CRM record; without the Insurance role, so never a work reviewer."""
    return department_verifier("INS")


@pytest.fixture
def reviewer(make_member):
    return make_member("work.reviewer@example.com")


@pytest.fixture
def make_cfs(business_rm):
    counter = iter(range(1, 100))

    def _make(name="Tara Menon", mobile_raw="9876501234", mobile_normalized="9876501234"):
        n = next(counter)
        client = Client.objects.create(
            client_code=f"C8{n:05d}",
            name=name,
            mobile_raw=mobile_raw,
            mobile_normalized=mobile_normalized,
            mobile_override=True,
            email="tara@example.com",
            assigned_rm=business_rm,
            onboarded_at=timezone.now(),
            created_by=business_rm.user,
        )
        return complete_kyc(client)

    return _make


@pytest.fixture
def submit(business_rm):
    counter = iter(range(1, 1000))

    def _submit(cfs, category="HEALTH_INS"):
        return BusinessTransaction.objects.create(
            client=cfs,
            rm=business_rm,
            submitted_by=business_rm.user,
            product_category=ProductCategory.objects.get(code=category),
            transaction_date=date(2026, 11, 2),
            amount=18000,
            annualized_amount=18000,
            frequency="ANNUAL",
            external_ref=f"CB-REF-{next(counter)}",
        )

    return _submit


def _verify(verifier, txn):
    txn.refresh_from_db()
    decided = crm_services.decide_transaction(
        actor=verifier,
        txn_id=txn.pk,
        version=txn.version,
        decision="VERIFIED",
        evidence_ref="LOG-1",
        note="",
    )
    txn.refresh_from_db()
    return decided


def _nothing_in_the_client_list():
    assert not InsuranceBusinessReceipt.objects.exists()
    assert not InsuranceClient.objects.exists()
    assert not InsuranceCrmLink.objects.exists()
    assert not InsuranceClientEvent.objects.exists()


# --- verification -----------------------------------------------------------------------------


def test_crm_verification_stores_work_and_links_nothing(make_cfs, submit, verifier, reviewer):
    txn = submit(make_cfs())
    _verify(verifier, txn)
    item = InsuranceWorkItem.objects.get(business_transaction=txn)
    assert (item.status, item.assignee.user_id) == ("ASSIGNED", reviewer.pk)
    _nothing_in_the_client_list()


def test_a_mobile_the_phone_parser_rejects_falls_back_to_the_normalised_value(
    make_cfs, submit, verifier, reviewer
):
    txn = submit(make_cfs(mobile_raw="not-a-number", mobile_normalized="  5551230001 "))
    _verify(verifier, txn)
    receipt = link_through_work(txn)
    client = InsuranceClient.objects.get()
    assert client.mobile_key == "5551230001"
    assert client.name == "Tara Menon"
    assert receipt.client == client


def test_without_a_normalised_mobile_only_the_digits_of_the_raw_value_are_kept(
    make_cfs, submit, verifier, reviewer
):
    txn = submit(make_cfs(mobile_raw="call 98-12 x", mobile_normalized=""))
    _verify(verifier, txn)
    link_through_work(txn)
    assert InsuranceClient.objects.get().mobile_key == "9812"


def test_a_non_insurance_bucket_or_an_unverified_record_creates_no_work(
    make_cfs, submit, verifier, reviewer
):
    cfs = make_cfs()
    sip = submit(cfs, "SIP")
    decided = _verify(department_verifier("OPS"), sip)
    assert decided.status == TransactionStatus.VERIFIED
    submit(cfs, "HEALTH_INS")  # still SUBMITTED
    work.sweep()
    assert not InsuranceWorkItem.objects.exists()
    _nothing_in_the_client_list()


def test_a_repeated_hook_and_job_add_nothing_and_no_policy(make_cfs, submit, verifier, reviewer):
    txn = submit(make_cfs())
    _verify(verifier, txn)
    receipt = link_through_work(txn)
    work.on_transaction_verified(txn)
    work.sweep()
    assert link_through_work(txn).pk == receipt.pk
    assert InsuranceWorkItem.objects.count() == 1
    assert InsuranceBusinessReceipt.objects.count() == 1
    assert InsuranceClient.objects.count() == 1
    assert InsuranceClientEvent.objects.filter(event_type="BUSINESS_RECEIVED").count() == 1
    assert not InsurancePolicy.objects.exists()


def test_a_health_category_leaves_the_insurance_type_empty_instead_of_guessing(
    make_cfs, submit, verifier, reviewer
):
    health = submit(make_cfs(), "HEALTH_INS")
    _verify(verifier, health)
    assert link_through_work(health).insurance_type is None
    life = submit(
        make_cfs(name="Uma Pillai", mobile_raw="9000011111", mobile_normalized="9000011111"),
        "LIFE_INS",
    )
    _verify(verifier, life)
    assert link_through_work(life).insurance_type.code == "LIFE"


# --- the read-only reconciliation command -----------------------------------------------------


def _verified_before_the_hook(submit, make_cfs, verifier, category="HEALTH_INS", **cfs_kwargs):
    txn = submit(make_cfs(**cfs_kwargs), category)
    BusinessTransaction.objects.filter(pk=txn.pk).update(
        status=TransactionStatus.VERIFIED,
        verified_by=verifier,
        verified_at=timezone.now(),
        evidence_ref="OLD-LOG",
    )
    return txn


def _report():
    out = StringIO()
    call_command(COMMAND, stdout=out)
    return out.getvalue()


def test_the_command_counts_unlinked_business_without_naming_or_writing(make_cfs, submit, verifier):
    _verified_before_the_hook(submit, make_cfs, verifier)
    _verified_before_the_hook(
        submit,
        make_cfs,
        verifier,
        "SIP",
        name="Not Insurance",
        mobile_raw="9111122222",
        mobile_normalized="9111122222",
    )
    text = _report()
    assert "Verified Insurance business records not linked: 1" in text
    assert "Read only: nothing was written." in text
    for private in ("Tara Menon", "9876501234", "CB-REF"):
        assert private not in text
    assert not InsuranceWorkItem.objects.exists()
    _nothing_in_the_client_list()


def test_apply_is_refused_and_writes_nothing(make_cfs, submit, verifier):
    _verified_before_the_hook(submit, make_cfs, verifier)
    with pytest.raises(CommandError, match="Automatic linking was removed"):
        call_command(COMMAND, "--apply", stdout=StringIO())
    assert not InsuranceWorkItem.objects.exists()
    _nothing_in_the_client_list()


def test_rejected_and_pending_business_is_not_counted(make_cfs, submit, verifier):
    submit(make_cfs())
    rejected = submit(
        make_cfs(name="Wrong Person", mobile_raw="9222233333", mobile_normalized="9222233333")
    )
    BusinessTransaction.objects.filter(pk=rejected.pk).update(
        status=TransactionStatus.REJECTED,
        verified_by=verifier,
        verified_at=timezone.now(),
        decision_note="Wrong amount",
    )
    assert "Verified Insurance business records not linked: 0" in _report()
