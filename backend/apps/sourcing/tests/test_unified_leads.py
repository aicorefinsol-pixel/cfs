"""Unified Leads (Dec 2026): RM-first SIP / Lumpsum journey with Operations requests, Insurance
quotation / payment workflow, stage clocks, overdue handling, independent work credits, identity
and permission rules, DB guards. Time is controlled by passing `now` / patching timezone.now so
nothing waits on a real clock."""

from datetime import timedelta

import pytest
from django.db import connection, transaction
from django.db.utils import DatabaseError, IntegrityError
from django.utils import timezone

from apps.accounts import roles
from apps.clients.models import Client
from apps.notifications.models import Notification
from apps.sourcing import sla_services
from apps.sourcing.models import (
    InsuranceQuotation,
    LeadPayment,
    LeadProposal,
    LeadStageSla,
    LeadWorkCredit,
    SlaOverdueReason,
    SourcedProspect,
    SourcedProspectEvent,
    SourcingCredit,
)

from .conftest import SUBMIT
from .test_sourcing_flow import _company, _submit
from .test_workflow import (  # noqa: F401  (people is a fixture)
    _insurance_started,
    act,
    advance_request,
    earlier,
    lump_evidence,
    people,
    rm_first_request,
    sip_evidence,
    ws,
)

pytestmark = pytest.mark.django_db

LEADS = "/api/v1/lead-management/"


def post(api, url, body=None, *, expect=200):
    r = api.post(url, body or {}, format="json")
    assert r.status_code == expect, (url, r.status_code, r.content)
    return r.json()


def lead_post(api, pid, action, body=None, *, expect=200):
    body = dict(body or {})
    body.setdefault("version", ws(api, pid)["version"])
    if (
        action == "quotations"
    ):  # the quotation file is mandatory (Dec 2026): send a real PDF as multipart
        from .conftest import quote_pdf

        body.setdefault("file", quote_pdf())
        r = api.post(f"{LEADS}{pid}/{action}/", body, format="multipart")
        assert r.status_code == expect, (action, r.status_code, r.content)
        return r.json()
    return post(api, f"{LEADS}{pid}/{action}/", body, expect=expect)


def new_lead(client_for, who, product="SIP", **extra):
    return _submit(
        client_for(who["source"]),
        {
            "product": product,
            "name": "Meera Kapoor",
            "mobile": "98290 11122",
            "estimated_value": "2500000",
            "assigned_rm": who["rm"].employee.pk,
            **extra,
        },
    )


def first_contact(api, pid):
    return act(
        api,
        pid,
        "contacts",
        {"contacted_at": earlier(0.01), "outcome": "INTERESTED", "notes": "Spoke"},
        expect=201,
        versioned=False,
    )


def slas(api, pid, stage=None):
    rows = ws(api, pid)["lead"]["slas"]
    return [r for r in rows if stage is None or r["stage"] == stage]


# --- the SIP / Lumpsum journey ----------------------------------------------------------------


