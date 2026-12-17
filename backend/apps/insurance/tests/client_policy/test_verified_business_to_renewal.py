"""Verified Insurance business -> Insurance client -> policy -> renewal, end to end (5 Nov 2026).

Proves, without changing any of them, that the existing pieces work together:
- CRM verification (crm.services.decide_transaction) creates Insurance work; the reviewer's
  decision (rule of Dec 2026) creates the Insurance client and its receipt;
- the client page shows the verified business details read only from the CRM record
  (new read-only receipt fields; the receipt correction cannot change them);
- a policy added for that client enters the existing renewal workflow (run_renewal_schedule);
- direct Insurance entry (prospect, client, policy without a CRM record) still works;
- the CRM record and the RM insurance KPI (RM_R03) are not changed by any of it.
"""

from datetime import date, datetime, time, timedelta

import pytest
import time_machine
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.clients.models import Client
from apps.core.timeutils import IST
from apps.crm import services as crm_services
from apps.crm.models import BusinessTransaction, ProductCategory
from apps.insurance import renewal_services as rs
from apps.insurance import work
from apps.insurance.models import (
    InsuranceBusinessReceipt,
    InsuranceClient,
    InsurancePolicyTerm,
    RenewalCase,
)
from apps.insurance.tests.crm_link_support import link_through_work
from apps.org.models import Employee
from apps.performance.metrics import MetricContext, compute
from apps.verification.tests.support import complete_kyc, department_verifier

from .support import CLIENTS, TODAY

pytestmark = pytest.mark.django_db

PROSPECTS = "/api/v1/insurance/prospects/"
UNASSIGNED = "/api/v1/insurance/unassigned-clients/"


def receipts_url(client_id):
    return f"{CLIENTS}{client_id}/business-receipts/"


def run_schedule(day: date):
    when = datetime.combine(day, time(9, 0), tzinfo=IST)
    with time_machine.travel(when, tick=False):
        return rs.run_renewal_schedule(when)


def r03(employee, day=date(2026, 11, 2)):
    start = date(day.year, day.month, 1)
    end = date(day.year + (day.month == 12), day.month % 12 + 1, 1)
    start_dt = datetime.combine(start, time(0, 0), tzinfo=IST)
    end_dt = datetime.combine(end, time(0, 0), tzinfo=IST)
    context = MetricContext(
        employee=employee,
        period_start=start,
        period_end=end - timedelta(days=1),
        start=start_dt,
        end=end_dt,
        cutoff=end_dt,
    )
    return compute("RM_R03", context).actual


@pytest.fixture
def business_rm(make_member, ops_department):
    from apps.accounts import roles

    user = make_member(
        "rm.anil@example.com",
        held=(roles.EMPLOYEE,),
        department=ops_department,
        full_name="Anil RM",
    )
    return Employee.objects.get(user=user)


@pytest.fixture
def cfs_client(business_rm):
    from django.utils import timezone

    client = Client.objects.create(
        client_code="C000888",
        name="Meera Joshi",
        mobile_raw="+91 99887 76655",
        mobile_normalized="9988776655",
        email="meera@example.com",
        assigned_rm=business_rm,
        onboarded_at=timezone.now(),
        created_by=business_rm.user,
    )
    return complete_kyc(client)


@pytest.fixture
def verifier(db):
    """A plain INS-department employee: verifies the INSURANCE bucket, has NO Insurance role."""
    return department_verifier("INS")


@pytest.fixture
def submit(cfs_client, business_rm):
    def _submit(
        ref="LIC-1", category="LIFE_INS", amount=2000, frequency="MONTHLY", annualized=24000
    ):
        return BusinessTransaction.objects.create(
            client=cfs_client,
            rm=business_rm,
            submitted_by=business_rm.user,
            product_category=ProductCategory.objects.get(code=category),
            transaction_date=date(2026, 11, 2),
            amount=amount,
            frequency=frequency,
            annualized_amount=annualized,
            external_ref=ref,
        )

    return _submit


def verify(verifier, txn):
    txn.refresh_from_db()
    return crm_services.decide_transaction(
        actor=verifier,
        txn_id=txn.pk,
        version=txn.version,
        decision="VERIFIED",
        evidence_ref="LOG-1",
        note="",
    )


def verify_and_link(verifier, txn):
    """CRM verification, then the Insurance reviewer's decision (or its automatic reuse)."""
    verify(verifier, txn)
    link_through_work(txn)
    return txn


@pytest.fixture
def ins_employee(ins_user):
    return Employee.objects.get(user=ins_user)


@pytest.fixture
def manager_api(client_for, other_manager):
    """The acting Insurance user verified these records, so ANOTHER manager assigns them."""
    return client_for(other_manager)


