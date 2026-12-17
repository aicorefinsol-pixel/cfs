"""Source journey: read-only DM / Admin trace and funnel analytics. No ROI, RM excluded."""

import pytest

from apps.crm.tests.conftest import assign, assigned_lead, convert  # noqa: F401
from apps.leads.models import LeadOriginalSource

pytestmark = pytest.mark.django_db
P = "/api/v1/crm/pipeline/"


def test_dm_sees_the_journey_from_submission_to_interest_and_conversion(
    assigned_lead, client_for, rm_emp, dm, convert
):
    lead_id = assigned_lead()
    c = client_for(rm_emp.user)
    c.post(f"/api/v1/my-leads/{lead_id}/calls/", {"outcome": "CONNECTED_INTERESTED"}, format="json")
    c.post(P + "interested/", {"lead": lead_id}, format="json")
    assert convert(lead_id).status_code == 201
    r = client_for(dm).get(f"/api/v1/leads/{lead_id}/source-journey/")
    assert r.status_code == 200, r.content
    body = r.json()
    steps = [s["step"] for s in body["steps"]]
    for expected in ("SUBMITTED", "ASSIGNED", "FIRST_CALL", "INTERESTED", "CONVERTED"):
        assert expected in steps
    assert body["source"] == "META_ADS" and "not marketing ROI" in body["note"]
    assert "roi" not in str(body).lower().replace("not marketing roi", "")


def test_the_original_source_is_not_changed_by_viewing_or_by_the_pipeline(
    assigned_lead, client_for, rm_emp, dm
):
    lead_id = assigned_lead()
    before = LeadOriginalSource.objects.values().get(lead_id=lead_id)
    client_for(rm_emp.user).post(P + "interested/", {"lead": lead_id}, format="json")
    client_for(dm).get(f"/api/v1/leads/{lead_id}/source-journey/")
    assert LeadOriginalSource.objects.values().get(lead_id=lead_id) == before


def test_an_rm_gets_no_source_journey_or_analytics(assigned_lead, client_for, rm_emp):
    lead_id = assigned_lead()
    c = client_for(rm_emp.user)
    assert c.get(f"/api/v1/leads/{lead_id}/source-journey/").status_code == 403
    assert c.get("/api/v1/leads/source-analytics/").status_code == 403


def test_analytics_group_funnel_counts_by_every_dimension(assigned_lead, client_for, rm_emp, dm):
    lead_id = assigned_lead()
    client_for(rm_emp.user).post(P + "interested/", {"lead": lead_id}, format="json")
    c = client_for(dm)
    for dim in ("source", "campaign", "dm_employee", "rm", "product", "month"):
        r = c.get("/api/v1/leads/source-analytics/", {"dimension": dim})
        assert r.status_code == 200, (dim, r.content)
        assert r.json()["total_leads"] == 1
    src = c.get("/api/v1/leads/source-analytics/").json()["rows"]
    assert src[0]["key"] == "META_ADS" and src[0]["interested"] == 1 and src[0]["converted"] == 0
    assert c.get("/api/v1/leads/source-analytics/", {"dimension": "bogus"}).status_code == 400


# --- Dec 2026 step 4: source -> first verified business -----------------------------------------

from datetime import date  # noqa: E402
from decimal import Decimal  # noqa: E402


def _txn(
    client,
    bucket,
    amount,
    day,
    ref,
    *,
    status="VERIFIED",
    frequency="ONE_TIME",
    annualized=None,
    user=None,
):
    from apps.crm.models import BusinessTransaction, ProductCategory

    cat = ProductCategory.objects.filter(kpi_bucket=bucket).order_by("id").first()
    from django.utils import timezone

    user = user or client.assigned_rm.user
    extra = {}
    if status in ("VERIFIED", "REVERSED"):
        extra.update(verified_by=user, verified_at=timezone.now(), evidence_ref="RTA")
    if status == "REVERSED":
        extra.update(
            reversed_by=user, reversed_at=timezone.now(), reversal_reason="client cancelled"
        )
    return BusinessTransaction.objects.create(
        client=client,
        rm=client.assigned_rm,
        product_category=cat,
        transaction_date=day,
        amount=amount,
        frequency=frequency,
        annualized_amount=annualized or amount,
        external_ref=ref,
        status=status,
        submitted_by=user,
        **extra,
    )


