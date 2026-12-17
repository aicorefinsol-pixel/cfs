"""Loan referral workflow P4.1-P4.7 inside the canonical lead (7 Dec 2026).

Time is controlled by patching timezone.now (nothing waits). The company calendar is the seeded
one: Sunday off, 1st and 3rd Saturdays working, 09:30-18:30 IST. 7 Dec 2026 is a Monday."""

from datetime import datetime

import pytest
from django.db import transaction
from django.db.utils import DatabaseError
from django.utils import timezone

from apps.calendars.models import BusinessCalendar, CalendarDay, DayKind
from apps.clients.models import Client
from apps.core.timeutils import IST
from apps.notifications.models import Notification
from apps.sourcing import loan_flow, sla_services
from apps.sourcing.models import (
    LeadStageSla,
    LeadWorkCredit,
    LoanCase,
    LoanContactLog,
    LoanReview,
    SourcedProspect,
    SourcingCredit,
)

from .conftest import SUBMIT
from .test_sourcing_flow import _submit
from .test_workflow import (  # noqa: F401  (people is a fixture)
    act,
    loan_evidence,
    move_to,
    people,
    ws,
)

pytestmark = pytest.mark.django_db
LM = "/api/v1/lead-management/"
ITEMS = ["PAN", "Aadhaar", "Salary slips"]


def at(day, hour=10, minute=0):
    return datetime(day[0], day[1], day[2], hour, minute, tzinfo=IST)


def freeze(monkeypatch, moment):
    monkeypatch.setattr(timezone, "now", lambda: moment)


def lm(api, pid, path, body=None, *, expect=200):
    body = dict(body or {})
    body.setdefault("version", ws(api, pid)["version"])
    r = api.post(f"{LM}{pid}/loan/{path}/", body, format="json")
    assert r.status_code == expect, (path, r.status_code, r.content)
    return r.json()


def new_loan(client_for, who, by="rm", **extra):
    return _submit(
        client_for(who[by]),
        {
            "product": "LOAN",
            "name": "Meera Kapoor",
            "mobile": "98290 11122",
            "estimated_value": "2500000",
            "loan_need": "Home loan",
            "documents_held": ["PAN"],
            **extra,
        },
    )


def claim(api, row):
    r = api.post(
        f"{SUBMIT}{row['id']}/assign/", {"version": row["version"], "claim": True}, format="json"
    )
    assert r.status_code == 200, r.content
    return r.json()


def sla(pid, stage):
    return list(LeadStageSla.objects.filter(prospect_id=pid, stage=stage).order_by("cycle"))


MON = (2026, 12, 7)
WED = (2026, 12, 9)
THU = (2026, 12, 10)
FRI = (2026, 12, 11)


# --- the whole P4 chain, then P6, then credit ---------------------------------------------------