def assign_to(api, client_id, employee):
    """A record created from a work decision is unassigned (assigned-only scope hides it); the
    Insurance Manager assigns it, after which the client is in the assignee's scope."""
    row = api.get(UNASSIGNED, {"page_size": 100}).json()["results"]
    version = next(r["version"] for r in row if r["id"] == client_id)
    response = api.post(
        f"{CLIENTS}{client_id}/assign/",
        {"version": version, "responsible_employee": employee.pk},
        format="json",
    )
    assert response.status_code == 200, response.content
    return response.json()


def add_policy(make_policy, client_id, responsible, *, number="LIC/2026/0001", days=20):
    expiry = TODAY + timedelta(days=days)
    return make_policy(
        {"id": client_id},
        policy_number=number,
        start_date=(expiry - timedelta(days=364)).isoformat(),
        expiry_date=expiry.isoformat(),
        responsible_employee=responsible.pk,
    )


def test_verified_business_creates_the_client_then_its_policy_enters_renewals(
    submit,
    verifier,
    ins_client,
    manager_api,
    make_policy,
    ins_employee,
    business_rm,
    frozen_today,
):
    txn = submit()
    assert r03(business_rm) == 0  # pending business is not booked
    verify(verifier, txn)
    txn.refresh_from_db()
    crm_before = BusinessTransaction.objects.values().get(pk=txn.pk)
    kpi_before = r03(business_rm)
    assert kpi_before == 24000  # annualised premium of the verified record (unchanged rule)
    assert not InsuranceClient.objects.exists()  # the KPI never waits for Insurance work
    link_through_work(txn)

    client = InsuranceClient.objects.get()
    receipt = InsuranceBusinessReceipt.objects.get()
    assert receipt.client == client and receipt.source_transaction_id == txn.pk

    # Assigned-only: nobody is responsible yet, so the client is invisible to its would-be
    # owner (and its receipts answer 404) until the Insurance Manager assigns it.
    assert client.responsible_employee is None
    assert ins_client.get(receipts_url(client.pk)).status_code == 404
    assert ins_client.get(CLIENTS).json()["results"] == []
    refused = ins_client.post(  # the verifier cannot make themselves responsible
        f"{CLIENTS}{client.pk}/assign/",
        {"version": client.version, "responsible_employee": ins_employee.pk},
        format="json",
    )
    assert refused.status_code == 403, refused.content
    assign_to(manager_api, client.pk, ins_employee)
    # The client page lists the verified business, read only from the CRM record.
    response = ins_client.get(receipts_url(client.pk))
    assert response.status_code == 200, response.content
    [row] = response.json()
    source = row["source_transaction"]
    assert source["id"] == txn.pk and source["external_ref"] == "LIC-1"
    assert source["status"] == "VERIFIED"
    assert (
        source["amount"],
        source["frequency"],
        source["frequency_display"],
        source["annualized_amount"],
    ) == ("2000.00", "MONTHLY", "Monthly", "24000.00")
    assert source["verified_at"] is not None
    assert source["verified_by_name"] == (verifier.get_full_name() or verifier.email)
    # The client list shows the business RM (existing behaviour).
    listed = ins_client.get(CLIENTS).json()["results"]
    assert [c["original_business_rm"]["id"] for c in listed] == [business_rm.pk]

    # An Insurance user adds the policy for this client: it enters the renewal workflow.
    policy = add_policy(make_policy, client.pk, ins_employee, days=20)
    assert run_schedule(TODAY)["cases_created"] == 1
    term = InsurancePolicyTerm.objects.get(policy_id=policy["id"], sequence=1)
    case = RenewalCase.objects.get(term=term)
    assert case.status == "PENDING" and case.assigned_to == ins_employee
    assert run_schedule(TODAY)["cases_created"] == 0  # rerun: no duplicate case
    assert RenewalCase.objects.count() == 1

    # Neither the CRM record nor the RM's insurance KPI changed.
    assert BusinessTransaction.objects.values().get(pk=txn.pk) == crm_before
    assert r03(business_rm) == kpi_before


def test_more_business_of_the_same_cfs_client_links_to_the_same_client_and_policy_flow(
    submit, verifier, ins_client, manager_api, make_policy, ins_employee, frozen_today
):
    verify_and_link(verifier, submit(ref="LIC-1"))
    verify(verifier, submit(ref="LIC-2", amount=50000, frequency="ANNUAL", annualized=50000))
    client = InsuranceClient.objects.get()  # one client, no duplicate
    assign_to(manager_api, client.pk, ins_employee)
    rows = ins_client.get(receipts_url(client.pk)).json()
    assert [r["source_transaction"]["external_ref"] for r in rows] == ["LIC-1", "LIC-2"]
    assert rows[1]["source_transaction"]["amount"] == "50000.00"
    add_policy(make_policy, client.pk, ins_employee, number="LIC/2026/0001", days=10)
    add_policy(make_policy, client.pk, ins_employee, number="LIC/2026/0002", days=25)
    assert run_schedule(TODAY)["cases_created"] == 2  # one independent case per policy term
    assert set(RenewalCase.objects.values_list("policy__client_id", flat=True)) == {client.pk}


