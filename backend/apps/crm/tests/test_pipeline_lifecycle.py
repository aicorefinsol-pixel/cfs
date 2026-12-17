"""Dec 2026 (step 2): the DM-lead pipeline lifecycle (ACTIVE / NOT_INTERESTED_PENDING / CONVERTED /
NOT_INTERESTED) is separate from the client-opportunity lifecycle (OPEN / WON / LOST)."""

import pytest
from django.db import IntegrityError, transaction

from apps.crm.models import Opportunity, OpportunityProposal, OpportunityStage
from apps.leads.models import Lead, LeadClosureRequest, LeadStage

P = "/api/v1/crm/pipeline/"
EVID = {"evidence_kind": "CALL_RECORDING", "evidence_ref": "REC-2026-12-0007"}
pytestmark = pytest.mark.django_db


def interested(client_for, rm_emp, lead_id):
    return client_for(rm_emp.user).post(P + "interested/", {"lead": lead_id}, format="json")


def my_lead_ids(client_for, rm_emp):
    body = client_for(rm_emp.user).get("/api/v1/my-leads/").json()
    rows = body["results"] if isinstance(body, dict) else body
    return {r["id"] for r in rows}


def decide(client_for, dm, lead_id, decision, note=""):
    c = client_for(dm)
    version = c.get(f"/api/v1/leads/{lead_id}/").json()["version"]
    return c.post(
        f"/api/v1/leads/{lead_id}/closure/decide/",
        {"decision": decision, "version": version, "note": note},
        format="json",
    )


def request_not_interested(client_for, rm_emp, opp_id, reason="Client clearly refused"):
    return client_for(rm_emp.user).post(
        f"{P}{opp_id}/not-interested/", {"reason": reason, **EVID}, format="json"
    )


# --- L1 DM lead lifecycle ---------------------------------------------------------------------


def test_interested_lead_leaves_assigned_list_and_enters_the_pipeline(
    assigned_lead, client_for, rm_emp
):
    lead_id = assigned_lead()
    assert lead_id in my_lead_ids(client_for, rm_emp)
    opp = interested(client_for, rm_emp, lead_id).json()["id"]
    assert lead_id not in my_lead_ids(client_for, rm_emp)  # gone from the active Assigned list
    rows = client_for(rm_emp.user).get(P).json()["items"]
    assert [r["id"] for r in rows] == [opp] and rows[0]["kind"] == "DM_LEAD"
    assert rows[0]["lifecycle"] == "ACTIVE" and rows[0]["allowed_outcomes"] == [
        "CONVERT",
        "NOT_INTERESTED",
    ]
    lead = Lead.objects.get(pk=lead_id)
    assert lead.stage == LeadStage.ASSIGNED and lead.assigned_rm_id == rm_emp.pk  # not converted
    # the deep link still resolves (detail / call endpoints use the full own-leads scope)
    assert client_for(rm_emp.user).get(f"/api/v1/my-leads/{lead_id}/").status_code == 200


def test_repeated_interested_keeps_one_parent_and_the_db_forbids_a_second_live_one(
    assigned_lead, client_for, rm_emp
):
    lead_id = assigned_lead()
    first = interested(client_for, rm_emp, lead_id).json()["id"]
    assert interested(client_for, rm_emp, lead_id).json() == {"id": first, "created": False}
    opp = Opportunity.objects.get(pk=first)
    with pytest.raises(IntegrityError), transaction.atomic():
        Opportunity.objects.create(
            rm=opp.rm,
            lead=opp.lead,
            product_category=opp.product_category,
            pipeline_origin="DM_LEAD",
            created_by=opp.created_by,
        )


def test_pending_closure_is_outside_the_active_pipeline_and_the_assigned_list(
    assigned_lead, client_for, rm_emp
):
    lead_id = assigned_lead()
    opp = interested(client_for, rm_emp, lead_id).json()["id"]
    assert request_not_interested(client_for, rm_emp, opp).status_code == 200
    body = client_for(rm_emp.user).get(P).json()
    assert body["items"] == [] and [r["id"] for r in body["pending_closure"]] == [opp]
    assert body["counts"]["pending_closure"] == 1 and body["counts"]["lead_pipeline"] == 0
    assert Opportunity.objects.get(pk=opp).stage == OpportunityStage.NOT_INTERESTED_PENDING
    assert lead_id not in my_lead_ids(client_for, rm_emp)  # it is in the pending section, not twice