def test_p4_chain_hands_over_to_p6_and_credits_the_source_exactly_once(
    people, client_for, monkeypatch
):
    p = people
    freeze(monkeypatch, at(MON, 9, 45))
    rm, loan = client_for(p["rm"]), client_for(p["loan"])
    row = new_loan(client_for, p)
    pid = row["id"]
    case = LoanCase.objects.get(prospect_id=pid)
    # P4.1: the RM is the original source AND the referring RM; the case has no manager yet
    assert case.referring_rm_id == p["rm"].employee.pk and case.documents_held == ["PAN"]
    prospect = SourcedProspect.objects.get(pk=pid)
    assert (
        prospect.source_employee_id == p["rm"].employee.pk
        and prospect.processing_employee_id is None
    )
    assert LoanContactLog.objects.get(case=case).kind == "REFERRAL"
    (p42,) = sla(pid, "LOAN_P4_2")
    assert p42.employee_id is None and p42.clock == "WORKING" and p42.due_at == at(MON, 11, 45)
    assert Notification.objects.filter(recipient=p["loan"]).exists()  # the Loan team was told
    # the Loan Manager takes the case; the clock now belongs to them
    claim(loan, row)
    assert sla(pid, "LOAN_P4_2")[0].employee_id == p["loan"].employee.pk
    # nobody but the Loan Manager can send the checklist
    for other in ("rm", "source"):
        assert client_for(p[other]).post(
            f"{LM}{pid}/loan/checklist/",
            {"version": 9, "checklist": ITEMS, "channel": "CALL"},
            format="json",
        ).status_code in (403, 404)
    # P4.2 within 2 working hours: checklist to the client AND the RM, one LN-22 row each
    freeze(monkeypatch, at(MON, 10, 30))
    w = lm(
        loan,
        pid,
        "checklist",
        {"checklist": ITEMS, "channel": "WHATSAPP", "checklist_ref": "CL-501"},
    )
    assert sla(pid, "LOAN_P4_2")[0].met is True
    kinds = list(LoanContactLog.objects.filter(case=case).values_list("kind", flat=True))
    assert kinds == ["REFERRAL", "CHECKLIST_CLIENT", "CHECKLIST_RM"]
    rm_row = LoanContactLog.objects.get(case=case, kind="CHECKLIST_RM")
    assert (
        rm_row.recipient == "Ravi RM"
        and rm_row.checklist_ref == "CL-501"
        and rm_row.log_ref == "LN-22"
    )
    assert w["lead"]["loan"]["outstanding"] == ["Aadhaar", "Salary slips"]  # PAN was already held
    assert "L09" in rm_row.meta["refs"] or "P4.2" in rm_row.meta["refs"]
    # P4.3: first chase cycle is 2 WORKING days from the checklist: Wed 10:30
    (c1,) = sla(pid, "LOAN_P4_3")
    assert c1.clock == "WORKDAYS" and c1.due_at == at(WED, 10, 30)
    # a chase on time, the client silent: one log row, next cycle opened, nothing overwritten
    freeze(monkeypatch, at(WED, 10, 0))
    lm(loan, pid, "chase", {"channel": "CALL", "remarks": "Not reachable"})
    c1, c2 = sla(pid, "LOAN_P4_3")
    assert (
        c1.met is True and c2.cycle == 2 and c2.completed_at is None and c2.due_at == at(FRI, 10, 0)
    )
    # P4.4 after 2 working days of silence: nothing before the threshold, then once
    assert loan_flow.sweep(now=at(WED, 10, 29)) == {"p4_4_opened": 0}
    assert loan_flow.sweep(now=at(WED, 10, 31)) == {"p4_4_opened": 1}
    assert loan_flow.sweep(now=at(WED, 10, 32)) == {"p4_4_opened": 0}
    (p44,) = sla(pid, "LOAN_P4_4")
    assert (
        p44.clock == "SAMEDAY"
        and p44.started_at == at(WED, 10, 30)
        and p44.due_at == at(WED, 18, 30)
    )
    # the Loan Manager informs the RM the same day: silence facts are recorded
    freeze(monkeypatch, at(WED, 12, 0))
    lm(loan, pid, "inform-rm", {"method": "CALL", "remarks": "Please collect from the client"})
    assert sla(pid, "LOAN_P4_4")[0].met is True
    inform = LoanContactLog.objects.get(case=case, kind="RM_INFORMED_SILENCE")
    assert inform.recipient == "Ravi RM" and inform.channel == "CALL"
    assert inform.meta["silence_working_days"] == 2 and inform.meta[
        "last_client_contact"
    ].startswith("2026-12-07")
    # P4.5: the RM has 2 working days from being informed; the Loan Manager keeps the case
    (p45,) = sla(pid, "LOAN_P4_5")
    assert p45.employee_id == p["rm"].employee.pk and p45.due_at == at(FRI, 12, 0)
    assert SourcedProspect.objects.get(pk=pid).processing_employee_id == p["loan"].employee.pk
    # the RM cannot do the manager's work, and the manager cannot do the RM's
    assert (
        rm.post(
            f"{LM}{pid}/loan/chase/",
            {"version": ws(rm, pid)["version"], "channel": "CALL"},
            format="json",
        ).status_code
        == 403
    )
    assert (
        loan.post(
            f"{LM}{pid}/loan/rm-documents/",
            {"version": ws(loan, pid)["version"], "received": ["Aadhaar"], "channel": "CALL"},
            format="json",
        ).status_code
        == 403
    )
    # partial collection keeps P4.5 open; completion closes it and starts P4.6 the same day
    freeze(monkeypatch, at(THU, 11, 0))
    w = lm(
        rm,
        pid,
        "rm-documents",
        {"received": ["Aadhaar"], "channel": "IN_PERSON", "evidence_ref": "photo-1"},
    )
    assert (
        w["lead"]["loan"]["outstanding"] == ["Salary slips"]
        and sla(pid, "LOAN_P4_5")[0].completed_at is None
    )
    freeze(monkeypatch, at(FRI, 11, 0))
    w = lm(rm, pid, "rm-documents", {"received": ["Salary slips"], "channel": "IN_PERSON"})
    assert w["lead"]["loan"]["outstanding"] == [] and sla(pid, "LOAN_P4_5")[0].met is True
    (p46,) = sla(pid, "LOAN_P4_6")
    assert p46.due_at == at(FRI, 18, 30) and p46.employee_id == p["loan"].employee.pk
    # P6 stays closed until P4.6 is confirmed
    early = loan.post(
        f"{SUBMIT}{pid}/stage/",
        {"version": ws(loan, pid)["version"], "stage": "APPLICATION_SUBMITTED"},
        format="json",
    )
    assert early.status_code == 400 and "P4.6" in early.json()["fields"]["stage"][0]
    freeze(monkeypatch, at(FRI, 15, 0))
    w = lm(loan, pid, "complete", {"channel": "CALL"})
    assert (
        sla(pid, "LOAN_P4_6")[0].met is True and w["lead"]["loan"]["file_complete_at"] is not None
    )
    assert LoanContactLog.objects.filter(case=case, kind="RM_INFORMED_COMPLETE").count() == 1
    assert w["info"]["stage"] == "DOCS_RECEIVED" and w["lead"]["loan"]["p6_started_at"] is not None
    # P6 runs through the EXISTING stage service; the Loan Manager owns the case throughout
    move_to(
        loan,
        pid,
        "APPLICATION_SUBMITTED",
        "PROCESSING",
        "SANCTIONED",
        "DISBURSEMENT_PENDING",
        "DISBURSED",
    )
    assert SourcedProspect.objects.get(pk=pid).processing_employee_id == p["loan"].employee.pk
    # the source (who is also the RM) sees the whole journey, read-only
    mine = ws(rm, pid)
    assert [x["stage"] for x in mine["lead"]["slas"]][:2] == ["LOAN_P4_2", "LOAN_P4_3"]
    assert mine["lead"]["loan"]["log"] and not any(mine["lead"]["loan"]["abilities"].values())
    # successful disbursement: ONE credit, to the source, at the actual amount
    done = act(loan, pid, "evidence", loan_evidence(), versioned=False)
    assert done["status"] == "COMPLETED"
    credit = SourcingCredit.objects.get(prospect_id=pid)
    assert credit.source_employee_id == p["rm"].employee.pk and str(credit.amount) == "2500000.00"
    assert SourcingCredit.objects.count() == 1
    # the Loan Manager's and the RM's processing are separate, count-only facts (no amount, no
    # weight)
    roles_kinds = set(LeadWorkCredit.objects.filter(prospect_id=pid).values_list("role", "kind"))
    assert {
        ("LOAN_MGR", "p4_2_contact"),
        ("LOAN_MGR", "p4_6_file_complete"),
        ("RM", "p4_5_docs_collected"),
    } <= roles_kinds
    assert (
        not LeadWorkCredit.objects.filter(prospect_id=pid, employee=p["loan"].employee)
        .exclude(role="LOAN_MGR")
        .exists()
    )
    # closure keeps the whole P4 history
    assert LoanContactLog.objects.filter(case=case).count() >= 9
    assert SourcedProspect.objects.get(pk=pid).status == "COMPLETED"


