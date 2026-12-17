"""Complete interactive Business Sourcing workflow (Dec 2026): stages, calls, follow-ups, RM
selection, Not Interested, AUTOMATIC verification on valid evidence (no verifier), department-wise
client creation, KPI credit, reversal, audit. Every product is exercised end to end."""

from datetime import timedelta

import pytest
from django.db import DatabaseError, connection, transaction
from django.db.utils import IntegrityError
from django.utils import timezone

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.clients.models import Client
from apps.crm import services as crm
from apps.crm.models import BusinessTransaction
from apps.notifications.models import Notification
from apps.sourcing import reminders, stages
from apps.sourcing.models import (
    CreditState,
    LoanClient,
    SourcedProspect,
    SourcedProspectEvent,
    SourcingAssignment,
    SourcingContact,
    SourcingCredit,
    SourcingEvidence,
    SourcingFollowUp,
)
from apps.verification.tests.support import department_verifier

from .conftest import SUBMIT, finish_p4, issue_payload, quote_pdf
from .test_corrections import _txn
from .test_sourcing_flow import _company, _submit

pytestmark = pytest.mark.django_db

API = "/api/v1/sourcing/"
LOANS = "/api/v1/loan-clients/"
TODAY = lambda: timezone.localdate().isoformat()  # noqa: E731


# --- helpers ----------------------------------------------------------------------------------


def ws(api, pid):
    r = api.get(f"{SUBMIT}{pid}/workspace/")
    assert r.status_code == 200, r.content
    return r.json()


def act(api, pid, action, body=None, *, expect=200, versioned=True):
    body = dict(body or {})
    if versioned:
        body.setdefault("version", ws(api, pid)["version"])
    r = api.post(f"{SUBMIT}{pid}/{action}/", body, format="json")
    assert r.status_code == expect, (action, r.status_code, r.content)
    return r.json()


def later(hours=24):
    return (timezone.now() + timedelta(hours=hours)).isoformat()


def earlier(hours=1):
    return (timezone.now() - timedelta(hours=hours)).isoformat()


def move_to(api, pid, *codes):
    for code in codes:
        act(api, pid, "stage", {"stage": code})


@pytest.fixture
def people(member):
    return {
        "source": member("RM", name="Sonia Source"),
        "ops": member("OPS", name="Omkar Ops"),
        "ops2": member("OPS", name="Other Ops"),
        "rm": member("RM", held=(roles.EMPLOYEE, roles.RELATIONSHIP_MANAGER), name="Ravi RM"),
        "rm2": member("RM", held=(roles.EMPLOYEE, roles.RELATIONSHIP_MANAGER), name="Rhea RM"),
        "loan": member("LOAN", name="Lata Loan"),
        "loan2": member("LOAN", name="Lalit Loan"),
    }


def rm_first_request(api_for, who, product="SIP", *, rm_key="rm", extra=None, **payload):
    """The final SIP / Lumpsum journey up to the Operations request: the source creates the lead
    and selects the RM; the RM logs the first contact, proposes the product and records the
    client's interest; the system opens the Operations request. Returns (lead_id, request_id)."""
    row = _submit(
        api_for(who["source"]),
        {
            "product": product,
            "name": "Meera Kapoor",
            "mobile": "98290 11122",
            "estimated_value": "2500000",
            "assigned_rm": who[rm_key].employee.pk,
            **payload,
        },
    )
    lead = row["id"]
    rm_api = api_for(who[rm_key])
    act(
        rm_api,
        lead,
        "contacts",
        {"contacted_at": earlier(0.01), "outcome": "INTERESTED", "notes": "Spoke to the client"},
        expect=201,
        versioned=False,
    )
    r = rm_api.post(
        f"/api/v1/lead-management/{lead}/proposals/",
        {"version": ws(rm_api, lead)["version"], "product": product},
        format="json",
    )
    assert r.status_code == 200, r.content
    prop = r.json()["lead"]["proposals"][0]["id"]
    r = rm_api.post(
        f"/api/v1/lead-management/{lead}/proposals/{prop}/response/",
        {
            "version": ws(rm_api, lead)["version"],
            "response": "INTERESTED",
            "interest_level": "HIGH",
        },
        format="json",
    )
    assert r.status_code == 200, r.content
    request_id = r.json()["lead"]["requests"][0]["id"]
    return lead, request_id


def advance_request(api, rid):
    """Operations work on a request up to the shared purchase link: documents, onboarding, link."""
    r = api.post(
        f"{SUBMIT}{rid}/documents/",
        {"title": "KYC pack", "reference": "kyc-pack-1.pdf"},
        format="json",
    )
    assert r.status_code == 201, r.content
    for action, body in (
        ("kyc", {"status": "NO"}),
        ("documents-done", {}),
        ("onboard", {}),
        ("purchase-link", {"link_ref": "https://pay.example/abc", "channel": "WhatsApp"}),
    ):
        r = api.post(
            f"/api/v1/lead-management/{rid}/ops/{action}/",
            {"version": ws(api, rid)["version"], **body},
            format="json",
        )
        assert r.status_code == 200, (action, r.content)


def started(api_for, who, product, processor, **payload):
    """Loan / Insurance: the source submits; the processor claims (or the manager assigns).
    SIP / Lumpsum: the RM-first journey opens an Operations request, which Operations claims; the
    returned id is the REQUEST (it carries the evidence, credit and client)."""
    if product in ("SIP", "LUMPSUM"):
        _, req = rm_first_request(api_for, who, product, **payload)
        api = api_for(processor)
        claimed = api.post(
            f"{SUBMIT}{req}/assign/",
            {"version": ws(api, req)["version"], "claim": True},
            format="json",
        )
        assert claimed.status_code == 200, claimed.content
        advance_request(api, req)
        return req, api
    row = _submit(
        api_for(who["source"]),
        {
            "product": product,
            "name": "Meera Kapoor",
            "mobile": "98290 11122",
            "estimated_value": "2500000",
            **payload,
        },
    )
    api = api_for(processor)
    claimed = api.post(
        f"{SUBMIT}{row['id']}/assign/", {"version": row["version"], "claim": True}, format="json"
    )
    assert claimed.status_code == 200, claimed.content
    return row["id"], api


def sip_evidence(**kw):
    body = {
        "reference": "SIP-FOLIO-7781",
        "event_date": TODAY(),
        "instalment_amount": "25000",
        "category": "Axis Bluechip Fund",
        "proof_ref": "mandate-and-bank-credit.pdf",
    }
    body.update(kw)
    return body


def lump_evidence(**kw):
    body = {
        "reference": "LS-UTR-5521",
        "event_date": TODAY(),
        "amount": "400000",
        "category": "Flexi-cap mutual fund",
        "proof_ref": "contract-note.pdf",
    }
    body.update(kw)
    return body


def loan_evidence(**kw):
    body = {
        "reference": "HL/2026/00991",
        "event_date": TODAY(),
        "amount": "2500000",
        "category": "Home loan",
        "proof_ref": "disbursement-letter.pdf",
    }
    body.update(kw)
    return body


# --- stage model ------------------------------------------------------------------------------