def test_sip_and_lumpsum_rm_first_journey_end_to_end(people, client_for):
    p = people
    source, rm, ops = client_for(p["source"]), client_for(p["rm"]), client_for(p["ops"])
    lead = new_lead(client_for, p)
    pid = lead["id"]
    # four identities, the lead is with the RM, Operations has nothing yet
    w = ws(rm, pid)
    assert w["lead"]["workflow"] == "RM_FIRST" and w["lead"]["lead_no"] == f"LD-{pid:06d}"
    assert w["info"]["source_employee"]["full_name"] == "Sonia Source"
    assert (
        w["lead"]["assigned_rm"]["full_name"] == "Ravi RM"
        and w["info"]["processing_employee"]["full_name"] == "Ravi RM"
    )
    assert ops.get(f"{SUBMIT}{pid}/").status_code == 404
    assert client_for(p["ops"]).get(SUBMIT, {"view": "queue"}).json()["results"] == []
    # Sent by Me / Received views of the one record
    assert [r["id"] for r in source.get(LEADS, {"view": "sent"}).json()["results"]] == [pid]
    assert [r["id"] for r in rm.get(LEADS, {"view": "received"}).json()["results"]] == [pid]
    assert source.get(LEADS, {"view": "received"}).json()["results"] == []
    # First Contact (2h) is running, from the backend
    (fc,) = slas(rm, pid, "RM_FIRST_CONTACT")
    assert (
        fc["state"] == "RUNNING"
        and fc["hours"] == 2
        and fc["seconds_remaining"] > 0
        and fc["employee"]["full_name"] == "Ravi RM"
    )
    # no product may be proposed before the first contact
    early = lead_post(rm, pid, "proposals", {"product": "SIP"}, expect=409)
    assert early["code"] == "invalid_state"
    first_contact(rm, pid)
    (fc,) = slas(rm, pid, "RM_FIRST_CONTACT")
    assert fc["state"] == "DONE" and fc["completed_by"] == "Ravi RM"
    # two products proposed; the client answers per product
    w = lead_post(rm, pid, "proposals", {"product": "SIP", "notes": "25k monthly"})
    w = lead_post(rm, pid, "proposals", {"product": "LUMPSUM"})
    sip_prop, lump_prop = [x["id"] for x in w["lead"]["proposals"]]
    assert (
        lead_post(rm, pid, "proposals", {"product": "SIP"}, expect=409)["code"] == "invalid_state"
    )  # duplicate
    # a call back needs a future follow-up
    cb = post(
        rm,
        f"{LEADS}{pid}/proposals/{lump_prop}/response/",
        {"version": ws(rm, pid)["version"], "response": "CALLBACK"},
        expect=400,
    )
    assert "next_followup_at" in cb["fields"]
    # Not interested needs the objection, and creates NO request
    post(
        rm,
        f"{LEADS}{pid}/proposals/{lump_prop}/response/",
        {"version": ws(rm, pid)["version"], "response": "NOT_INTERESTED"},
        expect=400,
    )
    w = post(
        rm,
        f"{LEADS}{pid}/proposals/{lump_prop}/response/",
        {
            "version": ws(rm, pid)["version"],
            "response": "NOT_INTERESTED",
            "objection": "Wants FD only",
        },
    )
    assert (
        w["lead"]["requests"] == [] and SourcedProspect.objects.filter(parent_id=pid).count() == 0
    )
    # Interested -> an Operations request for THAT product only, Operations is notified
    w = post(
        rm,
        f"{LEADS}{pid}/proposals/{sip_prop}/response/",
        {"version": ws(rm, pid)["version"], "response": "INTERESTED", "interest_level": "HIGH"},
    )
    (req,) = w["lead"]["requests"]
    rid = req["id"]
    assert req["product"] == "SIP" and req["stage"] == "REQUESTED"
    assert (
        Notification.objects.filter(
            recipient=p["ops"], title__startswith="New Operations request"
        ).count()
        == 1
    )
    # the final answer cannot be changed afterwards
    post(
        rm,
        f"{LEADS}{pid}/proposals/{sip_prop}/response/",
        {"version": ws(rm, pid)["version"], "response": "NOT_INTERESTED", "objection": "x"},
        expect=409,
    )
    # the request: same source / RM, Operations queue, Document Collection (3h) runs from queue
    # entry
    r = ws(client_for(p["ops"]), rid)
    assert r["lead"]["workflow"] == "OPS_REQUEST" and r["lead"]["parent"]["id"] == pid
    assert (
        r["info"]["source_employee"]["full_name"] == "Sonia Source"
        and r["lead"]["assigned_rm"]["full_name"] == "Ravi RM"
    )
    assert r["info"]["client_owner"]["full_name"] == "Ravi RM"
    (dc,) = slas(ops, rid, "OPS_DOC_COLLECTION")
    assert dc["state"] == "RUNNING" and dc["hours"] == 3 and dc["employee"] is None
    assert [q["id"] for q in ops.get(SUBMIT, {"view": "queue"}).json()["results"]] == [rid]
    # RM and Operations cannot overwrite each other's work
    assert (
        rm.post(
            f"{SUBMIT}{rid}/contacts/",
            {"contacted_at": earlier(), "outcome": "CONNECTED", "notes": "x"},
            format="json",
        ).status_code
        == 403
    )
    assert rm.post(
        f"{LEADS}{rid}/ops/documents-done/", {"version": 1}, format="json"
    ).status_code in (403, 409)
    assert (
        ops.get(f"{SUBMIT}{pid}/").status_code == 404
        and ops.post(
            f"{LEADS}{pid}/proposals/", {"version": 1, "product": "SIP"}, format="json"
        ).status_code
        == 404
    )
    # Operations takes it; the clock now belongs to that employee
    post(ops, f"{SUBMIT}{rid}/assign/", {"version": ws(ops, rid)["version"], "claim": True})
    assert slas(ops, rid, "OPS_DOC_COLLECTION")[0]["employee"]["full_name"] == "Omkar Ops"
    # documents first, then onboarding; the purchase link only after onboarding
    lead_post(
        ops, rid, "ops/kyc", {"status": "NO"}
    )  # KYC Status comes before Document Collection (Dec 2026)
    assert lead_post(ops, rid, "ops/documents-done", expect=400)["fields"]["documents"]
    post(ops, f"{SUBMIT}{rid}/documents/", {"title": "KYC", "reference": "kyc.pdf"}, expect=201)
    assert lead_post(ops, rid, "ops/onboard", expect=409)["code"] == "invalid_state"
    assert (
        lead_post(ops, rid, "ops/purchase-link", {"link_ref": "x"}, expect=409)["code"]
        == "invalid_state"
    )
    lead_post(ops, rid, "ops/documents-done")
    assert slas(ops, rid, "OPS_DOC_COLLECTION")[0]["state"] == "DONE"
    before = Client.objects.count()
    lead_post(ops, rid, "ops/onboard")
    assert Client.objects.count() == before  # no client is created by onboarding a new mobile
    assert slas(ops, rid, "OPS_PURCHASE_LINK")[0]["hours"] == 4
    # the purchase is not assumed: evidence is refused until the link is shared
    assert ops.post(f"{SUBMIT}{rid}/evidence/", sip_evidence(), format="json").status_code == 409
    lead_post(
        ops,
        rid,
        "ops/purchase-link",
        {"link_ref": "https://pay.example/sip", "channel": "WhatsApp"},
    )
    (po,) = slas(ops, rid, "OPS_PURCHASE_OUTCOME")
    assert po["state"] == "RUNNING" and po["hours"] == 24 and po["clock"] == "WALL"
    assert SourcingCredit.objects.count() == 0  # a shared link is not a purchase
    # SUCCESS = verified evidence: source credited ONCE, client created in the RM's list
    done = lead_post(ops, rid, "ops/outcome", {"outcome": "SUCCESS", **sip_evidence()})
    assert done["info"]["status"] == "COMPLETED" and done["credit"]["amount"] == "25000.00"
    credit = SourcingCredit.objects.get()
    assert credit.source_employee_id == p["source"].employee.pk and credit.prospect_id == rid
    assert Client.objects.get().assigned_rm_id == p["rm"].employee.pk
    assert slas(ops, rid, "OPS_PURCHASE_OUTCOME")[0]["state"] == "DONE"
    # a retry creates nothing new
    lead_post(ops, rid, "ops/outcome", {"outcome": "SUCCESS", **sip_evidence()}, expect=409)
    assert SourcingCredit.objects.count() == 1 and Client.objects.count() == 1
    # three independent credits: source business credit, RM handling, Operations processing
    credits = {(c["role"], c["kind"]) for c in ws(source, rid)["lead"]["work_credits"]}
    assert ("OPERATIONS", "PURCHASE_SUCCESS") in credits and ("RM", "CLIENT_HANDLED") in credits
    assert not LeadWorkCredit.objects.filter(employee=p["source"].employee).exists()
    assert not SourcingCredit.objects.filter(source_employee=p["rm"].employee).exists()
    # the parent lead settles; the source sees the whole journey read-only
    parent = ws(source, pid)
    assert parent["info"]["status"] == "COMPLETED" and parent["abilities"]["read_only"]
    assert not any(v for k, v in parent["lead"]["abilities"].items())
    kinds = set(SourcedProspectEvent.objects.filter(prospect_id=pid).values_list("kind", flat=True))
    assert {"SUBMITTED", "SLA_STARTED", "SLA_DONE", "CONTACT", "PROPOSAL", "REQUEST"} <= kinds
    assert (
        SourcingCredit.objects.filter(prospect_id=pid).count() == 0
    )  # the lead itself carries no credit