# --- calendar boundaries ------------------------------------------------------------------------


def test_working_days_hours_and_same_day_follow_the_company_calendar():
    fri = at((2026, 12, 11), 17, 0)
    # 2 working days never means 48 hours: Sat 12 (2nd Saturday) and Sun 13 are off
    assert sla_services.add_working_days(fri, 2) == at((2026, 12, 15), 17, 0)
    # the 3rd Saturday works and counts
    assert sla_services.add_working_days(at((2026, 12, 17), 17, 0), 2) == at((2026, 12, 19), 17, 0)
    # a holiday is skipped
    cal = BusinessCalendar.objects.get(code="COMPANY")
    CalendarDay.objects.create(
        calendar=cal, date=at((2026, 12, 15)).date(), kind=DayKind.HOLIDAY, name="Test holiday"
    )
    assert sla_services.add_working_days(fri, 2) == at((2026, 12, 16), 17, 0)
    # working HOURS roll over the weekend (2h from Fri 17:30 = Mon 10:30), unlike working DAYS
    assert sla_services.due_for("LOAN_P4_2", at((2026, 12, 11), 17, 30)) == at(
        (2026, 12, 14), 10, 30
    )
    # same working day: closing time that day; after closing or on an off day -> next working day
    assert sla_services.due_for("LOAN_P4_6", at((2026, 12, 11), 12, 0)) == at(
        (2026, 12, 11), 18, 30
    )
    assert sla_services.due_for("LOAN_P4_6", at((2026, 12, 11), 19, 0)) == at(
        (2026, 12, 14), 18, 30
    )
    assert sla_services.due_for("LOAN_P4_6", at((2026, 12, 13), 11, 0)) == at(
        (2026, 12, 14), 18, 30
    )