@pytest.mark.parametrize("product", ["INSURANCE", "LOAN", "SIP", "LUMPSUM"])
def test_every_stage_transition_of_every_product_follows_the_rules(product):
    flow = stages.flow(product)
    manual = stages.manual_codes(product)
    assert flow[0][0] == "SUBMITTED" and flow[-1][0] == "VERIFIED"
    assert [c for c, _, k in flow if k == "system"][-2:] == ["EVIDENCE_SUBMITTED", "VERIFIED"]
    for current in [c for c, _, _ in flow] + ["NOT_INTERESTED"]:
        for target in [c for c, _, _ in flow] + ["NOT_INTERESTED"]:
            ok, backward = stages.can_move(product, current, target)
            if target not in manual or current in (
                "EVIDENCE_SUBMITTED",
                "VERIFIED",
                "NOT_INTERESTED",
            ):
                assert not ok, (
                    current,
                    target,
                )  # system stages and closed prospects never move by hand
            elif target == current:
                assert not ok
            elif target == "FOLLOW_UP" or current == "FOLLOW_UP":
                assert ok and not backward
            else:
                forward = stages.index(product, target) > stages.index(product, current)
                assert ok and backward == (not forward), (current, target)


def test_the_user_facing_flows_match_the_approved_labels():
    assert [lab for _, lab, _ in stages.flow("INSURANCE")] == [
        "Prospect Submitted",
        "Assigned",
        "Contact Pending",
        "Contacted",
        "Interested",
        "Follow-up Scheduled",
        "Documents Pending",
        "Documents Received",
        "Proposal Submitted",
        "Insurer Processing",
        "Policy Issued",
        "Evidence Submitted",
        "Verified / Completed",
    ]
    assert [lab for _, lab, _ in stages.flow("LOAN")][-5:] == [
        "Sanctioned",
        "Disbursement Pending",
        "Disbursed",
        "Evidence Submitted",
        "Verified / Completed",
    ]
    assert "RM Assigned" in [lab for _, lab, _ in stages.flow("SIP")]
    assert "Mandate Pending" in [lab for _, lab, _ in stages.flow("SIP")]
    assert "Funds Credited" in [lab for _, lab, _ in stages.flow("LUMPSUM")]


# --- SIP end to end ---------------------------------------------------------------------------


def test_sip_end_to_end_with_drag_and_drop_rm_automatic_verification_and_credit(people, client_for):
    p = people
    pid, ops = started(client_for, p, "SIP", p["ops"])
    detail = ws(ops, pid)
    assert (
        detail["info"]["stage"] == "AWAITING_PURCHASE"
        and detail["info"]["processing_employee"]["full_name"] == "Omkar Ops"
    )
    assert detail["assignments"][0]["employee"]["full_name"] == "Omkar Ops"

    # calls and follow-ups
    r = ops.post(
        f"{SUBMIT}{pid}/contacts/",
        {
            "contacted_at": earlier(),
            "mode": "CALL",
            "outcome": "INTERESTED",
            "notes": "Wants Rs 25,000 monthly",
            "next_followup_at": later(48),
        },
        format="json",
    )
    assert r.status_code == 201, r.content
    assert ws(ops, pid)["info"]["status"] == "IN_PROGRESS"
    assert len([f for f in ws(ops, pid)["followups"] if f["status"] == "PENDING"]) == 1
    # the RM chosen on the lead is already the request's client owner (no Operations selection step)
    assert detail["info"]["client_owner"]["full_name"] == "Ravi RM"

    # the final client owner can still be changed, with history; the request's own stage is
    # untouched
    after = act(
        ops, pid, "client-owner", {"rm": p["rm2"].employee.pk, "reason": "Rhea covers Jaipur"}
    )
    assert (
        after["client_owner"]["full_name"] == "Rhea RM"
        and after["stage_code"] == "AWAITING_PURCHASE"
    )
    act(ops, pid, "client-owner", {"rm": p["rm"].employee.pk, "reason": "Back to Ravi"})
    owners = [a for a in ws(ops, pid)["assignments"] if a["kind"] == "CLIENT_OWNER"]
    assert [o["employee"]["full_name"] for o in owners] == ["Rhea RM", "Ravi RM"]

    done = act(ops, pid, "evidence", sip_evidence(), versioned=False)
    assert (
        done["status"] == "COMPLETED"
        and done["stage"] == "VERIFIED"
        and not done["already_completed"]
    )
    assert done["client"]["type"] == "crm" and done["credit"]["amount"] == "25000.00"

    # the client is in the SELECTED RM's list, owned by that RM; the RM is not credited
    client = Client.objects.get(client_code=done["client"]["code"])
    assert client.assigned_rm_id == p["rm"].employee.pk and client.mobile_normalized == "9829011122"
    credit = SourcingCredit.objects.get()
    assert credit.source_employee_id == p["source"].employee.pk and credit.product == "SIP"
    assert not SourcingCredit.objects.filter(source_employee=p["rm"].employee).exists()
    assert not SourcingCredit.objects.filter(source_employee=p["ops"].employee).exists()

    # auto verification is on record; there is no pending-verification state anywhere
    kinds = list(
        SourcedProspectEvent.objects.filter(prospect_id=pid).values_list("kind", flat=True)
    )
    for k in (
        "SUBMITTED",
        "ASSIGNED",
        "CONTACT",
        "FOLLOWUP",
        "STAGE_CHANGE",
        "OWNER",
        "EVIDENCE",
        "CLIENT",
        "COMPLETED",
        "CREDITED",
        "AUTO_VERIFIED",
    ):
        assert k in kinds, k
    assert not any(
        "PENDING_VERIFICATION" in s
        for s in (c[0] for c in SourcedProspect._meta.get_field("status").choices)
    )

    # the source employee follows everything but changes nothing
    src = ws(client_for(p["source"]), pid)
    assert (
        src["info"]["status"] == "COMPLETED"
        and src["info"]["source_employee"]["full_name"] == "Sonia Source"
    )
    assert (
        not any(v for k, v in src["abilities"].items() if k != "read_only")
        and src["abilities"]["read_only"]
    )
    assert len(src["contacts"]) == 1 and src["evidence"][0]["reference"] == "SIP-FOLIO-7781"
    assert (
        src["lead"]["parent"]["lead_no"].startswith("LD-")
        and src["lead"]["workflow"] == "OPS_REQUEST"
    )
    timeline = client_for(p["source"]).get(f"{SUBMIT}{pid}/events/").json()
    assert "AUTO_VERIFIED" in [t["kind"] for t in timeline]

    # a retry of the same evidence changes nothing (idempotent): no second credit, no second client
    again = ops.post(f"{SUBMIT}{pid}/evidence/", sip_evidence(), format="json")
    assert again.status_code == 200 and again.json()["already_completed"] is True
    assert SourcingCredit.objects.count() == 1 and Client.objects.count() == 1
    assert SourcingEvidence.objects.count() == 1
    other = ops.post(
        f"{SUBMIT}{pid}/evidence/", sip_evidence(reference="DIFFERENT-1"), format="json"
    )
    assert other.status_code == 409 and SourcingCredit.objects.count() == 1
    assert AuditLog.objects.filter(action="sourcing.auto_verified").count() == 1


def test_sip_links_an_existing_client_of_the_selected_rm_without_a_duplicate(people, client_for):
    p = people
    existing = Client.objects.create(
        client_code="CFS-00777",
        name="Meera Kapoor",
        mobile_raw="9829011122",
        mobile_normalized="9829011122",
        assigned_rm=p["rm"].employee,
        onboarded_at=timezone.now(),
        created_by=p["rm"],
    )
    pid, ops = started(client_for, p, "SIP", p["ops"])
    done = act(ops, pid, "evidence", sip_evidence(), versioned=False)
    assert done["client"]["linked"] is True and done["client"]["code"] == "CFS-00777"
    assert (
        Client.objects.count() == 1
        and existing.events.filter(action="client.business_linked").exists()
    )


