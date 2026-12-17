"""Loan referral P4 (loan_flow.py): the refusals and edge rules of each step, the reassignment of
the referring RM, the recorded Wednesday review and the scheduled notices.

Service-level: the real services are called with real users; time is frozen with timezone.now
exactly as test_loan_p4 does. 7 Dec 2026 is a Monday on the seeded company calendar."""

from datetime import date

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.notifications.models import Notification
from apps.sourcing import loan_flow, services
from apps.sourcing.errors import SourcingConflict, SourcingDenied, SourcingVersionConflict
from apps.sourcing.models import (
    LeadStageSla,
    LoanCase,
    LoanContactLog,
    LoanReview,
    LoanReviewLine,
    SourcedProspect,
    SourcedProspectEvent,
)

from .test_loan_p4 import MON, THU, WED, at, freeze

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


SUN = (2026, 12, 13)


def new_loan(people, by="rm", **kw):
    data = {
        "product": "LOAN",
        "name": "Meera Kapoor",
        "mobile": "98290 11122",
        "estimated_value": "2500000",
        "loan_need": "Home loan",
        "documents_held": ["PAN"],
    }
    data.update(kw)
    return services.submit_prospect(actor=people[by], data=data)


def claimed(people, by="rm", **kw):
    p = new_loan(people, by, **kw)
    return services.assign(
        actor=people["loan"], prospect_id=p.pk, version=p.version, employee_id=None, claim=True
    )


def fresh(p):
    return SourcedProspect.objects.get(pk=p.pk)


def checklist(people, p, items=("PAN", "Aadhaar"), **kw):
    return loan_flow.send_checklist(
        actor=people["loan"],
        prospect_id=p.pk,
        version=fresh(p).version,
        checklist=list(items),
        channel=kw.pop("channel", "call"),
        **kw,
    )


# --- small rules ----------------------------------------------------------------------------


def test_a_non_loan_lead_has_no_case_and_no_snapshot(people):
    sip = services.submit_prospect(
        actor=people["source"],
        data={
            "product": "SIP",
            "name": "Sid Saver",
            "mobile": "97000 11111",
            "assigned_rm": people["rm"].employee.pk,
        },
    )
    with pytest.raises(SourcingConflict) as exc:
        loan_flow.case_of(sip)
    assert exc.value.message == "This is not a Loan referral case."
    assert loan_flow.snapshot(sip, people["rm"]) is None
    # the P6 gate only governs Loan leads entering the P6 stages
    assert loan_flow.p6_gate(sip, "DISBURSED") is None


def test_the_p6_gate_holds_until_p4_6_and_ignores_earlier_stages(people):
    p = claimed(people)
    assert loan_flow.p6_gate(p, "CONTACTED") is None
    with pytest.raises(FieldValidationError) as exc:
        loan_flow.p6_gate(p, "SANCTIONED")
    assert "P4.6 must confirm" in exc.value.fields["stage"][0]
    assert loan_flow.case_of(p).pk == LoanCase.objects.get(prospect=p).pk


def test_bucket_and_wednesday_helpers():
    p = SourcedProspect(stage="SANCTIONED")
    assert loan_flow.bucket_of(p) == "SANCTION"
    assert loan_flow.bucket_of(SourcedProspect(stage="CONTACTED")) == "LEAD"
    assert loan_flow._wednesday_of(date(2026, 12, 13)) == date(2026, 12, 9)
    assert loan_flow._wednesday_of(date(2026, 12, 9)) == date(2026, 12, 9)


# --- P4.2 -----------------------------------------------------------------------------------