def test_rejection_restores_the_same_parent_to_active(assigned_lead, client_for, rm_emp, dm):
    lead_id = assigned_lead()
    opp = interested(client_for, rm_emp, lead_id).json()["id"]
    request_not_interested(client_for, rm_emp, opp)
    assert decide(client_for, dm, lead_id, "REJECT", "Call the client again").status_code == 200
    o = Opportunity.objects.get(pk=opp)
    assert o.stage == OpportunityStage.OPEN and o.closed_at is None
    assert Opportunity.objects.count() == 1  # never a duplicate parent
    assert [r["id"] for r in client_for(rm_emp.user).get(P).json()["items"]] == [opp]
    assert (
        LeadClosureRequest.objects.filter(lead_id=lead_id, status="REJECTED").count() == 1
    )  # history kept


def test_approval_marks_not_interested_never_lost_and_keeps_history(
    assigned_lead, client_for, rm_emp, dm
):
    lead_id = assigned_lead()
    opp = interested(client_for, rm_emp, lead_id).json()["id"]
    request_not_interested(client_for, rm_emp, opp)
    assert decide(client_for, dm, lead_id, "APPROVE").status_code == 200
    o = Opportunity.objects.get(pk=opp)
    assert o.stage == OpportunityStage.NOT_INTERESTED and o.closed_at is not None
    assert Lead.objects.get(pk=lead_id).stage == LeadStage.CLOSED
    changes = list(o.stage_changes.values_list("new_stage", flat=True))
    assert changes == ["OPEN", "NOT_INTERESTED_PENDING", "NOT_INTERESTED"]
    body = client_for(rm_emp.user).get(P).json()
    assert body["items"] == [] and body["pending_closure"] == []


def test_a_closure_filed_from_the_lead_page_also_moves_the_parent(
    assigned_lead, client_for, rm_emp, dm
):
    lead_id = assigned_lead()
    opp = interested(client_for, rm_emp, lead_id).json()["id"]
    r = client_for(rm_emp.user).post(
        f"/api/v1/my-leads/{lead_id}/closure-request/",
        {"reason": "Not interested", **EVID},
        format="json",
    )
    assert r.status_code in (200, 201), r.content
    assert Opportunity.objects.get(pk=opp).stage == OpportunityStage.NOT_INTERESTED_PENDING


def test_conversion_is_terminal_converted_and_does_not_open_a_client_opportunity(
    assigned_lead, client_for, rm_emp, convert
):
    lead_id = assigned_lead()
    opp_id = interested(client_for, rm_emp, lead_id).json()["id"]
    assert convert(lead_id).status_code == 201
    opp = Opportunity.objects.get(pk=opp_id)
    assert opp.stage == OpportunityStage.CONVERTED and opp.closed_at is not None
    assert opp.lead_id == lead_id and opp.client_id is not None  # lineage kept
    assert Opportunity.objects.count() == 1  # no second opportunity was created automatically
    assert client_for(rm_emp.user).get(P).json()["items"] == []
    d = client_for(rm_emp.user).get(f"{P}{opp_id}/").json()
    assert d["lifecycle"] == "CONVERTED" and d["allowed_outcomes"] == []  # read-only resume
    # the future opportunity is opened explicitly through the existing-client workflow
    r = client_for(rm_emp.user).post(P + "open-client/", {"client": opp.client_id}, format="json")
    assert r.status_code == 201 and Opportunity.objects.count() == 2


def test_conversion_with_a_pending_closure_cancels_it_and_converts(
    assigned_lead, client_for, rm_emp, convert
):
    lead_id = assigned_lead()
    opp_id = interested(client_for, rm_emp, lead_id).json()["id"]
    request_not_interested(client_for, rm_emp, opp_id)
    assert convert(lead_id).status_code == 201
    assert Opportunity.objects.get(pk=opp_id).stage == OpportunityStage.CONVERTED