def test_failed_purchase_creates_no_credit_and_settles_the_lead(people, client_for):
    p = people
    pid, rid = rm_first_request(client_for, p)
    ops = client_for(p["ops"])
    post(ops, f"{SUBMIT}{rid}/assign/", {"version": ws(ops, rid)["version"], "claim": True})
    advance_request(ops, rid)
    assert lead_post(ops, rid, "ops/outcome", {"outcome": "FAILED"}, expect=400)["fields"]["reason"]
    lead_post(
        ops, rid, "ops/outcome", {"outcome": "FAILED", "reason": "Client's bank mandate rejected"}
    )
    w = ws(ops, rid)
    assert (
        w["info"]["status"] == "FAILED"
        and not SourcingCredit.objects.exists()
        and not Client.objects.exists()
    )
    assert ws(client_for(p["source"]), pid)["info"]["status"] in ("FAILED", "NOT_INTERESTED")
    assert ops.post(f"{SUBMIT}{rid}/evidence/", sip_evidence(), format="json").status_code == 409


def test_multiple_products_open_separate_requests_each_with_its_own_credit(people, client_for):
    p = people
    pid, sip_req = rm_first_request(client_for, p, "SIP")
    rm = client_for(p["rm"])
    w = lead_post(rm, pid, "proposals", {"product": "LUMPSUM"})
    lump = [x["id"] for x in w["lead"]["proposals"] if x["product"] == "LUMPSUM"][0]
    w = post(
        rm,
        f"{LEADS}{pid}/proposals/{lump}/response/",
        {"version": ws(rm, pid)["version"], "response": "INTERESTED"},
    )
    lump_req = [r["id"] for r in w["lead"]["requests"] if r["product"] == "LUMPSUM"][0]
    assert lump_req != sip_req and SourcedProspect.objects.filter(parent_id=pid).count() == 2
    ops = client_for(p["ops"])
    for rid in (sip_req, lump_req):
        post(ops, f"{SUBMIT}{rid}/assign/", {"version": ws(ops, rid)["version"], "claim": True})
        advance_request(ops, rid) if rid == sip_req else None
    lead_post(ops, sip_req, "ops/outcome", {"outcome": "SUCCESS", **sip_evidence()})
    # the lead is still open while the Lumpsum request is open; the SIP credit stands alone
    assert ws(rm, pid)["info"]["status"] in ("ASSIGNED", "IN_PROGRESS")
    assert SourcingCredit.objects.count() == 1 and SourcingCredit.objects.get().product == "SIP"
    advance_request(ops, lump_req)
    lead_post(ops, lump_req, "ops/outcome", {"outcome": "SUCCESS", **lump_evidence()})
    assert SourcingCredit.objects.count() == 2 and {
        c.product for c in SourcingCredit.objects.all()
    } == {"SIP", "LUMPSUM"}
    assert ws(rm, pid)["info"]["status"] == "COMPLETED"


def test_request_is_idempotent_per_product_and_unique_in_the_database(people, client_for):
    from apps.sourcing import ops_flow

    pid, rid = rm_first_request(client_for, people)
    prop = LeadProposal.objects.get(prospect_id=pid)
    again = ops_flow.open_request(SourcedProspect.objects.get(pk=pid), prop, people["rm"])
    assert again.pk == rid and SourcedProspect.objects.filter(parent_id=pid).count() == 1
    clone = SourcedProspect.objects.get(pk=rid)
    with pytest.raises(IntegrityError), transaction.atomic():
        SourcedProspect.objects.create(
            product="SIP",
            name="x",
            name_key="x",
            mobile="9",
            source_employee=clone.source_employee,
            processing_department=clone.processing_department,
            parent_id=pid,
            workflow="OPS_REQUEST",
        )


def test_a_sip_lead_needs_an_active_rm_and_an_employee_source(people, client_for, make_user):
    p = people
    r = client_for(p["source"]).post(
        SUBMIT, {"product": "SIP", "name": "A B", "mobile": "98290 11122"}, format="json"
    )
    assert r.status_code == 400 and "assigned_rm" in r.json()["fields"]
    r = client_for(p["source"]).post(
        SUBMIT,
        {
            "product": "SIP",
            "name": "A B",
            "mobile": "98290 11122",
            "assigned_rm": p["loan"].employee.pk,
        },
        format="json",
    )
    assert r.status_code == 400  # not a Relationship Manager
    # the source is the creator for ever, even when the RM and the creator are one person
    row = _submit(
        client_for(p["rm"]),
        {
            "product": "SIP",
            "name": "Self Lead",
            "mobile": "97110 22233",
            "assigned_rm": p["rm"].employee.pk,
        },
    )
    assert row["source_employee"]["id"] == row["processing_employee"]["id"]
    w = ws(client_for(p["rm"]), row["id"])
    assert w["lead"]["role_of_viewer"] in ("rm", "processor", "source")
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
        cur.execute(
            "UPDATE sourcing_prospect SET source_employee_id = %s WHERE id = %s",
            [p["ops"].employee.pk, row["id"]],
        )


