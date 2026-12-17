"""Dec 2026: RM Goal Planning + mandatory product selection, Operations KYC Status before Document
Collection,
"Collect From RM" (task for the assigned RM) and the preserved SLA / attribution history."""

import pytest

from apps.notifications.models import Notification
from apps.sourcing.models import (
    EventKind,
    LeadStageSla,
    RmDocumentRequest,
    SourcedProspect,
    SourcedProspectEvent,
    SourcingCredit,
)
from apps.tasks import services as task_services
from apps.tasks.models import Task, TaskStatus

from .conftest import SUBMIT, quote_pdf
from .test_sourcing_flow import _submit
from .test_workflow import (  # noqa: F401  (people is a fixture)
    earlier,
    people,
    rm_first_request,
    ws,
)

pytestmark = pytest.mark.django_db
L = "/api/v1/lead-management/"


def post(api, pid, action, body=None, *, expect=200):
    body = dict(body or {})
    body.setdefault("version", ws(api, pid)["version"])
    r = api.post(f"{L}{pid}/{action}/", body, format="json")
    assert r.status_code == expect, (action, r.status_code, r.content)
    return r.json()


def rm_lead(api_for, who, *, contact=True):
    """An RM-first SIP lead; the RM has logged the first contact (stage CONTACTED)."""
    row = _submit(
        api_for(who["source"]),
        {
            "product": "SIP",
            "name": "Meera Kapoor",
            "mobile": "98290 11122",
            "estimated_value": "2500000",
            "assigned_rm": who["rm"].employee.pk,
        },
    )
    rm = api_for(who["rm"])
    if contact:
        r = rm.post(
            f"{SUBMIT}{row['id']}/contacts/",
            {"contacted_at": earlier(0.01), "outcome": "INTERESTED", "notes": "Spoke"},
            format="json",
        )
        assert r.status_code == 201, r.content
    return row["id"], rm


def clocks(pid, stage):
    return list(LeadStageSla.objects.filter(prospect_id=pid, stage=stage).order_by("cycle"))


# --- CHANGE 1: Goal Planning + product selection ------------------------------------------------


def test_goal_planning_saves_persists_and_keeps_the_stage(client_for, people):
    pid, rm = rm_lead(client_for, people)
    before = SourcedProspect.objects.get(pk=pid)
    out = post(rm, pid, "rm/goal-planning", {"note": "Retirement in 10 years"})
    p = SourcedProspect.objects.get(pk=pid)
    assert p.goal_planning_at is not None and p.goal_planning_note == "Retirement in 10 years"
    assert p.goal_planning_by_id == people["rm"].employee.pk
    assert p.stage == before.stage == "CONTACTED" and p.status == before.status  # never advances
    assert out["lead"]["purpose_product"]["goal_planning"] is True and not p.proposals.exists()
    assert (
        p.assigned_rm_id == before.assigned_rm_id
        and p.source_employee_id == before.source_employee_id
    )


def test_goal_planning_restarts_the_clock_as_a_new_cycle_and_history_stays(client_for, people):
    pid, rm = rm_lead(client_for, people)
    first_contact = clocks(pid, "RM_FIRST_CONTACT")[0]
    post(rm, pid, "rm/goal-planning", {"note": "one"})
    post(rm, pid, "rm/goal-planning", {"note": "two"})
    c1, c2 = clocks(pid, "RM_PRODUCT_SELECTION")
    assert (c1.cycle, c2.cycle) == (1, 2)
    assert (
        c1.stopped_at is not None and c1.completed_at is None and "Goal Planning" in c1.stop_reason
    )  # kept, never erased
    assert c2.stopped_at is None and c2.completed_at is None and c2.due_at > c2.started_at
    first_contact.refresh_from_db()
    assert (
        first_contact.completed_at is not None and first_contact.met is not None
    )  # earlier SLA history intact
    kinds = list(
        SourcedProspectEvent.objects.filter(
            prospect_id=pid, new_status="RM_PRODUCT_SELECTION"
        ).values_list("kind", flat=True)
    )
    assert kinds.count(EventKind.SLA_STARTED) == 2 and kinds.count(EventKind.SLA_STOPPED) == 1


def test_goal_planning_before_first_contact_is_refused(client_for, people):
    pid, rm = rm_lead(client_for, people, contact=False)
    post(rm, pid, "rm/goal-planning", {}, expect=409)
    assert SourcedProspect.objects.get(pk=pid).goal_planning_at is None