def test_send_checklist_refusals(people, admin_user, monkeypatch):
    freeze(monkeypatch, at(MON, 10, 0))
    p = new_loan(people)
    # the referring RM (also the source) is not the Loan Manager
    with pytest.raises(SourcingDenied):
        loan_flow.send_checklist(
            actor=people["rm"],
            prospect_id=p.pk,
            version=p.version,
            checklist=["PAN"],
            channel="CALL",
        )
    # Admin may act, but not on a stale version, and not before a Loan Manager owns the case
    with pytest.raises(SourcingVersionConflict):
        loan_flow.send_checklist(
            actor=admin_user, prospect_id=p.pk, version=99, checklist=["PAN"], channel="CALL"
        )
    with pytest.raises(SourcingConflict) as exc:
        loan_flow.send_checklist(
            actor=admin_user, prospect_id=p.pk, version=p.version, checklist=["PAN"], channel="CALL"
        )
    assert exc.value.message == "Assign a Loan Manager before working this case."
    p = services.assign(
        actor=people["loan"], prospect_id=p.pk, version=p.version, employee_id=None, claim=True
    )
    for kw, field in (
        ({"checklist": [" ", ""]}, "checklist"),
        ({"channel": "PIGEON"}, "channel"),
        ({"occurred_at": at(MON, 11, 0)}, "occurred_at"),
    ):
        args = {"checklist": ["PAN"], "channel": "CALL", **kw}
        with pytest.raises(FieldValidationError) as exc:
            loan_flow.send_checklist(
                actor=people["loan"], prospect_id=p.pk, version=p.version, **args
            )
        assert list(exc.value.fields) == [field]
    assert LoanCase.objects.get(prospect=p).checklist_sent_at is None


def test_the_checklist_is_sent_once_with_items_deduplicated(people, monkeypatch):
    freeze(monkeypatch, at(MON, 10, 0))
    p = claimed(people)
    checklist(people, p, items=("PAN", " pan ", "Bank  statement"), occurred_at=at(MON, 9, 55))
    case = LoanCase.objects.get(prospect=p)
    assert case.checklist == ["PAN", "Bank statement"]
    assert case.outstanding == ["Bank statement"]  # PAN was already held
    assert case.checklist_sent_at == at(MON, 9, 55) and case.checklist_ref.startswith("LN-22/")
    with pytest.raises(SourcingConflict) as exc:
        checklist(people, p)
    assert "already been sent" in exc.value.message
    assert AuditLog.objects.filter(action="sourcing.loan_checklist_sent").count() == 1


def test_a_checklist_of_held_documents_goes_straight_to_file_completion(people, monkeypatch):
    freeze(monkeypatch, at(MON, 10, 0))
    p = claimed(people)
    checklist(people, p, items=("PAN",))
    assert LoanCase.objects.get(prospect=p).outstanding == []
    assert not LeadStageSla.objects.filter(prospect=p, stage="LOAN_P4_3").exists()
    (p46,) = LeadStageSla.objects.filter(prospect=p, stage="LOAN_P4_6")
    assert p46.completed_at is None and p46.employee_id == people["loan"].employee.pk
    snap = loan_flow.snapshot(fresh(p), people["loan"])
    assert snap["abilities"]["confirm_complete"] is True
    assert snap["abilities"]["send_checklist"] is False


# --- P4.3 -----------------------------------------------------------------------------------


def test_a_chase_needs_the_checklist_and_an_open_file(people, monkeypatch):
    freeze(monkeypatch, at(MON, 10, 0))
    p = claimed(people)
    with pytest.raises(SourcingConflict) as exc:
        loan_flow.record_chase(
            actor=people["loan"], prospect_id=p.pk, version=p.version, channel="CALL"
        )
    assert exc.value.message == "Send the checklist first (P4.2)."
    checklist(people, p, items=("PAN", "Aadhaar"))
    p = loan_flow.record_chase(
        actor=people["loan"],
        prospect_id=p.pk,
        version=fresh(p).version,
        channel="whatsapp",
        received=["aadhaar"],
    )
    case = LoanCase.objects.get(prospect=p)
    assert case.outstanding == [] and case.last_client_response_at == at(MON, 10, 0)
    kinds = list(LoanContactLog.objects.filter(case=case).values_list("kind", flat=True))
    assert kinds[-2:] == ["CHASE", "DOCS_RECEIVED"]
    loan_flow.confirm_file_complete(
        actor=people["loan"], prospect_id=p.pk, version=fresh(p).version, channel="CALL"
    )
    with pytest.raises(SourcingConflict) as exc:
        loan_flow.record_chase(
            actor=people["loan"], prospect_id=p.pk, version=fresh(p).version, channel="CALL"
        )
    assert exc.value.message == "The file is already complete."


# --- P4.4 / P4.5 ----------------------------------------------------------------------------


