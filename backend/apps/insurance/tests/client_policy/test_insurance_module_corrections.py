"""Insurance module corrections (4 Nov 2026).

Requirement 2 (replaced Dec 2026): a VERIFIED Insurance-bucket Business Transaction creates
Insurance work; a client and receipt appear only after a reviewer decides; pending / rejected
never do; repeats never duplicate. Requirement 3: company per policy. Requirement 6:
Insurance-department responsible employees only, enforced by the API. Requirement 7: a
completed renewal is no longer Pending anywhere and its history is kept."""

from datetime import date, timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts import roles
from apps.clients.models import Client
from apps.core.errors import ConflictError
from apps.crm import services as crm_services
from apps.crm.models import BusinessTransaction, ProductCategory
from apps.insurance import renewal_services as rs
from apps.insurance import work
from apps.insurance.models import (
    InsuranceBusinessReceipt,
    InsuranceClient,
    InsuranceClientEvent,
    InsurancePolicy,
    InsuranceWorkItem,
    RenewalCase,
)
from apps.insurance.tests.crm_link_support import link_through_work
from apps.insurance.tests.work_support import give_access
from apps.org.models import Employee
from apps.verification.tests.support import complete_kyc, department_verifier

from .support import CLIENTS, POLICIES, SUMMARY, TODAY

pytestmark = pytest.mark.django_db

RESPONSIBLE = "/api/v1/insurance/responsible-options/"
CASES = "/api/v1/insurance/renewal-cases/"
DASHBOARD = "/api/v1/insurance/renewals/dashboard/"


# --- Requirement 2: Business Transactions -> Insurance Client List ------------------------------


@pytest.fixture
def rm(make_member, ops_department):
    user = make_member(
        "rm.anil@example.com",
        held=(roles.EMPLOYEE,),
        department=ops_department,
        full_name="Anil RM",
    )
    return Employee.objects.get(user=user)


@pytest.fixture
def cfs_client(rm):
    client = Client.objects.create(
        client_code="C000777",
        name="Meera Joshi",
        mobile_raw="+91 99887 76655",
        mobile_normalized="9988776655",
        email="meera@example.com",
        assigned_rm=rm,
        onboarded_at=timezone.now(),
        created_by=rm.user,
    )
    return complete_kyc(client)


@pytest.fixture
def verifier(db):
    """A plain INS-department employee: verifies the INSURANCE bucket, has NO Insurance role."""
    return department_verifier("INS")


@pytest.fixture
def submit(cfs_client, rm):
    def _submit(category="LIFE_INS", ref="LIC-1", client=None, day=date(2026, 11, 2)):
        return BusinessTransaction.objects.create(
            client=client or cfs_client,
            rm=rm,
            submitted_by=rm.user,
            product_category=ProductCategory.objects.get(code=category),
            transaction_date=day,
            amount=24000,
            annualized_amount=24000,
            frequency="ANNUAL",
            external_ref=ref,
        )

    return _submit


@pytest.fixture
def reviewer(make_member):
    return make_member("work.reviewer@example.com")


def _decide(verifier, txn, decision="VERIFIED"):
    txn.refresh_from_db()
    return crm_services.decide_transaction(
        actor=verifier,
        txn_id=txn.pk,
        version=txn.version,
        decision=decision,
        evidence_ref="LOG-1" if decision == "VERIFIED" else "",
        note="Rejected: wrong amount" if decision == "REJECTED" else "",
    )


def test_a_reviewed_insurance_transaction_creates_the_insurance_client(
    submit, verifier, reviewer, rm, cfs_client
):
    txn = submit()
    assert not InsuranceClient.objects.exists()  # pending: nothing yet
    cfs_before = Client.objects.values().get(pk=cfs_client.pk)
    _decide(verifier, txn)
    assert not InsuranceClient.objects.exists()  # verified: work only
    link_through_work(txn)
    client = InsuranceClient.objects.get()
    assert (client.name, client.mobile, client.mobile_key, client.email) == (
        "Meera Joshi",
        "+91 99887 76655",
        "9988776655",
        "meera@example.com",
    )
    assert client.responsible_employee is None  # never guessed
    receipt = InsuranceBusinessReceipt.objects.get()
    assert receipt.client == client and receipt.source_transaction_id == txn.pk
    assert receipt.referring_rm == rm and receipt.received_on == date(2026, 11, 2)
    assert receipt.insurance_type.code == "LIFE"
    assert not InsurancePolicy.objects.exists()  # business received is not a policy
    events = list(InsuranceClientEvent.objects.filter(client=client).order_by("id"))
    assert [e.event_type for e in events] == [
        "CREATED",
        "BUSINESS_RECEIVED",
        "IDENTITY_LINK_VERIFIED",
    ]
    assert all(e.actor == reviewer for e in events)  # the reviewer, never the CRM verifier
    assert events[0].changes["source"]["crm_transaction_id"] == txn.pk
    # The CFS client is untouched; the CRM transaction is only changed by its own verification.
    assert Client.objects.values().get(pk=cfs_client.pk) == cfs_before
    txn.refresh_from_db()
    assert txn.status == "VERIFIED"