def test_next_stage_is_blocked_without_the_selected_product_after_goal_planning(client_for, people):
    pid, rm = rm_lead(client_for, people)
    post(rm, pid, "rm/goal-planning", {})
    r = rm.post(
        f"{L}{pid}/proposals/", {"version": ws(rm, pid)["version"], "product": "SIP"}, format="json"
    )
    assert (
        r.status_code == 400 and "product" in r.json()["fields"]
    )  # backend refuses; Goal Planning is no bypass
    assert SourcedProspect.objects.get(pk=pid).stage == "CONTACTED"
    post(rm, pid, "rm/select-product", {"product": "SIP"})
    out = post(rm, pid, "proposals", {"product": "SIP"})
    assert out["lead"]["proposals"][0]["product"] == "SIP"
    assert SourcedProspect.objects.get(pk=pid).stage == "PROPOSED"


def test_a_different_product_than_selected_cannot_be_proposed(client_for, people):
    pid, rm = rm_lead(client_for, people)
    post(rm, pid, "rm/goal-planning", {})
    post(rm, pid, "rm/select-product", {"product": "LOAN"})
    r = rm.post(
        f"{L}{pid}/proposals/", {"version": ws(rm, pid)["version"], "product": "SIP"}, format="json"
    )
    assert r.status_code == 400


@pytest.mark.parametrize("product", ["SIP", "LUMPSUM", "LOAN", "INSURANCE"])
def test_all_four_product_selections_work_and_complete_the_clock(client_for, people, product):
    pid, rm = rm_lead(client_for, people)
    post(rm, pid, "rm/goal-planning", {})
    out = post(rm, pid, "rm/select-product", {"product": product})
    p = SourcedProspect.objects.get(pk=pid)
    assert p.selected_product == product and p.stage == "CONTACTED"
    assert out["lead"]["purpose_product"]["selected_product"] == product
    (clock,) = clocks(pid, "RM_PRODUCT_SELECTION")
    assert clock.completed_at is not None


@pytest.mark.parametrize("bad", ["", "BONDS", "sip"])
def test_invalid_product_is_rejected_by_the_backend(client_for, people, bad):
    pid, rm = rm_lead(client_for, people)
    post(rm, pid, "rm/select-product", {"product": bad}, expect=400)
    assert SourcedProspect.objects.get(pk=pid).selected_product == ""


def test_only_the_assigned_rm_can_goal_plan_or_select(client_for, people):
    pid, _ = rm_lead(client_for, people)
    for who in ("rm2", "ops", "source"):
        api = client_for(people[who])
        for action, body in (("rm/goal-planning", {}), ("rm/select-product", {"product": "SIP"})):
            r = api.post(f"{L}{pid}/{action}/", {"version": 1, **body}, format="json")
            assert r.status_code in (403, 404, 409), (who, action, r.status_code)
    assert SourcedProspect.objects.get(pk=pid).goal_planning_at is None


def test_existing_proposal_path_without_goal_planning_is_unchanged(client_for, people):
    pid, rm = rm_lead(client_for, people)
    post(rm, pid, "proposals", {"product": "LUMPSUM"})
    assert SourcedProspect.objects.get(pk=pid).stage == "PROPOSED"


def test_goal_planning_leaves_ownership_and_credit_untouched(client_for, people):
    pid, rm = rm_lead(client_for, people)
    before = (
        SourcedProspect.objects.get(pk=pid).source_employee_id,
        SourcedProspect.objects.get(pk=pid).assigned_rm_id,
        SourcingCredit.objects.count(),
    )
    post(rm, pid, "rm/goal-planning", {})
    post(rm, pid, "rm/select-product", {"product": "SIP"})
    p = SourcedProspect.objects.get(pk=pid)
    assert (p.source_employee_id, p.assigned_rm_id, SourcingCredit.objects.count()) == before


# --- CHANGE 2: KYC Status ----------------------------------------------------------------------


def ops_request(client_for, people):
    _, rid = rm_first_request(client_for, people)
    ops = client_for(people["ops"])
    assert (
        ops.post(
            f"{SUBMIT}{rid}/assign/",
            {"version": ws(ops, rid)["version"], "claim": True},
            format="json",
        ).status_code
        == 200
    )
    return rid, ops


