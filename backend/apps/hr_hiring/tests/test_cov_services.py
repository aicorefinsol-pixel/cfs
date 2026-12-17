"""Additional service coverage for HR Hiring: matrix validation, requirement creation and
reassignment, cancellation with an open hold, stage ordering, interview progress, partial
closures, hold decisions and the overdue-reason review loop."""

from datetime import date

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.hr_hiring import services
from apps.hr_hiring.errors import HiringConflict, HiringNotAllowed, HiringNotFound
from apps.hr_hiring.models import (
    Closure,
    Event,
    MatrixVersion,
    OverdueReview,
    OverdueReviewLog,
    Requirement,
)
from apps.notifications.models import Notification
from apps.org.tests.factories import EmployeeFactory

from .conftest import _dept, do_stage, finish, ist, pdf

pytestmark = pytest.mark.django_db


def _fields(excinfo):
    return excinfo.value.fields


def _create(admin, ops, hr, **kw):
    args = dict(
        actor=admin,
        title="Branch RM",
        department_id=ops.pk,
        vacancies=1,
        jd_details="",
        hr_owner_id=hr.employee.pk,
    )
    args.update(kw)
    return services.create_requirement(**args)


def _overdue_with_reason(req, freeze, hr):
    freeze(ist(2026, 12, 23))
    services.flag_overdue()
    services.submit_overdue_reason(actor=hr, req_id=req.pk, reason="Candidates unavailable")


# ---- H10 matrix ----------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("jd", "message"),
    [
        ("abc", "Enter a number."),
        ("NaN", "Enter a number."),
        ("Infinity", "Enter a number."),
        (None, "Enter a number."),
    ],
)
def test_matrix_weight_must_be_a_finite_number(freeze, admin, jd, message):
    with pytest.raises(FieldValidationError) as exc:
        services.create_matrix_version(
            actor=admin, jd=jd, interview="0.3", close="0.25", effective_from=date(2026, 12, 20)
        )
    assert _fields(exc) == {"jd_weight": [message]}


def test_matrix_effective_from_must_be_a_date(freeze, admin):
    with pytest.raises(FieldValidationError) as exc:
        services.create_matrix_version(
            actor=admin, jd="0.2", interview="0.3", close="0.25", effective_from="2026-12-20"
        )
    assert _fields(exc) == {"effective_from": ["Choose a date."]}


def test_matrix_new_version_is_numbered_and_audited(freeze, admin):
    before = MatrixVersion.objects.count()
    row = services.create_matrix_version(
        actor=admin,
        jd="0.2",
        interview="0.30",
        close="0.250",
        effective_from=date(2026, 12, 20),
        note="n" * 400,
    )
    assert row.version == before + 1 and len(row.note) == 300
    assert str(row.jd_weight) == "0.200" and row.created_by == admin
    log = AuditLog.objects.get(action="hr_hiring.matrix_created", entity_id=str(row.pk))
    assert log.new_value == {
        "version": row.version,
        "effective_from": "2026-12-20",
        "jd_weight": "0.200",
        "interview_weight": "0.300",
        "close_weight": "0.250",
    }
    # in force only from its effective date
    assert services.current_matrix(date(2026, 12, 19)).pk != row.pk
    assert services.current_matrix(date(2026, 12, 20)).pk == row.pk


def test_current_matrix_before_any_version_is_a_conflict():
    with pytest.raises(HiringConflict) as exc:
        services.current_matrix(date(1990, 1, 1))
    assert exc.value.message == "No H10 matrix version is in force yet."


# ---- creation ------------------------------------------------------------------------------------
def test_create_requirement_validation(freeze, admin, hr, ops):
    with pytest.raises(FieldValidationError) as exc:
        _create(admin, ops, hr, title="ab")
    assert _fields(exc) == {"title": ["Enter at least 3 characters."]}
    with pytest.raises(FieldValidationError) as exc:
        _create(admin, ops, hr, department_id=987654)
    assert _fields(exc) == {"department": ["Choose a department."]}
    for bad in ("many", None, 0, 501):
        with pytest.raises(FieldValidationError) as exc:
            _create(admin, ops, hr, vacancies=bad)
        assert _fields(exc) == {"vacancies": ["Enter the number of vacancies (1 or more)."]}