def test_a_mobile_owned_by_another_rm_is_refused_not_silently_reassigned(people, client_for):
    p = people
    Client.objects.create(
        client_code="CFS-00888",
        name="Meera Kapoor",
        mobile_raw="9829011122",
        mobile_normalized="9829011122",
        assigned_rm=p["rm2"].employee,
        onboarded_at=timezone.now(),
        created_by=p["rm2"],
    )
    _, rid = rm_first_request(client_for, p)
    ops = client_for(p["ops"])
    assert (
        ops.post(
            f"{SUBMIT}{rid}/assign/",
            {"version": ws(ops, rid)["version"], "claim": True},
            format="json",
        ).status_code
        == 200
    )
    assert (
        ops.post(
            f"{SUBMIT}{rid}/documents/", {"title": "KYC", "reference": "k.pdf"}, format="json"
        ).status_code
        == 201
    )
    assert (
        ops.post(
            f"/api/v1/lead-management/{rid}/ops/kyc/",
            {"version": ws(ops, rid)["version"], "status": "NO"},
            format="json",
        ).status_code
        == 200
    )
    r = ops.post(
        f"/api/v1/lead-management/{rid}/ops/documents-done/",
        {"version": ws(ops, rid)["version"]},
        format="json",
    )
    assert r.status_code == 200, r.content
    r = ops.post(
        f"/api/v1/lead-management/{rid}/ops/onboard/",
        {"version": ws(ops, rid)["version"]},
        format="json",
    )
    assert (
        r.status_code == 409 and "CFS-00888" in r.json()["message"]
    )  # never silently moved to Ravi
    # and the purchase cannot be recorded around it: the link was never shared
    assert ops.post(f"{SUBMIT}{rid}/evidence/", sip_evidence(), format="json").status_code == 409
    assert Client.objects.get().assigned_rm_id == p["rm2"].employee.pk
    assert not SourcingCredit.objects.exists() and not SourcingEvidence.objects.exists()


# --- Lumpsum end to end -----------------------------------------------------------------------


def test_lumpsum_end_to_end(people, client_for):
    p = people
    pid, ops = started(client_for, p, "LUMPSUM", p["ops"], estimated_value="400000")
    act(ops, pid, "client-owner", {"rm": p["rm2"].employee.pk, "reason": "Rhea covers this client"})
    done = act(ops, pid, "evidence", lump_evidence(), versioned=False)
    assert done["status"] == "COMPLETED" and done["credit"]["amount"] == "400000.00"
    assert Client.objects.get().assigned_rm_id == p["rm2"].employee.pk
    credit = SourcingCredit.objects.get()
    assert credit.product == "LUMPSUM" and credit.source_employee_id == p["source"].employee.pk
    # category (fund house / PMS / AIF category) is mandatory
    pid2, ops2 = started(
        client_for, p, "LUMPSUM", p["ops"], name="Other Person", mobile="97110 22233"
    )
    r = ops2.post(
        f"{SUBMIT}{pid2}/evidence/", lump_evidence(category="", reference="LS-2"), format="json"
    )
    assert r.status_code == 400 and "category" in r.json()["fields"]


# --- Loan end to end + Loan Client List -------------------------------------------------------


def test_loan_end_to_end_creates_a_loan_client_owned_by_the_processor(people, client_for, member):
    p = people
    pid, api = started(client_for, p, "LOAN", p["loan"])
    api.post(
        f"{SUBMIT}{pid}/documents/",
        {"title": "PAN + salary slips", "reference": "drive://docs/123"},
        format="json",
    )
    assert (
        api.post(
            f"{SUBMIT}{pid}/contacts/",
            {"contacted_at": earlier(), "outcome": "CONNECTED", "notes": "Docs requested"},
            format="json",
        ).status_code
        == 201
    )
    move_to(api, pid, "CONTACTED", "INTERESTED", "DOCS_PENDING")
    finish_p4(
        api, pid
    )  # P4.6 lifts the gate in front of the existing P6 stages (-> Documents Received)
    move_to(
        api,
        pid,
        "APPLICATION_SUBMITTED",
        "PROCESSING",
        "SANCTIONED",
        "DISBURSEMENT_PENDING",
        "DISBURSED",
    )
    done = act(api, pid, "evidence", loan_evidence(), versioned=False)
    assert done["status"] == "COMPLETED" and done["client"]["type"] == "loan"

    lc = LoanClient.objects.get()
    assert lc.owner_id == p["loan"].employee.pk and lc.source_employee_id == p["source"].employee.pk
    assert (
        lc.mobile == "9829011122" and lc.client_code == f"LN-{lc.pk:05d}" and lc.prospect_id == pid
    )
    credit = SourcingCredit.objects.get()
    assert credit.source_employee_id == p["source"].employee.pk and credit.product == "LOAN"
    assert credit.amount == 2500000

    # Loan Client List: owner sees it, a colleague does not, a non-Loan employee is refused
    listing = api.get(LOANS).json()["results"]
    assert [r["client_code"] for r in listing] == [lc.client_code]
    assert (
        listing[0]["owner"]["full_name"] == "Lata Loan"
        and listing[0]["source_employee"]["full_name"] == "Sonia Source"
    )
    assert listing[0]["loan_count"] == 1 and listing[0]["last_reference"] == "HL/2026/00991"
    assert client_for(p["loan2"]).get(LOANS).json()["results"] == []
    assert client_for(p["loan2"]).get(f"{LOANS}{lc.pk}/").status_code == 404
    assert client_for(p["source"]).get(LOANS).status_code == 403
    detail = api.get(f"{LOANS}{lc.pk}/").json()
    assert (
        detail["loans"][0]["amount"] == "2500000.00"
        and detail["loans"][0]["loan_type"] == "Home loan"
    )
    assert (
        detail["loans"][0]["proof_ref"] == "disbursement-letter.pdf"
        and detail["loans"][0]["prospect"] == pid
    )
    assert detail["history"][0]["action"] == "created"
    # search, filter, status management with history
    assert api.get(f"{LOANS}?search=HL/2026").json()["count"] == 1
    assert api.get(f"{LOANS}?search=9829011122").json()["count"] == 1
    assert api.get(f"{LOANS}?search=nobody").json()["count"] == 0
    assert api.get(f"{LOANS}?status=CLOSED").json()["count"] == 0
    no_reason = api.post(
        f"{LOANS}{lc.pk}/status/", {"version": lc.version, "status": "CLOSED"}, format="json"
    )
    assert no_reason.status_code == 400
    ok = api.post(
        f"{LOANS}{lc.pk}/status/",
        {"version": lc.version, "status": "CLOSED", "reason": "Loan repaid"},
        format="json",
    )
    assert ok.status_code == 200 and ok.json()["client"]["status"] == "CLOSED"
    stale = api.post(
        f"{LOANS}{lc.pk}/status/", {"version": lc.version, "status": "ACTIVE"}, format="json"
    )
    assert stale.status_code == 409
    assert (
        api.post(
            f"{LOANS}{lc.pk}/note/", {"note": "Called for feedback"}, format="json"
        ).status_code
        == 200
    )
    actions = [h["action"] for h in api.get(f"{LOANS}{lc.pk}/").json()["history"]]
    assert actions == ["created", "status_changed", "note"]
    # only a manager / Admin changes the owner
    lc.refresh_from_db()
    deny = api.post(
        f"{LOANS}{lc.pk}/owner/",
        {"version": lc.version, "employee": p["loan2"].employee.pk},
        format="json",
    )
    assert deny.status_code == 403