def test_kyc_must_be_recorded_before_documents_and_onboarding(client_for, people):
    rid, ops = ops_request(client_for, people)
    assert SourcedProspect.objects.get(pk=rid).kyc_status == ""
    assert (
        ops.post(
            f"{SUBMIT}{rid}/documents/", {"title": "x", "reference": "x.pdf"}, format="json"
        ).status_code
        == 201
    )
    post(ops, rid, "ops/documents-done", expect=409)
    post(ops, rid, "ops/onboard", expect=409)
    post(ops, rid, "ops/kyc", {"status": "MAYBE"}, expect=400)


def test_kyc_yes_skips_document_collection_and_creates_no_task(client_for, people):
    rid, ops = ops_request(client_for, people)
    out = post(ops, rid, "ops/kyc", {"status": "YES"})
    p = SourcedProspect.objects.get(pk=rid)
    assert p.kyc_status == "YES" and p.stage == "KYC_DONE" and p.kyc_recorded_at is not None
    (doc,) = clocks(rid, "OPS_DOC_COLLECTION")
    assert (
        doc.stopped_at is not None and doc.completed_at is None
    )  # skipped, never faked as collected
    assert (
        out["lead"]["abilities"]["can_complete_documents"] is False
        and out["lead"]["abilities"]["can_collect_from_rm"] is False
    )
    post(ops, rid, "ops/documents-done", expect=409)
    post(ops, rid, "ops/collect-from-rm", {"required_documents": "PAN"}, expect=409)
    assert not RmDocumentRequest.objects.filter(prospect=rid).exists()
    # the downstream flow continues: onboarding, purchase link are still mandatory and reachable
    post(ops, rid, "ops/onboard")
    assert clocks(rid, "OPS_PURCHASE_LINK")
    assert [s["state"] for s in out["lead"]["journey"]["steps"] if s["key"] == "documents"] == [
        "skipped"
    ]


def test_kyc_no_enters_document_collection_and_it_is_mandatory(client_for, people):
    rid, ops = ops_request(client_for, people)
    out = post(ops, rid, "ops/kyc", {"status": "NO"})
    p = SourcedProspect.objects.get(pk=rid)
    assert p.kyc_status == "NO" and p.stage == "KYC_NOT_DONE"
    (doc,) = clocks(rid, "OPS_DOC_COLLECTION")
    assert doc.stopped_at is None and doc.completed_at is None
    assert out["lead"]["abilities"]["can_complete_documents"] is True
    post(ops, rid, "ops/onboard", expect=409)  # cannot bypass the documents
    post(ops, rid, "ops/documents-done", expect=400)  # and at least one document is needed
    assert (
        ops.post(
            f"{SUBMIT}{rid}/documents/", {"title": "x", "reference": "x.pdf"}, format="json"
        ).status_code
        == 201
    )
    post(ops, rid, "ops/documents-done")
    post(ops, rid, "ops/onboard")


def test_kyc_is_recorded_once_and_only_by_operations(client_for, people):
    rid, ops = ops_request(client_for, people)
    for who in ("rm", "source", "ops2"):
        r = client_for(people[who]).post(
            f"{L}{rid}/ops/kyc/", {"version": 1, "status": "YES"}, format="json"
        )
        assert r.status_code in (403, 404, 409), who
    post(ops, rid, "ops/kyc", {"status": "NO"})
    post(ops, rid, "ops/kyc", {"status": "YES"}, expect=409)
    assert SourcedProspect.objects.get(pk=rid).kyc_status == "NO"


# --- CHANGE 3: Collect From RM ------------------------------------------------------------------


def _pdf():
    return quote_pdf("pan.pdf")


def test_collect_from_rm_creates_a_complete_task_for_the_assigned_rm(client_for, people):
    rid, ops = ops_request(client_for, people)
    post(ops, rid, "ops/kyc", {"status": "NO"})
    parent = SourcedProspect.objects.get(pk=rid).parent
    before = (parent.source_employee_id, parent.assigned_rm_id, SourcingCredit.objects.count())
    out = post(ops, rid, "ops/collect-from-rm", {"required_documents": "PAN card\nAadhaar"})
    req = RmDocumentRequest.objects.get(prospect=rid)
    task = req.task
    assert (
        task.assigned_to_id == people["rm"].employee.pk and req.rm_id == people["rm"].employee.pk
    )  # the RM on the lead
    assert task.status == TaskStatus.PENDING
    lead = SourcedProspect.objects.get(pk=rid)
    for needle in (
        lead.lead_no,
        "Meera Kapoor",
        "9829011122",
        "SIP",
        "PAN card",
        "Aadhaar",
        "Omkar Ops",
        "collect these documents",
    ):
        assert needle in task.description, needle
    assert Notification.objects.filter(recipient=people["rm"], task=task).exists()
    assert out["lead"]["rm_document_requests"][0]["task_reference"] == task.reference
    parent.refresh_from_db()
    assert (
        parent.source_employee_id,
        parent.assigned_rm_id,
        SourcingCredit.objects.count(),
    ) == before
    # the RM finds it in the ordinary task list
    r = client_for(people["rm"]).get("/api/v1/tasks/")
    assert r.status_code == 200 and task.title in str(r.json())