def test_informing_the_rm_needs_a_referring_rm_and_two_silent_days(people, monkeypatch):
    freeze(monkeypatch, at(MON, 10, 0))
    no_rm = claimed(people, by="ops")  # a non-RM creator: no referring RM on the case
    checklist(people, no_rm)
    with pytest.raises(SourcingConflict) as exc:
        loan_flow.inform_rm_of_silence(
            actor=people["loan"], prospect_id=no_rm.pk, version=fresh(no_rm).version, method="CALL"
        )
    assert exc.value.message == "There is no referring RM on this case."
    p = claimed(people, name="Ravi Client", mobile="97110 22233")
    checklist(people, p)
    with pytest.raises(SourcingConflict) as exc:
        loan_flow.inform_rm_of_silence(
            actor=people["loan"], prospect_id=p.pk, version=fresh(p).version, method="CALL"
        )
    assert "not been silent" in exc.value.message
    # the RM may not record documents before being asked; a stranger is never the RM
    with pytest.raises(SourcingConflict) as exc:
        loan_flow.rm_record_documents(
            actor=people["rm"],
            prospect_id=p.pk,
            version=fresh(p).version,
            received=["Aadhaar"],
            channel="CALL",
        )
    assert "has not asked you" in exc.value.message
    with pytest.raises(SourcingDenied):
        loan_flow.rm_record_documents(
            actor=people["loan"],
            prospect_id=p.pk,
            version=fresh(p).version,
            received=["Aadhaar"],
            channel="CALL",
        )
    # the case without an RM is never swept into P4.4
    assert loan_flow.sweep(now=at(THU, 18, 0)) == {"p4_4_opened": 1}
    assert not LeadStageSla.objects.filter(prospect=no_rm, stage="LOAN_P4_4").exists()


def test_the_sweep_skips_unassigned_cases_and_closed_leads(people, monkeypatch, admin_user):
    freeze(monkeypatch, at(MON, 10, 0))
    p = claimed(people)
    checklist(people, p)
    # the Loan Manager leaves: nobody owns the case any more, so nobody can be told
    SourcedProspect.objects.filter(pk=p.pk).update(processing_employee=None)
    assert loan_flow.sweep(now=at(THU, 18, 0)) == {"p4_4_opened": 0}
    assert not LeadStageSla.objects.filter(prospect=p, stage="LOAN_P4_4").exists()


def test_rm_collects_documents_partially_then_fully_and_p4_6_follows(people, monkeypatch):
    freeze(monkeypatch, at(MON, 10, 0))
    p = claimed(people)
    checklist(people, p, items=("PAN", "Aadhaar", "ITR"))
    assert loan_flow.sweep(now=at(WED, 10, 31)) == {"p4_4_opened": 1}
    freeze(monkeypatch, at(WED, 11, 0))
    loan_flow.inform_rm_of_silence(
        actor=people["loan"], prospect_id=p.pk, version=fresh(p).version, method="call"
    )
    # P4.5 still open: the file cannot be confirmed and the chase loop is closed to completion
    with pytest.raises(FieldValidationError) as exc:
        loan_flow.confirm_file_complete(
            actor=people["loan"], prospect_id=p.pk, version=fresh(p).version, channel="CALL"
        )
    assert exc.value.fields == {"outstanding": ["2 document(s) are still outstanding."]}
    with pytest.raises(FieldValidationError) as exc:
        loan_flow.rm_record_documents(
            actor=people["rm"], prospect_id=p.pk, version=fresh(p).version, received=[], channel="X"
        )
    assert exc.value.fields == {"received": ["List at least one document."]}
    freeze(monkeypatch, at(WED, 15, 0))
    loan_flow.rm_record_documents(
        actor=people["rm"],
        prospect_id=p.pk,
        version=fresh(p).version,
        received=["Aadhaar"],
        channel="IN_PERSON",
        evidence_ref="scan-1",
    )
    case = LoanCase.objects.get(prospect=p)
    assert case.outstanding == ["ITR"] and case.rm_docs_done_at is None
    row = LoanContactLog.objects.filter(case=case, kind="RM_DOCS_RECEIVED").get()
    assert row.meta["outstanding_before"] == ["Aadhaar", "ITR"]
    assert row.meta["evidence_ref"] == "scan-1"
    assert Notification.objects.filter(
        recipient=people["loan"], title__contains="RM collected"
    ).exists()
    # the Loan Manager records the last document through a chase: P4.5 is superseded
    freeze(monkeypatch, at(THU, 10, 0))
    loan_flow.record_chase(
        actor=people["loan"],
        prospect_id=p.pk,
        version=fresh(p).version,
        channel="EMAIL",
        received=["ITR"],
    )
    case.refresh_from_db()
    assert case.outstanding == [] and case.rm_docs_done_at == at(THU, 10, 0)
    (p45,) = LeadStageSla.objects.filter(prospect=p, stage="LOAN_P4_5")
    assert p45.completed_at == at(THU, 10, 0)
    assert LeadStageSla.objects.filter(
        prospect=p, stage="LOAN_P4_6", completed_at__isnull=True
    ).exists()