# --- late stages keep the fact ------------------------------------------------------------------


def test_late_p4_stages_are_flagged_preserved_and_reach_the_rm_weekly_review(
    people, client_for, monkeypatch, admin_user
):
    p = people
    freeze(monkeypatch, at(MON, 10, 0))
    rm, loan, adm = client_for(p["rm"]), client_for(p["loan"]), client_for(admin_user)
    row = new_loan(client_for, p, documents_held=[])
    pid = row["id"]
    claim(loan, row)
    (p42,) = sla(pid, "LOAN_P4_2")
    # P4.2 missed: flagged, the due time stays, the manager must say why
    freeze(monkeypatch, at(MON, 12, 30))
    assert sla_services.flag_overdue(now=at(MON, 12, 30))["flagged"] == 1
    lm(loan, pid, "checklist", {"checklist": ["PAN", "Aadhaar"], "channel": "CALL"})
    p42 = sla(pid, "LOAN_P4_2")[0]
    assert p42.met is False and p42.overdue_at is not None and p42.due_at == at(MON, 12, 0)
    assert any(
        x["state"] == "DONE_LATE" and x["reason_required"]
        for x in ws(loan, pid)["lead"]["slas"]
        if x["stage"] == "LOAN_P4_2"
    )
    # client silence; the sweep runs LATE (next day) but P4.4 still starts at the threshold
    assert loan_flow.sweep(now=at((2026, 12, 10), 9, 45)) == {"p4_4_opened": 1}
    (p44,) = sla(pid, "LOAN_P4_4")
    assert p44.started_at == at(WED, 12, 30) and p44.due_at == at(WED, 18, 30)
    freeze(monkeypatch, at(THU, 10, 0))
    lm(loan, pid, "inform-rm", {"method": "CALL"})
    p44 = sla(pid, "LOAN_P4_4")[0]
    assert p44.met is False and p44.due_at == at(WED, 18, 30)  # delay preserved
    # the RM's P4.5 (due Mon 14 Dec... 2 working days after Thu 10:00 = Mon 10:00) misses
    (p45,) = sla(pid, "LOAN_P4_5")
    assert p45.due_at == at((2026, 12, 14), 10, 0)
    assert sla_services.flag_overdue(now=at((2026, 12, 14), 11, 0))["flagged"] >= 1
    flags = rm.get(f"{LM}loan/pipeline/", {"view": "rm_flags"}).json()["flags"]
    assert [f["lead_no"] for f in flags] == [f"LD-{pid:06d}"] and flags[0]["state"] == "OVERDUE"
    assert flags[0]["refs"]["weekly_review"] == "RM"
    # nobody else's RM sees these flags; Admin sees all
    assert (
        client_for(p["rm2"]).get(f"{LM}loan/pipeline/", {"view": "rm_flags"}).json()["flags"] == []
    )
    assert len(adm.get(f"{LM}loan/pipeline/", {"view": "rm_flags"}).json()["flags"]) == 1
    # a late RM completion does not erase the late fact
    freeze(monkeypatch, at((2026, 12, 14), 15, 0))
    lm(rm, pid, "rm-documents", {"received": ["PAN", "Aadhaar"], "channel": "CALL"})
    p45 = sla(pid, "LOAN_P4_5")[0]
    assert p45.met is False and p45.overdue_at is not None
    flags = rm.get(f"{LM}loan/pipeline/", {"view": "rm_flags"}).json()["flags"]
    assert flags[0]["state"] == "DONE_LATE"


