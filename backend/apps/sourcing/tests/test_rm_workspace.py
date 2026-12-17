"""RM Workspace (Dec 2026): the combined follow-up dashboard
(GET /rm-workspace/follow-ups/), the lead journey read model,
and the FOLLOW_UP stage simplification.
The two follow-up models stay separate; only the read is joined."""

from datetime import UTC, timedelta

import pytest
from django.utils import timezone

from apps.leads.models import Lead, LeadAssignment, LeadCall
from apps.sourcing import journey, stages
from apps.sourcing.models import FollowUpStatus, SourcedProspect, SourcingFollowUp

from .conftest import SUBMIT
from .test_sourcing_flow import _submit
from .test_workflow import act, earlier, people, ws  # noqa: F401

pytestmark = pytest.mark.django_db
URL = "/api/v1/rm-workspace/follow-ups/"
LEADS = "/api/v1/lead-management/"


def _dm_lead(rm_user, when, *, name="Asha Verma", assigned=True):
    emp = rm_user.employee
    lead = Lead.objects.create(
        name=name,
        phone_raw="+91 98765 43210",
        phone_normalized="9876543210",
        stage="ASSIGNED",
        assigned_rm=emp,
        assigned_at=timezone.now(),
        created_by=rm_user,
    )
    a = LeadAssignment.objects.create(
        lead=lead, rm=emp, assigned_by=rm_user, ended_at=None if assigned else timezone.now()
    )
    call = LeadCall.objects.create(
        lead=lead,
        assignment=a,
        logged_by=rm_user,
        called_at=when - timedelta(days=2),
        outcome="BUSY_CALL_BACK",
        next_followup_at=when,
    )
    return lead, call


def _business(client, rm, name="Meera Kapoor"):
    row = _submit(
        client,
        {
            "product": "SIP",
            "name": name,
            "mobile": "98290 11122",
            "estimated_value": "500000",
            "assigned_rm": rm.employee.pk,
        },
    )
    return row["id"]


def _callback(rm_api, lead, when):
    act(
        rm_api,
        lead,
        "contacts",
        {"contacted_at": earlier(0.01), "outcome": "INTERESTED", "notes": "Spoke"},
        expect=201,
        versioned=False,
    )
    r = rm_api.post(
        f"{LEADS}{lead}/proposals/",
        {"version": ws(rm_api, lead)["version"], "product": "SIP"},
        format="json",
    )
    assert r.status_code == 200, r.content
    prop = r.json()["lead"]["proposals"][0]["id"]
    r = rm_api.post(
        f"{LEADS}{lead}/proposals/{prop}/response/",
        {
            "version": ws(rm_api, lead)["version"],
            "response": "CALLBACK",
            "objection": "Call after Diwali",
            "next_followup_at": when.isoformat(),
        },
        format="json",
    )
    assert r.status_code == 200, r.content


def test_permissions_anonymous_and_non_rm_are_refused(api_client, client_for, people):
    assert api_client.get(URL).status_code in (401, 403)
    assert client_for(people["ops"]).get(URL).status_code == 403


def test_dm_and_business_are_combined_sorted_and_classified_by_the_server(client_for, people):
    rm = people["rm"]
    now = timezone.now()
    _dm_lead(rm, now - timedelta(hours=3))
    lead = _business(client_for(people["source"]), rm)
    SourcingFollowUp.objects.create(
        prospect_id=lead,
        due_at=now - timedelta(hours=5),
        note="Call back",
        assigned_employee=rm.employee,
        created_by=rm,
    )
    SourcingFollowUp.objects.create(
        prospect_id=lead,
        due_at=now + timedelta(days=3),
        note="Later",
        assigned_employee=rm.employee,
        created_by=rm,
    )
    body = client_for(rm).get(URL).json()
    assert set(body) == {"as_of", "counts", "overdue", "today", "upcoming"}
    assert body["counts"]["overdue"] == 2 and body["counts"]["upcoming"] == 1
    assert [r["lead_type"] for r in body["overdue"]] == [
        "BUSINESS",
        "DM_ASSIGNED",
    ]  # earliest due first
    row = body["overdue"][0]
    assert row["followup_id"] and row["call_id"] is None and row["note"] == "Call back"
    assert body["overdue"][1]["call_id"] and body["overdue"][1]["followup_id"] is None
    assert body["upcoming"][0]["lead_type"] == "BUSINESS"


def test_a_proposal_callback_appears_once(client_for, people):
    rm = people["rm"]
    lead = _business(client_for(people["source"]), rm)
    _callback(client_for(rm), lead, timezone.now() + timedelta(days=2))
    rows = [r for k in ("overdue", "today", "upcoming") for r in client_for(rm).get(URL).json()[k]]
    assert len([r for r in rows if r["lead_id"] == lead]) == 1


def test_only_my_own_rows_are_returned(client_for, people):
    rm, other = people["rm"], people["rm2"]
    _dm_lead(other, timezone.now() + timedelta(days=1), name="Private Client")
    lead = _business(client_for(people["source"]), other)
    SourcingFollowUp.objects.create(
        prospect_id=lead,
        due_at=timezone.now() + timedelta(days=1),
        note="Not mine",
        assigned_employee=other.employee,
        created_by=other,
    )
    body = client_for(rm).get(URL).json()
    assert body["counts"] == {"overdue": 0, "today": 0, "upcoming": 0}
    assert "Private Client" not in str(body) and "Not mine" not in str(body)


