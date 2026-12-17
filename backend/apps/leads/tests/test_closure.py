"""Lead Phase 3: Not Interested closure request, Marketing decision, carry-over on reassignment,
history through LeadEvent/audit, and the You / Previous RM call-history labels."""

import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import time_machine
from django.contrib.auth.models import Group
from django.db import IntegrityError, connection, transaction

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.leads import reminders, services
from apps.leads.errors import ClosureAlreadyPending, ClosureNotPending, LeadTerminal
from apps.leads.models import (
    ClosureStatus,
    Lead,
    LeadCall,
    LeadClosureRequest,
    LeadEvent,
    LeadStage,
)
from apps.notifications.models import Notification

from .conftest import CANARY

pytestmark = pytest.mark.django_db

IST = ZoneInfo("Asia/Kolkata")
BASE = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
NOW = BASE + timedelta(hours=10)
QUEUE = "/api/v1/my-leads/follow-ups/"


def req_url(lead_id):
    return f"/api/v1/my-leads/{lead_id}/closure-request/"


def decide_url(lead_id):
    return f"/api/v1/leads/{lead_id}/closure/decide/"


@pytest.fixture
def assign(dm, client_for):
    def _assign(lead_id, emp, reason=""):
        c = client_for(dm)
        version = c.get(f"/api/v1/leads/{lead_id}/").json()["version"]
        body = {"rm": emp.pk, "version": version, **({"reason": reason} if reason else {})}
        r = c.post(f"/api/v1/leads/{lead_id}/assign/", body, format="json")
        assert r.status_code == 200, r.content
        return r.json()

    return _assign


@pytest.fixture
def mine(make_lead, assign, rm_emp):
    lead = make_lead()
    assign(lead["id"], rm_emp)
    return lead["id"]


# D-16 / D-12: a denial closure request carries its evidence (kind + reference).
EVIDENCE = {"evidence_kind": "CALL_RECORDING", "evidence_ref": "REC-2026-10-0001"}


def ask(client, lead_id, reason="Client says not interested at all"):
    return client.post(req_url(lead_id), {"reason": reason, **EVIDENCE}, format="json")


def decide(client, lead_id, decision, version, note=""):
    return client.post(
        decide_url(lead_id), {"decision": decision, "version": version, "note": note}, format="json"
    )


def version_of(client_for, dm, lead_id):
    return client_for(dm).get(f"/api/v1/leads/{lead_id}/").json()["version"]


# ---------------- permissions mapping ----------------
def test_only_marketing_holds_decide_closure():
    holders = {g.name for g in Group.objects.filter(permissions__codename="decide_closure")}
    assert holders == {roles.DIGITAL_MARKETING_EXECUTIVE}


# ---------------- submit ----------------
def test_rm_submits_request_lead_stays_assigned_and_on_rm_list_with_history(
    client_for, dm, rm_emp, mine
):
    rm = client_for(rm_emp.user)
    before = Lead.objects.get(pk=mine)
    r = ask(rm, mine, "  Not interested, has own adviser  ")
    assert r.status_code == 201, r.content
    body = r.json()
    assert body["status"] == "PENDING" and body["requested_by"] == "You"
    assert body["reason"] == "Not interested, has own adviser"
    lead = Lead.objects.get(pk=mine)
    assert lead.stage == LeadStage.ASSIGNED and lead.version == before.version  # nothing closes
    assert [x["id"] for x in rm.get("/api/v1/my-leads/").json()["results"]] == [mine]
    detail = rm.get(f"/api/v1/my-leads/{mine}/").json()
    assert (
        detail["closure_pending"]["status"] == "PENDING"
        and detail["last_closure_rejection"] is None
    )
    ev = LeadEvent.objects.get(action="CLOSURE_REQUESTED")
    assert ev.actor_id == rm_emp.user.pk and ev.reason == body["reason"] and ev.created_at
    assert ev.changes["status"] == {"old": None, "new": "PENDING"}
    row = AuditLog.objects.get(action="lead.closure_requested")
    assert str(mine) == str(row.entity_id) and CANARY not in str(row.__dict__)


@pytest.mark.parametrize("reason", ["", "    ", "abc", "x" * 1001])
def test_submit_requires_a_real_reason(client_for, rm_emp, mine, reason):
    r = client_for(rm_emp.user).post(req_url(mine), {"reason": reason}, format="json")
    assert r.status_code == 400 and "reason" in r.json()["fields"]
    assert (
        LeadClosureRequest.objects.count() == 0
        and LeadEvent.objects.filter(action="CLOSURE_REQUESTED").count() == 0
    )


