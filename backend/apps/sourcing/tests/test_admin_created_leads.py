"""Admin-created leads (9 Dec 2026, Option A): an Admin without an employee record may create a
Business Lead.
created_by is the real Admin user, source_employee is NULL, the lead follows its normal workflow and
completes,
the processing employee keeps their normal work credit, and NOBODY earns sourcing credit (no
SourcingCredit
row, no CREDITED event). Employee-created leads are unchanged."""

import pytest
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.clients.models import Client
from apps.insurance.models import InsuranceClient, InsurancePolicy, Prospect, ProspectConversion
from apps.sourcing.models import (
    LeadWorkCredit,
    LoanClient,
    SourcedProspect,
    SourcedProspectEvent,
    SourcingCredit,
)

from .conftest import SUBMIT, finish_p4, issue_payload, quote_pdf
from .test_sourcing_flow import _company, _submit
from .test_workflow import (  # noqa: F401  (people is a fixture)
    act,
    advance_request,
    earlier,
    loan_evidence,
    lump_evidence,
    move_to,
    people,
    sip_evidence,
    ws,
)

pytestmark = pytest.mark.django_db
LEADS = "/api/v1/lead-management/"


def _no_credit_anywhere(lead_ids):
    assert SourcingCredit.objects.count() == 0
    assert not SourcedProspectEvent.objects.filter(
        prospect_id__in=lead_ids, kind="CREDITED"
    ).exists()
    assert not AuditLog.objects.filter(action="sourcing.credit_given").exists()


def _admin_sip_or_lumpsum(client_for, admin_user, people, product, evidence):
    """Admin creates it and selects the RM; the RM contacts and proposes; Operations processes and
    completes."""
    admin = client_for(admin_user)
    row = _submit(
        admin,
        {
            "product": product,
            "name": "Meera Kapoor",
            "mobile": "98290 11122",
            "estimated_value": "500000",
            "assigned_rm": people["rm"].employee.pk,
        },
    )
    lead = row["id"]
    rm = client_for(people["rm"])
    act(
        rm,
        lead,
        "contacts",
        {"contacted_at": earlier(0.01), "outcome": "INTERESTED", "notes": "Spoke"},
        expect=201,
        versioned=False,
    )
    r = rm.post(
        f"{LEADS}{lead}/proposals/",
        {"version": ws(rm, lead)["version"], "product": product},
        format="json",
    )
    assert r.status_code == 200, r.content
    prop = r.json()["lead"]["proposals"][0]["id"]
    r = rm.post(
        f"{LEADS}{lead}/proposals/{prop}/response/",
        {"version": ws(rm, lead)["version"], "response": "INTERESTED", "interest_level": "HIGH"},
        format="json",
    )
    assert r.status_code == 200, r.content
    req = r.json()["lead"]["requests"][0]["id"]
    ops = client_for(people["ops"])
    assert (
        ops.post(
            f"{SUBMIT}{req}/assign/",
            {"version": ws(ops, req)["version"], "claim": True},
            format="json",
        ).status_code
        == 200
    )
    advance_request(ops, req)
    done = act(ops, req, "evidence", evidence, versioned=False)
    return lead, req, ops, done


def test_admin_without_an_employee_record_creates_a_lead_with_no_source_employee(
    people, client_for, admin_user
):
    row = _submit(
        client_for(admin_user),
        {
            "product": "LOAN",
            "name": "Meera Kapoor",
            "mobile": "98290 11122",
            "estimated_value": "2500000",
        },
    )
    lead = SourcedProspect.objects.get(pk=row["id"])
    assert lead.created_by_id == admin_user.pk  # the real, authenticated Admin
    assert lead.source_employee_id is None  # no fake employee
    assert row["source_employee"] is None
    from apps.org.models import Employee

    assert not Employee.objects.filter(user=admin_user).exists()
    sub = SourcedProspectEvent.objects.get(prospect=lead, kind="SUBMITTED")
    assert sub.actor_id == admin_user.pk and sub.meta.get("admin_created") is True
    audit = AuditLog.objects.get(action="sourcing.prospect_submitted", entity_id=str(lead.pk))
    assert audit.context["source_employee_id"] is None and audit.context["admin_created"] is True


def test_employee_created_lead_still_stores_the_employee_as_source(people, client_for):
    row = _submit(
        client_for(people["source"]),
        {
            "product": "LOAN",
            "name": "Meera Kapoor",
            "mobile": "98290 11122",
            "estimated_value": "2500000",
        },
    )
    lead = SourcedProspect.objects.get(pk=row["id"])
    assert (
        lead.source_employee_id == people["source"].employee.pk
        and lead.created_by_id == people["source"].pk
    )
    sub = SourcedProspectEvent.objects.get(prospect=lead, kind="SUBMITTED")
    assert "admin_created" not in sub.meta  # employee leads are recorded exactly as before