def test_closed_voided_and_reassigned_rows_are_excluded(client_for, people):
    rm = people["rm"]
    lead = _business(client_for(people["source"]), rm)
    done = SourcingFollowUp.objects.create(
        prospect_id=lead,
        due_at=timezone.now() - timedelta(hours=1),
        note="done",
        assigned_employee=rm.employee,
        created_by=rm,
        status=FollowUpStatus.COMPLETED,
        closed_at=timezone.now(),
        closed_by=rm,
        outcome="Spoke",
    )
    assert done.status != FollowUpStatus.PENDING
    SourcedProspect.objects.filter(pk=lead).update(status="CANCELLED")
    SourcingFollowUp.objects.create(
        prospect_id=lead,
        due_at=timezone.now() - timedelta(hours=1),
        note="cancelled lead",
        assigned_employee=rm.employee,
        created_by=rm,
    )
    _dm_lead(
        rm, timezone.now() - timedelta(hours=2), assigned=False
    )  # assignment ended: reassigned away
    assert client_for(rm).get(URL).json()["counts"] == {"overdue": 0, "today": 0, "upcoming": 0}


def test_follow_up_is_no_longer_a_new_manual_option_but_history_and_transitions_still_work():
    for product in ("INSURANCE", "LOAN", "SIP", "LUMPSUM"):
        assert "FOLLOW_UP" not in [o["code"] for o in stages.options(product, "ASSIGNED")]
        # an old record sitting on FOLLOW_UP can still move out by hand
        out = [o["code"] for o in stages.options(product, "FOLLOW_UP")]
        assert out and "FOLLOW_UP" not in out
        assert stages.can_move(product, "ASSIGNED", "FOLLOW_UP") == (
            True,
            False,
        )  # the rule itself is untouched
        assert stages.can_move(product, "FOLLOW_UP", out[0])[0]


def test_level_of_reports_only_the_servers_own_state_never_a_percentage_band():
    from datetime import datetime

    t0 = datetime(2026, 12, 9, 10, tzinfo=UTC)

    def mk(left, state="RUNNING"):
        return {
            "completed_at": None,
            "state": state,
            "started_at": t0,
            "due_at": t0 + timedelta(hours=10),
            "seconds_remaining": left,
        }

    # A clock with 1 second of a 10 hour window left is still simply within its deadline:
    # no Warning / Critical band.
    assert journey.level_of(mk(36000)) == journey.level_of(mk(1)) == "ON_TRACK"
    assert journey.level_of(mk(0, "OVERDUE")) == "OVERDUE"
    assert (
        journey.level_of(None) is None and journey.level_of({**mk(1), "completed_at": t0}) is None
    )
    assert not hasattr(journey, "WARNING_BELOW") and not hasattr(journey, "CRITICAL_BELOW")


def test_rm_first_journey_points_the_rm_at_the_first_contact_with_a_real_sla(client_for, people):
    rm = people["rm"]
    lead = _business(client_for(people["source"]), rm)
    j = ws(client_for(rm), lead)["lead"]["journey"]
    assert j["kind"] == "rm_first" and j["current"] == "contact"
    cur = next(s for s in j["steps"] if s["key"] == "contact")
    assert cur["state"] == "current" and cur["can_act"] and cur["department"]["code"] == "RM"
    assert (
        cur["sla"]["stage"] == "RM_FIRST_CONTACT"
        and cur["sla"]["clock"] == "WORKING"
        and cur["level"] == "ON_TRACK"
    )
    assert next(s for s in j["steps"] if s["key"] == "product_SIP")["state"] == "locked"
    # a viewer who is not the RM sees the same step but cannot act on it
    j2 = ws(client_for(people["source"]), lead)["lead"]["journey"]
    assert next(s for s in j2["steps"] if s["key"] == "contact")["can_act"] is False


def test_steps_without_a_catalogue_clock_are_reported_not_invented(client_for, people):
    gaps = {(g["workflow"], g["step"]) for g in journey.sla_gaps()}
    assert (
        ("insurance", "decision") in gaps
        and ("rm_first", "product_SIP") in gaps
        and ("operations", "onboard") in gaps
    )
    rm = people["rm"]
    lead = _business(client_for(people["source"]), rm)
    j = ws(client_for(rm), lead)["lead"]["journey"]
    propose = next(s for s in j["steps"] if s["key"] == "product_SIP")
    assert propose["sla_defined"] is False and propose["sla"] is None and propose["level"] is None


# --- the other three workflows (the journey follows the real clocks) ---


def test_insurance_journey_follows_first_touch_then_quotation_and_hands_to_the_next_step(
    people, client_for, member, ins_type
):
    from .test_unified_leads import _insurance_started, first_contact, lead_post

    pid, api, _mgr, _ = _insurance_started(client_for, member, people, ins_type)
    j = ws(api, pid)["lead"]["journey"]
    assert j["kind"] == "insurance" and j["current"] == "contact"
    cur = next(s for s in j["steps"] if s["key"] == "contact")
    assert (
        cur["department"]["code"] == "INS"
        and cur["sla"]["stage"] == "INS_FIRST_TOUCH"
        and cur["sla"]["hours"] == 2
        and cur["can_act"]
    )
    assert j["next"]["title"] == "Prepare the quotation"
    first_contact(api, pid)
    j = ws(api, pid)["lead"]["journey"]
    assert j["current"] == "quotation"
    assert next(s for s in j["steps"] if s["key"] == "contact")["state"] == "done"
    assert next(s for s in j["steps"] if s["key"] == "quotation")["sla"]["hours"] == 4
    lead_post(
        api, pid, "quotations", {"insurer": "HDFC Life", "premium": "46000", "details": "Term 1Cr"}
    )
    j = ws(api, pid)["lead"]["journey"]
    assert j["current"] == "decision"
    assert (
        next(s for s in j["steps"] if s["key"] == "decision")["sla_defined"] is False
    )  # no catalogue clock: reported, not invented