def test_create_requirement_owner_must_be_plain_hr(freeze, admin, hr, ops, make_user):
    wrong_dept = EmployeeFactory(
        user=make_user(roles.HR, email="hh-cov-ops@example.com"), department=ops
    )
    boss_hr_user = make_user(roles.HR, roles.BOSS, email="hh-cov-boss@example.com")
    boss_hr = EmployeeFactory(user=boss_hr_user, department=_dept("HR", "Human Resources"))
    no_role = EmployeeFactory(
        user=make_user(email="hh-cov-norole@example.com"), department=_dept("HR", "Human Resources")
    )
    for emp_id in (wrong_dept.pk, boss_hr.pk, no_role.pk, 999999):
        with pytest.raises(FieldValidationError) as exc:
            _create(admin, ops, hr, hr_owner_id=emp_id)
        assert _fields(exc) == {"hr_owner": ["Choose an active HR employee with a login."]}


def test_create_requirement_notifies_owner(req, hr):
    n = Notification.objects.get(recipient=hr)
    assert n.title == f"New hiring requirement {req.ref}"
    assert n.body == "Senior RM (2 vacancy). Due 22 Dec 2026."
    assert n.dedup_key == f"hr-hiring:{req.pk}:assigned:{hr.pk}"


# ---- reassign ------------------------------------------------------------------------------------
def test_reassign_moves_owner_with_event_audit_and_notification(req, admin, hr, hr_two):
    out = services.reassign(
        actor=admin, req_id=req.pk, hr_owner_id=hr_two.employee.pk, reason="Workload balance"
    )
    assert out.hr_owner == hr_two.employee and out.version == req.version + 1
    ev = Event.objects.get(requirement=req, kind="REASSIGNED")
    assert ev.detail == {
        "old": hr.employee.pk,
        "new": hr_two.employee.pk,
        "reason": "Workload balance",
    }
    assert AuditLog.objects.filter(action="hr_hiring.reassigned", entity_id=str(req.pk)).exists()
    n = Notification.objects.get(recipient=hr_two)
    assert n.title == f"Hiring requirement {req.ref} assigned to you" and n.body == "Senior RM"
    # the old owner can no longer work it
    with pytest.raises(HiringNotAllowed):
        services.upload_evidence(actor=hr, req_id=req.pk, upload=pdf())


def test_reassign_refusals(req, admin, hr, hr_two):
    with pytest.raises(HiringNotAllowed):
        services.reassign(
            actor=hr, req_id=req.pk, hr_owner_id=hr_two.employee.pk, reason="Mine now"
        )
    with pytest.raises(HiringNotFound):
        services.reassign(
            actor=admin, req_id=987654, hr_owner_id=hr_two.employee.pk, reason="Missing"
        )
    with pytest.raises(HiringConflict) as exc:
        services.reassign(
            actor=admin, req_id=req.pk, hr_owner_id=hr.employee.pk, reason="Same person"
        )
    assert exc.value.message == "That employee already owns this requirement."
    with pytest.raises(FieldValidationError) as exc:
        services.reassign(actor=admin, req_id=req.pk, hr_owner_id=hr_two.employee.pk, reason="x")
    assert _fields(exc) == {"reason": ["Enter at least 5 characters."]}
    services.cancel(actor=admin, req_id=req.pk, reason="Role dropped")
    with pytest.raises(HiringConflict) as exc:
        services.reassign(
            actor=admin, req_id=req.pk, hr_owner_id=hr_two.employee.pk, reason="Too late now"
        )
    assert exc.value.message == "This requirement is no longer in progress."