# --- RM reassignment --------------------------------------------------------------------------


def test_rm_reassignment_keeps_history_and_the_open_clock_moves(people, client_for, admin_user):
    p = people
    lead = new_lead(client_for, p)
    pid = lead["id"]
    rm, rm2 = client_for(p["rm"]), client_for(p["rm2"])
    assert (
        rm.post(
            f"{LEADS}{pid}/reassign-rm/",
            {"version": lead["version"], "rm": p["rm2"].employee.pk, "reason": "x"},
            format="json",
        ).status_code
        == 403
    )
    adm = client_for(admin_user)
    lead_post(adm, pid, "reassign-rm", {"rm": p["rm2"].employee.pk, "reason": "Ravi on leave"})
    w = ws(rm2, pid)
    assert (
        w["lead"]["assigned_rm"]["full_name"] == "Rhea RM"
        and w["info"]["source_employee"]["full_name"] == "Sonia Source"
    )
    fc = slas(rm2, pid, "RM_FIRST_CONTACT")[0]
    assert (
        fc["employee"]["full_name"] == "Ravi RM" and fc["responsible"]["full_name"] == "Rhea RM"
    )  # due time unchanged
    assert (
        client_for(p["rm"]).get(f"{SUBMIT}{pid}/").status_code == 404
    )  # the old RM no longer sees it
    assert [a["employee"]["full_name"] for a in w["assignments"]] == ["Ravi RM", "Rhea RM"]
    first_contact(rm2, pid)
    # work already done by the earlier RM stays on record with that RM
    lead_post(rm2, pid, "proposals", {"product": "SIP"})
    assert LeadWorkCredit.objects.filter(
        prospect_id=pid, employee=p["rm2"].employee, role="RM"
    ).exists()


def test_operations_reassignment_keeps_the_stage_with_the_person_who_held_it(
    people, client_for, member
):
    p = people
    _, rid = rm_first_request(client_for, p)
    ops = client_for(p["ops"])
    post(ops, f"{SUBMIT}{rid}/assign/", {"version": ws(ops, rid)["version"], "claim": True})
    post(ops, f"{SUBMIT}{rid}/documents/", {"title": "KYC", "reference": "k.pdf"}, expect=201)
    lead_post(ops, rid, "ops/kyc", {"status": "NO"})
    lead_post(ops, rid, "ops/documents-done")
    mgr = client_for(
        member("OPS", held=(roles.EMPLOYEE, roles.OPERATIONS_MANAGER), name="Olive Manager")
    )
    post(
        mgr,
        f"{SUBMIT}{rid}/assign/",
        {"version": ws(mgr, rid)["version"], "employee": p["ops2"].employee.pk, "reason": "Leave"},
    )
    docs = LeadStageSla.objects.get(prospect_id=rid, stage="OPS_DOC_COLLECTION")
    assert docs.employee_id == p["ops"].employee.pk and docs.completed_by_id == p["ops"].employee.pk
    # the new processor continues with the next stage; the old one can no longer act
    ops2 = client_for(p["ops2"])
    lead_post(ops2, rid, "ops/onboard")
    assert (
        LeadStageSla.objects.get(prospect_id=rid, stage="OPS_PURCHASE_LINK").employee_id
        == p["ops2"].employee.pk
    )
    assert ops.post(
        f"{LEADS}{rid}/ops/purchase-link/",
        {"version": ws(ops2, rid)["version"], "link_ref": "x"},
        format="json",
    ).status_code in (403, 404)


# --- overdue ----------------------------------------------------------------------------------


def test_overdue_is_flagged_once_keeps_the_due_time_and_needs_the_employees_reason(
    people, client_for, admin_user
):
    p = people
    lead = new_lead(client_for, p)
    pid = lead["id"]
    rm, source, adm = client_for(p["rm"]), client_for(p["source"]), client_for(admin_user)
    row = LeadStageSla.objects.get(prospect_id=pid, stage="RM_FIRST_CONTACT")
    due = row.due_at
    assert sla_services.flag_overdue(now=due - timedelta(minutes=1)) == {"flagged": 0}
    late = due + timedelta(minutes=5)
    assert sla_services.flag_overdue(now=late) == {"flagged": 1}
    assert sla_services.flag_overdue(now=late) == {"flagged": 0}  # idempotent
    row.refresh_from_db()
    assert row.overdue_at == late and row.due_at == due and row.completed_at is None
    assert SourcedProspectEvent.objects.filter(prospect_id=pid, kind="SLA_OVERDUE").count() == 1
    assert Notification.objects.filter(recipient=p["rm"], kind="OVERDUE_REASON").count() == 1
    assert Notification.objects.filter(recipient=admin_user, kind="SLA_OVERDUE").count() == 1
    # Admin sees it; the source cannot file the reason, the RM can (once)
    assert [x["lead_no"] for x in adm.get(f"{LEADS}overdue/").json()["results"]] == [
        f"LD-{pid:06d}"
    ]
    assert source.get(f"{LEADS}overdue/").status_code == 403
    assert source.post(
        f"{LEADS}sla/{row.pk}/reason/", {"reason": "Because of me"}, format="json"
    ).status_code in (403, 404)
    short = rm.post(f"{LEADS}sla/{row.pk}/reason/", {"reason": "x"}, format="json")
    assert short.status_code == 400
    obj = sla_services.submit_overdue_reason(
        actor=p["rm"], sla_id=row.pk, reason="Client was travelling", now=late
    )
    assert obj.reason == "Client was travelling"
    assert (
        rm.post(
            f"{LEADS}sla/{row.pk}/reason/", {"reason": "Again please"}, format="json"
        ).status_code
        == 409
    )
    assert adm.get(f"{LEADS}overdue/", {"missing_reason": "1"}).json()["results"] == []
    # the reason is permanent and the overdue fact cannot be erased, even in the database
    with pytest.raises(DatabaseError), transaction.atomic():
        SlaOverdueReason.objects.filter(pk=obj.pk).update(reason="edited")
    with pytest.raises(DatabaseError), transaction.atomic():
        LeadStageSla.objects.filter(pk=row.pk).update(overdue_at=None)
    with pytest.raises(DatabaseError), transaction.atomic():
        LeadStageSla.objects.filter(pk=row.pk).update(due_at=due + timedelta(days=3))
    with pytest.raises(DatabaseError), transaction.atomic():
        LeadStageSla.objects.filter(pk=row.pk).delete()