def test_pending_and_rejected_transactions_create_nothing(submit, verifier):
    submit(ref="LIC-PENDING")
    rejected = submit(ref="LIC-REJ")
    _decide(verifier, rejected, "REJECTED")
    assert not InsuranceClient.objects.exists()
    assert not InsuranceBusinessReceipt.objects.exists()
    assert not InsuranceWorkItem.objects.exists()


def test_non_insurance_transactions_create_nothing(submit, cfs_client):
    txn = submit("LUMPSUM_MF", ref="MF-1")
    _decide(department_verifier("OPS"), txn)
    assert not InsuranceClient.objects.exists()
    assert not InsuranceWorkItem.objects.exists()


def test_repeated_verification_retries_and_repeated_requests_never_duplicate(
    submit, verifier, reviewer, ins_client
):
    txn = submit()
    _decide(verifier, txn)
    with pytest.raises(ConflictError):  # verifying again: refused by the CRM state rule
        _decide(verifier, txn)
    receipt = link_through_work(txn)
    for _ in range(3):  # a retried / repeated hook
        work.on_transaction_verified(txn)
        assert link_through_work(txn).pk == receipt.pk
    assert InsuranceWorkItem.objects.count() == 1
    assert InsuranceClient.objects.count() == 1
    assert InsuranceBusinessReceipt.objects.filter(source_transaction=txn).count() == 1
    # The former manual route refuses CRM business altogether.
    again = ins_client.post(
        "/api/v1/insurance/business-receipts/",
        {"source_transaction": txn.pk, "client": receipt.client_id},
        format="json",
    )
    assert again.status_code == 400 and "source_transaction" in again.json()["fields"]
    # Database-level safeguard: a second receipt for the same transaction is impossible.
    with pytest.raises(IntegrityError), transaction.atomic():
        InsuranceBusinessReceipt.objects.create(
            client=receipt.client,
            referring_rm=receipt.referring_rm,
            received_on=TODAY,
            source_transaction=txn,
            created_by=verifier,
            updated_by=verifier,
        )


def test_more_business_of_the_same_client_reuses_the_earlier_decision(submit, verifier, reviewer):
    first = _decide(verifier, submit(ref="LIC-1"))
    link_through_work(first)
    second = _decide(verifier, submit("HEALTH_INS", ref="HI-2"))
    item = InsuranceWorkItem.objects.get(business_transaction=second)
    assert item.status == "VERIFIED"  # applied with no second identity verification
    client = InsuranceClient.objects.get()
    receipts = list(client.business_receipts.order_by("id"))
    assert len(receipts) == 2 and receipts[1].insurance_type is None  # no guessed type
    assert client.events.filter(event_type="BUSINESS_RECEIVED").count() == 2


def test_an_existing_record_with_the_same_mobile_and_name_is_not_linked_automatically(
    submit, verifier, make_client, reviewer, other_manager
):
    existing = make_client(name="MEERA  JOSHI", mobile="9988776655")
    txn = _decide(verifier, submit())
    assert list(InsuranceClient.objects.values_list("pk", flat=True)) == [existing["id"]]
    assert not InsuranceBusinessReceipt.objects.exists()
    item = InsuranceWorkItem.objects.get(business_transaction=txn)
    # its owner may not verify it: nobody has it until a manager gives another verifier access
    assert (item.assignee_id, item.attention) == (None, "ACCESS_REQUIRED")
    record = InsuranceClient.objects.get(pk=existing["id"])
    item = give_access(other_manager, item, record, reviewer)
    assert item.assignee_id == reviewer.employee.pk
    assert not InsuranceBusinessReceipt.objects.exists()  # access links nothing
    assert InsuranceWorkItem.objects.get(business_transaction=txn).status == "ASSIGNED"


def test_ambiguous_matches_are_never_merged(submit, verifier, make_client, reviewer, other_manager):
    first = make_client(name="Meera A", mobile="9988776655")
    second = make_client(name="Meera B", mobile="99887 76655", confirm_duplicate=True)
    txn = _decide(verifier, submit())
    item = InsuranceWorkItem.objects.get(business_transaction=txn)
    for existing in (first, second):  # their owner may not decide: another verifier is given both
        record = InsuranceClient.objects.get(pk=existing["id"])
        item = give_access(other_manager, item, record, reviewer)
    assert item.assignee_id == reviewer.employee.pk
    receipt = link_through_work(txn)  # that verifier creates a new one
    assert receipt.client_id not in (first["id"], second["id"])
    assert InsuranceClient.objects.count() == 3
    assert not InsuranceBusinessReceipt.objects.filter(
        client_id__in=[first["id"], second["id"]]
    ).exists()