def test_operations_journey_starts_with_document_collection(people, client_for):
    from .conftest import SUBMIT as _S  # noqa: F401
    from .test_workflow import rm_first_request

    lead, req = rm_first_request(client_for, people)
    ops = client_for(people["ops"])
    assert (
        ops.post(
            f"{SUBMIT}{req}/assign/",
            {"version": ws(ops, req)["version"], "claim": True},
            format="json",
        ).status_code
        == 200
    )
    j = ws(ops, req)["lead"]["journey"]
    # the KYC status question now sits immediately before Document Collection
    assert j["kind"] == "operations" and j["current"] == "kyc"
    keys = [s["key"] for s in j["steps"]]
    assert keys.index("kyc") + 1 == keys.index("documents")
    assert (
        next(s for s in j["steps"] if s["key"] == "documents")["state"] == "locked"
    )  # until KYC is recorded
    kyc = ops.post(
        f"/api/v1/lead-management/{req}/ops/kyc/",
        {"version": ws(ops, req)["version"], "status": "NO"},
        format="json",
    )
    assert kyc.status_code == 200, kyc.content
    j = ws(ops, req)["lead"]["journey"]
    assert j["current"] == "documents"
    cur = next(s for s in j["steps"] if s["key"] == "documents")
    assert (
        cur["sla"]["stage"] == "OPS_DOC_COLLECTION"
        and cur["department"]["code"] == "OPS"
        and cur["can_act"]
    )
    assert next(s for s in j["steps"] if s["key"] == "onboard")["sla_defined"] is False
    # the RM's parent lead shows the handover as done
    parent = ws(client_for(people["rm"]), lead)["lead"]["journey"]
    assert parent["kind"] == "rm_first" and parent["finished"] is False


def test_loan_journey_shows_the_p4_stage_and_keeps_p45_with_the_rm(people, client_for):
    from .test_loan_p4 import claim, new_loan

    row = new_loan(client_for, people)
    claim(client_for(people["loan"]), row)
    j = ws(client_for(people["loan"]), row["id"])["lead"]["journey"]
    assert j["kind"] == "loan"
    step = next(s for s in j["steps"] if s["key"] == j["current"])
    assert (
        step["sla"]["stage"] == "LOAN_P4_2"
        and step["department"]["code"] == "LOAN"
        and step["can_act"]
    )
    rm_step = next(s for s in j["steps"] if s["key"] == "rm_documents")
    assert (
        rm_step["department"]["code"] == "RM" and rm_step["state"] == "not_triggered"
    )  # conditional, never started


def test_opening_the_workspace_never_starts_or_restarts_a_clock(client_for, people):
    from apps.sourcing.models import LeadStageSla

    rm = people["rm"]
    lead = _business(client_for(people["source"]), rm)
    before = list(
        LeadStageSla.objects.filter(prospect_id=lead).values_list(
            "id", "started_at", "due_at", "cycle"
        )
    )
    for _ in range(3):
        ws(client_for(rm), lead)
        client_for(rm).get(URL)
    assert (
        list(
            LeadStageSla.objects.filter(prospect_id=lead).values_list(
                "id", "started_at", "due_at", "cycle"
            )
        )
        == before
    )


# --- STANDARD leads, Loan P6, manual stages, action targets, bounded follow-ups ---


def _standard_sip(client_for, people, **fields):
    lead = _business(client_for(people["source"]), people["rm"])
    SourcedProspect.objects.filter(pk=lead).update(workflow="STANDARD", **fields)
    return lead


def test_a_standard_lead_gets_a_stage_aware_journey_without_invented_clocks(
    client_for, people, admin_user
):
    lead = _standard_sip(
        client_for,
        people,
        processing_employee=people["ops"].employee,
        status="ASSIGNED",
        stage="CONTACTED",
    )
    j = ws(client_for(admin_user), lead)["lead"]["journey"]
    assert j["kind"] == "standard" and j["stage"]["code"] == "CONTACTED"
    assert j["current"] == "stage_INTERESTED"
    cur = next(s for s in j["steps"] if s["key"] == j["current"])
    assert (
        cur["action"] == "stage"
        and cur["can_act"]
        and cur["sla"] is None
        and cur["sla_defined"] is False
    )
    assert not any("FOLLOW_UP" in s["key"] for s in j["steps"])
    assert j["steps"][-1]["key"] == "evidence"
    assert next(s for s in j["steps"] if s["key"] == "stage_INTERESTED")["state"] == "current"
    assert next(s for s in j["steps"] if s["key"] == "stage_KYC_PENDING")["state"] == "locked"
    # someone who cannot work the lead sees the step but cannot act
    assert (
        next(
            s
            for s in ws(client_for(people["source"]), lead)["lead"]["journey"]["steps"]
            if s["key"] == "stage_INTERESTED"
        )["can_act"]
        is False
    )


def test_an_unassigned_standard_lead_asks_for_an_assignment_first(client_for, people, admin_user):
    lead = _standard_sip(
        client_for, people, processing_employee=None, status="SUBMITTED", stage="SUBMITTED"
    )
    j = ws(client_for(admin_user), lead)["lead"]["journey"]
    assert (
        j["current"] == "assign"
        and next(s for s in j["steps"] if s["key"] == "assign")["action"] == "assign"
    )