def test_a_late_completion_stays_late_and_is_recorded_as_such(people, client_for, monkeypatch):
    p = people
    lead = new_lead(client_for, p)
    pid = lead["id"]
    due = LeadStageSla.objects.get(prospect_id=pid, stage="RM_FIRST_CONTACT").due_at
    late = due + timedelta(hours=1)
    monkeypatch.setattr(timezone, "now", lambda: late)
    act(
        client_for(p["rm"]),
        pid,
        "contacts",
        {
            "contacted_at": (late - timedelta(minutes=1)).isoformat(),
            "outcome": "CONNECTED",
            "notes": "Late call",
        },
        expect=201,
        versioned=False,
    )
    row = LeadStageSla.objects.get(prospect_id=pid, stage="RM_FIRST_CONTACT")
    assert row.met is False and row.overdue_at is not None and row.completed_at == late
    cr = LeadWorkCredit.objects.get(prospect_id=pid, kind="FIRST_CONTACT")
    assert cr.sla_met is False  # the late fact is on the work credit, nobody erased it
    d = slas(client_for(p["rm"]), pid, "RM_FIRST_CONTACT")[0]
    assert d["state"] == "DONE_LATE" and d["reason_required"] and d["overdue_seconds"] >= 3600


@pytest.mark.parametrize(
    "stage", ["OPS_DOC_COLLECTION", "OPS_PURCHASE_LINK", "OPS_PURCHASE_OUTCOME"]
)
def test_every_operations_stage_goes_overdue_and_reports_it(people, client_for, stage):
    p = people
    _, rid = rm_first_request(client_for, p)
    ops = client_for(p["ops"])
    post(ops, f"{SUBMIT}{rid}/assign/", {"version": ws(ops, rid)["version"], "claim": True})
    if stage != "OPS_DOC_COLLECTION":
        post(ops, f"{SUBMIT}{rid}/documents/", {"title": "KYC", "reference": "k.pdf"}, expect=201)
        lead_post(ops, rid, "ops/kyc", {"status": "NO"})
        lead_post(ops, rid, "ops/documents-done")
        lead_post(ops, rid, "ops/onboard")
    if stage == "OPS_PURCHASE_OUTCOME":
        lead_post(ops, rid, "ops/purchase-link", {"link_ref": "x"})
    row = LeadStageSla.objects.get(prospect_id=rid, stage=stage, completed_at__isnull=True)
    assert sla_services.flag_overdue(now=row.due_at + timedelta(seconds=1))["flagged"] >= 1
    d = slas(ops, rid, stage)[-1]
    assert d["state"] == "OVERDUE" and d["overdue_flagged_at"] and d["reason_required"]
    sla_services.submit_overdue_reason(
        actor=p["ops"],
        sla_id=row.pk,
        reason="Client unreachable",
        now=row.due_at + timedelta(minutes=1),
    )
    assert not slas(ops, rid, stage)[-1]["reason_required"]
    # an overdue purchase observation is not a failure and is never assumed successful
    assert (
        SourcedProspect.objects.get(pk=rid).status in ("ASSIGNED", "IN_PROGRESS")
        and not SourcingCredit.objects.exists()
    )


def test_the_working_calendar_decides_the_deadline_of_a_two_hour_stage_but_not_the_24h_window(
    people, client_for
):
    p = people
    _, rid = rm_first_request(client_for, p)
    ops = client_for(p["ops"])
    post(ops, f"{SUBMIT}{rid}/assign/", {"version": ws(ops, rid)["version"], "claim": True})
    advance_request(ops, rid)
    wall = LeadStageSla.objects.get(prospect_id=rid, stage="OPS_PURCHASE_OUTCOME")
    assert wall.due_at - wall.started_at == timedelta(hours=24)
    work = LeadStageSla.objects.get(prospect_id=rid, stage="OPS_PURCHASE_LINK")
    assert work.due_at - work.started_at >= timedelta(
        hours=4
    )  # never less; longer across closed hours


# --- Insurance --------------------------------------------------------------------------------


