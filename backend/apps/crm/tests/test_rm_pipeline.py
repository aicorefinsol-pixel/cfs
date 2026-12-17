"""RM pipeline (Dec 2026): Interested / Not Interested, one parent per lead or client, product
proposals, follow-up order, calls counted once, conversion keeps the lineage."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.crm import pipeline
from apps.crm.models import (
    Opportunity,
    OpportunityEvent,
    OpportunityProposal,
    OpportunityStage,
    RmActivity,
)
from apps.leads.models import Lead, LeadCall, LeadClosureRequest, LeadStage

P = "/api/v1/crm/pipeline/"
EVID = {"evidence_kind": "CALL_RECORDING", "evidence_ref": "REC-2026-12-0001"}

pytestmark = pytest.mark.django_db


def interested(client_for, rm_emp, lead_id, note=""):
    return client_for(rm_emp.user).post(
        P + "interested/", {"lead": lead_id, "note": note}, format="json"
    )


def test_interested_creates_one_parent_and_keeps_the_lead(assigned_lead, client_for, rm_emp):
    lead_id = assigned_lead()
    r = interested(client_for, rm_emp, lead_id)
    assert r.status_code == 201 and r.json()["created"] is True
    lead = Lead.objects.get(pk=lead_id)
    assert lead.stage == LeadStage.ASSIGNED and lead.assigned_rm_id == rm_emp.pk  # not converted
    opp = Opportunity.objects.get()
    assert opp.lead_id == lead_id and opp.client_id is None and opp.interested_at is not None
    assert opp.product_category.code == "OTHER" and opp.product_category.kpi_bucket == "NONE"


def test_repeat_interested_does_not_duplicate(assigned_lead, client_for, rm_emp):
    lead_id = assigned_lead()
    first = interested(client_for, rm_emp, lead_id).json()["id"]
    r = interested(client_for, rm_emp, lead_id)
    assert r.status_code == 200 and r.json() == {"id": first, "created": False}
    assert Opportunity.objects.count() == 1


def test_interested_requires_the_assigned_rm(assigned_lead, client_for, rm2_emp, dm):
    lead_id = assigned_lead()
    assert interested(client_for, rm2_emp, lead_id).status_code == 404
    assert (
        client_for(dm).post(P + "interested/", {"lead": lead_id}, format="json").status_code == 403
    )
    assert not Opportunity.objects.exists()


def test_not_interested_uses_the_closure_request_and_never_bypasses_approval(
    assigned_lead, client_for, rm_emp, dm
):
    lead_id = assigned_lead()
    opp = interested(client_for, rm_emp, lead_id).json()["id"]
    r = client_for(rm_emp.user).post(
        f"{P}{opp}/not-interested/", {"reason": "Client says no, not now", **EVID}, format="json"
    )
    assert r.status_code == 200, r.content
    assert r.json()["mode"] == "closure_request"
    assert LeadClosureRequest.objects.filter(lead_id=lead_id, status="PENDING").count() == 1
    assert Lead.objects.get(pk=lead_id).stage == LeadStage.ASSIGNED  # still the RM's until approved
    # Dec 2026 lifecycle: the item waits outside the active pipeline until Marketing decides
    assert Opportunity.objects.get(pk=opp).stage == OpportunityStage.NOT_INTERESTED_PENDING


def test_rejected_not_interested_leaves_the_lead_with_the_rm_and_approval_closes_the_item(
    assigned_lead, client_for, rm_emp, dm
):
    lead_id = assigned_lead()
    opp = interested(client_for, rm_emp, lead_id).json()["id"]
    client_for(rm_emp.user).post(
        f"{P}{opp}/not-interested/", {"reason": "Client says no, not now", **EVID}, format="json"
    )
    c = client_for(dm)
    version = c.get(f"/api/v1/leads/{lead_id}/").json()["version"]
    r = c.post(
        f"/api/v1/leads/{lead_id}/closure/decide/",
        {"decision": "REJECT", "version": version, "note": "Call again"},
        format="json",
    )
    assert r.status_code == 200, r.content
    assert Lead.objects.get(pk=lead_id).stage == LeadStage.ASSIGNED
    assert Opportunity.objects.get(pk=opp).stage == OpportunityStage.OPEN
    # a second request, approved this time
    client_for(rm_emp.user).post(
        f"{P}{opp}/not-interested/",
        {"reason": "Client firmly refused again", **EVID},
        format="json",
    )
    version = c.get(f"/api/v1/leads/{lead_id}/").json()["version"]
    assert (
        c.post(
            f"/api/v1/leads/{lead_id}/closure/decide/",
            {"decision": "APPROVE", "version": version},
            format="json",
        ).status_code
        == 200
    )
    assert Lead.objects.get(pk=lead_id).stage == LeadStage.CLOSED
    assert Opportunity.objects.get(pk=opp).stage == OpportunityStage.NOT_INTERESTED  # never LOST


def test_conversion_links_the_same_parent_and_keeps_lineage(
    assigned_lead, convert, client_for, rm_emp
):
    lead_id = assigned_lead()
    opp_id = interested(client_for, rm_emp, lead_id).json()["id"]
    assert convert(lead_id).status_code == 201
    opp = Opportunity.objects.get(pk=opp_id)
    assert opp.lead_id == lead_id and opp.client_id is not None
    assert Opportunity.objects.count() == 1
    assert Lead.objects.get(pk=lead_id).stage == LeadStage.CONVERTED


def test_one_parent_many_products_unique_per_product(assigned_lead, client_for, rm_emp):
    lead_id = assigned_lead()
    opp = interested(client_for, rm_emp, lead_id).json()["id"]
    c = client_for(rm_emp.user)
    for product in ("SIP", "LUMPSUM", "INSURANCE", "LOAN"):
        r = c.post(
            f"{P}{opp}/proposals/", {"product": product, "expected_amount": "50000"}, format="json"
        )
        assert r.status_code == 201, r.content
    assert c.post(f"{P}{opp}/proposals/", {"product": "SIP"}, format="json").status_code == 409
    assert Opportunity.objects.count() == 1 and OpportunityProposal.objects.count() == 4


def test_goal_planning_is_an_activity_not_a_proposal(assigned_lead, client_for, rm_emp):
    opp = interested(client_for, rm_emp, assigned_lead()).json()["id"]
    r = client_for(rm_emp.user).post(
        f"{P}{opp}/goal-planning/", {"note": "Retirement goal"}, format="json"
    )
    assert r.status_code == 201
    assert OpportunityProposal.objects.count() == 0
    assert OpportunityEvent.objects.filter(kind="GOAL_PLANNING").count() == 1


def test_callback_needs_a_future_time_and_not_interested_needs_a_reason(
    assigned_lead, client_for, rm_emp
):
    opp = interested(client_for, rm_emp, assigned_lead()).json()["id"]
    c = client_for(rm_emp.user)
    prop = c.post(f"{P}{opp}/proposals/", {"product": "SIP"}, format="json").json()
    url = f"{P}proposals/{prop['id']}/response/"
    assert c.post(url, {"version": 1, "response": "CALLBACK"}, format="json").status_code == 400
    assert (
        c.post(url, {"version": 1, "response": "NOT_INTERESTED"}, format="json").status_code == 400
    )
    when = (timezone.now() + timedelta(days=2)).isoformat()
    r = c.post(url, {"version": 1, "response": "CALLBACK", "next_followup_at": when}, format="json")
    assert r.status_code == 200 and r.json()["response"] == "CALLBACK"
    # stale version
    assert (
        c.post(
            url, {"version": 1, "response": "CALLBACK", "next_followup_at": when}, format="json"
        ).status_code
        == 409
    )


def test_a_proposal_or_interest_is_never_verified_revenue(assigned_lead, client_for, rm_emp):
    from apps.crm.models import BusinessTransaction

    opp = interested(client_for, rm_emp, assigned_lead()).json()["id"]
    client_for(rm_emp.user).post(
        f"{P}{opp}/proposals/", {"product": "LUMPSUM", "expected_amount": "900000"}, format="json"
    )
    assert not BusinessTransaction.objects.exists()


def test_lead_call_through_the_pipeline_is_one_leadcall_only(assigned_lead, client_for, rm_emp):
    opp = interested(client_for, rm_emp, assigned_lead()).json()["id"]
    r = client_for(rm_emp.user).post(
        f"{P}{opp}/call/", {"outcome": "CONNECTED_INTERESTED", "notes": "spoke"}, format="json"
    )
    assert r.status_code == 201, r.content
    assert r.json()["source"] == "LEAD_CALL"
    assert LeadCall.objects.count() == 1 and RmActivity.objects.count() == 0


def test_client_call_through_the_pipeline_is_one_activity_only(client_obj, client_for, rm_emp):
    opp = (
        client_for(rm_emp.user)
        .post(P + "open-client/", {"client": client_obj.pk}, format="json")
        .json()["id"]
    )
    r = client_for(rm_emp.user).post(
        f"{P}{opp}/call/", {"outcome": "Spoke about SIP"}, format="json"
    )
    assert r.status_code == 201, r.content
    assert r.json()["source"] == "RM_ACTIVITY"
    assert (
        RmActivity.objects.filter(opportunity_id=opp).count() == 1 and LeadCall.objects.count() == 0
    )
    # opening again returns the same parent
    again = client_for(rm_emp.user).post(
        P + "open-client/", {"client": client_obj.pk}, format="json"
    )
    assert again.json() == {"id": opp, "created": False}


def test_followup_order_overdue_today_upcoming_other_one_row_per_parent(
    make_lead, assign, client_for, rm_emp
):
    c = client_for(rm_emp.user)
    ids = []
    for i in range(4):
        lead = make_lead(phone=f"+91 9876500{i:03d}", name=f"Lead {i}")
        assign(lead["id"], rm_emp)
        ids.append(c.post(P + "interested/", {"lead": lead["id"]}, format="json").json()["id"])
    now = timezone.now()
    # overdue / upcoming set through follow-ups; overdue is created by back-dating the event detail
    c.post(
        f"{P}{ids[1]}/followup/", {"due_at": (now + timedelta(days=5)).isoformat()}, format="json"
    )
    c.post(
        f"{P}{ids[2]}/followup/",
        {"due_at": (now + timedelta(minutes=5)).isoformat()},
        format="json",
    )
    c.post(
        f"{P}{ids[2]}/followup/", {"due_at": (now + timedelta(days=9)).isoformat()}, format="json"
    )  # reschedule
    ev = OpportunityEvent.objects.filter(opportunity_id=ids[0]).first()
    OpportunityEvent.objects.bulk_create(
        [
            OpportunityEvent(
                opportunity_id=ids[0],
                kind="FOLLOWUP_SET",
                actor=rm_emp.user,
                detail={"due_at": (now - timedelta(hours=3)).isoformat()},
            )
        ]
    )
    out = pipeline.pipeline_rows(rm_emp.user, now=now)
    by_id = {r["id"]: r for r in out["items"]}
    assert len(out["items"]) == 4
    assert by_id[ids[0]]["bucket"] == "overdue" and by_id[ids[0]]["overdue_seconds"] >= 3 * 3600
    assert (
        by_id[ids[2]]["bucket"] == "upcoming"
    )  # the latest valid follow-up wins, not the earlier one
    assert by_id[ids[3]]["bucket"] == "other"
    order = [r["bucket"] for r in out["items"]]
    assert order == sorted(order, key=lambda b: pipeline.ORDER[b])
    assert ev is not None


def test_future_followup_is_not_a_call(assigned_lead, client_for, rm_emp):
    opp = interested(client_for, rm_emp, assigned_lead()).json()["id"]
    client_for(rm_emp.user).post(
        f"{P}{opp}/followup/",
        {"due_at": (timezone.now() + timedelta(days=1)).isoformat()},
        format="json",
    )
    assert LeadCall.objects.count() == 0 and RmActivity.objects.count() == 0
    row = pipeline.pipeline_rows(rm_emp.user)["items"][0]
    assert row["last_activity_at"] is None


def test_another_rm_cannot_read_or_act_on_the_item(assigned_lead, client_for, rm_emp, rm2_emp):
    opp = interested(client_for, rm_emp, assigned_lead()).json()["id"]
    c2 = client_for(rm2_emp.user)
    assert c2.get(f"{P}{opp}/").status_code == 404
    assert c2.post(f"{P}{opp}/proposals/", {"product": "SIP"}, format="json").status_code == 404
    assert c2.get(P).json()["items"] == []


def test_dm_cannot_use_the_rm_pipeline(dm, client_for):
    assert client_for(dm).get(P).status_code == 403