def test_a_directly_entered_client_is_not_linked_by_itself_and_its_policy_still_renews(
    submit, verifier, ins_client, make_client, make_policy, ins_employee, frozen_today
):
    existing = make_client(name="Meera Joshi", mobile="9988776655")
    verify(verifier, submit())
    assert InsuranceClient.objects.count() == 1
    assert not InsuranceBusinessReceipt.objects.exists()
    assert ins_client.get(receipts_url(existing["id"])).json() == []
    add_policy(make_policy, existing["id"], ins_employee, days=5)
    assert run_schedule(TODAY)["cases_created"] == 1


def test_a_repeated_hook_and_rejected_business_create_nothing_extra(submit, verifier, ins_client):
    txn = verify_and_link(verifier, submit())
    txn.refresh_from_db()
    for _ in range(2):
        work.on_transaction_verified(txn)
    rejected = submit(ref="LIC-REJ")
    rejected.refresh_from_db()
    crm_services.decide_transaction(
        actor=verifier,
        txn_id=rejected.pk,
        version=rejected.version,
        decision="REJECTED",
        evidence_ref="",
        note="Wrong amount",
    )
    submit(ref="LIC-PENDING")
    work.sweep()
    assert InsuranceClient.objects.count() == 1
    assert InsuranceBusinessReceipt.objects.count() == 1


def test_the_receipt_correction_cannot_change_the_verified_details(
    submit, verifier, ins_client, manager_api, ins_employee
):
    verify_and_link(verifier, submit())
    receipt = InsuranceBusinessReceipt.objects.get()
    assign_to(manager_api, receipt.client_id, ins_employee)
    response = ins_client.patch(
        f"/api/v1/insurance/business-receipts/{receipt.pk}/",
        {
            "version": receipt.version,
            "reason": "Typo",
            "policy_details": "Proposal 779",
            "amount": "1",
            "annualized_amount": "1",
            "verified_by_name": "Someone",
        },
        format="json",
    )
    assert response.status_code in (200, 400)
    source = ins_client.get(receipts_url(receipt.client_id)).json()[0]["source_transaction"]
    assert (source["amount"], source["annualized_amount"]) == ("2000.00", "24000.00")
    txn = BusinessTransaction.objects.get()
    assert (txn.amount, txn.annualized_amount) == (2000, 24000)


def test_the_receipt_list_adds_no_query_per_row(
    submit, verifier, ins_client, manager_api, ins_employee
):
    verify_and_link(verifier, submit(ref="LIC-1"))
    client_id = InsuranceClient.objects.get().pk
    assign_to(manager_api, client_id, ins_employee)
    with CaptureQueriesContext(connection) as one:
        assert ins_client.get(receipts_url(client_id)).status_code == 200
    verify(verifier, submit(ref="LIC-2"))
    verify(verifier, submit(ref="LIC-3"))
    with CaptureQueriesContext(connection) as three:
        assert len(ins_client.get(receipts_url(client_id)).json()) == 3
    assert len(three.captured_queries) == len(one.captured_queries)


def test_direct_insurance_entry_still_works_and_enters_renewals(
    ins_client, make_prospect, make_client, make_policy, ins_employee, frozen_today
):
    assert make_prospect()["status"] == "NEW"  # direct prospect entry
    client = make_client(name="Kavita Sharma", mobile="98765 43210")  # direct client entry
    assert ins_client.get(receipts_url(client["id"])).json() == []  # no CRM business
    add_policy(make_policy, client["id"], ins_employee, number="DIRECT/1", days=15)
    assert run_schedule(TODAY)["cases_created"] == 1
    assert not BusinessTransaction.objects.exists()


def test_a_hand_recorded_receipt_has_no_verified_details(ins_client, make_client, business_rm):
    """Receipts recorded by hand before 4 Nov 2026 have no CRM record: source is null."""
    client = make_client()
    InsuranceBusinessReceipt.objects.create(
        client_id=client["id"],
        referring_rm=business_rm,
        received_on=TODAY,
        created_by=business_rm.user,
        updated_by=business_rm.user,
    )
    [row] = ins_client.get(receipts_url(client["id"])).json()
    assert row["source_transaction"] is None