def test_a_reversed_transaction_keeps_the_insurance_records(submit, verifier, reviewer):
    txn = _decide(verifier, submit())
    link_through_work(txn)
    txn.refresh_from_db()
    crm_services.reverse_transaction(
        actor=verifier, txn_id=txn.pk, version=txn.version, reason="Policy cancelled by insurer"
    )
    assert InsuranceClient.objects.count() == 1
    assert InsuranceBusinessReceipt.objects.filter(source_transaction=txn).count() == 1


def test_the_job_stores_work_for_earlier_verified_records_and_links_nothing(submit, verifier):
    txn = submit()
    BusinessTransaction.objects.filter(pk=txn.pk).update(  # verified with no hook
        status="VERIFIED", verified_by=verifier, verified_at=timezone.now(), evidence_ref="L"
    )
    submit(ref="LIC-PENDING")
    out = StringIO()
    call_command("link_verified_insurance_business", stdout=out)
    assert "Verified Insurance business records not linked: 1" in out.getvalue()
    with pytest.raises(CommandError):
        call_command("link_verified_insurance_business", "--apply", stdout=StringIO())
    assert not InsuranceWorkItem.objects.exists()
    work.sweep()
    work.sweep()
    assert InsuranceWorkItem.objects.get().business_transaction_id == txn.pk
    assert not InsuranceBusinessReceipt.objects.exists()
    assert not InsuranceClient.objects.exists()


# --- Requirement 3: company per policy ---------------------------------------------------------


def test_one_client_can_hold_policies_of_different_insurers(
    ins_client, make_client, make_policy, company, options, frozen_today
):
    other = ins_client.post(
        "/api/v1/insurance/companies/",
        {"name": "HDFC Life", "portal_name": "", "portal_url": ""},
        format="json",
    ).json()
    client = make_client()
    first = make_policy(client, policy_number="SH/1")
    second = make_policy(client, policy_number="HD/1", company=other["id"])  # same type
    assert first["company"]["name"] == "Star Health"
    assert second["company"]["name"] == "HDFC Life"
    assert second["insurance_type"]["id"] == first["insurance_type"]["id"]
    again = ins_client.get(f"{POLICIES}{first['id']}/").json()
    assert again["company"]["name"] == "Star Health"  # not overwritten by the second policy
    rows = {
        r["id"]: r["company"]["name"]
        for r in ins_client.get(POLICIES, {"client": client["id"]}).json()["results"]
    }
    assert rows == {first["id"]: "Star Health", second["id"]: "HDFC Life"}
    missing = ins_client.post(
        POLICIES,
        {
            "client": client["id"],
            "insurance_type": options["health"].pk,
            "policy_number": "X/1",
            "premium_amount": "1",
            "premium_frequency": "ANNUAL",
            # Dec 2026: a new recurring policy needs its contractual date
            "renewal_date": "2026-12-31",
            "start_date": "2026-01-01",
            "expiry_date": "2026-12-31",
        },
        format="json",
    )
    assert missing.status_code == 400 and "company" in missing.json()["fields"]


# --- Requirement 6: Insurance-department responsible employees ---------------------------------


def test_policies_and_options_accept_only_insurance_department_employees(
    ins_client,
    make_member,
    ops_department,
    make_client,
    make_policy,
    company,
    options,
    frozen_today,
):
    ins = Employee.objects.get(user=make_member("ins.two@example.com", full_name="Ina INS"))
    ops = Employee.objects.get(
        user=make_member(
            "ops.two@example.com",
            held=(roles.EMPLOYEE,),
            department=ops_department,
            full_name="Oscar OPS",
        )
    )
    names = [e["full_name"] for e in ins_client.get(RESPONSIBLE).json()]
    assert "Ina INS" in names and "Oscar OPS" not in names
    client = make_client()
    refused = ins_client.post(
        POLICIES,
        {
            "client": client["id"],
            "company": company["id"],
            "insurance_type": options["health"].pk,
            "policy_number": "REF/1",
            "premium_amount": "1",
            "premium_frequency": "ANNUAL",
            # Dec 2026: a new recurring policy needs its contractual date
            "renewal_date": "2026-12-31",
            "start_date": "2026-01-01",
            "expiry_date": "2026-12-31",
            "responsible_employee": ops.pk,
        },
        format="json",
    )
    assert refused.status_code == 400 and "responsible_employee" in refused.json()["fields"]
    ok = make_policy(client, policy_number="OK/1", responsible_employee=ins.pk)
    assert ok["responsible_employee"]["id"] == ins.pk
    moved = ins_client.patch(
        f"{POLICIES}{ok['id']}/",
        {"version": ok["version"], "responsible_employee": ops.pk},
        format="json",
    )
    assert moved.status_code == 400
    client_edit = ins_client.patch(
        f"{CLIENTS}{client['id']}/",
        {"version": client["version"], "responsible_employee": ops.pk},
        format="json",
    )
    assert client_edit.status_code == 400