def test_a_historical_follow_up_record_still_builds_a_journey_and_moves_on(
    client_for, people, admin_user
):
    lead = _standard_sip(
        client_for,
        people,
        processing_employee=people["ops"].employee,
        status="IN_PROGRESS",
        stage="FOLLOW_UP",
    )
    w = ws(client_for(admin_user), lead)
    j = w["lead"]["journey"]
    assert j["stage"]["code"] == "FOLLOW_UP" and j["current"] == "stage_KYC_PENDING"
    assert (
        "FOLLOW_UP" not in [o["code"] for o in w["stage_options"]] and w["stage_options"]
    )  # can move out, cannot move in


def test_loan_journey_exposes_the_actual_p6_stage_and_the_next_one(client_for, people, admin_user):
    from django.utils import timezone as tz

    from apps.sourcing.models import LeadStageSla, LoanCase

    from .test_loan_p4 import claim, new_loan

    row = new_loan(client_for, people)
    claim(client_for(people["loan"]), row)
    now = tz.now()
    LeadStageSla.objects.filter(prospect_id=row["id"], completed_at__isnull=True).update(
        completed_at=now, completed_by=people["loan"].employee, met=True
    )
    LoanCase.objects.filter(prospect_id=row["id"]).update(file_complete_at=now, p6_started_at=now)
    SourcedProspect.objects.filter(pk=row["id"]).update(stage="PROCESSING")
    j = ws(client_for(admin_user), row["id"])["lead"]["journey"]
    assert j["kind"] == "loan" and j["stage"]["code"] == "PROCESSING"
    assert [s["key"] for s in j["steps"]][-6:] == [
        "stage_APPLICATION_SUBMITTED",
        "stage_PROCESSING",
        "stage_SANCTIONED",
        "stage_DISBURSEMENT_PENDING",
        "stage_DISBURSED",
        "evidence",
    ]
    assert j["current"] == "stage_SANCTIONED"
    assert next(s for s in j["steps"] if s["key"] == "stage_PROCESSING")["state"] == "done"
    assert next(s for s in j["steps"] if s["key"] == "stage_DISBURSED")["state"] == "locked"


def test_before_p4_6_the_loan_p6_stages_are_not_offered(client_for, people):
    from .test_loan_p4 import claim, new_loan

    row = new_loan(client_for, people)
    claim(client_for(people["loan"]), row)
    j = ws(client_for(people["loan"]), row["id"])["lead"]["journey"]
    assert j["current"] == "checklist"
    assert all(s["state"] != "current" for s in j["steps"] if s["key"].startswith("stage_"))


@pytest.mark.parametrize("make", ["insurance", "rm_first", "ops"])
def test_inherently_controlled_workflows_offer_no_manual_stage_list(
    make, client_for, people, member, ins_type, admin_user
):
    from .test_unified_leads import _insurance_started
    from .test_workflow import rm_first_request

    if make == "insurance":
        lead, _a, _m, _ = _insurance_started(client_for, member, people, ins_type)
    elif make == "rm_first":
        lead = _business(client_for(people["source"]), people["rm"])
    else:
        _l, lead = rm_first_request(client_for, people)
        ops = client_for(people["ops"])
        ops.post(
            f"{SUBMIT}{lead}/assign/",
            {"version": ws(ops, lead)["version"], "claim": True},
            format="json",
        )
    assert ws(client_for(admin_user), lead)["stage_options"] == []


def test_a_standard_lead_keeps_its_manual_stage_options(client_for, people, admin_user):
    lead = _standard_sip(
        client_for,
        people,
        processing_employee=people["ops"].employee,
        status="ASSIGNED",
        stage="CONTACTED",
    )
    codes = [o["code"] for o in ws(client_for(admin_user), lead)["stage_options"]]
    assert "INTERESTED" in codes and "FOLLOW_UP" not in codes


def test_every_journey_action_has_a_frontend_target_and_the_other_way_round():
    import re
    from pathlib import Path

    f = Path(__file__).resolve().parents[4] / "frontend/src/features/leadHub/journeyTargets.ts"
    if not f.exists():
        pytest.skip("frontend sources are not next to the backend in this checkout")
    block = f.read_text().split("JOURNEY_TARGETS")[1].split("};")[0]
    assert set(re.findall(r"^\s+(\w+): \{ page", block, re.M)) == set(journey.ACTIONS)


def test_follow_up_totals_are_exact_while_rows_are_bounded_and_correctly_merged(client_for, people):
    from apps.sourcing import rm_workspace

    rm = people["rm"]
    now = timezone.now()
    for h in (9, 7, 5):
        _dm_lead(rm, now - timedelta(hours=h), name=f"DM {h}")
    lead = _business(client_for(people["source"]), rm)
    for h in (8, 6, 4):
        SourcingFollowUp.objects.create(
            prospect_id=lead,
            due_at=now - timedelta(hours=h),
            note=f"B{h}",
            assigned_employee=rm.employee,
            created_by=rm,
        )
    out = rm_workspace.follow_ups(rm, now=now, cap=4)
    assert out["counts"]["overdue"] == 6  # exact, although only 4 rows are returned
    assert [(r["lead_type"][0], r["due_at"]) for r in out["overdue"]] == sorted(
        [(r["lead_type"][0], r["due_at"]) for r in out["overdue"]], key=lambda x: x[1]
    )
    assert [r["name"] for r in out["overdue"]] == ["DM 9", "Meera Kapoor", "DM 7", "Meera Kapoor"]
    assert len(out["overdue"]) == 4


def test_follow_up_endpoint_does_not_load_an_unbounded_dm_list():
    import inspect

    from apps.sourcing import rm_workspace

    assert "10**6" not in inspect.getsource(rm_workspace)


# --- RM_FIRST with several products ---


