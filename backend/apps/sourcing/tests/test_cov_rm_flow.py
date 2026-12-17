"""RM-first SIP / Lumpsum qualification (rm_flow.py): who may act, the order of the steps (first
contact, Goal Planning, product selection, proposal, the client's answer), how the lead resolves,
and RM reassignment.

Service-level: the real services are called with real users; each test checks the error raised or
the rows, events, follow-ups and notifications written."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.notifications.models import Notification
from apps.sourcing import rm_flow, services
from apps.sourcing import workflow_services as wf
from apps.sourcing.errors import (
    SourcingConflict,
    SourcingDenied,
    SourcingNotFound,
    SourcingVersionConflict,
)
from apps.sourcing.models import (
    LeadProposal,
    LeadStageSla,
    SourcedProspect,
    SourcedProspectEvent,
    SourcingAssignment,
    SourcingFollowUp,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def people(member):
    """The same cast as test_workflow's `people` fixture."""
    return {
        "source": member("RM", name="Sonia Source"),
        "ops": member("OPS", name="Omkar Ops"),
        "ops2": member("OPS", name="Other Ops"),
        "rm": member("RM", held=(roles.EMPLOYEE, roles.RELATIONSHIP_MANAGER), name="Ravi RM"),
        "rm2": member("RM", held=(roles.EMPLOYEE, roles.RELATIONSHIP_MANAGER), name="Rhea RM"),
        "loan": member("LOAN", name="Lata Loan"),
        "loan2": member("LOAN", name="Lalit Loan"),
    }


def lead(people, product="SIP", rm="rm"):
    return services.submit_prospect(
        actor=people["source"],
        data={
            "product": product,
            "name": "Meera Kapoor",
            "mobile": "98290 11122",
            "assigned_rm": people[rm].employee.pk,
        },
    )


def fresh(p):
    return SourcedProspect.objects.get(pk=p.pk)


def contacted(people, product="SIP"):
    p = lead(people, product)
    wf.log_contact(
        actor=people["rm"],
        prospect_id=p.pk,
        data={
            "contacted_at": timezone.now() - timedelta(minutes=5),
            "outcome": "CONNECTED",
            "notes": "First call",
        },
    )
    return fresh(p)


def propose(people, p, product="SIP", actor="rm"):
    return rm_flow.propose_product(
        actor=people[actor],
        prospect_id=p.pk,
        version=fresh(p).version,
        data={"product": product, "notes": "Monthly SIP"},
    )


def respond(people, p, prop, actor="rm", **data):
    return rm_flow.record_response(
        actor=people[actor],
        prospect_id=p.pk,
        version=fresh(p).version,
        proposal_id=prop.pk,
        data=data,
    )


# --- access and order -------------------------------------------------------------------------


def test_rm_steps_refuse_a_non_rm_first_lead_a_stale_version_and_other_people(people):
    loan = services.submit_prospect(
        actor=people["source"],
        data={"product": "LOAN", "name": "Lena Loan", "mobile": "97000 22222"},
    )
    with pytest.raises(SourcingConflict) as exc:
        rm_flow.propose_product(
            actor=people["source"], prospect_id=loan.pk, version=loan.version, data={}
        )
    assert exc.value.message == "This is not an RM-first SIP / Lumpsum lead."
    p = lead(people)
    with pytest.raises(SourcingVersionConflict):
        rm_flow.select_product(actor=people["rm"], prospect_id=p.pk, version=99, product="SIP")
    # the source sees the lead but cannot do the RM's work
    with pytest.raises(SourcingDenied):
        rm_flow.select_product(
            actor=people["source"], prospect_id=p.pk, version=p.version, product="SIP"
        )


def test_nothing_happens_before_the_first_contact(people):
    p = lead(people)
    calls = (
        (
            lambda: rm_flow.propose_product(
                actor=people["rm"], prospect_id=p.pk, version=p.version, data={"product": "SIP"}
            ),
            "Log the first contact before proposing products.",
        ),
        (
            lambda: rm_flow.save_goal_planning(
                actor=people["rm"], prospect_id=p.pk, version=p.version
            ),
            "Log the first contact before Goal Planning.",
        ),
        (
            lambda: rm_flow.select_product(
                actor=people["rm"], prospect_id=p.pk, version=p.version, product="SIP"
            ),
            "Log the first contact before choosing the product.",
        ),
    )
    for call, message in calls:
        with pytest.raises(SourcingConflict) as exc:
            call()
        assert exc.value.message == message
    assert not LeadProposal.objects.exists()


def test_the_first_contact_moves_the_lead_to_contacted_once(people):
    p = contacted(people)
    assert p.stage == "CONTACTED"
    (clock,) = LeadStageSla.objects.filter(prospect=p, stage="RM_FIRST_CONTACT")
    assert clock.completed_at is not None and clock.employee_id == people["rm"].employee.pk
    # a second call finds no open First Contact clock: no new stage event
    wf.log_contact(
        actor=people["rm"],
        prospect_id=p.pk,
        data={"contacted_at": timezone.now(), "outcome": "NO_ANSWER", "notes": "Again"},
    )
    assert (
        SourcedProspectEvent.objects.filter(
            prospect=p, kind="STAGE_CHANGE", new_status="CONTACTED"
        ).count()
        == 1
    )