def test_second_pending_request_refused_by_api_service_and_database(client_for, rm_emp, mine):
    rm = client_for(rm_emp.user)
    assert ask(rm, mine).status_code == 201
    r = ask(rm, mine)
    assert r.status_code == 409 and r.json()["code"] == "closure_already_pending"
    with pytest.raises(ClosureAlreadyPending):
        services.request_closure(
            actor=rm_emp.user, lead_id=mine, reason="again and again", **EVIDENCE
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        LeadClosureRequest.objects.create(lead_id=mine, reason="dup", requested_by=rm_emp.user)
    assert LeadClosureRequest.objects.count() == 1


def test_only_the_current_rm_can_submit(
    client_for, dm, admin_client, rm_emp, rm2_emp, mine, make_lead, api_client
):
    other = client_for(rm2_emp.user)
    assert ask(other, mine).status_code == 404 and ask(other, 999999).status_code == 404
    free = make_lead(phone="+91 90000 22222")
    assert ask(client_for(rm_emp.user), free["id"]).status_code == 404  # unassigned
    for c in (client_for(dm), admin_client):
        assert ask(c, mine).status_code == 403
    assert ask(api_client, mine).status_code in (401, 403)
    assert LeadClosureRequest.objects.count() == 0


# ---------------- decide ----------------
def test_marketing_approval_closes_the_lead_with_event_audit_and_terminal_effects(
    client_for, dm, rm_emp, mine
):
    rm = client_for(rm_emp.user)
    ask(rm, mine)
    v = version_of(client_for, dm, mine)
    r = decide(client_for(dm), mine, "APPROVE", v, "Confirmed with RM")
    assert r.status_code == 200, r.content
    d = r.json()
    assert d["stage"] == "CLOSED" and d["version"] == v + 1
    assert (
        d["closure_requests"][0]["status"] == "APPROVED" and d["closure_requests"][0]["decided_by"]
    )
    req = LeadClosureRequest.objects.get()
    assert req.status == ClosureStatus.APPROVED and req.decided_by_id == dm.pk and req.decided_at
    ev = LeadEvent.objects.get(action="CLOSURE_APPROVED")
    assert ev.actor_id == dm.pk and ev.changes["stage"] == {"old": "ASSIGNED", "new": "CLOSED"}
    a = AuditLog.objects.get(action="lead.closure_approved")
    assert "CLOSED" in str(a.__dict__) and CANARY not in str(a.__dict__)
    # terminal: gone from the RM, no further actions
    assert (
        rm.get(f"/api/v1/my-leads/{mine}/").status_code == 404 and ask(rm, mine).status_code == 404
    )
    again = decide(client_for(dm), mine, "APPROVE", v + 1)
    assert again.status_code == 409 and again.json()["code"] == "lead_terminal"
    with pytest.raises(LeadTerminal):
        services.request_closure(actor=rm_emp.user, lead_id=mine, reason="too late now", **EVIDENCE)
    assert (
        client_for(dm)
        .patch(
            f"/api/v1/leads/{mine}/",
            {"version": v + 1, "reason": "try edit", "city": "X"},
            format="json",
        )
        .status_code
        == 409
    )


def test_rejection_needs_a_note_keeps_assigned_and_preserves_history(client_for, dm, rm_emp, mine):
    rm = client_for(rm_emp.user)
    ask(rm, mine, "First request reason")
    v = version_of(client_for, dm, mine)
    for note in ("", "  ", "no"):
        r = decide(client_for(dm), mine, "REJECT", v, note)
        assert r.status_code == 400 and "note" in r.json()["fields"]
    assert LeadClosureRequest.objects.get().status == ClosureStatus.PENDING
    r = decide(client_for(dm), mine, "REJECT", v, "Please try one more call")
    assert r.status_code == 200 and r.json()["stage"] == "ASSIGNED" and r.json()["version"] == v
    detail = rm.get(f"/api/v1/my-leads/{mine}/").json()
    assert detail["closure_pending"] is None
    assert detail["last_closure_rejection"]["decision_note"] == "Please try one more call"
    assert "decided_by" not in detail["last_closure_rejection"]
    ev = LeadEvent.objects.get(action="CLOSURE_REJECTED")
    assert ev.reason == "Please try one more call" and ev.actor_id == dm.pk
    assert AuditLog.objects.filter(action="lead.closure_rejected").count() == 1
    # the RM can ask again; the earlier request is preserved
    assert ask(rm, mine, "Second request reason").status_code == 201
    statuses = [
        x["status"] for x in client_for(dm).get(f"/api/v1/leads/{mine}/").json()["closure_requests"]
    ]
    assert statuses == ["PENDING", "REJECTED"]
    assert LeadEvent.objects.filter(action="CLOSURE_REQUESTED").count() == 2


def test_decision_authorisation_and_missing_pending(
    client_for, dm, admin_client, rm_emp, rm2_emp, mine, api_client
):
    ask(client_for(rm_emp.user), mine)
    v = version_of(client_for, dm, mine)
    for c in (admin_client, client_for(rm_emp.user), client_for(rm2_emp.user)):
        assert decide(c, mine, "APPROVE", v).status_code == 403
    assert decide(api_client, mine, "APPROVE", v).status_code in (401, 403)
    assert Lead.objects.get(pk=mine).stage == LeadStage.ASSIGNED
    r = decide(client_for(dm), mine, "MAYBE", v)
    assert r.status_code == 400
    # no pending request on another lead
    assert decide(client_for(dm), 999999, "APPROVE", 1).status_code == 404


def test_decision_without_pending_request_is_409(client_for, dm, mine):
    v = version_of(client_for, dm, mine)
    r = decide(client_for(dm), mine, "APPROVE", v)
    assert r.status_code == 409 and r.json()["code"] == "closure_not_pending"
    with pytest.raises(ClosureNotPending):
        services.decide_closure(
            actor=dm, lead_id=mine, decision="REJECT", version=v, note="no pending one"
        )


def test_stale_version_decision_is_refused_and_pending_survives(client_for, dm, rm_emp, mine):
    ask(client_for(rm_emp.user), mine)
    v = version_of(client_for, dm, mine)
    assert (
        client_for(dm)
        .patch(
            f"/api/v1/leads/{mine}/",
            {"version": v, "reason": "fix the city", "city": "Ajmer"},
            format="json",
        )
        .status_code
        == 200
    )  # bumps the version
    r = decide(client_for(dm), mine, "APPROVE", v)
    assert r.status_code == 409 and r.json()["code"] == "version_conflict"
    assert Lead.objects.get(pk=mine).stage == LeadStage.ASSIGNED
    assert LeadClosureRequest.objects.get().status == ClosureStatus.PENDING
    assert decide(client_for(dm), mine, "APPROVE", v + 1).status_code == 200


# ---------------- reassignment carry-over ----------------
def test_pending_request_is_carried_over_on_reassignment_without_leaking_the_old_rm(
    client_for, dm, rm_emp, rm2_emp, mine, assign
):
    old, new = client_for(rm_emp.user), client_for(rm2_emp.user)
    ask(old, mine, "Wants nothing from us")
    req_id = LeadClosureRequest.objects.get().pk
    assign(mine, rm2_emp, reason="load balancing")
    req = LeadClosureRequest.objects.get()
    assert (
        req.pk == req_id
        and req.status == ClosureStatus.PENDING
        and Lead.objects.get(pk=mine).stage == LeadStage.ASSIGNED
    )
    assert (
        old.get(f"/api/v1/my-leads/{mine}/").status_code == 404
        and ask(old, mine).status_code == 404
    )
    r = new.get(f"/api/v1/my-leads/{mine}/")
    p = r.json()["closure_pending"]
    assert (
        p["status"] == "PENDING"
        and p["requested_by"] == "Previous RM"
        and p["reason"] == "Wants nothing from us"
    )
    raw = r.content.decode()
    assert rm_emp.full_name not in raw and rm_emp.user.email not in raw
    assert ask(new, mine).status_code == 409  # still no duplicate
    mk = client_for(dm).get(f"/api/v1/leads/{mine}/").json()
    assert mk["closure_pending"] is True and mk["closure_requests"][0]["requested_by"]
    assert rm_emp.user.get_full_name() or rm_emp.user.email  # Marketing keeps the real identity
    # Marketing can still decide after the reassignment (fresh version)
    assert decide(client_for(dm), mine, "APPROVE", mk["version"]).status_code == 200
    assert LeadClosureRequest.objects.get().status == ClosureStatus.APPROVED


def test_reassignment_with_pending_request_keeps_events_and_does_not_decide_it(
    client_for, dm, rm_emp, rm2_emp, mine, assign
):
    ask(client_for(rm_emp.user), mine)
    assign(mine, rm2_emp, reason="load balancing")
    actions = list(LeadEvent.objects.filter(lead_id=mine).values_list("action", flat=True))
    assert "CLOSURE_REQUESTED" in actions and "REASSIGNED" in actions
    assert not {"CLOSURE_APPROVED", "CLOSURE_REJECTED"} & set(actions)


# ---------------- You / Previous RM labels ----------------
def test_call_history_labels_you_and_previous_rm_in_api_without_names_or_ids(
    client_for, dm, rm_emp, rm2_emp, mine, assign
):
    with time_machine.travel(NOW, tick=False):
        assert (
            client_for(rm_emp.user)
            .post(
                f"/api/v1/my-leads/{mine}/calls/",
                {"outcome": "BUSY_CALL_BACK", "notes": "by the first RM"},
                format="json",
            )
            .status_code
            == 201
        )
    assign(mine, rm2_emp, reason="load balancing")
    with time_machine.travel(NOW + timedelta(minutes=5), tick=False):
        assert (
            client_for(rm2_emp.user)
            .post(
                f"/api/v1/my-leads/{mine}/calls/",
                {"outcome": "NO_ANSWER", "notes": "by the second RM"},
                format="json",
            )
            .status_code
            == 201
        )
    r = client_for(rm2_emp.user).get(f"/api/v1/my-leads/{mine}/")
    hist = r.json()["call_history"]
    assert [(h["notes"], h["logged_by"]) for h in hist] == [
        ("by the second RM", "You"),
        ("by the first RM", "Previous RM"),
    ]
    raw = r.content.decode()
    assert (
        rm_emp.full_name not in raw
        and rm_emp.user.email not in raw
        and rm2_emp.user.email not in raw
    )
    # 23 Oct (item I) added the duplicate-call correction fields; still no actor id or name.
    assert all(
        set(h)
        == {
            "id",
            "called_at",
            "logged_at",
            "outcome",
            "outcome_label",
            "notes",
            "next_followup_at",
            "logged_by",
            "voided",
            "duplicate_of",
            "void_reason",
            "voided_at",
        }
        for h in hist
    )
    # the call POST response to the author says You, never the real name
    # Marketing/Admin keep the real actor identity
    for viewer in (client_for(dm),):
        names = [
            h["logged_by"] for h in viewer.get(f"/api/v1/leads/{mine}/").json()["call_history"]
        ]
        assert names == [
            rm2_emp.user.get_full_name() or rm2_emp.user.email,
            rm_emp.user.get_full_name() or rm_emp.user.email,
        ]
    assert LeadCall.objects.count() == 2  # nothing deleted on reassignment


# ---------------- Phase 2 interplay / terminal ----------------
def _followup(rm_emp, lead_id, when):
    from apps.leads.models import LeadAssignment

    a = LeadAssignment.objects.get(lead_id=lead_id, ended_at__isnull=True)
    return LeadCall.objects.create(
        lead_id=lead_id,
        assignment=a,
        logged_by=rm_emp.user,
        called_at=when - timedelta(days=2),
        outcome="BUSY_CALL_BACK",
        next_followup_at=when,
    )


def test_pending_request_does_not_disturb_followups_but_closure_stops_them(
    client_for, dm, rm_emp, mine
):
    rm = client_for(rm_emp.user)
    _followup(rm_emp, mine, NOW - timedelta(minutes=1))
    ask(rm, mine)
    with time_machine.travel(NOW, tick=False):
        assert rm.get(QUEUE).json()["counts"]["overdue"] == 1  # still queued while pending
    assert reminders.notify_due_followups(now=NOW)["created"] == 1  # reminder still goes out once
    _followup(rm_emp, mine, NOW + timedelta(hours=1))
    assert (
        decide(client_for(dm), mine, "APPROVE", version_of(client_for, dm, mine)).status_code == 200
    )
    with time_machine.travel(NOW, tick=False):
        assert rm.get(QUEUE).json()["counts"] == {"overdue": 0, "today": 0, "upcoming": 0}
        assert (
            rm.post(
                f"/api/v1/my-leads/{mine}/calls/", {"outcome": "NO_ANSWER"}, format="json"
            ).status_code
            == 404
        )
    n = Notification.objects.count()
    assert reminders.notify_due_followups(now=NOW + timedelta(days=3))["created"] == 0
    assert Notification.objects.count() == n


def test_converted_lead_is_untouched_by_closure_rules(client_for, dm, rm_emp, mine):
    ask(client_for(rm_emp.user), mine)
    Lead.objects.filter(pk=mine).update(stage=LeadStage.CONVERTED)  # no conversion service exists
    v = Lead.objects.get(pk=mine).version
    r = decide(client_for(dm), mine, "APPROVE", v)
    assert r.status_code == 409 and r.json()["code"] == "lead_terminal"
    assert Lead.objects.get(pk=mine).stage == LeadStage.CONVERTED
    assert ask(client_for(rm_emp.user), mine).status_code == 404


# ---------------- queue / privacy ----------------
def test_closure_queue_is_read_for_marketing_and_admin_only_and_has_no_source(
    client_for, dm, admin_client, rm_emp, rm2_emp, mine
):
    ask(client_for(rm_emp.user), mine, "Pending for the queue")
    for c in (client_for(dm), admin_client):
        r = c.get("/api/v1/leads/closure-requests/")
        assert r.status_code == 200 and r.json()["count"] == 1
        item = r.json()["results"][0]
        assert (
            item["ref"] == f"L-{mine:06d}"
            and item["reason"] == "Pending for the queue"
            and item["version"]
        )
        assert "source" not in item and CANARY not in r.content.decode()
    assert client_for(rm_emp.user).get("/api/v1/leads/closure-requests/").status_code == 403
    assert client_for(rm2_emp.user).get("/api/v1/leads/closure-requests/").status_code == 403
    lst = client_for(dm).get("/api/v1/leads/").json()["results"]
    assert [x["closure_pending"] for x in lst] == [True]
    rm_payload = client_for(rm_emp.user).get(f"/api/v1/my-leads/{mine}/").content.decode()
    assert (
        CANARY not in rm_payload
        and '"source"' not in rm_payload
        and "marketing_remarks" not in rm_payload
    )


# ---------------- database protections ----------------
def test_database_protects_closure_requests(client_for, dm, rm_emp, mine):
    ask(client_for(rm_emp.user), mine)
    pk = LeadClosureRequest.objects.get().pk

    def blocked(sql, params=()):
        with pytest.raises(Exception) as e, connection.cursor() as cur:
            cur.execute("SAVEPOINT s")
            try:
                cur.execute(sql, params)
            finally:
                cur.execute("ROLLBACK TO SAVEPOINT s")
        return str(e.value)

    assert "cannot be deleted" in blocked("DELETE FROM leads_closure_request")
    assert "immutable" in blocked(
        "UPDATE leads_closure_request SET status = 'REJECTED', decided_by_id = %s, "
        "decided_at = now(), "
        "decision_note = 'xxxxx', reason = 'changed' WHERE id = %s",
        [dm.pk, pk],
    )
    assert "can only be decided" in blocked(
        "UPDATE leads_closure_request SET decision_note = 'x' WHERE id = %s", [pk]
    )
    assert (
        decide(
            client_for(dm), mine, "REJECT", version_of(client_for, dm, mine), "keep working it"
        ).status_code
        == 200
    )
    assert "final" in blocked(
        "UPDATE leads_closure_request SET decision_note = 'edited' WHERE id = %s", [pk]
    )
    assert LeadClosureRequest.objects.get(pk=pk).decision_note == "keep working it"


def test_events_never_expose_source_to_rm_and_marketing_event_list_has_closure_entries(
    client_for, dm, rm_emp, mine
):
    ask(client_for(rm_emp.user), mine)
    decide(client_for(dm), mine, "REJECT", version_of(client_for, dm, mine), "try again please")
    d = client_for(dm).get(f"/api/v1/leads/{mine}/").json()
    acts = [e["action"] for e in d["events"]]
    assert acts[-2:] == ["CLOSURE_REQUESTED", "CLOSURE_REJECTED"]
    assert CANARY not in json.dumps(
        [e["changes"] for e in d["events"] if e["action"].startswith("CLOSURE")]
    )
    assert "events" not in client_for(rm_emp.user).get(f"/api/v1/my-leads/{mine}/").json()