def _rm_ready(client_for, people):
    lead = _business(client_for(people["source"]), people["rm"])
    api = client_for(people["rm"])
    act(
        api,
        lead,
        "contacts",
        {"contacted_at": earlier(0.01), "outcome": "INTERESTED", "notes": "Spoke"},
        expect=201,
        versioned=False,
    )
    return lead, api


def _propose(api, lead, product, expect=200):
    r = api.post(
        f"{LEADS}{lead}/proposals/",
        {"version": ws(api, lead)["version"], "product": product},
        format="json",
    )
    assert r.status_code == expect, r.content
    return r


def _respond(api, lead, product, response, **extra):
    prop = next(x for x in ws(api, lead)["lead"]["proposals"] if x["product"] == product)["id"]
    r = api.post(
        f"{LEADS}{lead}/proposals/{prop}/response/",
        {"version": ws(api, lead)["version"], "response": response, **extra},
        format="json",
    )
    assert r.status_code == 200, r.content
    return r


def _jr(api, lead):
    j = ws(api, lead)["lead"]["journey"]
    return j, {s["key"]: s for s in j["steps"]}


def test_rm_first_both_products_are_offered_until_each_is_proposed(client_for, people):
    lead, api = _rm_ready(client_for, people)
    j, st = _jr(api, lead)
    assert st["product_SIP"]["state"] == "current" and st["product_LUMPSUM"]["state"] == "current"
    assert st["product_SIP"]["action"] == "rm_propose" and st["product_SIP"]["can_act"]
    assert st["handover"]["state"] == "locked"


def test_rm_first_sip_proposed_and_pending_asks_for_the_answer_and_keeps_lumpsum_available(
    client_for, people
):
    lead, api = _rm_ready(client_for, people)
    _propose(api, lead, "SIP")
    j, st = _jr(api, lead)
    assert (
        j["current"] == "product_SIP"
        and st["product_SIP"]["state"] == "current"
        and st["product_SIP"]["action"] == "rm_respond_SIP"
    )
    assert (
        st["product_LUMPSUM"]["state"] == "available" and st["product_LUMPSUM"]["can_act"]
    )  # allowed by the existing can_propose
    assert st["handover"]["state"] == "locked"
    _propose(api, lead, "SIP", expect=409)  # the backend still refuses a duplicate


def test_rm_first_sip_interested_reflects_the_operations_handover_and_offers_lumpsum(
    client_for, people
):
    lead, api = _rm_ready(client_for, people)
    _propose(api, lead, "SIP")
    _respond(api, lead, "SIP", "INTERESTED", interest_level="HIGH")
    w = ws(api, lead)
    req = w["lead"]["requests"][0]["lead_no"]
    j, st = _jr(api, lead)
    assert st["product_SIP"]["state"] == "done" and req in st["product_SIP"]["instruction"]
    assert st["handover"]["state"] == "done" and req in st["handover"]["instruction"]
    assert all(s["state"] != "locked" for k, s in st.items() if k in ("product_SIP", "handover"))
    assert (
        st["product_LUMPSUM"]["state"] == "current"
        and st["product_LUMPSUM"]["action"] == "rm_propose"
    )
    assert j["current"] == "product_LUMPSUM"


def test_rm_first_every_product_proposed_leaves_no_propose_step_and_answers_map_to_states(
    client_for, people
):
    lead, api = _rm_ready(client_for, people)
    _propose(api, lead, "SIP")
    _respond(api, lead, "SIP", "INTERESTED", interest_level="HIGH")
    _propose(api, lead, "LUMPSUM")
    _respond(api, lead, "LUMPSUM", "NOT_INTERESTED", objection="Prefers FDs")
    j, st = _jr(api, lead)
    assert not any(s["action"] == "rm_propose" for s in j["steps"])
    assert st["product_SIP"]["state"] == "done" and st["product_LUMPSUM"]["state"] == "done"
    assert "Prefers FDs" in st["product_LUMPSUM"]["instruction"]
    assert st["handover"]["state"] == "done"


def test_rm_first_a_callback_is_waiting_not_locked_and_the_other_product_stays_offered(
    client_for, people
):
    lead, api = _rm_ready(client_for, people)
    _propose(api, lead, "SIP")
    _respond(
        api,
        lead,
        "SIP",
        "CALLBACK",
        objection="After Diwali",
        next_followup_at=(timezone.now() + timedelta(days=3)).isoformat(),
    )
    j, st = _jr(api, lead)
    assert (
        st["product_SIP"]["state"] == "waiting"
        and st["product_SIP"]["can_act"]
        and st["product_SIP"]["action"] == "rm_respond_SIP"
    )
    assert st["product_LUMPSUM"]["state"] == "current"
    _propose(api, lead, "LUMPSUM")
    _respond(api, lead, "LUMPSUM", "NOT_INTERESTED", objection="No")
    j, st = _jr(api, lead)
    assert (
        j["current"] == "product_SIP" and st["product_SIP"]["state"] == "waiting"
    )  # only the call back is left to do


def test_rm_first_a_completed_lead_shows_unproposed_products_as_not_needed_not_locked(
    client_for, people
):
    lead, api = _rm_ready(client_for, people)
    _propose(api, lead, "SIP")
    _respond(api, lead, "SIP", "NOT_INTERESTED", objection="No")
    SourcedProspect.objects.filter(pk=lead).update(status="COMPLETED")
    j, st = _jr(api, lead)
    assert (
        j["finished"]
        and st["product_LUMPSUM"]["state"] == "skipped"
        and st["product_SIP"]["state"] == "done"
    )


# --- Loan P4.4 / P4.5 are conditional ---


def _loan_states(api, pid):
    j = ws(api, pid)["lead"]["journey"]
    return j, {s["key"]: s for s in j["steps"]}