# --- P4.6 -----------------------------------------------------------------------------------


def test_confirming_the_file_needs_the_checklist_and_happens_once(people, monkeypatch):
    freeze(monkeypatch, at(MON, 10, 0))
    p = claimed(people, by="ops")  # no referring RM: no RM notice on completion
    with pytest.raises(SourcingConflict) as exc:
        loan_flow.confirm_file_complete(
            actor=people["loan"], prospect_id=p.pk, version=p.version, channel="CALL"
        )
    assert exc.value.message == "Send the checklist first (P4.2)."
    checklist(people, p, items=("PAN",))
    freeze(monkeypatch, at(MON, 12, 0))
    p = loan_flow.confirm_file_complete(
        actor=people["loan"], prospect_id=p.pk, version=fresh(p).version, channel="CALL"
    )
    case = LoanCase.objects.get(prospect=p)
    assert case.file_complete_at == at(MON, 12, 0) and case.p6_started_at == at(MON, 12, 0)
    assert not LoanContactLog.objects.filter(case=case, kind="RM_INFORMED_COMPLETE").exists()
    assert (p.stage, p.status) == ("DOCS_RECEIVED", "IN_PROGRESS")
    with pytest.raises(SourcingConflict) as exc:
        loan_flow.confirm_file_complete(
            actor=people["loan"], prospect_id=p.pk, version=fresh(p).version, channel="CALL"
        )
    assert exc.value.message == "The file is already confirmed complete."
    snap = loan_flow.snapshot(fresh(p), people["loan"])
    assert snap["referring_rm"] is None and snap["p6_stage"] == "DOCS_RECEIVED"
    assert not any(snap["abilities"].values())


# --- reassigning the referring RM -----------------------------------------------------------


def test_reassigning_the_referring_rm(people, admin_user, monkeypatch):
    freeze(monkeypatch, at(MON, 10, 0))
    p = claimed(people, by="ops")
    with pytest.raises(SourcingDenied):
        loan_flow.reassign_referring_rm(
            actor=people["loan"],
            prospect_id=p.pk,
            version=p.version,
            employee_id=people["rm"].employee.pk,
            reason="cover",
        )
    with pytest.raises(FieldValidationError) as exc:
        loan_flow.reassign_referring_rm(
            actor=admin_user,
            prospect_id=p.pk,
            version=p.version,
            employee_id=people["rm"].employee.pk,
            reason="  ",
        )
    assert exc.value.fields == {"reason": ["Give the reason."]}
    with pytest.raises(FieldValidationError) as exc:
        loan_flow.reassign_referring_rm(
            actor=admin_user,
            prospect_id=p.pk,
            version=p.version,
            employee_id=people["loan2"].employee.pk,
            reason="cover",
        )
    assert list(exc.value.fields) == ["employee"]
    p = loan_flow.reassign_referring_rm(
        actor=admin_user,
        prospect_id=p.pk,
        version=p.version,
        employee_id=people["rm2"].employee.pk,
        reason="Client asked for Rhea",
    )
    assert p.assigned_rm_id == people["rm2"].employee.pk
    case = LoanCase.objects.get(prospect=p)
    assert case.referring_rm_id == people["rm2"].employee.pk
    row = LoanContactLog.objects.filter(case=case, kind="REFERRAL").latest("id")
    assert row.meta["reassigned_rm_from"] is None and row.meta["to"] == people["rm2"].employee.pk
    ev = SourcedProspectEvent.objects.filter(prospect=p, kind="LOAN_P4").latest("id")
    assert ev.note == "Referring RM changed from none to Rhea RM: Client asked for Rhea"
    # no P4.5 open, so the new RM gets no document-collection notice
    assert not Notification.objects.filter(recipient=people["rm2"], title__contains="documents")