def test_a_non_admin_user_without_an_employee_is_still_denied(
    make_user, client_for, submit_payload
):
    nobody = make_user()
    api = client_for(nobody)
    assert api.post(SUBMIT, submit_payload("LOAN"), format="json").status_code == 403
    assert api.get(f"{LEADS}rm-options/").status_code == 403
    assert api.get(f"{LEADS}client-match/", {"mobile": "9829011122"}).status_code == 403


def test_admin_can_load_what_the_create_form_needs(people, client_for, admin_user, ins_type):
    api = client_for(admin_user)
    r = api.get(f"{LEADS}rm-options/")
    assert r.status_code == 200 and {"Ravi RM", "Rhea RM"} <= {x["full_name"] for x in r.json()}
    assert api.get(f"{LEADS}client-match/", {"mobile": "9829011122"}).status_code == 200
    assert api.get("/api/v1/sourcing/insurance-types/").status_code == 200


@pytest.mark.parametrize("product", ["SIP", "LUMPSUM"])
def test_admin_must_choose_an_rm_for_sip_and_lumpsum_and_it_is_never_inferred(
    people, client_for, admin_user, product
):
    api = client_for(admin_user)
    r = api.post(
        SUBMIT, {"product": product, "name": "Meera Kapoor", "mobile": "98290 11122"}, format="json"
    )
    assert r.status_code == 400 and "assigned_rm" in r.json()["fields"]
    not_rm = api.post(
        SUBMIT,
        {
            "product": product,
            "name": "Meera Kapoor",
            "mobile": "98290 11122",
            "assigned_rm": people["ops"].employee.pk,
        },
        format="json",
    )
    assert not_rm.status_code == 400 and "assigned_rm" in not_rm.json()["fields"]
    assert SourcedProspect.objects.count() == 0


def test_admin_loan_lead_completes_and_the_loan_client_has_no_source_employee(
    people, client_for, admin_user
):
    row = _submit(
        client_for(admin_user),
        {
            "product": "LOAN",
            "name": "Meera Kapoor",
            "mobile": "98290 11122",
            "estimated_value": "2500000",
        },
    )
    pid = row["id"]
    api = client_for(people["loan"])
    assert (
        api.post(
            f"{SUBMIT}{pid}/assign/", {"version": row["version"], "claim": True}, format="json"
        ).status_code
        == 200
    )
    api.post(
        f"{SUBMIT}{pid}/documents/", {"title": "PAN", "reference": "drive://docs/1"}, format="json"
    )
    assert (
        api.post(
            f"{SUBMIT}{pid}/contacts/",
            {"contacted_at": earlier(), "outcome": "CONNECTED", "notes": "Docs"},
            format="json",
        ).status_code
        == 201
    )
    move_to(api, pid, "CONTACTED", "INTERESTED", "DOCS_PENDING")
    finish_p4(api, pid)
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
    assert (
        lc.source_employee_id is None
        and lc.owner_id == people["loan"].employee.pk
        and lc.prospect_id == pid
    )
    _no_credit_anywhere([pid])
    # the processing employee is still the attributed owner and the lead stays visible to Admin
    assert SourcedProspect.objects.get(pk=pid).processing_employee_id == people["loan"].employee.pk
    assert [
        r["id"] for r in client_for(admin_user).get(LEADS, {"view": "all"}).json()["results"]
    ] == [pid]
    # the Loan Client List and detail serialise the missing source without error
    lst = api.get("/api/v1/loan-clients/").json()["results"]
    assert lst[0]["source_employee"] is None
    assert api.get(f"/api/v1/loan-clients/{lc.pk}/").status_code == 200
    # repeating the evidence changes nothing
    again = api.post(f"{SUBMIT}{pid}/evidence/", loan_evidence(), format="json")
    assert again.status_code == 200 and again.json()["already_completed"] is True
    assert LoanClient.objects.count() == 1
    _no_credit_anywhere([pid])