def test_insurance_quotation_revision_payment_and_conversion(people, client_for, member, ins_type):
    pid, api, mgr_api, _ = _insurance_started(client_for, member, people, ins_type)
    company = _company(mgr_api)
    w = ws(api, pid)
    assert w["lead"]["workflow"] == "INS_V2" and slas(api, pid, "INS_FIRST_TOUCH")[0]["hours"] == 2
    assert (
        slas(api, pid, "INS_FIRST_TOUCH")[0]["employee"]["full_name"] == "Ishaan Processor"
    )  # taken at assignment
    # a quotation needs the first touch
    assert (
        lead_post(api, pid, "quotations", {"insurer": "HDFC Life", "premium": "42000"}, expect=409)[
            "code"
        ]
        == "invalid_state"
    )
    act(
        api,
        pid,
        "contacts",
        {"contacted_at": earlier(0.01), "outcome": "INTERESTED", "notes": "Term cover"},
        expect=201,
        versioned=False,
    )
    assert (
        slas(api, pid, "INS_FIRST_TOUCH")[0]["state"] == "DONE"
        and slas(api, pid, "INS_QUOTATION")[0]["hours"] == 4
    )
    bad = lead_post(api, pid, "quotations", {"insurer": "HDFC Life", "premium": "0"}, expect=400)
    assert "premium" in bad["fields"]
    v1 = lead_post(
        api, pid, "quotations", {"insurer": "HDFC Life", "premium": "46000", "details": "Term 1Cr"}
    )
    q1 = v1["lead"]["quotations"][0]["id"]
    # not satisfied: a fresh 4h clock and a second version; the first is kept
    lead_post(api, pid, "quotation-decision", {"quotation": q1, "decision": "REVISE"}, expect=400)
    lead_post(
        api, pid, "quotation-decision", {"quotation": q1, "decision": "REVISE", "note": "Too high"}
    )
    assert [(s["cycle"], s["state"]) for s in slas(api, pid, "INS_QUOTATION")] == [
        (1, "DONE"),
        (2, "RUNNING"),
    ]
    assert lead_post(
        api, pid, "quotations", {"insurer": "ICICI Pru", "premium": "42000"}, expect=400
    )["fields"]["revision_reason"]
    v2 = lead_post(
        api,
        pid,
        "quotations",
        {"insurer": "ICICI Pru", "premium": "42000", "revision_reason": "Lower premium"},
    )
    assert [q["version_no"] for q in v2["lead"]["quotations"]] == [1, 2] and v2["lead"][
        "quotations"
    ][0]["decision"] == "REVISE"
    q2 = v2["lead"]["quotations"][1]["id"]
    assert lead_post(
        api, pid, "quotation-decision", {"quotation": q1, "decision": "ACCEPTED"}, expect=409
    )  # already decided
    lead_post(api, pid, "quotation-decision", {"quotation": q2, "decision": "ACCEPTED"})
    assert slas(api, pid, "INS_PAYMENT_LINK")[0]["hours"] == 2
    # no payment can be confirmed before a link is out, and nothing is paid by elapsed time
    assert lead_post(
        api, pid, "payment", {"status": "PAID", "payment_ref": "U1", "amount": "42000"}, expect=409
    )
    lead_post(
        api, pid, "payment-link", {"link_ref": "https://pay.example/ins", "channel": "WhatsApp"}
    )
    (pc,) = slas(api, pid, "INS_PAYMENT_CONFIRM")
    assert pc["hours"] == 24 and pc["clock"] == "WALL" and pc["state"] == "RUNNING"
    assert sla_services.flag_overdue(now=timezone.now() + timedelta(days=3))["flagged"] >= 1
    assert LeadPayment.objects.get().status == "AWAITING"  # overdue never turns into PAID / FAILED
    # failed payment -> back to link sharing with a new 2h clock
    lead_post(api, pid, "payment", {"status": "FAILED"}, expect=400)
    lead_post(api, pid, "payment", {"status": "FAILED", "note": "Card declined"})
    assert (
        LeadPayment.objects.get().status == "FAILED"
        and slas(api, pid, "INS_PAYMENT_LINK")[-1]["state"] == "RUNNING"
    )
    lead_post(api, pid, "payment-link", {"link_ref": "https://pay.example/ins2"})
    # paid needs the reference; a different amount needs an explanation
    assert (
        "payment_ref"
        in lead_post(api, pid, "payment", {"status": "PAID", "amount": "42000"}, expect=400)[
            "fields"
        ]
    )
    assert (
        "note"
        in lead_post(
            api,
            pid,
            "payment",
            {"status": "PAID", "payment_ref": "UTR-1", "amount": "40000"},
            expect=400,
        )["fields"]
    )
    lead_post(api, pid, "payment", {"status": "PAID", "payment_ref": "UTR-1", "amount": "42000"})
    assert LeadPayment.objects.get().status == "PAID" and [
        e.new_status for e in LeadPayment.objects.get().events.all()
    ] == ["LINK_PENDING", "AWAITING", "FAILED", "AWAITING", "PAID"]
    # payment confirmed is NOT a policy: no client, no credit yet
    assert not SourcingCredit.objects.exists()
    from apps.insurance.models import InsuranceClient, ProspectConversion

    assert not InsuranceClient.objects.exists() and not ProspectConversion.objects.exists()
    payload = {
        "confirm_policy_issued": True,
        "client": {"mobile": "98290 11122", "email": "meera@example.com"},
        "policy": {
            "company": company,
            "policy_number": "TL/2026/0042",
            "premium_amount": "42,000",
            "premium_frequency": "ANNUAL",
            "sum_insured": "1,00,00,000",
            "start_date": "2026-11-01",
            "expiry_date": "2027-10-31",
            "renewal_date": "2027-10-15",
            "policy_issued_on": "2026-11-02",
            "evidence_ref": "policy-copy.pdf",
        },
    }
    done = act(api, pid, "evidence", payload, versioned=False)
    assert done["status"] == "COMPLETED"
    assert SourcingCredit.objects.count() == 1 and SourcingCredit.objects.get().amount == 42000
    again = api.post(f"{SUBMIT}{pid}/evidence/", payload, format="json")
    assert again.json()["already_completed"] is True and SourcingCredit.objects.count() == 1
    kinds = {(c.role, c.kind) for c in LeadWorkCredit.objects.filter(prospect_id=pid)}
    assert {
        ("INSURANCE", "FIRST_TOUCH"),
        ("INSURANCE", "QUOTATION_V1"),
        ("INSURANCE", "QUOTATION_V2"),
        ("INSURANCE", "PAYMENT_LINK"),
        ("INSURANCE", "PAYMENT_CONFIRMED"),
    } <= kinds