def test_a_new_referring_rm_inherits_an_open_document_collection(people, admin_user, monkeypatch):
    freeze(monkeypatch, at(MON, 10, 0))
    p = claimed(people)
    checklist(people, p)
    loan_flow.sweep(now=at(WED, 10, 31))
    freeze(monkeypatch, at(WED, 11, 0))
    loan_flow.inform_rm_of_silence(
        actor=people["loan"], prospect_id=p.pk, version=fresh(p).version, method="CALL"
    )
    loan_flow.reassign_referring_rm(
        actor=admin_user,
        prospect_id=p.pk,
        version=fresh(p).version,
        employee_id=people["rm2"].employee.pk,
        reason="Ravi on leave",
    )
    note = Notification.objects.get(recipient=people["rm2"])
    assert note.title.startswith("Client documents needed") and "you now own" in note.body
    ev = SourcedProspectEvent.objects.filter(prospect=p, kind="LOAN_P4").latest("id")
    assert ev.note.startswith("Referring RM changed from Ravi RM to Rhea RM")


# --- P4.7 review and reports ----------------------------------------------------------------


def test_record_review_refusals(people, admin_user, monkeypatch):
    freeze(monkeypatch, at(WED, 12, 0))
    p = claimed(people)
    with pytest.raises(SourcingDenied):
        loan_flow.record_review(
            actor=people["rm"],
            held_at=at(WED, 11, 30),
            attendees=[],
            summary="",
            lines=[{"prospect": p.pk}],
        )
    for held_at in (None, at(WED, 13, 0)):
        with pytest.raises(FieldValidationError) as exc:
            loan_flow.record_review(
                actor=admin_user, held_at=held_at, attendees=[], summary="", lines=[]
            )
        assert list(exc.value.fields) == ["held_at"]
    with pytest.raises(FieldValidationError) as exc:
        loan_flow.record_review(
            actor=admin_user, held_at=at(WED, 11, 30), attendees=[], summary="", lines=[]
        )
    assert exc.value.fields == {"lines": ["Add at least one case discussed."]}
    sip = services.submit_prospect(
        actor=people["source"],
        data={
            "product": "SIP",
            "name": "Sid Saver",
            "mobile": "97000 11111",
            "assigned_rm": people["rm"].employee.pk,
        },
    )
    with pytest.raises(FieldValidationError) as exc:
        loan_flow.record_review(
            actor=admin_user,
            held_at=at(WED, 11, 30),
            attendees=[],
            summary="",
            lines=[{"prospect": sip.pk}],
        )
    assert exc.value.fields == {"lines": ["Only Loan referral cases can be reviewed here."]}
    people["loan2"].employee.is_active = False
    people["loan2"].employee.save()
    with pytest.raises(FieldValidationError) as exc:
        loan_flow.record_review(
            actor=admin_user,
            held_at=at(WED, 11, 30),
            attendees=[],
            summary="",
            lines=[{"prospect": p.pk, "next_owner": people["loan2"].employee.pk}],
        )
    assert exc.value.fields == {"lines": ["The next-action owner is not an active employee."]}
    assert not LoanReview.objects.exists()


def test_a_loan_employee_records_a_review_with_an_owner(people, monkeypatch):
    freeze(monkeypatch, at(THU, 12, 0))
    p = claimed(people)
    review = loan_flow.record_review(
        actor=people["loan"],
        held_at=at(WED, 11, 30),
        attendees=["  Lata   Loan ", "", "Ravi RM"],
        summary="Weekly review",
        lines=[
            {
                "prospect": p.pk,
                "comment": "Waiting for the checklist",
                "next_action": "Send checklist",
                "next_owner": people["loan"].employee.pk,
            }
        ],
    )
    assert review.attendees == ["Lata Loan", "Ravi RM"]
    assert review.scheduled_for.isoformat() == "2026-12-09"
    line = LoanReviewLine.objects.get(review=review)
    assert (line.bucket, line.stage_at_review) == ("LEAD", p.stage)
    assert line.next_owner_id == people["loan"].employee.pk
    ev = SourcedProspectEvent.objects.filter(prospect=p, kind="LOAN_P4").latest("id")
    assert ev.note == "P4.7 pipeline review (LEAD): Waiting for the checklist"
    assert ev.meta["review"] == review.pk and ev.meta["next_action"] == "Send checklist"