def test_loan_with_a_referring_rm_shows_p44_and_p45_as_not_triggered_until_silence_starts_them(
    people, client_for, monkeypatch
):
    from .test_loan_p4 import MON, at, claim, freeze, lm, new_loan

    freeze(monkeypatch, at(MON, 10, 0))
    row = new_loan(client_for, people)
    loan = client_for(people["loan"])
    claim(loan, row)
    lm(loan, row["id"], "checklist", {"checklist": ["PAN", "Aadhaar"], "channel": "WHATSAPP"})
    j, st = _loan_states(loan, row["id"])
    assert (
        st["inform_rm"]["state"] == "not_triggered"
        and st["rm_documents"]["state"] == "not_triggered"
    )
    assert not st["inform_rm"]["can_act"] and not st["rm_documents"]["can_act"]
    assert j["current"] == "chase" and st["chase"]["state"] == "current"
    assert (
        st["file_complete"]["state"] != "done"
    )  # a later step must not turn a conditional one into Done


def test_loan_without_a_referring_rm_marks_p44_and_p45_not_applicable(
    people, client_for, monkeypatch
):
    from .test_loan_p4 import MON, at, claim, freeze, new_loan

    freeze(monkeypatch, at(MON, 10, 0))
    row = new_loan(client_for, people, by="ops", documents_held=[])
    claim(client_for(people["loan"]), row)
    j, st = _loan_states(client_for(people["loan"]), row["id"])
    assert (
        st["inform_rm"]["state"] == "not_applicable"
        and st["rm_documents"]["state"] == "not_applicable"
    )
    assert not st["inform_rm"]["can_act"] and not st["rm_documents"]["can_act"]
    assert j["current"] == "checklist"


def test_loan_p44_done_and_p45_active_after_the_real_notification(people, client_for, monkeypatch):
    from apps.sourcing import loan_flow

    from .test_loan_p4 import MON, WED, at, claim, freeze, lm, new_loan

    freeze(monkeypatch, at(MON, 9, 45))
    row = new_loan(client_for, people)
    pid, loan = row["id"], client_for(people["loan"])
    claim(loan, row)
    freeze(monkeypatch, at(MON, 10, 30))
    lm(loan, pid, "checklist", {"checklist": ["PAN", "Aadhaar"], "channel": "WHATSAPP"})
    freeze(monkeypatch, at(WED, 10, 0))
    lm(loan, pid, "chase", {"channel": "CALL", "remarks": "Not reachable"})
    # silence reaches the threshold: P4.4 opens (and only then)
    assert loan_flow.sweep(now=at(WED, 10, 31)) == {"p4_4_opened": 1}
    j, st = _loan_states(loan, pid)
    assert st["inform_rm"]["state"] == "current" and st["inform_rm"]["sla"]["stage"] == "LOAN_P4_4"
    assert st["rm_documents"]["state"] == "not_triggered"
    freeze(monkeypatch, at(WED, 12, 0))
    lm(loan, pid, "inform-rm", {"method": "CALL", "remarks": "Please collect"})
    j, st = _loan_states(client_for(people["rm"]), pid)
    assert (
        st["inform_rm"]["state"] == "done" and st["inform_rm"]["sla"]["completed_at"]
    )  # the real historical row is kept
    assert (
        st["rm_documents"]["state"] == "current"
        and st["rm_documents"]["department"]["code"] == "RM"
    )
    assert st["rm_documents"]["can_act"] and j["current"] == "rm_documents"
    assert st["rm_documents"]["responsible"]["id"] == people["rm"].employee.pk
    # the Loan Manager sees the same step but cannot act on it
    _j, st2 = _loan_states(loan, pid)
    assert st2["rm_documents"]["can_act"] is False


def test_loan_documents_completed_before_any_silence_skip_p44_and_p45(
    people, client_for, monkeypatch
):
    from apps.sourcing.models import LeadStageSla

    from .test_loan_p4 import MON, at, claim, freeze, lm, new_loan

    freeze(monkeypatch, at(MON, 10, 0))
    row = new_loan(client_for, people, documents_held=[])
    pid, loan = row["id"], client_for(people["loan"])
    claim(loan, row)
    lm(loan, pid, "checklist", {"checklist": ["PAN"], "channel": "EMAIL"})
    lm(loan, pid, "chase", {"channel": "CALL", "client_responded": True, "received": ["PAN"]})
    lm(loan, pid, "complete", {"channel": "CALL"})
    j, st = _loan_states(loan, pid)
    assert st["inform_rm"]["state"] == "skipped" and st["rm_documents"]["state"] == "skipped"
    assert not LeadStageSla.objects.filter(
        prospect_id=pid, stage__in=["LOAN_P4_4", "LOAN_P4_5"]
    ).exists()
    assert st["file_complete"]["state"] == "done"
    assert j["current"].startswith("stage_")  # P6 begins


# --- grouped milestones and follow-up load more ---