def test_a_declined_quotation_closes_as_not_interested_without_credit(
    people, client_for, member, ins_type
):
    pid, api, _, _ = _insurance_started(client_for, member, people, ins_type)
    act(
        api,
        pid,
        "contacts",
        {"contacted_at": earlier(0.01), "outcome": "INTERESTED", "notes": "x"},
        expect=201,
        versioned=False,
    )
    q = lead_post(api, pid, "quotations", {"insurer": "HDFC Life", "premium": "46000"})["lead"][
        "quotations"
    ][0]["id"]
    lead_post(api, pid, "quotation-decision", {"quotation": q, "decision": "DECLINED"}, expect=400)
    w = lead_post(
        api,
        pid,
        "quotation-decision",
        {"quotation": q, "decision": "DECLINED", "note": "Bought elsewhere"},
    )
    assert (
        w["info"]["status"] == "NOT_INTERESTED" and w["info"]["close_reason"] == "Bought elsewhere"
    )
    assert not SourcingCredit.objects.exists() and not LeadPayment.objects.exists()
    assert InsuranceQuotation.objects.get().decision == "DECLINED"


def test_the_source_and_strangers_cannot_work_an_insurance_lead(
    people, client_for, member, ins_type
):
    pid, api, _, _ = _insurance_started(client_for, member, people, ins_type)
    version = ws(api, pid)["version"]
    src = client_for(people["source"])
    stranger = client_for(member("LOAN", name="Outsider"))
    for url, body in [
        ("quotations", {"insurer": "X", "premium": "1"}),
        ("payment-link", {"link_ref": "x"}),
        ("payment", {"status": "PAID", "payment_ref": "x", "amount": "1"}),
        ("quotation-decision", {"quotation": 1, "decision": "ACCEPTED"}),
    ]:
        assert (
            src.post(
                f"{LEADS}{pid}/{url}/", {"version": version, **body}, format="json"
            ).status_code
            == 403
        ), url
        assert (
            stranger.post(
                f"{LEADS}{pid}/{url}/", {"version": version, **body}, format="json"
            ).status_code
            == 404
        ), url
    assert stranger.get(f"{SUBMIT}{pid}/workspace/").status_code == 404
    # the source sees the quotation and payment progress read-only
    assert "quotations" in ws(src, pid)["lead"] and ws(src, pid)["abilities"]["read_only"]


def test_a_payment_reference_cannot_confirm_two_leads(people, client_for, member, ins_type):
    pid, api, _, _ = _insurance_started(client_for, member, people, ins_type)
    # lead 2 for a different person, processed by the same employee
    row2 = _submit(
        client_for(people["source"]),
        {
            "product": "INSURANCE",
            "name": "Other Person",
            "mobile": "97110 22233",
            "insurance_type": ins_type.pk,
        },
    )
    mgr = client_for(
        member(
            "INS", held=(roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER), name="Mgr Two"
        )
    )
    proc2 = LeadStageSla.objects.filter(prospect_id=pid).first().employee
    post(mgr, f"{SUBMIT}{row2['id']}/assign/", {"version": row2["version"], "employee": proc2.pk})
    for lead in (pid, row2["id"]):
        act(
            api,
            lead,
            "contacts",
            {"contacted_at": earlier(0.01), "outcome": "INTERESTED", "notes": "x"},
            expect=201,
            versioned=False,
        )
        q = lead_post(api, lead, "quotations", {"insurer": "HDFC", "premium": "1000"})["lead"][
            "quotations"
        ][0]["id"]
        lead_post(api, lead, "quotation-decision", {"quotation": q, "decision": "ACCEPTED"})
        lead_post(api, lead, "payment-link", {"link_ref": "l"})
    lead_post(api, pid, "payment", {"status": "PAID", "payment_ref": "UTR-SAME", "amount": "1000"})
    r = lead_post(
        api,
        row2["id"],
        "payment",
        {"status": "PAID", "payment_ref": "UTR-SAME", "amount": "1000"},
        expect=400,
    )
    assert "payment_ref" in r["fields"] and LeadPayment.objects.filter(status="PAID").count() == 1


# --- RM submits from a CFS client profile ------------------------------------------------------


def test_an_rm_raises_a_lead_from_an_own_client_profile_without_duplicating_the_client(
    people, client_for, ins_type
):
    p = people
    own = Client.objects.create(
        client_code="CFS-00501",
        name="Asha Verma",
        mobile_raw="9829033344",
        mobile_normalized="9829033344",
        assigned_rm=p["rm"].employee,
        onboarded_at=timezone.now(),
        created_by=p["rm"],
    )
    other = Client.objects.create(
        client_code="CFS-00502",
        name="Not Mine",
        mobile_raw="9829055566",
        mobile_normalized="9829055566",
        assigned_rm=p["rm2"].employee,
        onboarded_at=timezone.now(),
        created_by=p["rm2"],
    )
    rm = client_for(p["rm"])
    row = _submit(
        rm,
        {
            "product": "INSURANCE",
            "existing_client": own.pk,
            "insurance_type": ins_type.pk,
            "estimated_value": "30000",
        },
    )
    assert (
        row["name"] == "Asha Verma"
        and SourcedProspect.objects.get(pk=row["id"]).existing_client_id == own.pk
    )
    w = ws(rm, row["id"])
    assert (
        w["lead"]["origin"] == "RM_CLIENT" and w["lead"]["existing_client"]["code"] == "CFS-00501"
    )
    assert w["info"]["source_employee"]["id"] == p["rm"].employee.pk
    # someone else's client cannot be used (no IDOR), nor a missing one
    for bad in (other.pk, 999999):
        r = rm.post(
            SUBMIT,
            {"product": "INSURANCE", "existing_client": bad, "insurance_type": ins_type.pk},
            format="json",
        )
        assert r.status_code == 400 and "existing_client" in r.json()["fields"]
    # a second open lead for the same person and product is refused
    dup = rm.post(
        SUBMIT,
        {"product": "INSURANCE", "existing_client": own.pk, "insurance_type": ins_type.pk},
        format="json",
    )
    assert dup.status_code == 409
    assert Client.objects.count() == 2  # no client was created by raising leads