def test_renewal_cases_can_only_be_reassigned_to_insurance_employees(
    make_member, ops_department, client_for, make_client, make_policy, frozen_today
):
    manager = make_member(
        "mgr@example.com", held=(roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER)
    )
    rita = Employee.objects.get(user=make_member("rita@example.com"))
    outsider = Employee.objects.get(
        user=make_member(  # Insurance access, but OPS department
            "ops.ins@example.com", department=ops_department, full_name="Opal OPS"
        )
    )
    policy = make_policy(
        make_client(),
        expiry_date=(TODAY + timedelta(days=20)).isoformat(),
        start_date=(TODAY - timedelta(days=345)).isoformat(),
        responsible_employee=rita.pk,
    )
    rs.run_renewal_schedule(timezone.now())
    case = RenewalCase.objects.get(policy_id=policy["id"])
    api = client_for(manager)
    assert outsider.pk not in [
        a["id"] for a in api.get("/api/v1/insurance/renewals/assignees/").json()
    ]
    refused = api.post(
        f"{CASES}{case.pk}/reassign/",
        {"version": case.version, "employee": outsider.pk, "reason": "Load"},
        format="json",
    )
    assert refused.status_code == 400
    case.refresh_from_db()
    assert case.assigned_to == rita  # existing assignment preserved


def test_non_insurance_users_cannot_reach_the_options_or_clients(make_member, client_for):
    plain = client_for(make_member("plain@example.com", held=(roles.EMPLOYEE,)))
    for url in (RESPONSIBLE, CLIENTS, POLICIES, CASES):
        assert plain.get(url).status_code == 403


# --- Requirement 7: a completed renewal is no longer Pending ------------------------------------


def test_a_completed_renewal_leaves_every_pending_view_and_keeps_its_history(
    ins_client, make_member, client_for, make_client, make_policy, frozen_today
):
    rita = Employee.objects.get(user=make_member("rita.r@example.com"))
    expiry = TODAY + timedelta(days=20)
    policy = make_policy(
        make_client(),
        start_date=(expiry - timedelta(days=364)).isoformat(),
        expiry_date=expiry.isoformat(),
        responsible_employee=rita.pk,
    )
    rs.run_renewal_schedule(timezone.now())
    case = RenewalCase.objects.get(policy_id=policy["id"])
    assert ins_client.get(f"{POLICIES}{policy['id']}/").json()["renewal_status"] == "PENDING"
    assert ins_client.get(POLICIES, {"renewal": "pending"}).json()["count"] == 1
    assert ins_client.get(DASHBOARD).json()["cards"]["open_cases"] == 1
    body = {
        "version": policy["version"],
        "premium_amount": "25,000",
        "premium_frequency": "ANNUAL",
        "policy_number": "SH/2027/0001",
        "start_date": (expiry + timedelta(days=1)).isoformat(),
        "expiry_date": (expiry + timedelta(days=365)).isoformat(),
    }
    # The assignee completes it (approved rule: assignee or Insurance Manager once assigned).
    renewed = client_for(rita.user).post(f"{POLICIES}{policy['id']}/renew/", body, format="json")
    assert renewed.status_code == 200, renewed.content
    assert renewed.json()["renewal_status"] == "RENEWED"
    assert ins_client.get(POLICIES, {"renewal": "pending"}).json()["count"] == 0
    assert ins_client.get(SUMMARY).json()["pending_count"] == 0
    dashboard = ins_client.get(DASHBOARD).json()
    assert dashboard["cards"]["open_cases"] == 0
    assert dashboard["cards"]["renewed_this_month"] == 1
    assert ins_client.get(CASES, {"status": "open"}).json()["count"] == 0
    assert ins_client.get(CASES, {"status": "RENEWED"}).json()["count"] == 1
    case.refresh_from_db()
    assert case.status == "RENEWED"  # kept, not deleted, with its full history
    assert list(case.events.values_list("event_type", flat=True))[-2:] == [
        "RENEWED",
        "TERM_CREATED",
    ]
    detail = ins_client.get(f"{CASES}{case.pk}/").json()
    assert (
        detail["status"] == "RENEWED" and detail["renewal_term"]["policy_number"] == "SH/2027/0001"
    )