# ---- cancel --------------------------------------------------------------------------------------
def test_cancel_closes_a_requested_hold_as_rejected(req, admin, hr):
    hold = services.request_hold(actor=hr, req_id=req.pk, reason="Budget not approved")
    services.cancel(actor=admin, req_id=req.pk, reason="Position frozen")
    hold.refresh_from_db()
    assert hold.status == "REJECTED" and hold.decided_by == admin
    assert hold.decision_reason == "Requirement cancelled" and hold.hold_end is None
    req.refresh_from_db()
    assert req.status == "CANCELLED" and req.cancel_reason == "Position frozen"
    assert services.sla_view(req)["state"] == "CANCELLED"
    assert services.sla_view(req)["seconds_remaining"] == 0
    assert Notification.objects.filter(
        recipient=hr, title=f"Hiring requirement {req.ref} cancelled"
    ).exists()
    with pytest.raises(HiringConflict) as exc:
        services.cancel(actor=admin, req_id=req.pk, reason="Cancel again")
    assert exc.value.message == "Only a requirement in progress can be cancelled."


def test_cancel_ends_an_approved_hold_without_extension(req, freeze, admin, hr):
    freeze(ist(2026, 12, 14, 11))
    hold = services.request_hold(actor=hr, req_id=req.pk, reason="Budget not approved")
    services.decide_hold(actor=admin, hold_id=hold.pk, decision="APPROVE", reason="Fine")
    freeze(ist(2026, 12, 15, 11))
    services.cancel(actor=admin, req_id=req.pk, reason="Position frozen")
    hold.refresh_from_db()
    assert hold.status == "ENDED" and hold.hold_end == ist(2026, 12, 15, 11)
    assert hold.ended_by == admin and hold.extended_by_seconds == 0
    assert hold.decision_reason == "Fine"  # the original decision is kept
    req.refresh_from_db()
    assert req.due_at == req.original_due_at


# ---- stages --------------------------------------------------------------------------------------
def test_complete_stage_rejects_close_and_unknown(req, hr):
    for stage in ("CLOSE", "OTHER"):
        with pytest.raises(FieldValidationError) as exc:
            services.complete_stage(actor=hr, req_id=req.pk, stage=stage)
        assert _fields(exc) == {"stage": ["Choose Prepare JD or Conduct Interview."]}


def test_stage_credit_event_and_audit(req, hr):
    do_stage(hr, req, "JD")
    rec = req.stages.get(stage="JD")
    assert rec.credit == req.matrix.jd_weight and rec.completed_by == hr.employee
    ev = Event.objects.get(requirement=req, kind="STAGE_COMPLETED")
    assert ev.detail == {"stage": "JD", "completed_by": hr.employee.pk, "credit": str(rec.credit)}
    assert AuditLog.objects.filter(
        action="hr_hiring.stage_completed", entity_id=str(req.pk), new_value__stage="JD"
    ).exists()


def test_interview_progress_only_during_interview(req, hr):
    with pytest.raises(HiringConflict) as exc:
        services.record_progress(actor=hr, req_id=req.pk, note="Shortlisted three")
    assert "interview stage is in progress" in exc.value.message
    do_stage(hr, req, "JD")
    with pytest.raises(FieldValidationError) as exc:
        services.record_progress(actor=hr, req_id=req.pk, note="ok")
    assert _fields(exc) == {"note": ["Enter at least 5 characters."]}
    services.record_progress(actor=hr, req_id=req.pk, note="  Shortlisted three  ")
    ev = Event.objects.get(requirement=req, kind="INTERVIEW_PROGRESS")
    assert ev.detail == {"note": "Shortlisted three"} and ev.actor == hr