# --- guards, listing, concurrency --------------------------------------------------------------


def test_quotation_and_payment_history_cannot_be_rewritten_or_deleted(
    people, client_for, member, ins_type
):
    pid, api, _, _ = _insurance_started(client_for, member, people, ins_type)
    act(
        api,
        pid,
        "contacts",
        {"contacted_at": earlier(0.01), "outcome": "INTERESTED", "notes": "x"},
        expect=201,
        versioned=False,
    )
    lead_post(api, pid, "quotations", {"insurer": "HDFC", "premium": "1000"})
    with pytest.raises(DatabaseError), transaction.atomic():
        InsuranceQuotation.objects.update(premium=1)
    with pytest.raises(DatabaseError), transaction.atomic():
        InsuranceQuotation.objects.all().delete()
    q = InsuranceQuotation.objects.get()
    q.decision = "ACCEPTED"
    q.save(update_fields=["decision"])
    with pytest.raises(DatabaseError), transaction.atomic():
        InsuranceQuotation.objects.update(decision="DECLINED")
    with pytest.raises(DatabaseError), transaction.atomic():
        LeadWorkCredit.objects.all().update(kind="X")
    with pytest.raises(DatabaseError), transaction.atomic():
        LeadWorkCredit.objects.all().delete()


def test_sent_received_and_all_views_are_scoped_in_the_backend(people, client_for, admin_user):
    p = people
    new_lead(client_for, p)
    assert client_for(p["loan"]).get(LEADS, {"view": "received"}).json()["results"] == []
    assert client_for(p["loan"]).get(LEADS, {"view": "sent"}).json()["results"] == []
    assert client_for(p["rm2"]).get(LEADS, {"view": "received"}).json()["results"] == []
    assert client_for(p["rm"]).get(LEADS, {"view": "all"}).status_code == 403
    assert client_for(p["rm"]).get(LEADS, {"view": "bogus"}).status_code == 400
    assert len(client_for(admin_user).get(LEADS, {"view": "all"}).json()["results"]) == 1
    row = client_for(p["source"]).get(LEADS, {"view": "sent"}).json()["results"][0]
    assert (
        row["current_clock"]["stage"] == "RM_FIRST_CONTACT"
        and row["current_clock"]["overdue"] is False
        and row["lead_no"].startswith("LD-")
    )
    assert client_for(p["rm"]).get(LEADS).status_code == 200  # default view is Received


def test_a_stale_version_is_refused_not_applied(people, client_for):
    p = people
    lead = new_lead(client_for, p)
    rm = client_for(p["rm"])
    first_contact(rm, lead["id"])
    r = rm.post(f"{LEADS}{lead['id']}/proposals/", {"version": 1, "product": "SIP"}, format="json")
    assert r.status_code == 409 and not LeadProposal.objects.exists()


# --- contribution report ----------------------------------------------------------------------


def test_contribution_report_counts_each_sale_once_and_is_scoped(people, client_for, admin_user):
    p = people
    _, rid = rm_first_request(client_for, p)  # SIP, will be credited
    ops = client_for(p["ops"])
    post(ops, f"{SUBMIT}{rid}/assign/", {"version": ws(ops, rid)["version"], "claim": True})
    advance_request(ops, rid)
    pending = client_for(p["source"]).get(f"{LEADS}contribution/").json()
    sip = next(x for x in pending["products"] if x["product"] == "SIP")
    assert sip["achieved"] == "0" and sip["pending_count"] == 1 and sip["converted"] == 0
    lead_post(ops, rid, "ops/outcome", {"outcome": "SUCCESS", **sip_evidence()})
    # a Loan prospect of the same source is only pipeline
    _submit(
        client_for(p["source"]),
        {
            "product": "LOAN",
            "name": "Loan Person",
            "mobile": "97110 22233",
            "estimated_value": "900000",
        },
    )
    rep = client_for(p["source"]).get(f"{LEADS}contribution/").json()
    sip = next(x for x in rep["products"] if x["product"] == "SIP")
    loan = next(x for x in rep["products"] if x["product"] == "LOAN")
    assert sip["achieved"] == "25000.00" and sip["converted"] == 1 and sip["pending_count"] == 0
    assert (
        sip["target"] == "30000.00" and sip["remaining"] == "5000.00" and sip["pct"] == "83.3"
    )  # configured target
    assert (
        loan["achieved"] == "0"
        and loan["pending_count"] == 1
        and loan["pending_value"] == "900000.00"
    )
    assert rep["scope"] == "self" and len(rep["employees"]) == 1
    # RM and Operations did the work but own no business credit
    for who in ("rm", "ops"):
        mine = client_for(p[who]).get(f"{LEADS}contribution/").json()
        assert next(x for x in mine["products"] if x["product"] == "SIP")["achieved"] == "0"
        assert mine["work_credits"] and all(
            w["employee"]["id"] == p[who].employee.pk for w in mine["work_credits"]
        )
    adm = client_for(admin_user).get(f"{LEADS}contribution/").json()
    assert adm["scope"] == "all" and adm["employees"][0]["employee"]["full_name"] == "Sonia Source"
    assert {w["role"] for w in adm["work_credits"]} >= {"RM", "OPERATIONS"}
    assert [d["department"] for d in adm["departments"]] == ["OPS"]
    one = (
        client_for(admin_user)
        .get(f"{LEADS}contribution/", {"employee": p["rm"].employee.pk})
        .json()
    )
    assert next(x for x in one["products"] if x["product"] == "SIP")["achieved"] == "0"