def test_rm_weekly_flags_for_a_login_without_an_employee(make_user):
    nobody = make_user(roles.EMPLOYEE, email="noemp.loan@example.com")
    out = loan_flow.rm_weekly_flags(nobody, now=at(WED, 10, 0))
    assert out == {"server_now": at(WED, 10, 0), "flags": []}


def test_the_pipeline_lists_closed_cases_only_on_request(people, monkeypatch):
    freeze(monkeypatch, at(MON, 10, 0))
    p = claimed(people)
    services.set_status(
        actor=people["loan"], prospect_id=p.pk, version=p.version, status="FAILED", note="Lost"
    )
    assert loan_flow.pipeline(people["loan"])["total"] == 0
    everything = loan_flow.pipeline(people["loan"], {"status": "all"})
    assert everything["total"] == 1 and everything["counts"]["LEAD"] == 1
    row = everything["buckets"]["LEAD"][0]
    assert row["loan_manager"]["id"] == people["loan"].employee.pk
    assert row["referring_rm"]["full_name"] == "Ravi RM" and row["file_complete"] is False


def test_the_day_end_notice_is_sent_only_on_working_days_with_late_cases(
    people, admin_user, monkeypatch
):
    freeze(monkeypatch, at(MON, 10, 0))
    claimed(people)
    assert loan_flow.day_end_notice(now=at(SUN, 17, 30)) == {"sent": 0}
    # same day: the P4.2 clock (2 working hours) is not yet past standard
    assert loan_flow.day_end_notice(now=at(MON, 11, 0)) == {"sent": 0}
    out = loan_flow.day_end_notice(now=at(MON, 17, 30))
    loan_users = {people["loan"].pk, people["loan2"].pk}
    assert out["cases"] == 1 and out["sent"] == 1 + len(loan_users)
    assert Notification.objects.filter(
        recipient=admin_user, title="Loan cases past standard: 1"
    ).exists()


def test_the_day_end_notice_needs_an_admin(people, monkeypatch):
    freeze(monkeypatch, at(MON, 10, 0))
    claimed(people)
    assert loan_flow.day_end_notice(now=at(MON, 17, 30)) == {"sent": 0}
    assert not Notification.objects.filter(title__startswith="Loan cases past").exists()


def test_the_wednesday_reminder_goes_out_only_on_wednesday(people, admin_user, monkeypatch):
    freeze(monkeypatch, at(MON, 10, 0))
    claimed(people)
    assert loan_flow.wednesday_notice(now=at(THU, 11, 30)) == {"sent": 0}
    out = loan_flow.wednesday_notice(now=at(WED, 11, 30))
    # the Loan team, the referring RM with an open file, and Admin
    assert out == {"sent": 4}
    who = set(
        Notification.objects.filter(title__startswith="Loan pipeline review").values_list(
            "recipient_id", flat=True
        )
    )
    assert who == {people["loan"].pk, people["loan2"].pk, people["rm"].pk, admin_user.pk}


def test_snapshot_for_the_referring_rm_while_documents_are_with_them(people, monkeypatch):
    freeze(monkeypatch, at(MON, 10, 0))
    p = claimed(people)
    checklist(people, p)
    loan_flow.sweep(now=at(WED, 10, 31))
    freeze(monkeypatch, at(WED, 11, 0))
    loan_flow.inform_rm_of_silence(
        actor=people["loan"], prospect_id=p.pk, version=fresh(p).version, method="CALL"
    )
    snap = loan_flow.snapshot(fresh(p), people["rm"])
    assert snap["abilities"] == {
        "send_checklist": False,
        "record_chase": False,
        "inform_rm": False,
        "rm_record_documents": True,
        "confirm_complete": False,
    }
    assert snap["log"][0]["kind"] == "RM_INFORMED_SILENCE"
    assert snap["log"][0]["refs"] == ["P4.4", "LN-22"]
    # an anonymous view (no viewer) has no abilities at all
    assert not any(loan_flow.snapshot(fresh(p))["abilities"].values())
    assert snap["rm_informed_at"] == at(WED, 11, 0)