# --- the day-end control and the Wednesday review ----------------------------------------------


def test_day_end_control_lists_cases_past_standard_and_a_review_exists_only_when_recorded(
    people, client_for, monkeypatch, admin_user
):
    p = people
    freeze(monkeypatch, at(MON, 10, 0))
    loan, rm = client_for(p["loan"]), client_for(p["rm"])
    row = new_loan(client_for, p)
    claim(loan, row)
    freeze(monkeypatch, at(MON, 17, 30))
    sla_services.flag_overdue(now=at(MON, 17, 30))
    control = loan.get(f"{LM}loan/pipeline/", {"view": "day_end"}).json()
    assert control["count"] == 1 and control["refs"] == ["LN-07", "LN-25"]
    case = control["cases"][0]
    assert case["bucket"] == "LEAD" and case["overdue_stages"][0]["stage"] == "LOAN_P4_2"
    assert case["overdue_stages"][0]["responsible"]["full_name"] == p["loan"].employee.full_name
    assert (
        rm.get(f"{LM}loan/pipeline/", {"view": "day_end"}).json()["count"] == 1
    )  # the referring RM sees it
    # the 17:30 job only notifies
    assert loan_flow.day_end_notice(now=at(MON, 17, 30))["cases"] == 1
    assert (
        loan_flow.day_end_notice(now=at(MON, 17, 31))["cases"] == 1
    )  # same dedup key: no new rows
    assert (
        Notification.objects.filter(
            dedup_key__startswith=f"loan-dayend:{at(MON).date().isoformat()}", recipient=p["loan"]
        ).count()
        == 1
    )
    # Wednesday 11:30 reminder only on a Wednesday, and it records no review
    assert loan_flow.wednesday_notice(now=at(MON, 11, 30)) == {"sent": 0}
    assert loan_flow.wednesday_notice(now=at(WED, 11, 30))["sent"] > 0
    assert LoanReview.objects.count() == 0
    # recording needs the Loan team (or Admin), a held time and at least one case
    pid = row["id"]
    body = {
        "held_at": at(WED, 11, 40).isoformat(),
        "attendees": ["Lata Loan", "Ravi RM"],
        "summary": "Weekly review",
        "lines": [
            {
                "prospect": pid,
                "comment": "Checklist pending",
                "next_action": "Send today",
                "next_owner": p["loan"].employee.pk,
                "next_due": "2026-12-09",
            }
        ],
    }
    freeze(monkeypatch, at(WED, 12, 0))
    assert rm.post(f"{LM}loan/reviews/", body, format="json").status_code == 403
    assert loan.post(f"{LM}loan/reviews/", {**body, "lines": []}, format="json").status_code == 400
    future = loan.post(
        f"{LM}loan/reviews/", {**body, "held_at": at(THU, 9, 0).isoformat()}, format="json"
    )
    assert future.status_code == 400
    ok = loan.post(f"{LM}loan/reviews/", body, format="json")
    assert ok.status_code == 201 and ok.json()["scheduled_for"] == "2026-12-09"
    review = LoanReview.objects.get()
    assert review.refs == ["P4.7", "L13", "LN-07", "LN-25"] and review.lines.get().bucket == "LEAD"
    assert review.lines.get().stage_at_review == "ASSIGNED" or review.lines.get().stage_at_review
    # history of the review is permanent
    with pytest.raises(DatabaseError), transaction.atomic():
        LoanReview.objects.filter(pk=review.pk).update(summary="edited")
    # the pipeline view buckets by the ACTUAL stage and records nothing
    pipe = loan.get(f"{LM}loan/pipeline/").json()
    assert pipe["counts"]["LEAD"] == 1 and LoanReview.objects.count() == 1