def _converted(assigned_lead, convert):
    from apps.clients.models import Client

    lead_id = assigned_lead()
    assert convert(lead_id).status_code == 201
    return lead_id, Client.objects.get()


def _prospect_for(lead_id, client, rm, product="LOAN", **kw):
    from apps.leads.models import Lead
    from apps.org.models import Department
    from apps.sourcing.models import SourcedProspect

    fields = dict(
        product=product,
        name="P",
        name_key="p",
        mobile="9000000099",
        source_employee=rm,
        processing_department=Department.objects.get(code="RM"),
        processing_employee=rm,
        client_owner=rm,
        assigned_rm=rm,
        created_by=rm.user,
        workflow="RM_FIRST",
        status="COMPLETED",
        stage="VERIFIED",
        origin_lead=Lead.objects.get(pk=lead_id),
    )
    fields.update(kw)
    return SourcedProspect.objects.create(**fields)


def _evidence(prospect, day, ref, product, amount="250000", transaction=None, voided=False):
    from django.utils import timezone

    from apps.sourcing.models import SourcingEvidence

    return SourcingEvidence.objects.create(
        prospect=prospect,
        product=product,
        reference=ref,
        event_date=day,
        amount=amount,
        proof_ref="proof",
        submitted_by=prospect.created_by,
        auto_verified_at=timezone.now(),
        transaction=transaction,
        **({"voided_at": timezone.now(), "void_reason": "corrected"} if voided else {}),
    )


def test_first_verified_business_is_prominent_and_amounts_stay_per_product(
    assigned_lead, convert, client_for, dm
):
    lead_id, client = _converted(assigned_lead, convert)
    _txn(client, "LUMPSUM", "100000", date(2026, 12, 20), "LS-1")
    _txn(
        client, "SIP", "5000", date(2026, 12, 10), "SIP-1", frequency="MONTHLY", annualized="60000"
    )
    _txn(
        client, "SIP", "2000", date(2026, 12, 25), "SIP-2", frequency="MONTHLY", annualized="24000"
    )
    body = client_for(dm).get(f"/api/v1/leads/{lead_id}/source-journey/").json()
    first = body["first_verified_business"]
    assert (
        first["product"] == "SIP" and first["amount"] == "5000.00" and first["date"] == "2026-12-10"
    )
    assert first["basis"] == "monthly instalment" and first["route"] == "TRANSACTION"
    assert body["client_relationship_id"] == client.client_code and first["lead_id"] == lead_id
    totals = {
        (t["product"], t["basis"]): (t["events"], t["amount"])
        for t in body["verified_business"]["by_product"]
    }
    assert totals == {
        ("SIP", "monthly instalment"): (2, "7000.00"),
        ("LUMPSUM", "booked amount"): (1, "100000.00"),
    }
    assert len(body["verified_business"]["subsequent"]) == 2
    assert [s["step"] for s in body["steps"]].count("FIRST_VERIFIED_BUSINESS") == 1


def test_linked_evidence_and_its_transaction_are_one_business_and_reversals_are_not_business(
    assigned_lead, convert, client_for, dm, rm_emp
):
    lead_id, client = _converted(assigned_lead, convert)
    txn = _txn(client, "LUMPSUM", "100000", date(2026, 12, 12), "LS-9")
    _evidence(
        _prospect_for(lead_id, client, rm_emp, "LUMPSUM", crm_client=client),
        date(2026, 12, 12),
        "LS-9",
        "LUMPSUM",
        "100000",
        transaction=txn,
    )
    _txn(client, "SIP", "9000", date(2026, 12, 2), "SIP-R", frequency="MONTHLY", status="REVERSED")
    body = client_for(dm).get(f"/api/v1/leads/{lead_id}/source-journey/").json()
    assert body["verified_business"]["events"] == 1  # evidence + its transaction counted once
    assert body["verified_business"]["reversed_events"] == 1
    assert (
        body["first_verified_business"]["product"] == "LUMPSUM"
    )  # the reversed SIP is not first business