def test_close_positions_order_evidence_and_count(req, hr):
    with pytest.raises(HiringConflict) as exc:
        services.close_positions(actor=hr, req_id=req.pk, count=1)
    assert "before closing positions" in exc.value.message
    do_stage(hr, req, "JD", "jd.pdf", b"1")
    do_stage(hr, req, "INTERVIEW", "iv.pdf", b"2")
    with pytest.raises(HiringConflict) as exc:
        services.close_positions(actor=hr, req_id=req.pk, count=1)
    assert exc.value.message.startswith("Upload the closure evidence")
    services.upload_evidence(actor=hr, req_id=req.pk, upload=pdf("offer.pdf", b"3"))
    for bad in ("two", 0, 3):
        with pytest.raises(FieldValidationError) as exc:
            services.close_positions(actor=hr, req_id=req.pk, count=bad)
        assert _fields(exc) == {"count": ["Enter 1 to 2 positions."]}
    out = services.close_positions(actor=hr, req_id=req.pk, count="1", note=" first offer ")
    assert out.status == "ACTIVE" and Closure.objects.get(requirement=req).note == "first offer"
    with pytest.raises(FieldValidationError) as exc:
        services.close_positions(actor=hr, req_id=req.pk, count=2)
    assert _fields(exc) == {"count": ["Enter 1 to 1 positions."]}
    out = services.close_positions(actor=hr, req_id=req.pk, count=1)
    assert out.status == "COMPLETED" and out.overdue_at is None
    ev = Event.objects.get(requirement=req, kind="COMPLETED")
    assert ev.detail == {"late": False}
    assert services.sla_view(out)["state"] == "DONE"
    # nothing more can be filed on a completed requirement
    with pytest.raises(HiringConflict):
        services.upload_evidence(actor=hr, req_id=req.pk, upload=pdf("late.pdf", b"9"))


def test_non_hr_actor_cannot_work_a_stage(req, make_user):
    rm = make_user(roles.RELATIONSHIP_MANAGER, email="hh-cov-rm@example.com")
    with pytest.raises(HiringNotAllowed):
        services.record_progress(actor=rm, req_id=req.pk, note="Not my job")


# ---- holds ---------------------------------------------------------------------------------------
def test_request_hold_notifies_admins_not_boss(req, hr, admin, admin_two, boss):
    hold = services.request_hold(actor=hr, req_id=req.pk, reason="Budget not approved")
    recipients = set(
        Notification.objects.filter(dedup_key__contains=f":hold{hold.pk}:").values_list(
            "recipient_id", flat=True
        )
    )
    assert recipients == {admin.pk, admin_two.pk}
    assert services.sla_view(req)["hold_request_pending"] == hold.pk


def test_decide_hold_refusals(req, hr, admin):
    hold = services.request_hold(actor=hr, req_id=req.pk, reason="Budget not approved")
    with pytest.raises(HiringNotFound):
        services.decide_hold(actor=admin, hold_id=987654, decision="APPROVE")
    with pytest.raises(FieldValidationError) as exc:
        services.decide_hold(actor=admin, hold_id=hold.pk, decision="MAYBE")
    assert _fields(exc) == {"decision": ["Choose APPROVE or REJECT."]}
    services.decide_hold(actor=admin, hold_id=hold.pk, decision="REJECT", reason="No budget")
    hold.refresh_from_db()
    assert hold.status == "REJECTED" and hold.decision_reason == "No budget"
    n = Notification.objects.get(
        recipient=hr, dedup_key=f"hr-hiring:{req.pk}:holddec{hold.pk}:{hr.pk}"
    )
    assert n.body == "No budget"
    assert n.title == f"SLA hold rejected ({req.ref})"


def test_the_hold_decision_notification_names_the_decision(req, hr, admin):
    hold = services.request_hold(actor=hr, req_id=req.pk, reason="Budget not approved")
    services.decide_hold(actor=admin, hold_id=hold.pk, decision="APPROVE")
    n = Notification.objects.get(
        recipient=hr, dedup_key=f"hr-hiring:{req.pk}:holddec{hold.pk}:{hr.pk}"
    )
    assert n.title == f"SLA hold approved ({req.ref})"
    assert n.body == "Approved"


def test_decide_hold_on_cancelled_requirement(req, hr, admin):
    hold = services.request_hold(actor=hr, req_id=req.pk, reason="Budget not approved")
    # cancelled concurrently by another path while the hold request was still open
    Requirement.objects.filter(pk=req.pk).update(
        status="CANCELLED", cancelled_at=ist(2026, 12, 14), cancelled_by=admin, cancel_reason="x"
    )
    with pytest.raises(HiringConflict) as exc:
        services.decide_hold(actor=admin, hold_id=hold.pk, decision="APPROVE")
    assert exc.value.message == "This requirement is no longer in progress."