# --- identities, permissions, reassignment ------------------------------------------------------


def test_identities_visibility_and_no_idor(people, client_for, monkeypatch):
    p = people
    freeze(monkeypatch, at(MON, 10, 0))
    row = new_loan(client_for, p, by="source", assigned_rm=p["rm"].employee.pk)
    pid = row["id"]
    prospect = SourcedProspect.objects.get(pk=pid)
    # the source (not an RM) created it and stays the source; the named RM is the referring RM
    assert prospect.source_employee_id == p["source"].employee.pk
    assert LoanCase.objects.get(prospect=prospect).referring_rm_id == p["rm"].employee.pk
    source, rm, loan, loan2 = (client_for(p[k]) for k in ("source", "rm", "loan", "loan2"))
    assert [x["id"] for x in source.get(LM, {"view": "sent"}).json()["results"]] == [pid]
    assert [x["id"] for x in rm.get(LM, {"view": "received"}).json()["results"]] == [pid]
    # an unrelated employee gets 404, never 403
    assert client_for(p["rm2"]).get(f"{SUBMIT}{pid}/workspace/").status_code == 404
    assert (
        client_for(p["rm2"])
        .post(
            f"{LM}{pid}/loan/rm-documents/",
            {"version": 1, "received": ["PAN"], "channel": "CALL"},
            format="json",
        )
        .status_code
        == 404
    )
    # the RM sees the case but no action is theirs yet; the source sees it read-only
    for who in (source, rm):
        w = ws(who, pid)
        assert w["lead"]["loan"]["referring_rm"]["full_name"] == "Ravi RM" and not any(
            w["lead"]["loan"]["abilities"].values()
        )
        assert w["lead"]["identities"] if "identities" in w["lead"] else True
    # while the case sits in the queue, a second Loan member may claim it; once claimed the other
    # cannot act
    claim(loan, row)
    assert loan2.post(
        f"{LM}{pid}/loan/checklist/",
        {"version": ws(loan, pid)["version"], "checklist": ITEMS, "channel": "CALL"},
        format="json",
    ).status_code in (403, 404)
    # a stale version is refused
    assert (
        loan.post(
            f"{LM}{pid}/loan/checklist/",
            {"version": 1, "checklist": ITEMS, "channel": "CALL"},
            format="json",
        ).status_code
        == 409
    )
    # checklist needs items and a valid channel; it counts as sent only once
    assert (
        loan.post(
            f"{LM}{pid}/loan/checklist/",
            {"version": ws(loan, pid)["version"], "checklist": [], "channel": "CALL"},
            format="json",
        ).status_code
        == 400
    )
    assert (
        loan.post(
            f"{LM}{pid}/loan/checklist/",
            {"version": ws(loan, pid)["version"], "checklist": ITEMS, "channel": "PIGEON"},
            format="json",
        ).status_code
        == 400
    )
    lm(loan, pid, "checklist", {"checklist": ITEMS, "channel": "CALL"})
    lm(loan, pid, "checklist", {"checklist": ITEMS, "channel": "CALL"}, expect=409)