def test_a_repeat_loan_customer_is_linked_not_duplicated_and_a_manager_sees_all(
    people, client_for, admin_user
):
    p = people
    pid, api = started(client_for, p, "LOAN", p["loan"])
    move_to(api, pid, "CONTACTED")
    finish_p4(api, pid)
    move_to(api, pid, "DISBURSED")
    act(api, pid, "evidence", loan_evidence(), versioned=False)
    pid2, api2 = started(
        client_for, p, "LOAN", p["loan2"]
    )  # same person, second loan, other processor
    move_to(api2, pid2, "CONTACTED")
    finish_p4(api2, pid2)
    move_to(api2, pid2, "DISBURSED")
    done = act(
        api2,
        pid2,
        "evidence",
        loan_evidence(reference="LAP/2026/10", amount="3000000", category="Loan against property"),
        versioned=False,
    )
    assert done["client"]["linked"] is True and LoanClient.objects.count() == 1
    lc = LoanClient.objects.get()
    assert lc.owner_id == p["loan"].employee.pk  # the existing relationship is preserved
    detail = client_for(admin_user).get(f"{LOANS}{lc.pk}/").json()
    assert len(detail["loans"]) == 2 and detail["client"]["loan_count"] == 2
    assert float(detail["client"]["total_disbursed"]) == 5500000.0
    assert SourcingCredit.objects.count() == 2
    # Admin reassigns the owner; history keeps it
    r = client_for(admin_user).post(
        f"{LOANS}{lc.pk}/owner/",
        {"version": lc.version, "employee": p["loan2"].employee.pk, "reason": "Workload"},
        format="json",
    )
    assert r.status_code == 200 and r.json()["client"]["owner"]["full_name"] == "Lalit Loan"
    assert "owner_changed" in [h["action"] for h in r.json()["history"]]


def test_loan_list_never_shows_unverified_prospects(people, client_for):
    p = people
    pid, api = started(client_for, p, "LOAN", p["loan"])
    move_to(api, pid, "CONTACTED")
    finish_p4(api, pid)
    move_to(api, pid, "DISBURSED")
    assert api.get(LOANS).json()["results"] == [] and not LoanClient.objects.exists()
    bad = api.post(f"{SUBMIT}{pid}/evidence/", loan_evidence(proof_ref=""), format="json")
    assert bad.status_code == 400 and not LoanClient.objects.exists()


# --- Insurance end to end ---------------------------------------------------------------------


def _insurance_started(client_for, member, people, ins_type):
    manager = member(
        "INS", held=(roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER), name="Maya Manager"
    )
    proc = member("INS", held=(roles.EMPLOYEE, roles.INSURANCE), name="Ishaan Processor")
    row = _submit(
        client_for(people["source"]),
        {
            "product": "INSURANCE",
            "name": "Meera Kapoor",
            "mobile": "98290 11122",
            "estimated_value": "42000",
            "insurance_type": ins_type.pk,
        },
    )
    r = client_for(manager).post(
        f"{SUBMIT}{row['id']}/assign/",
        {"version": row["version"], "employee": proc.employee.pk, "reason": "Term specialist"},
        format="json",
    )
    assert r.status_code == 200, r.content
    return row["id"], client_for(proc), client_for(manager), manager


def test_insurance_end_to_end_reuses_the_conversion_and_policy_services(
    people, client_for, member, ins_type
):
    pid, api, mgr_api, _ = _insurance_started(client_for, member, people, ins_type)
    company = _company(mgr_api)
    assert ws(api, pid)["assignments"][0]["reason"] == "Term specialist"
    api.post(
        f"{SUBMIT}{pid}/contacts/",
        {"contacted_at": earlier(), "outcome": "INTERESTED", "notes": "Wants term cover"},
        format="json",
    )
    quote = api.post(
        f"/api/v1/lead-management/{pid}/quotations/",
        {
            "version": ws(api, pid)["version"],
            "insurer": "HDFC Life",
            "premium": "42000",
            "file": quote_pdf(),
        },
        format="multipart",
    )
    assert quote.status_code == 200, quote.content
    from apps.insurance.models import Prospect  # the Insurance prospect status followed the stages

    assert Prospect.objects.get().status == "QUOTED"
    qid = quote.json()["lead"]["quotations"][0]["id"]
    # the policy cannot be converted before the payment is confirmed
    full = {
        k: v
        for k, v in issue_payload(company).items()
        if k in ("confirm_policy_issued", "client", "policy")
    }
    full["policy"]["evidence_ref"] = "policy-copy-TL-2026-0042.pdf"
    early = api.post(f"{SUBMIT}{pid}/evidence/", full, format="json")
    assert early.status_code == 400 and "payment" in early.json()["fields"]
    for url, body in (
        ("quotation-decision", {"quotation": qid, "decision": "ACCEPTED"}),
        ("payment-link", {"link_ref": "https://pay.example/ins1", "channel": "WhatsApp"}),
        ("payment", {"status": "PAID", "payment_ref": "UTR-998877", "amount": "42000"}),
    ):
        r = api.post(
            f"/api/v1/lead-management/{pid}/{url}/",
            {"version": ws(api, pid)["version"], **body},
            format="json",
        )
        assert r.status_code == 200, (url, r.content)

    payload = {
        k: v
        for k, v in issue_payload(company).items()
        if k in ("confirm_policy_issued", "client", "policy")
    }
    missing = api.post(f"{SUBMIT}{pid}/evidence/", payload, format="json")
    assert missing.status_code == 400 and "policy.evidence_ref" in missing.json()["fields"]
    from apps.insurance.models import InsuranceClient

    assert not InsuranceClient.objects.exists() and not SourcingCredit.objects.exists()

    payload["policy"]["evidence_ref"] = "policy-copy-TL-2026-0042.pdf"
    done = act(api, pid, "evidence", payload, versioned=False)
    assert (
        done["status"] == "COMPLETED"
        and done["stage"] == "VERIFIED"
        and done["client"]["type"] == "insurance"
    )
    assert InsuranceClient.objects.count() == 1
    from apps.insurance.models import InsurancePolicy, ProspectConversion

    conv = ProspectConversion.objects.get()
    assert (
        conv.source_employee_id == people["source"].employee.pk
        and conv.processing_employee.full_name == "Ishaan Processor"
    )
    assert (
        conv.client.responsible_employee.full_name == "Ishaan Processor"
        and InsurancePolicy.objects.count() == 1
    )
    credit = SourcingCredit.objects.get()
    assert credit.source_employee_id == people["source"].employee.pk and credit.amount == 42000
    ev = SourcingEvidence.objects.get()
    assert ev.reference == "TL/2026/0042" and ev.proof_ref == "policy-copy-TL-2026-0042.pdf"
    # retry: nothing new
    again = api.post(f"{SUBMIT}{pid}/evidence/", payload, format="json")
    assert again.status_code == 200 and again.json()["already_completed"] is True
    assert (
        InsuranceClient.objects.count() == 1
        and InsurancePolicy.objects.count() == 1
        and SourcingCredit.objects.count() == 1
    )


# --- Not Interested, failed, cancelled, reopen ------------------------------------------------