def test_end_hold_refusals(req, hr, admin):
    hold = services.request_hold(actor=hr, req_id=req.pk, reason="Budget not approved")
    with pytest.raises(HiringNotAllowed):
        services.end_hold(actor=hr, hold_id=hold.pk)
    with pytest.raises(HiringConflict) as exc:
        services.end_hold(actor=admin, hold_id=hold.pk)
    assert exc.value.message == "Only an active hold can be ended."


def test_end_hold_same_instant_keeps_deadline(req, freeze, hr, admin):
    hold = services.request_hold(actor=hr, req_id=req.pk, reason="Budget not approved")
    services.decide_hold(actor=admin, hold_id=hold.pk, decision="APPROVE")
    view = services.sla_view(req)
    assert view["state"] == "ON_HOLD" and view["on_hold_since"] == ist(2026, 12, 14)
    services.end_hold(actor=admin, hold_id=hold.pk)
    hold.refresh_from_db()
    req.refresh_from_db()
    assert hold.extended_by_seconds == 0 and hold.due_after == hold.due_before
    assert req.due_at == req.original_due_at


def test_request_hold_refused_once_overdue_flagged(req, freeze, hr):
    freeze(ist(2026, 12, 23))
    services.flag_overdue()
    freeze(ist(2026, 12, 14, 11))  # even if the clock reads earlier, the flag decides
    with pytest.raises(HiringConflict) as exc:
        services.request_hold(actor=hr, req_id=req.pk, reason="Need more time")
    assert "deadline has passed" in exc.value.message


# ---- overdue reasons and review ------------------------------------------------------------------
def test_flag_overdue_notifies_owner_and_admins(req, freeze, hr, admin):
    freeze(ist(2026, 12, 23))
    assert services.flag_overdue() == {"flagged": 1}
    req.refresh_from_db()
    ev = Event.objects.get(requirement=req, kind="OVERDUE")
    assert ev.actor is None and ev.detail == {"due_at": req.due_at.isoformat()}
    assert set(
        Notification.objects.filter(dedup_key__contains=":overdue:").values_list(
            "recipient_id", flat=True
        )
    ) == {hr.pk, admin.pk}


def test_submit_overdue_reason_scope(req, freeze, hr, hr_two, admin, make_user):
    freeze(ist(2026, 12, 23))
    services.flag_overdue()
    with pytest.raises(HiringNotAllowed):
        services.submit_overdue_reason(actor=hr_two, req_id=req.pk, reason="Not mine at all")
    with pytest.raises(FieldValidationError):
        services.submit_overdue_reason(actor=hr, req_id=req.pk, reason="no")
    services.cancel(actor=admin, req_id=req.pk, reason="Position frozen")
    with pytest.raises(HiringConflict) as exc:
        services.submit_overdue_reason(actor=hr, req_id=req.pk, reason="Too late for that")
    assert "not overdue" in exc.value.message
    req.refresh_from_db()
    assert services.reason_required(req) is False


def test_submit_overdue_reason_by_stage_performer(req, freeze, hr, hr_two, admin):
    do_stage(hr, req, "JD")
    services.reassign(
        actor=admin, req_id=req.pk, hr_owner_id=hr_two.employee.pk, reason="Workload balance"
    )
    freeze(ist(2026, 12, 23))
    services.flag_overdue()
    obj = services.submit_overdue_reason(actor=hr, req_id=req.pk, reason="JD took long")
    assert obj.submitted_by == hr
    review = OverdueReview.objects.get(requirement=req)
    assert review.status == "PENDING_REVIEW"
    assert OverdueReviewLog.objects.get(review=review).kind == "SUBMITTED"