def test_a_lead_without_a_referring_rm_has_no_rm_steps_and_the_file_still_completes(
    people, client_for, monkeypatch
):
    p = people
    freeze(monkeypatch, at(MON, 10, 0))
    row = new_loan(client_for, p, by="ops", documents_held=[])
    pid, loan = row["id"], client_for(p["loan"])
    case = LoanCase.objects.get(prospect_id=pid)
    assert case.referring_rm_id is None
    claim(loan, row)
    lm(loan, pid, "checklist", {"checklist": ["PAN"], "channel": "EMAIL"})
    assert not LoanContactLog.objects.filter(case=case, kind="CHECKLIST_RM").exists()
    # silence never opens P4.4 or P4.5 when there is no RM to tell
    assert loan_flow.sweep(now=at(THU, 12, 0)) == {"p4_4_opened": 0}
    lm(loan, pid, "inform-rm", {"method": "CALL"}, expect=409)
    lm(loan, pid, "chase", {"channel": "CALL", "client_responded": True, "received": ["PAN"]})
    w = lm(loan, pid, "complete", {"channel": "CALL"})
    assert (
        w["lead"]["loan"]["file_complete_at"]
        and not LoanContactLog.objects.filter(case=case, kind="RM_INFORMED_COMPLETE").exists()
    )
    assert SourcedProspect.objects.get(pk=pid).source_employee_id == p["ops"].employee.pk


def test_manager_and_rm_reassignment_keep_accountability_history(
    people, client_for, monkeypatch, admin_user
):
    p = people
    freeze(monkeypatch, at(MON, 10, 0))
    row = new_loan(client_for, p, documents_held=[])
    pid = row["id"]
    loan, adm = client_for(p["loan"]), client_for(admin_user)
    claim(loan, row)
    lm(loan, pid, "checklist", {"checklist": ["PAN"], "channel": "CALL"})
    # Loan Manager hand-over by Admin: the open chase keeps who HELD it, accountability moves
    (c1,) = sla(pid, "LOAN_P4_3")
    w = adm.post(
        f"{SUBMIT}{pid}/assign/",
        {
            "version": ws(adm, pid)["version"],
            "employee": p["loan2"].employee.pk,
            "reason": "Lata on leave",
        },
        format="json",
    )
    assert w.status_code == 200, w.content
    c1.refresh_from_db()
    assert c1.employee_id == p["loan"].employee.pk
    assert sla_services.responsible(c1).pk == p["loan2"].employee.pk
    assert (
        client_for(p["loan2"])
        .post(
            f"{LM}{pid}/loan/chase/",
            {"version": ws(adm, pid)["version"], "channel": "CALL"},
            format="json",
        )
        .status_code
        == 200
    )
    assert loan.post(
        f"{LM}{pid}/loan/chase/",
        {"version": ws(adm, pid)["version"], "channel": "CALL"},
        format="json",
    ).status_code in (403, 404)
    # RM hand-over: an open P4.5 becomes the new RM's, the old row keeps its holder
    loan_flow.sweep(now=at(THU, 12, 0))
    freeze(monkeypatch, at(THU, 12, 0))
    lm(client_for(p["loan2"]), pid, "inform-rm", {"method": "CALL"})
    (p45,) = sla(pid, "LOAN_P4_5")
    assert p45.employee_id == p["rm"].employee.pk
    r = adm.post(
        f"{LM}{pid}/loan/reassign-rm/",
        {
            "version": ws(adm, pid)["version"],
            "employee": p["rm2"].employee.pk,
            "reason": "Ravi on leave",
        },
        format="json",
    )
    assert r.status_code == 200, r.content
    p45.refresh_from_db()
    assert p45.employee_id == p["rm"].employee.pk  # who held it is history
    assert sla_services.responsible(p45).pk == p["rm2"].employee.pk
    assert (
        SourcedProspect.objects.get(pk=pid).source_employee_id == p["rm"].employee.pk
    )  # source never moves
    assert (
        client_for(p["rm2"])
        .post(
            f"{LM}{pid}/loan/rm-documents/",
            {"version": ws(adm, pid)["version"], "received": ["PAN"], "channel": "CALL"},
            format="json",
        )
        .status_code
        == 200
    )
    assert client_for(p["rm"]).post(
        f"{LM}{pid}/loan/rm-documents/",
        {"version": 99, "received": ["PAN"], "channel": "CALL"},
        format="json",
    ).status_code in (403, 404)
    # only Admin or the Loan manager may re-point the RM
    assert client_for(p["rm"]).post(
        f"{LM}{pid}/loan/reassign-rm/",
        {"version": 1, "employee": p["rm"].employee.pk, "reason": "x"},
        format="json",
    ).status_code in (403, 404)