def test_admin_sip_lead_completes_with_the_selected_rm_and_no_credit(
    people, client_for, admin_user
):
    lead, req, ops, done = _admin_sip_or_lumpsum(
        client_for, admin_user, people, "SIP", sip_evidence()
    )
    assert done["status"] == "COMPLETED" and done["stage"] == "VERIFIED"
    p = SourcedProspect.objects.get(pk=lead)
    assert p.source_employee_id is None and p.assigned_rm_id == people["rm"].employee.pk
    assert (
        SourcedProspect.objects.get(pk=req).source_employee_id is None
    )  # the Operations child inherits NULL
    assert (
        Client.objects.get().assigned_rm_id == people["rm"].employee.pk
    )  # the selected RM owns the client
    _no_credit_anywhere([lead, req])
    # processing attribution is intact: the RM and the Operations employee still earn their work
    # credits
    assert LeadWorkCredit.objects.filter(employee=people["rm"].employee).exists()
    assert SourcedProspect.objects.get(pk=req).processing_employee_id == people["ops"].employee.pk
    # a retry is a no-op
    assert (
        ops.post(f"{SUBMIT}{req}/evidence/", sip_evidence(), format="json").json()[
            "already_completed"
        ]
        is True
    )
    assert Client.objects.count() == 1
    assert AuditLog.objects.filter(action="sourcing.completed_without_credit").count() == 1
    _no_credit_anywhere([lead, req])


def test_admin_lumpsum_lead_completes_with_the_selected_rm_and_no_credit(
    people, client_for, admin_user
):
    lead, req, ops, done = _admin_sip_or_lumpsum(
        client_for, admin_user, people, "LUMPSUM", lump_evidence()
    )
    assert done["status"] == "COMPLETED"
    assert Client.objects.get().assigned_rm_id == people["rm"].employee.pk
    _no_credit_anywhere([lead, req])


def test_admin_insurance_lead_converts_with_no_source_and_no_credit(
    people, client_for, admin_user, member, ins_type
):
    from apps.accounts import roles

    manager = member(
        "INS", held=(roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER), name="Maya Manager"
    )
    proc = member("INS", held=(roles.EMPLOYEE, roles.INSURANCE), name="Ishaan Processor")
    row = _submit(
        client_for(admin_user),
        {
            "product": "INSURANCE",
            "name": "Meera Kapoor",
            "mobile": "98290 11122",
            "estimated_value": "42000",
            "insurance_type": ins_type.pk,
        },
    )
    pid = row["id"]
    lead = SourcedProspect.objects.get(pk=pid)
    ip = Prospect.objects.get()
    assert (
        lead.source_employee_id is None
        and ip.source_employee_id is None
        and ip.responsible_employee_id is None
    )
    mgr = client_for(manager)
    r = mgr.post(
        f"{SUBMIT}{pid}/assign/",
        {"version": row["version"], "employee": proc.employee.pk, "reason": "Term"},
        format="json",
    )
    assert r.status_code == 200, r.content
    api = client_for(proc)
    company = _company(mgr)
    api.post(
        f"{SUBMIT}{pid}/contacts/",
        {"contacted_at": earlier(), "outcome": "INTERESTED", "notes": "Cover"},
        format="json",
    )
    quote = api.post(
        f"{LEADS}{pid}/quotations/",
        {
            "version": ws(api, pid)["version"],
            "insurer": "HDFC Life",
            "premium": "42000",
            "file": quote_pdf(),
        },
        format="multipart",
    )
    assert quote.status_code == 200, quote.content
    qid = quote.json()["lead"]["quotations"][0]["id"]
    for url, body in (
        ("quotation-decision", {"quotation": qid, "decision": "ACCEPTED"}),
        ("payment-link", {"link_ref": "https://pay.example/ins1", "channel": "WhatsApp"}),
        ("payment", {"status": "PAID", "payment_ref": "UTR-998877", "amount": "42000"}),
    ):
        rr = api.post(
            f"{LEADS}{pid}/{url}/", {"version": ws(api, pid)["version"], **body}, format="json"
        )
        assert rr.status_code == 200, (url, rr.content)
    payload = {
        k: v
        for k, v in issue_payload(company).items()
        if k in ("confirm_policy_issued", "client", "policy")
    }
    payload["policy"]["evidence_ref"] = "policy-copy-TL-2026-0042.pdf"
    done = act(api, pid, "evidence", payload, versioned=False)
    assert (
        done["status"] == "COMPLETED"
        and done["stage"] == "VERIFIED"
        and done["client"]["type"] == "insurance"
    )
    conv = ProspectConversion.objects.get()
    assert conv.source_employee_id is None and conv.processing_employee_id == proc.employee.pk
    assert InsuranceClient.objects.count() == 1 and InsurancePolicy.objects.count() == 1
    _no_credit_anywhere([pid])
    # repeated completion creates nothing new
    again = api.post(f"{SUBMIT}{pid}/evidence/", payload, format="json")
    assert again.status_code == 200 and again.json()["already_completed"] is True
    assert InsuranceClient.objects.count() == 1 and InsurancePolicy.objects.count() == 1
    assert AuditLog.objects.filter(action="sourcing.completed_without_credit").count() == 1
    assert SourcedProspectEvent.objects.filter(prospect_id=pid, kind="COMPLETED").count() == 1
    _no_credit_anywhere([pid])