# --- Goal Planning and product selection -------------------------------------------------------


def test_goal_planning_restarts_the_stage_clock_each_time_and_is_never_a_product(people):
    p = contacted(people)
    p = rm_flow.save_goal_planning(
        actor=people["rm"], prospect_id=p.pk, version=p.version, note=" Child education "
    )
    assert p.goal_planning_note == "Child education" and p.stage == "CONTACTED"
    assert p.goal_planning_by_id == people["rm"].employee.pk
    p = rm_flow.save_goal_planning(actor=people["rm"], prospect_id=p.pk, version=p.version)
    events = list(
        SourcedProspectEvent.objects.filter(prospect=p, new_status="GOAL_PLANNING").order_by("id")
    )
    assert [e.meta["first"] for e in events] == [True, False]
    assert [e.meta["cycle"] for e in events] == [1, 2]
    assert events[1].note == "Goal Planning selected"
    # once Goal Planning is used, the proposal must match the selected product
    with pytest.raises(FieldValidationError) as exc:
        propose(people, p, "SIP")
    assert list(exc.value.fields) == ["product"]
    p = rm_flow.select_product(
        actor=people["rm"], prospect_id=p.pk, version=p.version, product="LUMPSUM"
    )
    assert p.selected_product == "LUMPSUM" and p.selected_product_at is not None
    ev = SourcedProspectEvent.objects.filter(prospect=p, new_status="PRODUCT:LUMPSUM").get()
    assert ev.meta["sla"] is not None
    prop = propose(people, p, "LUMPSUM")
    assert prop.product == "LUMPSUM" and fresh(p).stage == "PROPOSED"
    # with a proposal on the lead neither Goal Planning nor the selection can change
    with pytest.raises(SourcingConflict) as exc:
        rm_flow.save_goal_planning(actor=people["rm"], prospect_id=p.pk, version=fresh(p).version)
    assert "Goal Planning can no longer be changed" in exc.value.message
    with pytest.raises(SourcingConflict) as exc:
        rm_flow.select_product(
            actor=people["rm"], prospect_id=p.pk, version=fresh(p).version, product="SIP"
        )
    assert exc.value.message == "A product is already proposed on this lead."


def test_select_product_accepts_only_the_four_products(people):
    p = contacted(people)
    with pytest.raises(FieldValidationError) as exc:
        rm_flow.select_product(
            actor=people["rm"], prospect_id=p.pk, version=p.version, product="FD"
        )
    assert exc.value.fields == {"product": ["Choose SIP, Lumpsum, Loan or Insurance."]}
    p = rm_flow.select_product(
        actor=people["rm"], prospect_id=p.pk, version=p.version, product="LOAN"
    )
    assert p.selected_product == "LOAN"
    assert AuditLog.objects.filter(
        action="sourcing.product_selected", new_value={"product": "LOAN"}
    ).exists()


# --- proposals and answers --------------------------------------------------------------------


def test_propose_only_sip_or_lumpsum_and_each_only_once(people):
    p = contacted(people)
    with pytest.raises(FieldValidationError) as exc:
        propose(people, p, "LOAN")
    assert exc.value.fields == {"product": ["Choose SIP or Lumpsum."]}
    propose(people, p, "SIP")
    with pytest.raises(SourcingConflict) as exc:
        propose(people, p, "SIP")
    assert exc.value.message == "This product is already proposed on the lead."
    # a second, different product keeps the stage where it is
    propose(people, p, "LUMPSUM")
    assert fresh(p).stage == "PROPOSED"
    assert LeadProposal.objects.filter(prospect=p).count() == 2


@pytest.mark.parametrize(
    ("data", "field"),
    [
        ({"response": "MAYBE"}, "response"),
        ({"response": "NOT_INTERESTED"}, "objection"),
        ({"response": "CALLBACK"}, "next_followup_at"),
        ({"response": "CALLBACK", "next_followup_at": "past"}, "next_followup_at"),
        ({"response": "CALLBACK", "next_followup_at": "future", "expected_amount": "x"}, "e"),
        ({"response": "CALLBACK", "next_followup_at": "future", "expected_amount": "-1"}, "e"),
    ],
)
def test_record_response_validation(people, data, field):
    p = contacted(people)
    prop = propose(people, p)
    data = dict(data)
    if data.get("next_followup_at") == "past":
        data["next_followup_at"] = timezone.now() - timedelta(minutes=1)
    elif data.get("next_followup_at") == "future":
        data["next_followup_at"] = timezone.now() + timedelta(days=1)
    with pytest.raises(FieldValidationError) as exc:
        respond(people, p, prop, **data)
    assert list(exc.value.fields) == [{"e": "expected_amount"}.get(field, field)]
    prop.refresh_from_db()
    assert prop.response == "PENDING" and not SourcingFollowUp.objects.exists()