def test_contact_and_documents_stage_steps_carry_a_visual_group_but_keep_their_own_codes(
    client_for, people, admin_user, member, ins_type
):
    from apps.sourcing import journey as jr_mod

    assert jr_mod.GROUPS["CONTACT_PENDING"][0] == jr_mod.GROUPS["CONTACTED"][0] == "contact"
    assert jr_mod.GROUPS["DOCS_PENDING"][0] == jr_mod.GROUPS["DOCS_RECEIVED"][0] == "documents"
    from .test_unified_leads import _insurance_started

    lead, _a, _m, _ = _insurance_started(client_for, member, people, ins_type)
    SourcedProspect.objects.filter(pk=lead).update(
        workflow="STANDARD", status="ASSIGNED", stage="ASSIGNED"
    )
    j = ws(client_for(admin_user), lead)["lead"]["journey"]
    by = {s["key"]: s for s in j["steps"]}
    assert (
        by["stage_CONTACT_PENDING"]["group"]
        == by["stage_CONTACTED"]["group"]
        == {"key": "contact", "label": "Contact"}
    )
    assert (
        by["stage_DOCS_PENDING"]["group"]["key"]
        == by["stage_DOCS_RECEIVED"]["group"]["key"]
        == "documents"
    )
    assert by["stage_INTERESTED"]["group"] is None
    assert (
        j["current"] == "stage_CONTACT_PENDING" and by["stage_CONTACT_PENDING"]["action"] == "stage"
    )  # the real action is unchanged


def test_follow_up_load_more_is_exact_ordered_scoped_and_bounded(client_for, people):
    from apps.sourcing import rm_workspace

    rm, other = people["rm"], people["rm2"]
    now = timezone.now()
    for h in range(10, 5, -1):
        _dm_lead(rm, now - timedelta(hours=h), name=f"DM{h}")
    lead = _business(client_for(people["source"]), rm)
    for h in (9, 7, 5, 4):
        SourcingFollowUp.objects.create(
            prospect_id=lead,
            due_at=now - timedelta(hours=h),
            note=f"B{h}",
            assigned_employee=rm.employee,
            created_by=rm,
        )
    _dm_lead(other, now - timedelta(hours=11), name="NOT MINE")
    first = rm_workspace.follow_ups(rm, now=now, cap=4)
    assert first["counts"]["overdue"] == 9 and len(first["overdue"]) == 4
    more = rm_workspace.follow_ups(rm, now=now, cap=4, offset=4, section="overdue")
    assert more["counts"] == first["counts"] and more["today"] == more["upcoming"] == []
    again = rm_workspace.follow_ups(rm, now=now, cap=100, section="overdue")["overdue"]

    def key(r):
        return (r["lead_type"], r["lead_id"], r["call_id"], r["followup_id"])

    assert [key(r) for r in first["overdue"] + more["overdue"]] == [key(r) for r in again][
        :8
    ]  # pages follow the one global order
    assert [r["due_at"] for r in again] == sorted(r["due_at"] for r in again) and len(again) == 9
    assert "NOT MINE" not in str(again)
    rest = rm_workspace.follow_ups(rm, now=now, cap=4, offset=8, section="overdue")["overdue"]
    assert len(rest) == 1


def test_follow_up_endpoint_accepts_section_and_offset_and_ignores_bad_values(client_for, people):
    rm = people["rm"]
    _dm_lead(rm, timezone.now() - timedelta(hours=2))
    api = client_for(rm)
    assert api.get(URL + "?section=overdue&offset=0").json()["counts"]["overdue"] == 1
    assert api.get(URL + "?section=bogus&offset=abc").status_code == 200
    assert api.get(URL + "?section=overdue&offset=-5").status_code == 200
    assert api.get(URL + "?section=overdue&offset=1").json()["overdue"] == []


# --- V4: product-specific response actions ---


def _acts(api, lead):
    """{product: (state, action, can_act)} for the two product steps,
    plus the proposal ids by product."""
    w = ws(api, lead)["lead"]
    st = {s["key"]: s for s in w["journey"]["steps"]}
    ids = {p["product"]: p["id"] for p in w["proposals"]}
    return (
        w["journey"],
        {
            k.split("_", 1)[1]: (s["state"], s["action"], s["can_act"])
            for k, s in st.items()
            if k.startswith("product_")
        },
        ids,
    )


@pytest.mark.parametrize("first,second", [("SIP", "LUMPSUM"), ("LUMPSUM", "SIP")])
def test_both_products_pending_each_step_points_at_its_own_product_whatever_the_proposal_order(
    client_for, people, first, second
):
    lead, api = _rm_ready(client_for, people)
    _propose(api, lead, first)
    _propose(api, lead, second)
    j, acts, ids = _acts(api, lead)
    assert set(ids) == {"SIP", "LUMPSUM"} and ids["SIP"] != ids["LUMPSUM"]
    assert acts["SIP"] == ("current", "rm_respond_SIP", True) and acts["LUMPSUM"] == (
        "current",
        "rm_respond_LUMPSUM",
        True,
    )
    assert (
        j["current"] == "product_SIP"
    )  # the journey's own order (the lead's product first), not the order of creation
    _propose(api, lead, first, expect=409)  # no duplicate product, in either order


def test_sip_callback_with_lumpsum_pending(client_for, people):
    lead, api = _rm_ready(client_for, people)
    _propose(api, lead, "SIP")
    _respond(
        api,
        lead,
        "SIP",
        "CALLBACK",
        objection="Later",
        next_followup_at=(timezone.now() + timedelta(days=2)).isoformat(),
    )
    _propose(api, lead, "LUMPSUM")
    j, acts, ids = _acts(api, lead)
    assert acts["SIP"] == ("waiting", "rm_respond_SIP", True) and acts["LUMPSUM"] == (
        "current",
        "rm_respond_LUMPSUM",
        True,
    )
    assert j["current"] == "product_LUMPSUM"
    # The callback can still be answered and rescheduled: the existing rm_flow behaviour
    # (each CALLBACK adds its own follow-up) is unchanged.
    before = SourcingFollowUp.objects.filter(prospect_id=lead).count()
    _respond(
        api,
        lead,
        "SIP",
        "CALLBACK",
        objection="Next week",
        next_followup_at=(timezone.now() + timedelta(days=5)).isoformat(),
    )
    assert SourcingFollowUp.objects.filter(prospect_id=lead).count() == before + 1
    _respond(api, lead, "SIP", "INTERESTED", interest_level="HIGH")
    assert _acts(api, lead)[1]["SIP"][0] == "done"