def test_loan_evidence_from_the_leads_request_is_business_and_voided_evidence_is_not(
    assigned_lead, convert, client_for, dm, rm_emp
):
    lead_id, client = _converted(assigned_lead, convert)
    loan = _prospect_for(lead_id, client, rm_emp, "LOAN", mobile="9000000088")
    _evidence(loan, date(2026, 12, 18), "LN-1", "LOAN", "2500000")
    gone = _prospect_for(
        lead_id, client, rm_emp, "INSURANCE", mobile="9000000077", name="Q", name_key="q"
    )
    _evidence(gone, date(2026, 12, 3), "POL-1", "INSURANCE", "18000", voided=True)
    body = client_for(dm).get(f"/api/v1/leads/{lead_id}/source-journey/").json()
    first = body["first_verified_business"]
    assert (
        first["product"] == "LOAN"
        and first["amount"] == "2500000.00"
        and first["route"] == "SOURCING_EVIDENCE"
    )
    assert (
        first["basis"] == "disbursed amount" and body["verified_business"]["reversed_events"] == 1
    )


def test_journey_shows_calls_goal_and_product_response_without_private_data(
    assigned_lead, client_for, rm_emp, dm
):
    lead_id = assigned_lead()
    c = client_for(rm_emp.user)
    for _ in range(2):
        c.post(
            f"/api/v1/my-leads/{lead_id}/calls/",
            {"outcome": "CONNECTED_INTERESTED", "notes": "PRIVATE-NOTE"},
            format="json",
        )
    opp = c.post(P + "interested/", {"lead": lead_id}, format="json").json()["id"]
    c.post(
        f"{P}{opp}/goal-planning/",
        {"goal_name": "Retirement", "target_amount": "20000000"},
        format="json",
    )
    prop = c.post(f"{P}{opp}/proposals/", {"product": "SIP"}, format="json").json()
    c.post(
        f"{P}proposals/{prop['id']}/response/",
        {"version": prop["version"], "response": "NOT_INTERESTED", "objection": "FD"},
        format="json",
    )
    body = client_for(dm).get(f"/api/v1/leads/{lead_id}/source-journey/").json()
    names = [s["step"] for s in body["steps"]]
    assert names.count("FIRST_CALL") == 1 and names.count("CALL") == 1
    for s in ("INTERESTED", "FINANCE_GOAL", "PROPOSED", "PRODUCT_RESPONSE"):
        assert s in names
    assert "PRIVATE-NOTE" not in str(body) and "document" not in str(body).lower()


def test_analytics_new_funnel_columns_product_basis_and_filters(
    assigned_lead, convert, client_for, dm, rm_emp
):
    lead_id, client = _converted(assigned_lead, convert)
    _txn(client, "SIP", "5000", date(2026, 12, 10), "SIP-A", frequency="MONTHLY")
    _txn(client, "LUMPSUM", "100000", date(2026, 12, 11), "LS-A")
    c = client_for(dm)
    body = c.get("/api/v1/leads/source-analytics/").json()
    row = body["rows"][0]
    assert row["key"] == "META_ADS" and row["leads"] == 1 and row["converted"] == 1
    assert (
        row["first_verified_business"] == 1 and row["first_business_date_earliest"] == "2026-12-10"
    )
    assert row["avg_days_lead_to_first_business"] is not None
    first = {(p["product"], p["basis"]): p["amount"] for p in row["first_business_by_product"]}
    assert first == {("SIP", "monthly instalment"): "5000.00"}  # first business only
    allv = {(p["product"], p["basis"]): p["amount"] for p in row["all_verified_by_product"]}
    assert allv == {
        ("SIP", "monthly instalment"): "5000.00",
        ("LUMPSUM", "booked amount"): "100000.00",
    }
    assert "total_amount" not in row  # never one number across product units
    # filters and pagination
    assert (
        c.get("/api/v1/leads/source-analytics/", {"source": "GOOGLE_ADS"}).json()["total_leads"]
        == 0
    )
    assert c.get("/api/v1/leads/source-analytics/", {"rm": rm_emp.pk}).json()["total_leads"] == 1
    assert (
        c.get("/api/v1/leads/source-analytics/", {"start": "2099-01-01"}).json()["total_leads"] == 0
    )
    assert c.get("/api/v1/leads/source-analytics/", {"start": "nope"}).status_code == 400
    assert (
        c.get("/api/v1/leads/source-analytics/", {"page_size": "1", "page": "2"}).json()["rows"]
        == []
    )
    assert Decimal("0") == Decimal("0")