def test_a_proposal_of_another_lead_is_not_found(people):
    p = contacted(people)
    with pytest.raises(SourcingConflict) as exc:
        rm_flow.record_response(
            actor=people["rm"],
            prospect_id=p.pk,
            version=p.version,
            proposal_id=987654,
            data={"response": "INTERESTED"},
        )
    assert exc.value.message == "Proposal not found on this lead."


def test_call_back_then_not_interested_closes_the_lead_with_no_request(people):
    p = contacted(people)
    prop = propose(people, p)
    when = timezone.now() + timedelta(days=2)
    respond(
        people,
        p,
        prop,
        response="CALLBACK",
        next_followup_at=when,
        expected_amount="15000",
        interest_level="MEDIUM",
    )
    prop.refresh_from_db()
    assert prop.response == "CALLBACK" and str(prop.expected_amount) == "15000.00"
    fu = SourcingFollowUp.objects.get(prospect=p)
    assert fu.due_at == when and fu.note == "SIP: client asked for a call back"
    assert fresh(p).status == "IN_PROGRESS"  # a call back keeps the lead open
    respond(people, p, prop, response="NOT_INTERESTED", objection="Market fears")
    p = fresh(p)
    assert (p.status, p.stage, p.close_reason) == (
        "NOT_INTERESTED",
        "NOT_INTERESTED",
        "No product went ahead",
    )
    assert not p.requests.exists()
    # the client's final answer cannot be changed, and a closed lead takes no more work
    with pytest.raises(SourcingConflict):
        respond(people, p, prop, response="INTERESTED")
    snap = rm_flow.snapshot(p)
    assert snap["proposals"][0]["response"] == "NOT_INTERESTED"
    assert snap["proposals"][0]["expected_amount"] is None
    assert snap["proposals"][0]["objection"] == "Market fears"
    assert snap["proposals"][0]["request"] is None
    # resolving a closed lead again changes nothing
    version = p.version
    rm_flow.resolve(p, people["rm"])
    assert fresh(p).version == version


def test_an_interested_answer_opens_a_request_shown_in_the_snapshot(people):
    p = contacted(people)
    prop = propose(people, p)
    respond(people, p, prop, response="INTERESTED", interest_level="HIGH", expected_amount="")
    p = fresh(p)
    assert p.stage == "IN_PIPELINE" and p.status in ("ASSIGNED", "IN_PROGRESS")
    req = p.requests.get()
    snap = rm_flow.snapshot(p)["proposals"][0]
    assert snap["request"] == {
        "id": req.pk,
        "lead_no": req.lead_no,
        "status": req.status,
        "stage": req.stage,
    }
    assert snap["proposed_by"] == "Ravi RM" and snap["interest_level"] == "HIGH"


# --- reassignment -----------------------------------------------------------------------------


def test_reassign_rm_rules(people, admin_user):
    p = contacted(people)
    with pytest.raises(SourcingDenied):  # the source sees the lead but is not the RM's manager
        rm_flow.reassign_rm(
            actor=people["source"],
            prospect_id=p.pk,
            version=p.version,
            rm_id=people["rm2"].employee.pk,
            reason="mine",
        )
    for rm_id, reason, field in (
        (people["rm2"].employee.pk, " ", "reason"),
        (people["ops"].employee.pk, "cover", "rm"),
        (people["rm"].employee.pk, "cover", "rm"),
    ):
        with pytest.raises(FieldValidationError) as exc:
            rm_flow.reassign_rm(
                actor=admin_user, prospect_id=p.pk, version=p.version, rm_id=rm_id, reason=reason
            )
        assert list(exc.value.fields) == [field]


def test_the_rms_manager_moves_the_lead_and_its_follow_ups(people):
    from apps.org.models import Employee

    manager = people["rm2"]
    Employee.objects.filter(pk=people["rm"].employee.pk).update(reporting_manager=manager.employee)
    p = contacted(people)
    prop = propose(people, p)
    respond(
        people,
        p,
        prop,
        response="CALLBACK",
        next_followup_at=timezone.now() + timedelta(days=1),
    )
    p = rm_flow.reassign_rm(
        actor=manager,
        prospect_id=p.pk,
        version=fresh(p).version,
        rm_id=manager.employee.pk,
        reason="Ravi resigned",
    )
    assert p.assigned_rm_id == p.processing_employee_id == manager.employee.pk
    assert SourcingFollowUp.objects.get(prospect=p).assigned_employee_id == manager.employee.pk
    last = SourcingAssignment.objects.filter(prospect=p).latest("id")
    assert last.previous_employee_id == people["rm"].employee.pk and last.reason == "Ravi resigned"
    ev = SourcedProspectEvent.objects.filter(prospect=p, kind="ASSIGNED").latest("id")
    assert ev.note == "RM Ravi RM -> Rhea RM: Ravi resigned" and ev.meta["followups_moved"] == 1
    assert Notification.objects.filter(recipient=manager, title__startswith="Lead moved").exists()
    # the earlier RM's proposal stays theirs
    assert LeadProposal.objects.get(prospect=p).proposed_by_id == people["rm"].employee.pk
    # the earlier RM no longer even sees the lead
    with pytest.raises(SourcingNotFound):
        rm_flow.select_product(
            actor=people["rm"], prospect_id=p.pk, version=p.version, product="SIP"
        )