def test_not_interested_closes_with_no_credit_no_client_and_keeps_history(
    people, client_for, admin_user
):
    p = people
    pid, ops = started(client_for, p, "SIP", p["ops"])
    ops.post(
        f"{SUBMIT}{pid}/contacts/",
        {
            "contacted_at": earlier(),
            "outcome": "CALLBACK",
            "notes": "Call later",
            "next_followup_at": later(),
        },
        format="json",
    )
    assert act(ops, pid, "not-interested", {"reason": ""}, expect=400)
    closed = act(ops, pid, "not-interested", {"reason": "Not looking to invest now"})
    assert closed["status"] == "NOT_INTERESTED" and closed["stage_code"] == "NOT_INTERESTED"
    assert not SourcingCredit.objects.exists() and not Client.objects.exists()
    w = ws(ops, pid)
    assert (
        w["info"]["close_reason"] == "Not looking to invest now"
        and w["contacts"]
        and w["followups"][0]["status"] == "CANCELLED"
    )
    ev = SourcedProspectEvent.objects.get(prospect_id=pid, kind="NOT_INTERESTED")
    assert ev.actor_id == p["ops"].pk and ev.created_at and ev.note == "Not looking to invest now"
    # a closed prospect accepts no evidence and no stage move
    assert ops.post(f"{SUBMIT}{pid}/evidence/", sip_evidence(), format="json").status_code == 409
    assert (
        ops.post(
            f"{SUBMIT}{pid}/stage/", {"version": w["version"], "stage": "CONTACTED"}, format="json"
        ).status_code
        == 409
    )
    # reopen: Admin / manager only, same row, no duplicate prospect
    assert (
        ops.post(
            f"{SUBMIT}{pid}/reopen/", {"version": w["version"], "reason": "x"}, format="json"
        ).status_code
        == 403
    )
    r = act(client_for(admin_user), pid, "reopen", {"reason": "Client called back"})
    assert (
        r["status"] == "ASSIGNED" and SourcedProspect.objects.count() == 2
    )  # the RM lead + its one request


def test_failed_and_cancelled_need_a_reason_keep_the_work_and_give_no_credit(people, client_for):
    p = people
    pid, ops = started(client_for, p, "LOAN", p["loan"])
    api = ops
    api.post(
        f"{SUBMIT}{pid}/contacts/",
        {"contacted_at": earlier(), "outcome": "CONNECTED", "notes": "Docs awaited"},
        format="json",
    )
    v = ws(api, pid)["version"]
    assert (
        api.post(
            f"{SUBMIT}{pid}/status/", {"version": v, "status": "FAILED", "note": ""}, format="json"
        ).status_code
        == 400
    )
    r = api.post(
        f"{SUBMIT}{pid}/status/",
        {"version": v, "status": "FAILED", "note": "Bank declined"},
        format="json",
    )
    assert r.status_code == 200 and r.json()["status"] == "FAILED"
    assert (
        SourcingContact.objects.count() == 1
        and not SourcingCredit.objects.exists()
        and not LoanClient.objects.exists()
    )


# --- negatives: evidence validation, wrong / duplicate evidence -------------------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("reference", ""),
        ("reference", "!!"),
        ("event_date", None),
        ("instalment_amount", "0"),
        ("instalment_amount", "abc"),
        ("proof_ref", ""),
    ],
)
def test_missing_or_invalid_sip_evidence_never_completes(people, client_for, field, value):
    p = people
    pid, ops = started(client_for, p, "SIP", p["ops"])
    r = ops.post(f"{SUBMIT}{pid}/evidence/", sip_evidence(**{field: value}), format="json")
    assert r.status_code == 400, r.content
    assert (
        not SourcingCredit.objects.exists()
        and not Client.objects.exists()
        and not SourcingEvidence.objects.exists()
    )
    assert ws(ops, pid)["info"]["status"] != "COMPLETED"
    # the employee corrects and resubmits
    assert ops.post(f"{SUBMIT}{pid}/evidence/", sip_evidence(), format="json").status_code == 200


def test_evidence_dated_in_the_future_or_before_submission_is_refused(people, client_for):
    p = people
    pid, api = started(client_for, p, "LOAN", p["loan"])
    future = (timezone.localdate() + timedelta(days=2)).isoformat()
    past = (timezone.localdate() - timedelta(days=3)).isoformat()
    for when in (future, past):
        r = api.post(f"{SUBMIT}{pid}/evidence/", loan_evidence(event_date=when), format="json")
        assert r.status_code == 400 and "event_date" in r.json()["fields"]
    assert not SourcingCredit.objects.exists()


def test_the_same_reference_cannot_complete_two_prospects_or_double_credit(people, client_for):
    p = people
    pid, ops = started(client_for, p, "LUMPSUM", p["ops"])
    assert ops.post(f"{SUBMIT}{pid}/evidence/", lump_evidence(), format="json").status_code == 200
    pid2, ops2 = started(
        client_for, p, "LUMPSUM", p["ops"], name="Another Person", mobile="97110 22233"
    )
    r = ops2.post(
        f"{SUBMIT}{pid2}/evidence/", lump_evidence(reference="ls-utr-5521"), format="json"
    )
    assert r.status_code == 400 and "reference" in r.json()["fields"]
    assert SourcingCredit.objects.count() == 1 and Client.objects.count() == 1
    with (
        pytest.raises(IntegrityError),
        transaction.atomic(),
        connection.cursor() as cur,
    ):  # the database refuses it too
        cur.execute(
            "INSERT INTO sourcing_credit (prospect_id, product, "
            "source_employee_id, quarter_start, amount, "
            "completion_ref, evidence_ref, state, credited_at, "
            "reversal_reason) SELECT %s, product, "
            "source_employee_id, quarter_start, amount, "
            "completion_ref, '', 'CREDITED', now(), '' FROM sourcing_credit",
            [pid2],
        )


def _verified_txn(people, member, client_for, category, ref, **kw):
    txn = _txn(people["rm"], category, ref, when=timezone.localdate(), **kw)
    verifier = department_verifier("OPS")
    crm.decide_transaction(
        actor=verifier, txn_id=txn.pk, version=txn.version, decision="VERIFIED", evidence_ref="E"
    )
    txn.refresh_from_db()
    return txn


def test_a_verified_matching_crm_transaction_is_linked_without_a_duplicate_transaction(
    people, client_for, member
):
    p = people
    txn = _verified_txn(p, member, client_for, "SIP", "SIP-FOLIO-7781", amount=25000, annual=300000)
    pid, ops = started(client_for, p, "SIP", p["ops"])
    # txn's client belongs to the executing RM (Ravi == selected): linked, not duplicated
    before = BusinessTransaction.objects.count()
    done = act(ops, pid, "evidence", sip_evidence(crm_transaction=txn.pk), versioned=False)
    assert done["client"]["linked"] is True and BusinessTransaction.objects.count() == before
    assert SourcedProspect.objects.get(pk=pid).transaction_id == txn.pk
    # reversing the CRM transaction reverses the credit through the existing hook
    txn.refresh_from_db()
    crm.reverse_transaction(
        actor=department_verifier("OPS"),
        txn_id=txn.pk,
        version=txn.version,
        reason="Mandate bounced",
    )
    assert SourcingCredit.objects.get().state == CreditState.REVERSED
    assert SourcingEvidence.objects.get().voided_at is not None


@pytest.mark.parametrize(
    "case", ["unverified", "wrong_product", "wrong_amount", "wrong_reference", "other_person"]
)
def test_a_wrong_crm_transaction_never_completes(people, client_for, member, case):
    p = people
    category, ref, amount = "SIP", "SIP-FOLIO-7781", 25000
    if case == "wrong_product":
        category = "LUMPSUM_MF"
    if case == "wrong_amount":
        amount = 20000
    if case == "wrong_reference":
        ref = "SOMETHING-ELSE"
    txn = _txn(p["rm"], category, ref, amount=amount, annual=amount * 12, when=timezone.localdate())
    if case != "unverified":
        verifier = department_verifier("OPS")
        crm.decide_transaction(
            actor=verifier,
            txn_id=txn.pk,
            version=txn.version,
            decision="VERIFIED",
            evidence_ref="E",
        )
    if case == "other_person":
        Client.objects.filter(pk=txn.client_id).update(
            mobile_normalized="9000000001", mobile_override=True
        )
    pid, ops = started(client_for, p, "SIP", p["ops"])
    r = ops.post(f"{SUBMIT}{pid}/evidence/", sip_evidence(crm_transaction=txn.pk), format="json")
    assert r.status_code == 400 and "crm_transaction" in r.json()["fields"], r.content
    assert not SourcingCredit.objects.exists() and not SourcingEvidence.objects.exists()
    assert ws(ops, pid)["info"]["status"] != "COMPLETED"


