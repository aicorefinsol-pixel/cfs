"""RM pipeline services (apps.crm.pipeline) called directly: permission and input refusals, the
concurrent-parent fallback, client-item outcomes, product answers, the carrier settlement when an
item closes, the follow-up resolution across the call stores, the detail view of a client item
and the cross-store call links. The downstream workflows are the real ones (nothing mocked)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.core.errors import ConflictError, FieldValidationError
from apps.crm import pipeline
from apps.crm import services as crm
from apps.crm.models import (
    CallLink,
    Opportunity,
    OpportunityEvent,
    OpportunityProposal,
    OpportunityStage,
    ProductCategory,
)
from apps.leads.models import LeadClosureRequest
from apps.sourcing.models import SourcedProspect

pytestmark = pytest.mark.django_db
EVID = {"evidence_kind": "CALL_RECORDING", "evidence_ref": "REC-2026-12-0099"}


@pytest.fixture
def lead_opp(assigned_lead, rm_emp):
    opp, created = pipeline.mark_interested(
        actor=rm_emp.user, lead_id=assigned_lead(phone="+91 98765 33333")
    )
    assert created
    return opp


@pytest.fixture
def client_opp(client_obj, rm_emp):
    opp, created = pipeline.open_for_client(actor=rm_emp.user, client_id=client_obj.pk)
    assert created
    return opp


def _propose(rm_emp, opp, product, **kw):
    return pipeline.propose_product(actor=rm_emp.user, opportunity_id=opp.pk, product=product, **kw)


def _answer(rm_emp, prop, response, **kw):
    return pipeline.record_response(
        actor=rm_emp.user, proposal_id=prop.pk, version=prop.version, response=response, **kw
    )


# --- permissions and input ---------------------------------------------------------------------


def test_a_user_without_the_work_permission_is_refused_before_any_lookup(mis):
    with pytest.raises(crm.CrmNotAllowed):
        pipeline.mark_interested(actor=mis, lead_id=999999)
    with pytest.raises(crm.CrmNotAllowed):
        pipeline.link_calls(actor=mis, items=[("LEAD_CALL", 1), ("RM_ACTIVITY", 2)])


def test_amounts_must_be_non_negative_numbers(rm_emp, client_obj):
    for raw, message in (("abc", "Enter a number."), ("-5", "It cannot be negative.")):
        with pytest.raises(FieldValidationError) as err:
            pipeline.open_for_client(
                actor=rm_emp.user, client_id=client_obj.pk, potential_value=raw
            )
        assert err.value.fields == {"potential_value": [message]}
    assert not Opportunity.objects.exists()
    opp, _ = pipeline.open_for_client(
        actor=rm_emp.user, client_id=client_obj.pk, potential_value="2500.5", notes=" hi "
    )
    assert opp.potential_value == Decimal("2500.5") and opp.notes == "hi"


def test_without_the_neutral_category_no_parent_is_opened(rm_emp, client_obj):
    ProductCategory.objects.filter(code="OTHER").update(code="OTHER_GONE")
    with pytest.raises(crm.CrmStateError) as err:
        pipeline.open_for_client(actor=rm_emp.user, client_id=client_obj.pk)
    assert "category OTHER is missing" in err.value.message
    assert not Opportunity.objects.exists()


def test_an_unknown_opportunity_or_proposal_is_not_found(rm_emp, rm2_emp, lead_opp):
    with pytest.raises(crm.CrmNotFound):
        pipeline.set_followup(
            actor=rm2_emp.user,
            opportunity_id=lead_opp.pk,
            due_at=timezone.now() + timedelta(days=1),
        )
    prop = _propose(rm_emp, lead_opp, "SIP")
    with pytest.raises(crm.CrmNotFound):
        pipeline.record_response(
            actor=rm2_emp.user, proposal_id=prop.pk, version=1, response="CALLBACK"
        )


# --- Interested / Not Interested -----------------------------------------------------------------


def test_interested_is_refused_while_a_not_interested_request_is_pending(rm_emp, lead_opp):
    out = pipeline.not_interested(
        actor=rm_emp.user, opportunity_id=lead_opp.pk, reason="Client clearly refused", **EVID
    )
    assert out["mode"] == "closure_request"
    assert LeadClosureRequest.objects.get(pk=out["closure_request"]).status == "PENDING"
    with pytest.raises(crm.CrmStateError) as err:
        pipeline.mark_interested(actor=rm_emp.user, lead_id=lead_opp.lead_id)
    assert "pending" in err.value.message
    assert Opportunity.objects.count() == 1


def test_a_concurrent_live_parent_is_returned_instead_of_a_second_one(rm_emp, lead_opp):
    # the parent is live but no longer OPEN (as when a concurrent request moved it): the insert
    # hits the one-live-parent-per-lead index and the existing parent is returned
    Opportunity.objects.filter(pk=lead_opp.pk).update(stage=OpportunityStage.NOT_INTERESTED_PENDING)
    again, created = pipeline.mark_interested(actor=rm_emp.user, lead_id=lead_opp.lead_id)
    assert (again.pk, created) == (lead_opp.pk, False)
    assert Opportunity.objects.count() == 1


def test_overall_not_interested_on_a_client_item_closes_it_lost(rm_emp, client_opp):
    out = pipeline.not_interested(
        actor=rm_emp.user, opportunity_id=client_opp.pk, reason="Moved abroad"
    )
    assert out["mode"] == "closed"
    stored = Opportunity.objects.get(pk=client_opp.pk)
    assert (stored.stage, stored.close_reason) == ("LOST", "Moved abroad")
    assert OpportunityEvent.objects.filter(opportunity=stored, kind="LOST").count() == 1
    with pytest.raises(crm.CrmStateError):  # closed items take no more work
        _propose(rm_emp, stored, "SIP")


def test_a_client_item_closes_only_won_or_lost(rm_emp, client_opp, lead_opp):
    with pytest.raises(FieldValidationError) as err:
        pipeline.close_client_item(
            actor=rm_emp.user, opportunity_id=client_opp.pk, outcome="CONVERT"
        )
    assert err.value.fields == {"outcome": ["Choose WON or LOST."]}
    with pytest.raises(crm.CrmStateError):
        pipeline.close_client_item(actor=rm_emp.user, opportunity_id=lead_opp.pk, outcome="WON")
    assert Opportunity.objects.get(pk=client_opp.pk).stage == "OPEN"


# --- proposals and answers -----------------------------------------------------------------------


def test_proposal_and_answer_refusals(rm_emp, lead_opp):
    with pytest.raises(FieldValidationError) as product:
        _propose(rm_emp, lead_opp, "GOLD")
    assert "product" in product.value.fields
    prop = _propose(rm_emp, lead_opp, "SIP", expected_amount="1000")
    with pytest.raises(FieldValidationError) as response:
        _answer(rm_emp, prop, "MAYBE")
    assert "response" in response.value.fields
    later = timezone.now() + timedelta(days=3)
    callback = _answer(
        rm_emp,
        prop,
        "CALLBACK",
        next_followup_at=later,
        expected_amount="2500",
        interest_level="MEDIUM",
    )
    assert (callback.response, callback.expected_amount, callback.version) == (
        "CALLBACK",
        Decimal("2500"),
        2,
    )
    assert callback.next_followup_at == later and callback.interest_level == "MEDIUM"
    refused = _answer(rm_emp, callback, "NOT_INTERESTED", objection=" Prefers FD ")
    assert refused.objection == "Prefers FD" and refused.next_followup_at is None
    with pytest.raises(crm.CrmStateError) as final:
        _answer(rm_emp, refused, "INTERESTED")
    assert "already recorded" in final.value.message
    assert not SourcedProspect.objects.exists()


def test_a_follow_up_needs_a_future_time(rm_emp, lead_opp):
    for due in (None, timezone.now() - timedelta(minutes=1)):
        with pytest.raises(FieldValidationError) as err:
            pipeline.set_followup(actor=rm_emp.user, opportunity_id=lead_opp.pk, due_at=due)
        assert "due_at" in err.value.fields
    assert not OpportunityEvent.objects.filter(kind="FOLLOWUP_SET").exists()


def test_goal_planning_stores_the_goal_figures(rm_emp, client_opp):
    ev = pipeline.record_goal_planning(
        actor=rm_emp.user,
        opportunity_id=client_opp.pk,
        note="Retirement",
        goal={
            "goal_name": " Retire at 55 ",
            "target_amount": "5000000",
            "horizon_years": "12",
            "target_date": "2038-04-01",
        },
    )
    assert ev.detail == {
        "goal_name": "Retire at 55",
        "purpose": "",
        "target_amount": "5000000",
        "target_date": "2038-04-01",
        "horizon_years": "12",
        "preferences": "",
    }
    with pytest.raises(FieldValidationError) as err:
        pipeline.record_goal_planning(
            actor=rm_emp.user, opportunity_id=client_opp.pk, goal={"horizon_years": "-1"}
        )
    assert "horizon_years" in err.value.fields
    detail = pipeline.detail(rm_emp.user, client_opp.pk)
    assert [g["goal_name"] for g in detail["goal_planning"]] == ["Retire at 55"]


# --- carrier settlement --------------------------------------------------------------------------


def _sip_request(rm_emp, opp):
    prop = _answer(rm_emp, _propose(rm_emp, opp, "SIP", expected_amount="5000"), "INTERESTED")
    assert prop.request_id is not None
    return prop.request


def test_closing_won_after_the_request_completed_completes_the_carrier(rm_emp, client_opp):
    request = _sip_request(rm_emp, client_opp)
    carrier = request.parent
    assert carrier.existing_client_id == client_opp.client_id and carrier.mobile == "9876543210"
    SourcedProspect.objects.filter(pk=request.pk).update(status="COMPLETED")
    pipeline.close_client_item(actor=rm_emp.user, opportunity_id=client_opp.pk, outcome="WON")
    carrier.refresh_from_db()
    assert (carrier.status, carrier.stage) == ("COMPLETED", "VERIFIED")
    assert carrier.closed_at is not None and carrier.close_reason == ""


def test_closing_lost_after_the_request_failed_fails_the_carrier(rm_emp, client_opp):
    request = _sip_request(rm_emp, client_opp)
    carrier = request.parent
    SourcedProspect.objects.filter(pk=request.pk).update(status="FAILED")
    pipeline.not_interested(actor=rm_emp.user, opportunity_id=client_opp.pk, reason="No funds")
    carrier.refresh_from_db()
    assert (carrier.status, carrier.stage) == ("FAILED", "NOT_INTERESTED")
    assert carrier.close_reason == "Pipeline item closed"


def test_an_open_request_keeps_the_carrier_open(rm_emp, client_opp):
    request = _sip_request(rm_emp, client_opp)
    pipeline.close_client_item(
        actor=rm_emp.user, opportunity_id=client_opp.pk, outcome="LOST", reason="Changed mind"
    )
    carrier = SourcedProspect.objects.get(pk=request.parent_id)
    assert carrier.status == "ASSIGNED" and carrier.closed_at is None
    # the request keeps its own workflow
    assert SourcedProspect.objects.get(pk=request.pk).status == request.status


# --- follow-up resolution, calls and detail -------------------------------------------------------


def test_the_latest_record_decides_the_follow_up_bucket(rm_emp, lead_opp, client_opp):
    now = timezone.now()
    # lead item: a follow-up was set, then a real call that left none -> "other"
    pipeline.set_followup(
        actor=rm_emp.user, opportunity_id=lead_opp.pk, due_at=now + timedelta(hours=2)
    )
    call = pipeline.log_call(
        actor=rm_emp.user, opportunity_id=lead_opp.pk, outcome="CONNECTED_INTERESTED"
    )
    assert call["source"] == "LEAD_CALL"
    # client item: a call leaving tomorrow's follow-up, then a CALLBACK answer in 5 days
    pipeline.log_call(
        actor=rm_emp.user,
        opportunity_id=client_opp.pk,
        outcome="Spoke",
        next_followup_at=now + timedelta(days=1, hours=1),
    )
    prop = _propose(rm_emp, client_opp, "LUMPSUM")
    due = now + timedelta(days=5)
    _answer(rm_emp, prop, "CALLBACK", next_followup_at=due)
    rows = pipeline.pipeline_rows(rm_emp.user)
    by_id = {r["id"]: r for r in rows["items"]}
    lead_row, client_row = by_id[lead_opp.pk], by_id[client_opp.pk]
    assert (lead_row["bucket"], lead_row["followup_at"], lead_row["followup_source"]) == (
        "other",
        None,
        "",
    )
    assert lead_row["last_activity_at"] is not None and lead_row["kind"] == "DM_LEAD"
    assert (client_row["bucket"], client_row["followup_at"], client_row["followup_source"]) == (
        "upcoming",
        due,
        "PROPOSAL",
    )
    assert client_row["allowed_outcomes"] == ["WON", "LOST"] and client_row["products"] == [
        "LUMPSUM"
    ]
    assert [r["id"] for r in rows["items"]] == [client_opp.pk, lead_opp.pk]  # upcoming, other
    assert rows["counts"]["lead_pipeline"] == 1 and rows["counts"]["client_opportunities"] == 1


def test_a_client_item_detail_lists_its_calls_only(rm_emp, client_opp):
    first = pipeline.log_call(actor=rm_emp.user, opportunity_id=client_opp.pk, outcome="One")
    second = pipeline.log_call(actor=rm_emp.user, opportunity_id=client_opp.pk, outcome="Two")
    detail = pipeline.detail(rm_emp.user, client_opp.pk)
    assert [c["id"] for c in detail["calls"]] == [second["id"], first["id"]]  # newest first
    assert {c["source"] for c in detail["calls"]} == {"RM_ACTIVITY"}
    assert (detail["kind"], detail["lifecycle"], detail["lead_id"]) == ("CLIENT", "OPEN", None)
    assert detail["allowed_outcomes"] == ["WON", "LOST"]
    pipeline.close_client_item(actor=rm_emp.user, opportunity_id=client_opp.pk, outcome="WON")
    closed = pipeline.detail(rm_emp.user, client_opp.pk)
    assert closed["allowed_outcomes"] == [] and closed["lifecycle"] == "WON"
    assert closed["bucket"] == "other" and closed["followup_at"] is None


def test_the_pending_closure_list_names_the_request(rm_emp, lead_opp):
    pipeline.not_interested(
        actor=rm_emp.user, opportunity_id=lead_opp.pk, reason="Client clearly refused", **EVID
    )
    rows = pipeline.pending_closure_rows(rm_emp.user)
    assert len(rows) == 1
    assert rows[0]["id"] == lead_opp.pk and rows[0]["reason"] == "Client clearly refused"
    assert rows[0]["requested_at"] is not None and rows[0]["lifecycle"] == "NOT_INTERESTED_PENDING"
    assert pipeline.pipeline_rows(rm_emp.user)["counts"]["pending_closure"] == 1


def test_lifecycle_names_and_legacy_rows(lead_opp, client_opp):
    assert pipeline.lifecycle_state(lead_opp) == "ACTIVE"
    assert pipeline.lifecycle_state(client_opp) == "OPEN"
    legacy = Opportunity(pipeline_origin="", lead_id=lead_opp.lead_id, stage="OPEN")
    assert pipeline._kind(legacy) == "DM_LEAD"
    unknown = Opportunity(pipeline_origin="CLIENT", stage="SOMETHING")
    assert pipeline.lifecycle_state(unknown) == "SOMETHING"


def test_calls_from_different_stores_are_linked_once(rm_emp, lead_opp, client_opp):
    a = pipeline.log_call(actor=rm_emp.user, opportunity_id=lead_opp.pk, outcome="NO_ANSWER")
    b = pipeline.log_call(actor=rm_emp.user, opportunity_id=client_opp.pk, outcome="Spoke")
    c = pipeline.log_call(actor=rm_emp.user, opportunity_id=client_opp.pk, outcome="Again")
    for bad in ([("LEAD_CALL", a["id"])], [("LEAD_CALL", a["id"]), ("FAX", b["id"])]):
        with pytest.raises(FieldValidationError) as err:
            pipeline.link_calls(actor=rm_emp.user, items=bad)
        assert "items" in err.value.fields
    # a duplicated pair counts once, and one item is not enough
    with pytest.raises(FieldValidationError):
        pipeline.link_calls(actor=rm_emp.user, items=[("LEAD_CALL", a["id"])] * 2)
    key = pipeline.link_calls(
        actor=rm_emp.user,
        items=[("LEAD_CALL", a["id"]), ("RM_ACTIVITY", b["id"])],
        reason="Same call",
    )
    again = pipeline.link_calls(
        actor=rm_emp.user, items=[("RM_ACTIVITY", b["id"]), ("RM_ACTIVITY", c["id"])]
    )
    assert again == key  # joins the existing link instead of a new one
    assert sorted(
        CallLink.objects.filter(canonical_key=key).values_list("source", "source_id")
    ) == (sorted([("LEAD_CALL", a["id"]), ("RM_ACTIVITY", b["id"]), ("RM_ACTIVITY", c["id"])]))
    assert AuditLog.objects.filter(action="crm.call_linked").count() == 2


def test_a_stale_proposal_version_is_refused(rm_emp, lead_opp):
    prop = _propose(rm_emp, lead_opp, "LOAN")
    with pytest.raises(ConflictError) as err:
        pipeline.record_response(
            actor=rm_emp.user, proposal_id=prop.pk, version=9, response="CALLBACK"
        )
    assert err.value.code == "version_conflict"
    assert OpportunityProposal.objects.get(pk=prop.pk).response == "PENDING"


def test_a_second_open_request_for_the_same_client_and_product_is_refused(
    rm_emp, client_obj, client_opp
):
    first = _answer(
        rm_emp, _propose(rm_emp, client_opp, "LOAN"), "INTERESTED", extra={"loan_need": "Home loan"}
    )
    request = first.request
    assert request.product == "LOAN" and request.existing_client_id == client_obj.pk
    assert request.origin_lead_id is None  # a client item has no lead lineage
    pipeline.close_client_item(actor=rm_emp.user, opportunity_id=client_opp.pk, outcome="WON")
    second_opp, created = pipeline.open_for_client(actor=rm_emp.user, client_id=client_obj.pk)
    assert created and second_opp.pk != client_opp.pk
    prop = _propose(rm_emp, second_opp, "LOAN")
    with pytest.raises(crm.CrmStateError) as err:
        _answer(rm_emp, prop, "INTERESTED", extra={"loan_need": "Car loan"})
    assert "already exists" in err.value.message
    assert SourcedProspect.objects.filter(product="LOAN").count() == 1


def test_an_interested_answer_needs_a_ten_digit_mobile_for_the_carrier(rm_emp, client_opp):
    from apps.clients.models import Client

    Client.objects.filter(pk=client_opp.client_id).update(
        mobile_raw="98765", mobile_normalized="98765"
    )
    prop = _propose(rm_emp, client_opp, "SIP")
    with pytest.raises(FieldValidationError) as err:
        _answer(rm_emp, prop, "INTERESTED")
    assert err.value.fields == {"mobile": ["The lead needs a 10-digit mobile number."]}
    assert OpportunityProposal.objects.get(pk=prop.pk).response == "PENDING"
    assert not SourcedProspect.objects.exists()