def test_repeated_completion_of_an_admin_lead_is_idempotent(people, client_for, admin_user):
    from apps.sourcing import credit_services

    lead = SourcedProspect.objects.create(
        product="LOAN",
        name="Zed",
        name_key="zed",
        mobile="9829011199",
        processing_department=people["loan"].employee.department,
        created_by=admin_user,
        workflow="STANDARD",
        status="IN_PROGRESS",
    )
    assert lead.source_employee_id is None
    for _ in range(3):
        credit_services._grant(
            lead,
            amount="1000",
            completion_ref="txn:1",
            completed_on=timezone.localdate(),
            evidence_ref="p",
            actor=admin_user,
        )
    lead.refresh_from_db()
    assert lead.status == "COMPLETED"
    assert SourcedProspectEvent.objects.filter(prospect=lead, kind="COMPLETED").count() == 1
    assert AuditLog.objects.filter(action="sourcing.completed_without_credit").count() == 1
    _no_credit_anywhere([lead.pk])


def test_existing_employee_credit_is_unchanged(people, client_for):
    from .test_workflow import started

    pid, ops = started(client_for, people, "SIP", people["ops"])
    done = act(ops, pid, "evidence", sip_evidence(), versioned=False)
    assert done["credit"]["amount"] == "25000.00"
    credit = SourcingCredit.objects.get()
    assert credit.source_employee_id == people["source"].employee.pk
    assert SourcedProspectEvent.objects.filter(prospect_id=pid, kind="CREDITED").count() == 1
    assert AuditLog.objects.filter(action="sourcing.credit_given").count() == 1
    assert not AuditLog.objects.filter(action="sourcing.completed_without_credit").exists()
    again = ops.post(f"{SUBMIT}{pid}/evidence/", sip_evidence(), format="json")
    assert again.json()["already_completed"] is True and SourcingCredit.objects.count() == 1


def test_reports_and_lists_show_admin_created_leads_without_crediting_anyone(
    people, client_for, admin_user
):
    admin = client_for(admin_user)
    row = _submit(
        admin,
        {
            "product": "LOAN",
            "name": "Meera Kapoor",
            "mobile": "98290 11122",
            "estimated_value": "2500000",
        },
    )
    _submit(
        client_for(people["source"]),
        {"product": "LOAN", "name": "Other Person", "mobile": "97110 22233"},
    )
    sent = admin.get(LEADS, {"view": "sent"}).json()["results"]
    assert [r["id"] for r in sent] == [row["id"]] and sent[0]["source_employee"] is None
    assert sent[0]["created_by_name"]
    assert len(admin.get(LEADS, {"view": "all"}).json()["results"]) == 2
    assert (
        len(admin.get(SUBMIT).json()["results"]) == 2
    )  # the old list endpoint serialises the NULL source too
    assert admin.get(f"{SUBMIT}{row['id']}/workspace/").json()["info"]["source_employee"] is None
    assert admin.get(f"{SUBMIT}{row['id']}/events/").status_code == 200
    rep = admin.get("/api/v1/sourcing/admin/dashboard/")
    assert rep.status_code == 200
    names = [e["employee"]["full_name"] for e in rep.json().get("employees", [])]
    assert "Admin-created (no sourcing credit)" in names
    # a stranger still cannot see it
    assert client_for(people["rm2"]).get(f"{SUBMIT}{row['id']}/").status_code == 404


def test_a_reversal_reopens_an_admin_lead_and_it_can_complete_again_without_credit(
    people, admin_user
):
    from apps.sourcing import credit_services

    lead = SourcedProspect.objects.create(
        product="LOAN",
        name="Zed",
        name_key="zed",
        mobile="9829011199",
        processing_department=people["loan"].employee.department,
        created_by=admin_user,
        workflow="STANDARD",
        status="IN_PROGRESS",
    )
    grant = dict(
        amount="1000",
        completion_ref="txn:1",
        completed_on=timezone.localdate(),
        evidence_ref="p",
        actor=admin_user,
    )
    credit_services._grant(lead, **grant)
    lead.refresh_from_db()
    credit_services._reopen_without_credit(lead, actor=admin_user, reason="Cheque bounced")
    lead.refresh_from_db()
    assert lead.status == "IN_PROGRESS" and lead.closed_at is None
    assert SourcedProspectEvent.objects.filter(prospect=lead, kind="REVERSED").count() == 1
    assert AuditLog.objects.filter(action="sourcing.completion_reversed_no_credit").count() == 1
    credit_services._grant(lead, **{**grant, "completion_ref": "txn:2"})
    lead.refresh_from_db()
    assert lead.status == "COMPLETED"
    assert SourcedProspectEvent.objects.filter(prospect=lead, kind="COMPLETED").count() == 2
    _no_credit_anywhere([lead.pk])