def test_sip_interested_and_lumpsum_awaiting_a_response_has_one_response_target_only(
    client_for, people
):
    lead, api = _rm_ready(client_for, people)
    _propose(api, lead, "LUMPSUM")
    _propose(api, lead, "SIP")
    _respond(api, lead, "SIP", "INTERESTED", interest_level="HIGH")
    j, acts, ids = _acts(api, lead)
    assert (
        acts["SIP"][0] == "done" and acts["SIP"][1] is None and acts["SIP"][2] is False
    )  # nothing left to do for SIP
    assert (
        acts["LUMPSUM"] == ("current", "rm_respond_LUMPSUM", True)
        and j["current"] == "product_LUMPSUM"
    )
    r = api.post(
        f"{LEADS}{lead}/proposals/{ids['SIP']}/response/",
        {"version": ws(api, lead)["version"], "response": "NOT_INTERESTED"},
        format="json",
    )
    assert r.status_code in (
        400,
        409,
    )  # an answered proposal still refuses a second answer (rm_flow unchanged)


def test_every_response_action_has_a_frontend_target():
    assert {
        "rm_respond_SIP",
        "rm_respond_LUMPSUM",
    } <= journey.ACTIONS and "rm_respond" not in journey.ACTIONS


# --- V4: follow-up snapshot ---


def _freeze(monkeypatch, moment):
    monkeypatch.setattr(timezone, "now", lambda: moment)


def test_load_more_is_classified_at_the_first_requests_snapshot_not_at_a_new_now(
    client_for, people, monkeypatch
):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    ist = ZoneInfo("Asia/Kolkata")
    t0 = datetime(2026, 12, 9, 10, 0, 0, 123456, tzinfo=ist)
    rm = people["rm"]
    _freeze(monkeypatch, t0)
    for h in (5, 4, 3):
        _dm_lead(rm, t0 - timedelta(hours=h), name=f"DM{h}")
    lead = _business(client_for(people["source"]), rm)
    # Due 60 s AFTER the snapshot: "today" at t0, but already overdue by the time
    # of a naive second request.
    SourcingFollowUp.objects.create(
        prospect_id=lead,
        due_at=t0 + timedelta(seconds=60),
        note="soon",
        assigned_employee=rm.employee,
        created_by=rm,
    )
    api = client_for(rm)
    first = api.get(URL).json()
    assert first["counts"] == {"overdue": 3, "today": 1, "upcoming": 0}
    _freeze(
        monkeypatch, t0 + timedelta(seconds=90)
    )  # the second request would naturally see a different "now"
    naive = api.get(URL + "?section=overdue&offset=0").json()
    assert (
        naive["counts"]["overdue"] == 4 and naive["as_of"] != first["as_of"]
    )  # without the snapshot the buckets would have moved
    more = api.get(URL, {"section": "overdue", "offset": 2, "as_of": first["as_of"]}).json()
    assert (
        more["as_of"] == first["as_of"] and more["counts"] == first["counts"]
    )  # same instant, same exact counts
    assert len(more["overdue"]) == 1 and more["today"] == more["upcoming"] == []
    full = api.get(URL, {"section": "overdue", "offset": 0, "as_of": first["as_of"]}).json()[
        "overdue"
    ]

    def key(r):
        return (r["lead_type"], r["lead_id"], r["call_id"], r["followup_id"])

    assert [key(r) for r in first["overdue"][:2] + more["overdue"]] == [
        key(r) for r in full
    ]  # page 1 + page 2 = the one global order
    assert all(r["note"] != "soon" for r in full)
    # A timestamp in another offset names the same instant and is answered with the same
    # normalized snapshot.
    plus = first["as_of"]
    from django.utils.dateparse import parse_datetime

    same = api.get(
        URL,
        {
            "section": "overdue",
            "offset": 0,
            "as_of": parse_datetime(plus).astimezone(ist).isoformat(),
        },
    ).json()
    assert parse_datetime(same["as_of"]) == parse_datetime(plus)


def test_an_invalid_or_stale_snapshot_starts_a_new_one_safely(client_for, people, monkeypatch):
    from datetime import datetime

    from apps.sourcing.api.rm_workspace_views import parse_snapshot

    now = datetime(2026, 12, 9, 4, 30, tzinfo=UTC)
    _freeze(monkeypatch, now)
    assert parse_snapshot("2026-12-09T04:30:00Z", now) == now
    assert parse_snapshot("2026-12-09T10:00:00+05:30", now) == now
    for bad in (
        None,
        "",
        "garbage",
        "2026-12-09T04:30:00",
        "2026-12-09",
        "9999-99-99T00:00:00Z",
        "2026-12-08T04:30:00Z",
        "2026-12-10T04:30:00Z",
        "0001-01-01T00:00:00Z",
    ):
        assert parse_snapshot(bad, now) is None, bad
    _dm_lead(people["rm"], now - timedelta(hours=2))
    api = client_for(people["rm"])
    for bad in ("garbage", "2026-12-09T04:30:00", "2026-01-01T00:00:00Z"):
        r = api.get(URL, {"section": "overdue", "as_of": bad})
        assert r.status_code == 200 and r.json()["counts"]["overdue"] == 1
        assert parse_datetime_utc(r.json()["as_of"]) == now  # a fresh snapshot at the server clock


def parse_datetime_utc(s):
    from django.utils.dateparse import parse_datetime

    return parse_datetime(s)