# --- negatives: authority and attribution -----------------------------------------------------


def test_only_the_assigned_processor_can_work_a_prospect(people, client_for):
    p = people
    pid, ops = started(client_for, p, "SIP", p["ops"])
    version = ws(ops, pid)["version"]
    stranger = client_for(
        p["ops2"]
    )  # same department, not the assignee: sees only its queue -> 404 / 403
    for method, path, body in [
        ("post", f"{SUBMIT}{pid}/stage/", {"version": version, "stage": "CONTACTED"}),
        ("post", f"{SUBMIT}{pid}/client-owner/", {"version": version, "rm": p["rm"].employee.pk}),
        ("post", f"{SUBMIT}{pid}/evidence/", sip_evidence()),
        ("post", f"{SUBMIT}{pid}/assign/", {"version": version, "employee": p["ops2"].employee.pk}),
        ("post", f"{SUBMIT}{pid}/not-interested/", {"version": version, "reason": "x"}),
        (
            "post",
            f"{SUBMIT}{pid}/contacts/",
            {"contacted_at": earlier(), "outcome": "CONNECTED", "notes": "x"},
        ),
    ]:
        r = getattr(stranger, method)(path, body, format="json")
        assert r.status_code in (403, 404), (path, r.status_code)
    # the SOURCE is read-only: no stage, RM, evidence, calls, follow-ups, reassignment or reopening
    src = client_for(p["source"])
    for path, body in [
        (f"{SUBMIT}{pid}/stage/", {"version": version, "stage": "CONTACTED"}),
        (f"{SUBMIT}{pid}/client-owner/", {"version": version, "rm": p["rm"].employee.pk}),
        (f"{SUBMIT}{pid}/evidence/", sip_evidence()),
        (
            f"{SUBMIT}{pid}/contacts/",
            {"contacted_at": earlier(), "outcome": "CONNECTED", "notes": "x"},
        ),
        (f"{SUBMIT}{pid}/followups/", {"due_at": later()}),
        (f"{SUBMIT}{pid}/documents/", {"title": "t", "reference": "r"}),
        (f"{SUBMIT}{pid}/not-interested/", {"version": version, "reason": "x"}),
        (f"{SUBMIT}{pid}/assign/", {"version": version, "employee": p["ops2"].employee.pk}),
    ]:
        assert src.post(path, body, format="json").status_code == 403, path
    # Admin cannot submit evidence on behalf of the assignee either
    assert (
        SourcedProspect.objects.get(pk=pid).status == "IN_PROGRESS"
        and not SourcingEvidence.objects.exists()
    )


def test_admin_cannot_submit_evidence_for_someone_elses_assignment(people, client_for, admin_user):
    p = people
    pid, ops = started(client_for, p, "SIP", p["ops"])
    assert (
        client_for(admin_user)
        .post(f"{SUBMIT}{pid}/evidence/", sip_evidence(), format="json")
        .status_code
        == 403
    )


def test_the_source_employee_can_never_change_and_the_rm_gets_no_credit_from_ownership(
    people, client_for
):
    p = people
    pid, ops = started(client_for, p, "SIP", p["ops"])
    act(ops, pid, "evidence", sip_evidence(), versioned=False)
    # DB trigger rejects changes to the immutable source employee.
    with (
        pytest.raises(DatabaseError),
        transaction.atomic(),
        connection.cursor() as cur,
    ):
        cur.execute(
            "UPDATE sourcing_prospect SET source_employee_id = %s WHERE id = %s",
            [p["rm"].employee.pk, pid],
        )
    assert SourcedProspect.objects.get(pk=pid).source_employee_id == p["source"].employee.pk
    assert Client.objects.get().assigned_rm_id == p["rm"].employee.pk
    assert not SourcingCredit.objects.filter(source_employee=p["rm"].employee).exists()
    me = client_for(p["rm"]).get(f"{SUBMIT}{pid}/workspace/")
    assert (
        me.status_code == 200 and me.json()["abilities"]["read_only"]
    )  # the RM sees the request, never edits it
    assert (
        client_for(p["rm2"]).get(f"{SUBMIT}{pid}/").status_code == 404
    )  # an unrelated RM sees nothing


def test_manual_verified_or_completed_cannot_be_set_through_any_status_endpoint(people, client_for):
    p = people
    pid, ops = started(client_for, p, "SIP", p["ops"])
    v = ws(ops, pid)["version"]
    for stage in ("VERIFIED", "EVIDENCE_SUBMITTED", "RM_ASSIGNED", "NOT_INTERESTED", "SUBMITTED"):
        r = ops.post(f"{SUBMIT}{pid}/stage/", {"version": v, "stage": stage}, format="json")
        assert r.status_code == 400, stage
    for status in ("COMPLETED", "VERIFIED"):
        assert (
            ops.post(
                f"{SUBMIT}{pid}/status/", {"version": v, "status": status}, format="json"
            ).status_code
            == 400
        )
    assert SourcedProspect.objects.get(pk=pid).status == "IN_PROGRESS"


def test_a_backward_stage_move_needs_admin_and_a_reason(people, client_for, admin_user):
    p = people
    pid, ops = started(client_for, p, "LOAN", p["loan"])
    move_to(ops, pid, "CONTACTED", "INTERESTED", "DOCS_PENDING")
    v = ws(ops, pid)["version"]
    assert (
        ops.post(
            f"{SUBMIT}{pid}/stage/", {"version": v, "stage": "CONTACTED"}, format="json"
        ).status_code
        == 403
    )
    adm = client_for(admin_user)
    assert (
        adm.post(
            f"{SUBMIT}{pid}/stage/", {"version": v, "stage": "CONTACTED"}, format="json"
        ).status_code
        == 400
    )
    assert (
        adm.post(
            f"{SUBMIT}{pid}/stage/",
            {"version": v, "stage": "CONTACTED", "note": "Wrong click"},
            format="json",
        ).status_code
        == 200
    )


def test_a_stale_version_is_a_conflict(people, client_for):
    p = people
    pid, ops = started(client_for, p, "LOAN", p["loan"])
    v = ws(ops, pid)["version"]
    assert (
        ops.post(
            f"{SUBMIT}{pid}/stage/", {"version": v, "stage": "CONTACTED"}, format="json"
        ).status_code
        == 200
    )
    assert (
        ops.post(
            f"{SUBMIT}{pid}/stage/", {"version": v, "stage": "INTERESTED"}, format="json"
        ).status_code
        == 409
    )


# --- assignment -------------------------------------------------------------------------------