def test_review_reason_validation(req, freeze, hr, admin):
    with pytest.raises(FieldValidationError) as exc:
        services.review_reason(actor=admin, req_id=req.pk, decision="LOVE_IT")
    assert "decision" in _fields(exc)
    with pytest.raises(FieldValidationError) as exc:
        services.review_reason(actor=admin, req_id=req.pk, decision="REJECT", comment="no")
    assert _fields(exc) == {"comment": ["Tell the employee what is wrong or what is needed."]}
    with pytest.raises(HiringConflict) as exc:
        services.review_reason(actor=admin, req_id=req.pk, decision="ACCEPT")
    assert exc.value.message.startswith("No overdue reason has been submitted")


def test_review_reject_then_wait_then_respond_then_accept(req, freeze, hr, hr_two, admin):
    _overdue_with_reason(req, freeze, hr)
    rv = services.review_reason(
        actor=admin, req_id=req.pk, decision="REJECT", comment="Not specific enough"
    )
    assert rv.status == "REJECTED" and rv.reviewed_by == admin
    assert Notification.objects.filter(
        recipient=hr, title=f"Admin needs more on your overdue reason ({req.ref})"
    ).exists()
    with pytest.raises(HiringConflict) as exc:
        services.review_reason(actor=admin, req_id=req.pk, decision="ACCEPT")
    assert exc.value.message.startswith("Waiting for the employee's response")
    with pytest.raises(HiringNotAllowed):
        services.respond_to_review(actor=hr_two, req_id=req.pk, response="I was not involved")
    with pytest.raises(HiringNotAllowed):
        services.respond_to_review(actor=admin, req_id=req.pk, response="Admin answering")
    services.respond_to_review(actor=hr, req_id=req.pk, response="Two offers declined")
    with pytest.raises(HiringConflict) as exc:
        services.respond_to_review(actor=hr, req_id=req.pk, response="Answering twice")
    assert exc.value.message == "Nothing is waiting for your response on this requirement."
    services.review_reason(actor=admin, req_id=req.pk, decision="ACCEPT")
    with pytest.raises(HiringConflict) as exc:
        services.review_reason(actor=admin, req_id=req.pk, decision="ACCEPT")
    assert exc.value.message == "This explanation was already accepted."
    kinds = list(
        OverdueReviewLog.objects.filter(review__requirement=req)
        .order_by("id")
        .values_list("kind", flat=True)
    )
    assert kinds == ["SUBMITTED", "REJECTED", "EMPLOYEE_RESPONSE", "ACCEPTED"]
    audit = AuditLog.objects.filter(action="hr_hiring.overdue_review").order_by("id")
    assert [a.new_value["status"] for a in audit] == ["REJECTED", "ACCEPTED"]
    assert audit[0].old_value == {"status": "PENDING_REVIEW"}


def test_respond_without_review_is_conflict(req, hr):
    with pytest.raises(HiringConflict):
        services.respond_to_review(actor=hr, req_id=req.pk, response="Nothing to answer")


# ---- SLA view ------------------------------------------------------------------------------------
def test_sla_view_running_values(req, freeze):
    view = services.sla_view(req)
    assert view["state"] == "RUNNING" and view["overdue_seconds"] == 0
    assert view["seconds_remaining"] > 0 and view["working_days_remaining"] is not None
    assert view["hold_request_pending"] is None and view["reason_required"] is False
    assert view["server_now"] == ist(2026, 12, 14)


def test_sla_view_overdue_seconds(req, freeze):
    freeze(ist(2026, 12, 22, 11))
    view = services.sla_view(req)
    assert view["state"] == "OVERDUE" and view["seconds_remaining"] == 0
    assert view["overdue_seconds"] == 3600


def test_late_completion_marks_overdue_and_reports_done_late(req, freeze, hr):
    freeze(ist(2026, 12, 23))
    finish(hr, req)
    assert req.overdue_at == ist(2026, 12, 23)
    assert Event.objects.get(requirement=req, kind="COMPLETED").detail == {"late": True}
    view = services.sla_view(req)
    assert view["state"] == "DONE_LATE" and view["overdue_seconds"] == 24 * 3600