def test_product_not_interested_does_not_close_the_lead(assigned_lead, client_for, rm_emp):
    opp = interested(client_for, rm_emp, assigned_lead()).json()["id"]
    c = client_for(rm_emp.user)
    sip = c.post(f"{P}{opp}/proposals/", {"product": "SIP"}, format="json").json()
    loan = c.post(f"{P}{opp}/proposals/", {"product": "LOAN"}, format="json").json()
    r = c.post(
        f"{P}proposals/{sip['id']}/response/",
        {"version": sip["version"], "response": "NOT_INTERESTED", "objection": "Prefers FD"},
        format="json",
    )
    assert r.status_code == 200 and r.json()["response"] == "NOT_INTERESTED"
    assert Opportunity.objects.get(pk=opp).stage == OpportunityStage.OPEN
    assert OpportunityProposal.objects.get(pk=loan["id"]).response == "PENDING"
    assert not LeadClosureRequest.objects.exists()


def test_lead_pipeline_never_exposes_won_or_lost(assigned_lead, client_for, rm_emp):
    opp = interested(client_for, rm_emp, assigned_lead()).json()["id"]
    c = client_for(rm_emp.user)
    for outcome in ("WON", "LOST"):
        r = c.post(f"{P}{opp}/close/", {"outcome": outcome, "reason": "x"}, format="json")
        assert r.status_code == 409, r.content
    assert Opportunity.objects.get(pk=opp).stage == OpportunityStage.OPEN
    # the generic CRM close endpoint is closed to lead items as well
    from apps.crm.services import CrmStateError, close_opportunity

    o = Opportunity.objects.get(pk=opp)
    with pytest.raises(CrmStateError):
        close_opportunity(actor=rm_emp.user, opportunity_id=o.pk, version=o.version, stage="WON")


def test_the_database_forbids_a_lead_item_in_won_or_lost(assigned_lead, client_for, rm_emp):
    opp = interested(client_for, rm_emp, assigned_lead()).json()["id"]
    with pytest.raises(IntegrityError), transaction.atomic():
        from django.utils import timezone

        Opportunity.objects.filter(pk=opp).update(stage="WON", closed_at=timezone.now())


# --- L2 existing-client opportunities ---------------------------------------------------------


def test_client_opportunity_keeps_open_won_lost(client_obj, client_for, rm_emp):
    c = client_for(rm_emp.user)
    r = c.post(P + "open-client/", {"client": client_obj.pk}, format="json")
    assert r.status_code == 201
    opp = r.json()["id"]
    row = c.get(P).json()["items"][0]
    assert (
        row["kind"] == "CLIENT"
        and row["lifecycle"] == "OPEN"
        and row["allowed_outcomes"] == ["WON", "LOST"]
    )
    # LOST needs a reason, WON does not; a state outside the client lifecycle is refused
    assert c.post(f"{P}{opp}/close/", {"outcome": "LOST"}, format="json").status_code == 400
    assert (
        c.post(f"{P}{opp}/close/", {"outcome": "NOT_INTERESTED"}, format="json").status_code == 400
    )
    r = c.post(f"{P}{opp}/close/", {"outcome": "WON"}, format="json")
    assert r.status_code == 200 and r.json()["stage"] == "WON"
    assert c.get(P).json()["items"] == []
    # a closed item cannot be closed again
    assert (
        c.post(f"{P}{opp}/close/", {"outcome": "LOST", "reason": "late"}, format="json").status_code
        == 409
    )


def test_client_opportunity_lost_with_reason_and_history(client_obj, client_for, rm_emp):
    c = client_for(rm_emp.user)
    opp = c.post(P + "open-client/", {"client": client_obj.pk}, format="json").json()["id"]
    r = c.post(
        f"{P}{opp}/close/", {"outcome": "LOST", "reason": "Went with another firm"}, format="json"
    )
    assert r.status_code == 200 and r.json()["stage"] == "LOST"
    o = Opportunity.objects.get(pk=opp)
    assert o.close_reason == "Went with another firm"
    assert list(o.stage_changes.values_list("new_stage", flat=True)) == ["OPEN", "LOST"]
    # a client item can never enter a lead state
    with pytest.raises(IntegrityError), transaction.atomic():
        Opportunity.objects.filter(pk=opp).update(stage="CONVERTED")