def test_assignment_and_reassignment_history_is_kept_and_authorised(
    people, client_for, admin_user, member
):
    p = people
    _, req = rm_first_request(client_for, p)
    row = {"id": req, "version": ws(client_for(p["ops"]), req)["version"]}
    ops_mgr = member("OPS", held=(roles.EMPLOYEE, roles.OPERATIONS_MANAGER), name="Olive Manager")
    assert (
        client_for(p["ops"])
        .post(
            f"{SUBMIT}{row['id']}/assign/",
            {"version": row["version"], "employee": p["ops"].employee.pk},
            format="json",
        )
        .status_code
        == 403
    )
    mgr = client_for(ops_mgr)
    first = mgr.post(
        f"{SUBMIT}{row['id']}/assign/",
        {"version": row["version"], "employee": p["ops"].employee.pk},
        format="json",
    )
    assert first.status_code == 200, first.content
    mgr.post(f"{SUBMIT}{row['id']}/events/")  # method not allowed, harmless
    ws(mgr, row["id"])
    mgr.post(f"{SUBMIT}{row['id']}/followups/", {"due_at": later(3)}, format="json")
    second = mgr.post(
        f"{SUBMIT}{row['id']}/assign/",
        {
            "version": ws(mgr, row["id"])["version"],
            "employee": p["ops2"].employee.pk,
            "reason": "Leave cover",
        },
        format="json",
    )
    assert second.status_code == 200, second.content
    history = list(
        SourcingAssignment.objects.filter(prospect_id=row["id"], kind="PROCESSING").values_list(
            "employee__full_name", "previous_employee__full_name", "reason"
        )
    )
    assert history == [("Omkar Ops", None, ""), ("Other Ops", "Omkar Ops", "Leave cover")]
    # the pending follow-up moved to the new processor, the source is untouched
    assert SourcingFollowUp.objects.get().assigned_employee_id == p["ops2"].employee.pk
    assert SourcedProspect.objects.get(pk=row["id"]).source_employee_id == p["source"].employee.pk
    w = ws(client_for(p["source"]), row["id"])
    assert [a["assigned_by"] for a in w["assignments"]] and w["info"]["processing_employee"][
        "full_name"
    ] == "Other Ops"
    # an employee of another department cannot be chosen
    bad = mgr.post(
        f"{SUBMIT}{row['id']}/assign/",
        {"version": ws(mgr, row["id"])["version"], "employee": p["loan"].employee.pk},
        format="json",
    )
    assert bad.status_code == 400


def test_rm_selection_is_limited_to_active_rms_and_to_sip_and_lumpsum(people, client_for, member):
    p = people
    pid, ops = started(client_for, p, "SIP", p["ops"])
    not_rm = ops.post(
        f"{SUBMIT}{pid}/client-owner/",
        {"version": ws(ops, pid)["version"], "rm": p["loan"].employee.pk},
        format="json",
    )
    assert not_rm.status_code == 400
    changed = act(ops, pid, "client-owner", {"rm": p["rm2"].employee.pk})
    assert changed["client_owner"]["id"] == p["rm2"].employee.pk
    assert (
        ops.post(
            f"{SUBMIT}{pid}/client-owner/",
            {"version": ws(ops, pid)["version"], "rm": p["rm2"].employee.pk},
            format="json",
        ).status_code
        == 400
    )
    listing = ops.get(f"{API}relationship-managers/").json()
    assert {r["full_name"] for r in listing} == {"Ravi RM", "Rhea RM"}
    assert client_for(p["source"]).get(f"{API}relationship-managers/").status_code == 403
    loan_id, loan_api = started(
        client_for, p, "LOAN", p["loan"], name="Loan Person", mobile="97110 22233"
    )
    assert (
        loan_api.post(
            f"{SUBMIT}{loan_id}/client-owner/",
            {"version": ws(loan_api, loan_id)["version"], "rm": p["rm"].employee.pk},
            format="json",
        ).status_code
        == 409
    )


# --- follow-ups -------------------------------------------------------------------------------


def test_followups_add_edit_complete_reschedule_overdue_and_reminders(people, client_for):
    p = people
    pid, ops = started(client_for, p, "LOAN", p["loan"])
    assert (
        ops.post(f"{SUBMIT}{pid}/followups/", {"due_at": earlier()}, format="json").status_code
        == 400
    )
    created = ops.post(
        f"{SUBMIT}{pid}/followups/", {"due_at": later(2), "note": "Share sanction"}, format="json"
    )
    assert created.status_code == 201, created.content
    fid = created.json()["id"]
    assert (
        ops.post(
            f"{SUBMIT}{pid}/followups/",
            {"due_at": SourcingFollowUp.objects.get().due_at.isoformat()},
            format="json",
        ).status_code
        == 409
    )
    edited = ops.patch(
        f"{API}followups/{fid}/",
        {"due_at": later(5), "note": "Share sanction letter"},
        format="json",
    )
    assert edited.status_code == 200
    # it falls due: reminder job notifies the processor once; the follow-up shows as overdue
    SourcingFollowUp.objects.filter(pk=fid).update(due_at=timezone.now() - timedelta(minutes=5))
    assert ws(ops, pid)["followups"][0]["overdue"] is True
    assert reminders.notify_due_followups()["created"] == 1
    assert reminders.notify_due_followups()["created"] == 0
    note = Notification.objects.get(dedup_key=f"src-fu:{fid}")
    assert note.recipient_id == p["loan"].pk and "Meera Kapoor" in note.title
    # a due follow-up cannot be edited: it is rescheduled with a reason
    assert ops.patch(f"{API}followups/{fid}/", {"note": "x"}, format="json").status_code == 409
    assert (
        ops.post(
            f"{API}followups/{fid}/reschedule/", {"due_at": later(24), "reason": ""}, format="json"
        ).status_code
        == 400
    )
    new = ops.post(
        f"{API}followups/{fid}/reschedule/",
        {"due_at": later(24), "reason": "Client travelling"},
        format="json",
    )
    assert new.status_code == 200 and new.json()["id"] != fid
    rows = {f["id"]: f for f in ws(ops, pid)["followups"]}
    assert (
        rows[fid]["status"] == "RESCHEDULED" and rows[new.json()["id"]]["rescheduled_from"] == fid
    )
    done = ops.post(
        f"{API}followups/{new.json()['id']}/complete/",
        {"outcome": "Sanction shared"},
        format="json",
    )
    assert done.status_code == 200 and done.json()["status"] == "COMPLETED"
    assert (
        ops.post(f"{API}followups/{new.json()['id']}/complete/", {}, format="json").status_code
        == 409
    )
    # only the processor / a manager / Admin manage follow-ups; the source cannot, a stranger gets
    # 404
    assert (
        client_for(p["source"])
        .post(f"{API}followups/{fid}/cancel/", {"reason": "x"}, format="json")
        .status_code
        == 403
    )
    assert (
        client_for(p["ops"])
        .post(f"{API}followups/{fid}/cancel/", {"reason": "x"}, format="json")
        .status_code
        == 404
    )


def test_calls_validate_and_are_append_only(people, client_for):
    p = people
    pid, ops = started(client_for, p, "LOAN", p["loan"])
    bad = [
        {"contacted_at": later(5), "outcome": "CONNECTED", "notes": "x"},
        {"contacted_at": earlier(), "outcome": "NOPE", "notes": "x"},
        {"contacted_at": earlier(), "outcome": "CONNECTED", "notes": " "},
        {
            "contacted_at": earlier(),
            "outcome": "CONNECTED",
            "notes": "x",
            "next_followup_at": earlier(),
        },
    ]
    for body in bad:
        assert ops.post(f"{SUBMIT}{pid}/contacts/", body, format="json").status_code == 400, body
    assert (
        ops.post(
            f"{SUBMIT}{pid}/contacts/",
            {"contacted_at": earlier(), "outcome": "NO_ANSWER", "notes": "Rang out"},
            format="json",
        ).status_code
        == 201
    )
    row = SourcingContact.objects.get()
    assert row.caller_id == p["loan"].employee.pk
    for sql in ("UPDATE sourcing_contact SET notes = 'edited'", "DELETE FROM sourcing_contact"):
        with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
            cur.execute(sql)


