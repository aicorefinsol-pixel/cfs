"""The working part of a sourced prospect (workflow_services.py): stage rules, the call log,
follow-ups, documents, the SIP / Lumpsum client owner, Not Interested and reopen.

Service-level: each test calls the real service and checks the error code / field it raises or
the rows, events and audit records it writes."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.sourcing import services
from apps.sourcing import workflow_services as wf
from apps.sourcing.errors import (
    DuplicateSourcedProspect,
    SourcingConflict,
    SourcingDenied,
    SourcingNotFound,
    SourcingVersionConflict,
)
from apps.sourcing.models import (
    SourcedProspect,
    SourcedProspectEvent,
    SourcingContact,
    SourcingDocument,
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


def loan(people, by="source", **kw):
    data = {"product": "LOAN", "name": "Meera Kapoor", "mobile": "98290 11122", **kw}
    return services.submit_prospect(actor=people[by], data=data)


def claimed(people, **kw):
    p = loan(people, **kw)
    return services.assign(
        actor=people["loan"], prospect_id=p.pk, version=p.version, employee_id=None, claim=True
    )


def fresh(p):
    return SourcedProspect.objects.get(pk=p.pk)


def soon(hours=2):
    return timezone.now() + timedelta(hours=hours)


# --- stage ------------------------------------------------------------------------------------


def test_set_stage_needs_an_assignee_and_a_standard_workflow(people, admin_user):
    p = loan(people)
    with pytest.raises(SourcingConflict) as exc:
        wf.set_stage(actor=admin_user, prospect_id=p.pk, version=p.version, stage="CONTACTED")
    assert exc.value.message == "Assign a processing employee before working this prospect."
    rm_first = services.submit_prospect(
        actor=people["source"],
        data={
            "product": "SIP",
            "name": "Sid Saver",
            "mobile": "97000 11111",
            "assigned_rm": people["rm"].employee.pk,
        },
    )
    with pytest.raises(FieldValidationError) as exc:
        wf.set_stage(
            actor=admin_user, prospect_id=rm_first.pk, version=rm_first.version, stage="CONTACTED"
        )
    assert "set by its own actions" in exc.value.fields["stage"][0]


def test_set_stage_refuses_system_stages_and_needs_admin_and_reason_to_go_back(people, admin_user):
    p = claimed(people)
    with pytest.raises(FieldValidationError) as exc:
        wf.set_stage(actor=people["loan"], prospect_id=p.pk, version=p.version, stage="VERIFIED")
    assert exc.value.fields["stage"][0].startswith("'Verified / Completed' cannot be set by hand")
    p = wf.set_stage(actor=people["loan"], prospect_id=p.pk, version=p.version, stage="INTERESTED")
    assert (p.stage, p.status) == ("INTERESTED", "IN_PROGRESS")
    with pytest.raises(SourcingDenied):
        wf.set_stage(
            actor=people["loan"], prospect_id=p.pk, version=p.version, stage="CONTACTED", note="x"
        )
    with pytest.raises(FieldValidationError) as exc:
        wf.set_stage(actor=admin_user, prospect_id=p.pk, version=p.version, stage="CONTACTED")
    assert exc.value.fields == {"note": ["Give the reason for moving a stage back."]}
    p = wf.set_stage(
        actor=admin_user,
        prospect_id=p.pk,
        version=p.version,
        stage="CONTACTED",
        note=" Wrong click ",
    )
    ev = SourcedProspectEvent.objects.filter(prospect=p, kind="STAGE_CHANGE").latest("id")
    assert (ev.old_status, ev.new_status, ev.note) == ("INTERESTED", "CONTACTED", "Wrong click")
    assert ev.meta == {"product": "LOAN", "backward": True, "status_before": "IN_PROGRESS"}
    audit = AuditLog.objects.filter(action="sourcing.stage_changed").latest("id")
    assert audit.new_value == {"stage": "CONTACTED", "note": "Wrong click"}


def test_set_stage_refuses_a_stale_version(people):
    p = claimed(people)
    with pytest.raises(SourcingVersionConflict):
        wf.set_stage(actor=people["loan"], prospect_id=p.pk, version=0, stage="CONTACTED")


# --- calls ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"contacted_at": None}, "contacted_at"),
        ({"contacted_at": "future"}, "contacted_at"),
        ({"mode": "FAX"}, "mode"),
        ({"outcome": "MAYBE"}, "outcome"),
        ({"notes": "   "}, "notes"),
        ({"next_followup_at": "past"}, "next_followup_at"),
    ],
)
def test_log_contact_validation(people, override, field):
    p = claimed(people)
    data = {
        "contacted_at": timezone.now() - timedelta(minutes=10),
        "outcome": "CONNECTED",
        "notes": "Spoke",
        **override,
    }
    if data["contacted_at"] == "future":
        data["contacted_at"] = soon(1)
    if data.get("next_followup_at") == "past":
        data["next_followup_at"] = timezone.now() - timedelta(minutes=1)
    with pytest.raises(FieldValidationError) as exc:
        wf.log_contact(actor=people["loan"], prospect_id=p.pk, data=data)
    assert list(exc.value.fields) == [field]
    assert not SourcingContact.objects.exists()


def test_an_admin_without_an_employee_cannot_log_a_call(people, admin_user):
    p = claimed(people)
    with pytest.raises(SourcingDenied):
        wf.log_contact(
            actor=admin_user,
            prospect_id=p.pk,
            data={"contacted_at": timezone.now(), "outcome": "CONNECTED", "notes": "x"},
        )


def test_a_call_with_a_next_follow_up_schedules_it_and_moves_the_lead_on(people):
    p = claimed(people)
    nxt = soon(30)
    row = wf.log_contact(
        actor=people["loan"],
        prospect_id=p.pk,
        data={
            "contacted_at": timezone.now() - timedelta(minutes=5),
            "mode": "WHATSAPP",
            "outcome": "CALLBACK",
            "notes": " Call after salary ",
            "next_followup_at": nxt,
        },
    )
    assert row.notes == "Call after salary" and row.caller_id == people["loan"].employee.pk
    assert fresh(p).status == "IN_PROGRESS"
    fu = SourcingFollowUp.objects.get(prospect=p)
    assert fu.due_at == nxt and fu.note == "After call: CALLBACK"
    assert fu.assigned_employee_id == people["loan"].employee.pk
    ev = SourcedProspectEvent.objects.get(prospect=p, kind="CONTACT")
    assert ev.meta["mode"] == "WHATSAPP" and ev.meta["next_followup_at"] == nxt.isoformat()


# --- follow-ups -------------------------------------------------------------------------------


def test_follow_ups_need_a_future_time_and_a_free_slot(people):
    p = claimed(people)
    for due in (None, timezone.now() - timedelta(hours=1)):
        with pytest.raises(FieldValidationError) as exc:
            wf.add_followup(actor=people["loan"], prospect_id=p.pk, due_at=due)
        assert list(exc.value.fields) == ["due_at"]
    due = soon(5)
    wf.add_followup(actor=people["loan"], prospect_id=p.pk, due_at=due, note=" first ")
    with pytest.raises(SourcingConflict) as exc:
        wf.add_followup(actor=people["loan"], prospect_id=p.pk, due_at=due)
    assert "exactly that time" in exc.value.message
    assert SourcingFollowUp.objects.filter(prospect=p).count() == 1
    assert SourcingFollowUp.objects.get(prospect=p).note == "first"


def test_follow_ups_of_a_lead_nobody_works_or_a_stranger_cannot_see(people, member):
    p = loan(people)
    with pytest.raises(SourcingDenied):  # the source is read-only
        wf.add_followup(actor=people["source"], prospect_id=p.pk, due_at=soon())
    with pytest.raises(SourcingNotFound):
        wf.complete_followup(actor=people["loan"], followup_id=987654)
    p = claimed(people, name="Other Person", mobile="97110 22233")
    fu = wf.add_followup(actor=people["loan"], prospect_id=p.pk, due_at=soon())
    stranger = member("OPS")
    with pytest.raises(SourcingNotFound):  # the prospect is invisible: 404, never 403
        wf.cancel_followup(actor=stranger, followup_id=fu.pk, reason="no")


def test_edit_follow_up_time_and_note_and_refuse_a_clash(people):
    p = claimed(people)
    a = wf.add_followup(actor=people["loan"], prospect_id=p.pk, due_at=soon(3), note="A")
    b = wf.add_followup(actor=people["loan"], prospect_id=p.pk, due_at=soon(6), note="B")
    with pytest.raises(SourcingConflict) as exc:
        wf.edit_followup(actor=people["loan"], followup_id=b.pk, due_at=a.due_at)
    assert "exactly that time" in exc.value.message
    later = soon(9)
    edited = wf.edit_followup(
        actor=people["loan"], followup_id=b.pk, due_at=later, note="  Bring PAN  "
    )
    assert edited.due_at == later and edited.note == "Bring PAN"
    ev = SourcedProspectEvent.objects.filter(prospect=p, kind="FOLLOWUP").latest("id")
    assert ev.meta["action"] == "edited" and ev.meta["before"]["note"] == "B"
    only_note = wf.edit_followup(actor=people["loan"], followup_id=a.pk, note="Call at noon")
    assert only_note.note == "Call at noon" and only_note.due_at == a.due_at


def test_a_follow_up_already_due_is_rescheduled_not_edited(people):
    p = claimed(people)
    fu = wf.add_followup(actor=people["loan"], prospect_id=p.pk, due_at=soon(1))
    SourcingFollowUp.objects.filter(pk=fu.pk).update(due_at=timezone.now() - timedelta(hours=1))
    with pytest.raises(SourcingConflict) as exc:
        wf.edit_followup(actor=people["loan"], followup_id=fu.pk, note="x")
    assert "already due" in exc.value.message
    with pytest.raises(FieldValidationError) as exc:
        wf.reschedule_followup(actor=people["loan"], followup_id=fu.pk, due_at=soon(), reason=" ")
    assert exc.value.fields == {"reason": ["Give the reason for rescheduling."]}
    new = wf.reschedule_followup(
        actor=people["loan"], followup_id=fu.pk, due_at=soon(24), reason="Client travelling"
    )
    fu.refresh_from_db()
    assert fu.status == "RESCHEDULED" and fu.outcome == "Client travelling"
    assert new.rescheduled_from_id == fu.pk and new.reschedule_reason == "Client travelling"
    # a closed follow-up cannot be closed again
    with pytest.raises(SourcingConflict) as exc:
        wf.complete_followup(actor=people["loan"], followup_id=fu.pk)
    assert exc.value.message == "This follow-up is already closed."


def test_complete_and_cancel_follow_ups(people):
    p = claimed(people)
    a = wf.add_followup(actor=people["loan"], prospect_id=p.pk, due_at=soon(3))
    b = wf.add_followup(actor=people["loan"], prospect_id=p.pk, due_at=soon(4))
    done = wf.complete_followup(actor=people["loan"], followup_id=a.pk, outcome=" Agreed ")
    assert done.status == "COMPLETED" and done.outcome == "Agreed" and done.closed_at
    with pytest.raises(FieldValidationError) as exc:
        wf.cancel_followup(actor=people["loan"], followup_id=b.pk, reason="")
    assert exc.value.fields == {"reason": ["Give the reason."]}
    gone = wf.cancel_followup(actor=people["loan"], followup_id=b.pk, reason="Duplicate")
    assert gone.status == "CANCELLED" and gone.closed_by_id == people["loan"].pk
    actions = [
        e.meta["action"]
        for e in SourcedProspectEvent.objects.filter(prospect=p, kind="FOLLOWUP").order_by("id")
    ]
    assert actions == ["scheduled", "scheduled", "completed", "cancelled"]
    assert AuditLog.objects.filter(action="sourcing.followup_cancelled").count() == 1


# --- documents --------------------------------------------------------------------------------


def test_documents_need_a_title_and_a_reference(people):
    p = claimed(people)
    with pytest.raises(FieldValidationError) as exc:
        wf.add_document(actor=people["loan"], prospect_id=p.pk, title=" ", reference="")
    assert set(exc.value.fields) == {"title", "reference"}
    doc = wf.add_document(
        actor=people["loan"], prospect_id=p.pk, title=" Salary slip ", reference=" s3://slip "
    )
    assert (doc.title, doc.reference) == ("Salary slip", "s3://slip")
    assert SourcingDocument.objects.filter(prospect=p).count() == 1
    with pytest.raises(SourcingDenied):
        wf.add_document(actor=people["source"], prospect_id=p.pk, title="x", reference="y")


# --- client owner -----------------------------------------------------------------------------


def test_only_sip_and_lumpsum_get_a_client_owner(people):
    p = claimed(people)
    with pytest.raises(SourcingConflict) as exc:
        wf.select_client_owner(actor=people["loan"], prospect_id=p.pk, version=p.version, rm_id=1)
    assert "Only SIP and Lumpsum" in exc.value.message


# --- Not Interested / reopen ------------------------------------------------------------------


def test_not_interested_needs_a_reason_and_stops_everything(people):
    p = claimed(people)
    wf.add_followup(actor=people["loan"], prospect_id=p.pk, due_at=soon())
    with pytest.raises(FieldValidationError) as exc:
        wf.mark_not_interested(actor=people["loan"], prospect_id=p.pk, version=p.version, reason="")
    assert list(exc.value.fields) == ["reason"]
    p = wf.mark_not_interested(
        actor=people["loan"], prospect_id=p.pk, version=p.version, reason="Has a loan already"
    )
    assert (p.status, p.stage, p.close_reason) == (
        "NOT_INTERESTED",
        "NOT_INTERESTED",
        "Has a loan already",
    )
    ev = SourcedProspectEvent.objects.get(prospect=p, kind="NOT_INTERESTED")
    assert ev.meta["followups_cancelled"] == 1 and ev.meta["stage_before"] == "ASSIGNED"
    assert ev.meta["sla_stopped"] >= 1  # the P4.2 clock does not keep running
    with pytest.raises(SourcingConflict):
        wf.mark_not_interested(
            actor=people["loan"], prospect_id=p.pk, version=p.version, reason="x"
        )


def test_reopen_rules(people, admin_user):
    p = claimed(people)
    with pytest.raises(SourcingConflict) as exc:
        wf.reopen(actor=admin_user, prospect_id=p.pk, version=p.version, reason="x")
    assert "Only a Not Interested" in exc.value.message
    p = wf.mark_not_interested(
        actor=people["loan"], prospect_id=p.pk, version=p.version, reason="No need"
    )
    with pytest.raises(SourcingDenied):
        wf.reopen(actor=people["loan"], prospect_id=p.pk, version=p.version, reason="x")
    with pytest.raises(FieldValidationError) as exc:
        wf.reopen(actor=admin_user, prospect_id=p.pk, version=p.version, reason=" ")
    assert exc.value.fields == {"reason": ["Give the reason for reopening."]}
    p = wf.reopen(actor=admin_user, prospect_id=p.pk, version=p.version, reason="Called back")
    # it keeps its processor, so it returns as ASSIGNED, the same row
    assert (p.status, p.stage, p.closed_at, p.close_reason) == ("ASSIGNED", "ASSIGNED", None, "")
    assert SourcedProspect.objects.count() == 1
    ev = SourcedProspectEvent.objects.get(prospect=p, kind="REOPENED")
    assert (ev.old_status, ev.new_status, ev.note) == ("NOT_INTERESTED", "ASSIGNED", "Called back")


def test_a_queue_lead_reopens_as_submitted(people, admin_user):
    p = loan(people)
    p = services.set_status(
        actor=people["source"], prospect_id=p.pk, version=p.version, status="CANCELLED", note="Oops"
    )
    p = wf.reopen(actor=admin_user, prospect_id=p.pk, version=p.version, reason="Mistake")
    assert (p.status, p.stage) == ("SUBMITTED", "SUBMITTED")


def test_reopening_is_refused_while_a_duplicate_is_open(people, admin_user):
    p = claimed(people)
    p = wf.mark_not_interested(
        actor=people["loan"], prospect_id=p.pk, version=p.version, reason="No need"
    )
    loan(people, by="ops")  # the same client is sourced again while the first is closed
    with pytest.raises(DuplicateSourcedProspect):
        wf.reopen(actor=admin_user, prospect_id=p.pk, version=p.version, reason="Back")
    assert fresh(p).status == "NOT_INTERESTED"