def test_duplicate_active_request_is_prevented_until_the_task_is_done(client_for, people):
    rid, ops = ops_request(client_for, people)
    post(ops, rid, "ops/kyc", {"status": "NO"})
    post(ops, rid, "ops/collect-from-rm", {"required_documents": "PAN"})
    assert (
        ws(ops, rid)["lead"]["abilities"]["can_collect_from_rm"] is False
    )  # the UI offers no second request
    post(ops, rid, "ops/collect-from-rm", {"required_documents": "PAN"}, expect=409)
    assert RmDocumentRequest.objects.filter(prospect=rid).count() == 1 and Task.objects.count() == 1
    post(ops, rid, "ops/collect-from-rm", {"required_documents": ""}, expect=400)


def test_rm_submits_documents_and_operations_sees_files_and_completion(client_for, people):
    rid, ops = ops_request(client_for, people)
    post(ops, rid, "ops/kyc", {"status": "NO"})
    post(ops, rid, "ops/collect-from-rm", {"required_documents": "PAN"})
    req = RmDocumentRequest.objects.get(prospect=rid)
    rm_user = people["rm"]
    task = task_services.start_task(actor=rm_user, task=req.task, version=req.task.version)
    task_services.add_attachment(actor=rm_user, task=task, upload=_pdf())
    state = ws(ops, rid)["lead"]["rm_document_requests"][0]
    assert (
        state["completed"] is False
        and state["task_status"] == "IN_PROGRESS"
        and state["files"][0]["filename"] == "pan.pdf"
    )
    task_services.complete_task(
        actor=rm_user,
        task=task,
        version=task.version,
        work_completed="Collected",
        outcome="Done",
        remarks="-",
    )
    state = ws(ops, rid)["lead"]["rm_document_requests"][0]
    assert state["completed"] is True and state["task_status"] == "COMPLETED"
    fid = state["files"][0]["id"]
    r = ops.get(f"{L}{rid}/ops/rm-documents/{fid}/download/")
    assert r.status_code == 200 and "attachment" in r["Content-Disposition"]
    # a user who cannot see the lead cannot fetch the file
    assert (
        client_for(people["loan"]).get(f"{L}{rid}/ops/rm-documents/{fid}/download/").status_code
        == 404
    )
    # once the RM task is complete, a fresh request is allowed again; Operations then completes the
    # stage normally
    post(ops, rid, "ops/collect-from-rm", {"required_documents": "Bank statement"})
    assert RmDocumentRequest.objects.filter(prospect=rid).count() == 2


def test_unauthorised_employees_cannot_collect_from_rm(client_for, people):
    rid, ops = ops_request(client_for, people)
    post(ops, rid, "ops/kyc", {"status": "NO"})
    for who in ("rm", "source", "ops2", "loan"):
        r = client_for(people[who]).post(
            f"{L}{rid}/ops/collect-from-rm/",
            {"version": 1, "required_documents": "PAN"},
            format="json",
        )
        assert r.status_code in (403, 404, 409), (who, r.status_code)
    assert not RmDocumentRequest.objects.filter(prospect=rid).exists() and Task.objects.count() == 0


def test_collect_from_rm_needs_kyc_no(client_for, people):
    rid, ops = ops_request(client_for, people)
    post(
        ops, rid, "ops/collect-from-rm", {"required_documents": "PAN"}, expect=409
    )  # KYC not yet recorded
    assert Task.objects.count() == 0


def test_sla_history_survives_the_whole_flow(client_for, people):
    rid, ops = ops_request(client_for, people)
    before = list(
        LeadStageSla.objects.filter(prospect=rid).values_list(
            "id", "stage", "cycle", "started_at", "due_at"
        )
    )
    post(ops, rid, "ops/kyc", {"status": "YES"})
    after = list(
        LeadStageSla.objects.filter(prospect=rid).values_list(
            "id", "stage", "cycle", "started_at", "due_at"
        )
    )
    assert all(row in after for row in before)  # nothing rewritten or deleted