# --- reversal and correction ------------------------------------------------------------------


def test_admin_reversal_keeps_history_and_allows_corrected_resubmission(
    people, client_for, admin_user
):
    p = people
    pid, ops = started(client_for, p, "LOAN", p["loan"])
    move_to(ops, pid, "CONTACTED")
    finish_p4(ops, pid)
    move_to(ops, pid, "DISBURSED")
    act(ops, pid, "evidence", loan_evidence(), versioned=False)
    events_before = SourcedProspectEvent.objects.filter(prospect_id=pid).count()
    adm = client_for(admin_user)
    assert ops.post(f"{SUBMIT}{pid}/reverse/", {"reason": "x"}, format="json").status_code == 403
    assert adm.post(f"{SUBMIT}{pid}/reverse/", {"reason": ""}, format="json").status_code == 400
    r = adm.post(
        f"{SUBMIT}{pid}/reverse/", {"reason": "Disbursement cancelled by the bank"}, format="json"
    )
    assert r.status_code == 200, r.content
    credit = SourcingCredit.objects.get()
    assert credit.state == CreditState.REVERSED and credit.reversal_reason.startswith(
        "Disbursement"
    )
    ev = SourcingEvidence.objects.get()
    assert ev.voided_at is not None and ev.void_reason.startswith("Disbursement")
    prospect = SourcedProspect.objects.get(pk=pid)
    assert prospect.status == "IN_PROGRESS" and prospect.stage == "DISBURSED"
    assert LoanClient.objects.get().status == "INACTIVE"  # a client is never deleted
    assert (
        SourcedProspectEvent.objects.filter(prospect_id=pid).count() > events_before
    )  # append-only
    assert SourcedProspectEvent.objects.filter(prospect_id=pid, kind="REVERSED").count() == 1
    assert AuditLog.objects.filter(action="sourcing.credit_reversed").count() == 1
    assert (
        adm.post(f"{SUBMIT}{pid}/reverse/", {"reason": "again"}, format="json").status_code == 409
    )
    # corrected evidence: credit is reinstated ONCE, the client is reactivated
    fixed = act(
        ops,
        pid,
        "evidence",
        loan_evidence(reference="HL/2026/00991-R", amount="2400000"),
        versioned=False,
    )
    assert fixed["status"] == "COMPLETED" and SourcingCredit.objects.count() == 1
    c = SourcingCredit.objects.get()
    assert c.state == CreditState.CREDITED and c.amount == 2400000
    assert (
        SourcingEvidence.objects.count() == 2
        and SourcingEvidence.objects.filter(voided_at__isnull=True).count() == 1
    )
    assert LoanClient.objects.get().status == "ACTIVE" and LoanClient.objects.count() == 1


def test_credit_correction_by_admin_keeps_the_original_event(people, client_for, admin_user):
    p = people
    pid, ops = started(client_for, p, "LOAN", p["loan"])
    act(ops, pid, "evidence", loan_evidence(), versioned=False)
    credit = SourcingCredit.objects.get()
    r = client_for(admin_user).post(
        f"{API}credits/{credit.pk}/correct/",
        {"amount": "2000000", "reason": "Net of insurance"},
        format="json",
    )
    assert r.status_code == 200
    kinds = list(
        SourcedProspectEvent.objects.filter(prospect_id=pid).values_list("kind", flat=True)
    )
    assert "CREDITED" in kinds and "CORRECTED" in kinds


# --- admin dashboard --------------------------------------------------------------------------


def test_admin_dashboard_summarises_filters_and_is_admin_only(people, client_for, admin_user):
    p = people
    a, ops = started(client_for, p, "SIP", p["ops"])
    act(ops, a, "evidence", sip_evidence(), versioned=False)
    b, loan = started(client_for, p, "LOAN", p["loan"], name="Second Person", mobile="97110 22233")
    act(loan, b, "not-interested", {"reason": "Rates too high"})
    c, _ = started(client_for, p, "LOAN", p["loan"], name="Third Person", mobile="97110 33344")
    adm = client_for(admin_user)
    d = adm.get(f"{API}admin/dashboard/").json()
    assert d["totals"]["prospects"] == 3 and d["totals"]["not_interested"] == 1
    assert d["totals"]["evidence_submissions"] == 1 and d["totals"]["auto_verified"] == 1
    assert d["totals"]["clients_created"] == 1 and d["totals"]["credited_total"] == "25000.00"
    assert {x["product"]: x["completed"] for x in d["by_product"]} == {"LOAN": 0, "SIP": 1}
    emp = d["employees"][0]
    assert (
        emp["employee"]["full_name"] == "Sonia Source"
        and emp["submitted"] == 3
        and emp["completed"] == 1
    )
    assert emp["credit_by_product"]["SIP"]["amount"] == "25000.00"
    i16 = next(t for t in d["targets"] if t["code"] == "I16")
    assert i16["target"] == "30000.00" and i16["employees"][0]["pct"] == "83.3"
    assert {x["department"] for x in d["by_department"]} == {"OPS", "LOAN"}
    # filters narrow both the summary and the table
    assert adm.get(f"{API}admin/dashboard/?product=LOAN").json()["totals"]["prospects"] == 2
    assert adm.get(f"{API}admin/dashboard/?completion=completed").json()["totals"]["prospects"] == 1
    table = adm.get(f"{API}admin/prospects/?department=LOAN&status=NOT_INTERESTED").json()
    assert table["count"] == 1 and table["results"][0]["name"] == "Second Person"
    assert adm.get(f"{API}admin/prospects/?rm={p['rm'].employee.pk}").json()["count"] == 1
    assert (
        adm.get(f"{API}admin/prospects/?processing_employee={p['loan'].employee.pk}").json()[
            "count"
        ]
        == 2
    )
    assert (
        adm.get(f"{API}admin/prospects/?source_employee={p['rm'].employee.pk}").json()["count"] == 0
    )
    # nobody else gets it
    for who in ("source", "ops", "loan"):
        assert client_for(p[who]).get(f"{API}admin/dashboard/").status_code == 403
        assert client_for(p[who]).get(f"{API}admin/prospects/").status_code == 403


def test_the_workspace_of_a_stranger_is_a_404_and_stages_endpoint_lists_all_flows(
    people, client_for
):
    p = people
    pid, _ = started(client_for, p, "SIP", p["ops"])
    assert client_for(p["rm2"]).get(f"{SUBMIT}{pid}/workspace/").status_code == 404
    flows = client_for(p["rm2"]).get(f"{API}stages/").json()
    assert (
        set(flows) == {"INSURANCE", "LOAN", "SIP", "LUMPSUM"}
        and flows["SIP"][-1]["code"] == "VERIFIED"
    )


def test_evidence_is_atomic_when_client_creation_fails(people, client_for, monkeypatch):
    from apps.sourcing import client_services

    p = people
    pid, ops = started(client_for, p, "LUMPSUM", p["ops"])

    def boom(*a, **k):
        raise RuntimeError("database went away")

    monkeypatch.setattr(client_services, "_crm_client", boom)
    with pytest.raises(RuntimeError):
        ops.post(f"{SUBMIT}{pid}/evidence/", lump_evidence(), format="json")
    assert not SourcingEvidence.objects.exists() and not SourcingCredit.objects.exists()
    assert SourcedProspect.objects.get(pk=pid).status == "IN_PROGRESS"