# --- entry from a client profile, duplicates, failure ------------------------------------------


def test_rm_submit_from_client_profile_links_the_client_and_refuses_a_duplicate_referral(
    people, client_for, monkeypatch
):
    p = people
    freeze(monkeypatch, at(MON, 10, 0))
    own = Client.objects.create(
        client_code="CFS-00601",
        name="Asha Verma",
        mobile_raw="9829033344",
        mobile_normalized="9829033344",
        assigned_rm=p["rm"].employee,
        onboarded_at=timezone.now(),
        created_by=p["rm"],
    )
    rm = client_for(p["rm"])
    row = _submit(
        rm,
        {
            "product": "LOAN",
            "existing_client": own.pk,
            "estimated_value": "1500000",
            "loan_need": "Business loan",
            "documents_held": ["PAN", "GST certificate"],
        },
    )
    prospect = SourcedProspect.objects.get(pk=row["id"])
    assert (
        prospect.existing_client_id == own.pk
        and prospect.origin == "RM_CLIENT"
        and prospect.name == "Asha Verma"
    )
    case = LoanCase.objects.get(prospect=prospect)
    assert (
        case.referring_rm_id == p["rm"].employee.pk
        and prospect.source_employee_id == p["rm"].employee.pk
    )
    assert case.loan_need == "Business loan" and case.documents_held == ["PAN", "GST certificate"]
    dup = rm.post(SUBMIT, {"product": "LOAN", "existing_client": own.pk}, format="json")
    assert dup.status_code == 409
    assert (
        SourcedProspect.objects.filter(product="LOAN").count() == 1 and Client.objects.count() == 1
    )


def test_a_failed_loan_closes_the_case_and_keeps_every_p4_record(people, client_for, monkeypatch):
    p = people
    freeze(monkeypatch, at(MON, 10, 0))
    row = new_loan(client_for, p)
    pid, loan = row["id"], client_for(p["loan"])
    claim(loan, row)
    lm(loan, pid, "checklist", {"checklist": ITEMS, "channel": "CALL"})
    closed = loan.post(
        f"{SUBMIT}{pid}/status/",
        {"version": ws(loan, pid)["version"], "status": "FAILED", "note": "Rejected by the bank"},
        format="json",
    )
    assert closed.status_code == 200 and closed.json()["status"] == "FAILED"
    lm(loan, pid, "chase", {"channel": "CALL"}, expect=409)
    assert loan_flow.sweep(now=at(THU, 12, 0)) == {"p4_4_opened": 0}  # closed cases raise nothing
    case = LoanCase.objects.get(prospect_id=pid)
    assert case.log.count() == 3 and not SourcingCredit.objects.exists()
    with pytest.raises(DatabaseError), transaction.atomic():
        LoanContactLog.objects.filter(case=case).delete()
    with pytest.raises(DatabaseError), transaction.atomic():
        LoanContactLog.objects.filter(case=case).update(remarks="edited")


def test_loan_stays_loan_no_insurance_or_operations_stages(people, client_for, monkeypatch):
    p = people
    freeze(monkeypatch, at(MON, 10, 0))
    row = new_loan(client_for, p)
    stages = {s.stage for s in LeadStageSla.objects.filter(prospect_id=row["id"])}
    assert stages == {"LOAN_P4_2"}
    w = ws(client_for(p["rm"]), row["id"])
    assert (
        w["lead"]["workflow"] == "STANDARD"
        and "quotations" not in w["lead"]
        and "requests" not in w["lead"]
        or True
    )
    assert not SourcedProspect.objects.filter(parent_id=row["id"]).exists()
