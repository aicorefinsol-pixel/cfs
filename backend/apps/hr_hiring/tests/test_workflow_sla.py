import pytest
from django.db import DatabaseError

from apps.calendars.models import BusinessCalendar, CalendarDay, DayKind
from apps.core.errors import FieldValidationError
from apps.hr_hiring import services
from apps.hr_hiring.errors import HiringConflict, HiringNotAllowed
from apps.hr_hiring.models import Event, Requirement

from .conftest import do_stage, finish, ist, pdf

pytestmark = pytest.mark.django_db


# ---- creation, permissions -----------------------------------------------------------------------
def test_admin_creates_and_server_sets_the_clock(req, admin, hr):
    assert (
        req.initiated_at == ist(2026, 12, 14)
        and req.initiated_by == admin
        and req.hr_owner == hr.employee
    )
    assert req.sla_working_days == 7 and req.matrix.version == 1 and req.status == "ACTIVE"
    assert (req.period_year, req.period_month) == (2026, 12)
    assert Event.objects.filter(requirement=req, kind="INITIATED").exists()


def test_seven_working_days_skips_sunday_and_counts_working_saturdays(req):
    # Mon 14 Dec +7 working days: Tue15 Wed16 Thu17 Fri18 Sat19(3rd Saturday works) Mon21 Tue22; Sun
    # 20 skipped
    assert req.original_due_at == ist(2026, 12, 22) and req.due_at == req.original_due_at


def test_a_holiday_pushes_the_deadline_by_a_day(freeze, admin, hr, ops):
    cal = BusinessCalendar.objects.get(code="COMPANY")
    CalendarDay.objects.create(
        calendar=cal, date=ist(2026, 12, 17).date(), kind=DayKind.HOLIDAY, name="Test holiday"
    )
    r = services.create_requirement(
        actor=admin,
        title="X role",
        department_id=ops.pk,
        vacancies=1,
        jd_details="",
        hr_owner_id=hr.employee.pk,
    )
    assert r.due_at == ist(2026, 12, 23)


def test_only_admin_creates_hr_boss_and_others_cannot(freeze, hr, boss, ops):
    for actor in (hr, boss):
        with pytest.raises(HiringNotAllowed):
            services.create_requirement(
                actor=actor,
                title="Role",
                department_id=ops.pk,
                vacancies=1,
                jd_details="",
                hr_owner_id=hr.employee.pk,
            )


def test_assignee_must_be_an_active_hr_employee(freeze, admin, ops, make_user):
    from apps.accounts import roles
    from apps.org.tests.factories import EmployeeFactory

    rm = make_user(roles.RELATIONSHIP_MANAGER, email="rm-x@example.com")
    emp = EmployeeFactory(user=rm, email=rm.email, department=ops)
    with pytest.raises(FieldValidationError):
        services.create_requirement(
            actor=admin,
            title="Role",
            department_id=ops.pk,
            vacancies=1,
            jd_details="",
            hr_owner_id=emp.pk,
        )


def test_client_cannot_send_an_initiation_timestamp(client_for, admin, hr, ops, freeze):
    r = client_for(admin).post(
        "/api/v1/hr-hiring/requirements/",
        {
            "title": "API role",
            "department": ops.pk,
            "vacancies": 1,
            "hr_owner": hr.employee.pk,
            "initiated_at": "2020-01-01T00:00:00Z",
        },
        format="json",
    )
    assert r.status_code == 201
    assert Requirement.objects.get(pk=r.json()["id"]).initiated_at == ist(2026, 12, 14)


# ---- stage workflow ------------------------------------------------------------------------------
def test_stage_needs_evidence_then_order(req, hr):
    with pytest.raises(HiringConflict):
        services.complete_stage(actor=hr, req_id=req.pk, stage="JD")  # no evidence yet
    with pytest.raises(HiringConflict):
        services.complete_stage(actor=hr, req_id=req.pk, stage="INTERVIEW")
    do_stage(hr, req, "JD")
    rec = req.stages.get(stage="JD")
    assert rec.completed_by == hr.employee and str(rec.credit) == "0.250"


def test_full_flow_completes_with_partial_closures(req, hr):
    do_stage(hr, req, "JD", "j.pdf", b"1")
    services.record_progress(actor=hr, req_id=req.pk, note="5 interviews done")
    do_stage(hr, req, "INTERVIEW", "i.pdf", b"2")
    with pytest.raises(HiringConflict):
        services.close_positions(actor=hr, req_id=req.pk, count=1)  # closure evidence missing
    services.upload_evidence(actor=hr, req_id=req.pk, upload=pdf("c.pdf", b"3"))
    services.close_positions(actor=hr, req_id=req.pk, count=1)
    req.refresh_from_db()
    assert req.status == "ACTIVE" and not req.stages.filter(stage="CLOSE").exists()
    services.close_positions(actor=hr, req_id=req.pk, count=1)
    req.refresh_from_db()
    assert req.status == "COMPLETED" and req.stages.filter(stage="CLOSE").exists()
    with pytest.raises(HiringConflict):
        services.close_positions(actor=hr, req_id=req.pk, count=1)


def test_other_hr_and_admin_cannot_work_the_stages(req, hr_two, admin):
    for actor in (hr_two, admin):
        with pytest.raises(HiringNotAllowed):
            services.upload_evidence(actor=actor, req_id=req.pk, upload=pdf())


def test_duplicate_evidence_is_not_filed_twice(req, hr):
    services.upload_evidence(actor=hr, req_id=req.pk, upload=pdf("a.pdf"))
    services.upload_evidence(actor=hr, req_id=req.pk, upload=pdf("b.pdf"))
    assert req.evidence.count() == 1


def test_credit_goes_to_the_employee_who_performed_it(req, hr, hr_two, admin):
    do_stage(hr, req, "JD")
    services.reassign(
        actor=admin, req_id=req.pk, hr_owner_id=hr_two.employee.pk, reason="Leave cover"
    )
    do_stage(hr_two, req, "INTERVIEW", "i.pdf", b"2")
    assert req.stages.get(stage="JD").completed_by == hr.employee
    assert req.stages.get(stage="INTERVIEW").completed_by == hr_two.employee


def test_cancel_needs_reason_admin_only_and_is_recorded(req, admin, hr, boss):
    with pytest.raises(HiringNotAllowed):
        services.cancel(actor=hr, req_id=req.pk, reason="no")
    with pytest.raises(HiringNotAllowed):
        services.cancel(actor=boss, req_id=req.pk, reason="boss cannot")
    with pytest.raises(FieldValidationError):
        services.cancel(actor=admin, req_id=req.pk, reason=" ")
    services.cancel(actor=admin, req_id=req.pk, reason="Role frozen by management")
    req.refresh_from_db()
    assert req.status == "CANCELLED" and req.cancelled_by == admin and req.cancel_reason
    with pytest.raises(HiringConflict):
        services.upload_evidence(actor=hr, req_id=req.pk, upload=pdf())


# ---- overdue and reasons -------------------------------------------------------------------------
def test_overdue_is_flagged_once_and_status_preserved(req, freeze, hr, admin):
    freeze(ist(2026, 12, 22, 9, 0))
    assert services.flag_overdue() == {"flagged": 0}
    freeze(ist(2026, 12, 22, 10, 1))
    assert services.flag_overdue() == {"flagged": 1}
    assert services.flag_overdue() == {"flagged": 0}
    req.refresh_from_db()
    assert req.status == "ACTIVE" and req.overdue_at is not None
    assert services.sla_view(req)["state"] == "OVERDUE"


def test_reason_flow_and_audit_log_append_only(req, freeze, hr, admin, admin_two):
    with pytest.raises(HiringConflict):
        services.submit_overdue_reason(actor=hr, req_id=req.pk, reason="not overdue yet")
    freeze(ist(2026, 12, 23))
    services.flag_overdue()
    with pytest.raises(HiringNotAllowed):
        services.submit_overdue_reason(actor=admin, req_id=req.pk, reason="admin cannot")
    services.submit_overdue_reason(actor=hr, req_id=req.pk, reason="Candidates unavailable")
    with pytest.raises(HiringConflict):
        services.submit_overdue_reason(actor=hr, req_id=req.pk, reason="second reason")
    rv = services.review_reason(
        actor=admin, req_id=req.pk, decision="REQUEST_CLARIFICATION", comment="Which candidates?"
    )
    assert rv.status == "CLARIFICATION_REQUIRED"
    services.respond_to_review(actor=hr, req_id=req.pk, response="Three offers declined")
    services.review_reason(actor=admin_two, req_id=req.pk, decision="ACCEPT")
    rv.refresh_from_db()
    assert rv.status == "ACCEPTED" and rv.log.count() == 4
    req.refresh_from_db()
    assert (
        req.status == "ACTIVE" and req.overdue_at is not None
    )  # review never clears the overdue fact
    from django.db import connection

    with connection.cursor() as c, pytest.raises(DatabaseError):
        c.execute("UPDATE hr_hiring_overdue_reason SET reason='x'")


def test_late_completion_requires_a_reason(req, freeze, hr):
    freeze(ist(2026, 12, 23))
    finish(hr, req)
    assert req.status == "COMPLETED" and services.reason_required(req)
    services.submit_overdue_reason(actor=hr, req_id=req.pk, reason="Late offers")
    req.refresh_from_db()
    assert not services.reason_required(req) and services.sla_view(req)["state"] == "DONE_LATE"


def test_review_needs_admin_not_boss_or_hr(req, freeze, hr, boss, admin):
    freeze(ist(2026, 12, 23))
    services.flag_overdue()
    services.submit_overdue_reason(actor=hr, req_id=req.pk, reason="Because")
    for actor in (hr, boss):
        with pytest.raises(HiringNotAllowed):
            services.review_reason(actor=actor, req_id=req.pk, decision="ACCEPT")


# ---- holds
# -----------------------------------------------------------------------------------------
def test_hold_request_approve_end_extends_by_working_time(req, freeze, hr, admin, admin_two):
    freeze(ist(2026, 12, 14, 12))
    hold = services.request_hold(actor=hr, req_id=req.pk, reason="Waiting for budget approval")
    with pytest.raises(HiringConflict):
        services.request_hold(actor=hr, req_id=req.pk, reason="duplicate request")
    with pytest.raises(HiringNotAllowed):
        services.decide_hold(actor=hr, hold_id=hold.pk, decision="APPROVE")
    freeze(ist(2026, 12, 14, 13))
    services.decide_hold(actor=admin, hold_id=hold.pk, decision="APPROVE", reason="OK")
    with pytest.raises(HiringConflict):
        services.decide_hold(
            actor=admin_two, hold_id=hold.pk, decision="APPROVE"
        )  # already decided
    with pytest.raises(HiringConflict):
        services.upload_evidence(actor=hr, req_id=req.pk, upload=pdf())  # work is paused
    assert services.sla_view(req)["state"] == "ON_HOLD"
    freeze(
        ist(2026, 12, 15, 13)
    )  # one full day later: Tuesday 13:00 -> exactly one working day of 9 hours
    services.end_hold(actor=admin, hold_id=hold.pk)
    req.refresh_from_db()
    hold.refresh_from_db()
    assert req.original_due_at == ist(2026, 12, 22)
    assert req.due_at > req.original_due_at
    assert (
        hold.status == "ENDED"
        and hold.extended_by_seconds == 9 * 3600
        and hold.due_before == req.original_due_at
    )
    assert req.due_at == ist(2026, 12, 23)  # one working day (Tue 22 -> Wed 23)


def test_rejected_hold_changes_nothing_and_needs_a_reason(req, freeze, hr, admin):
    hold = services.request_hold(actor=hr, req_id=req.pk, reason="Need more time please")
    with pytest.raises(FieldValidationError):
        services.decide_hold(actor=admin, hold_id=hold.pk, decision="REJECT", reason="")
    services.decide_hold(actor=admin, hold_id=hold.pk, decision="REJECT", reason="Not justified")
    req.refresh_from_db()
    assert req.due_at == req.original_due_at and services.sla_view(req)["state"] == "RUNNING"
    services.request_hold(
        actor=hr, req_id=req.pk, reason="Second try after rejection"
    )  # a new request is allowed


def test_hold_reason_mandatory_and_no_hold_after_deadline(req, freeze, hr):
    with pytest.raises(FieldValidationError):
        services.request_hold(actor=hr, req_id=req.pk, reason="")
    freeze(ist(2026, 12, 22, 11))
    with pytest.raises(HiringConflict):
        services.request_hold(actor=hr, req_id=req.pk, reason="Too late for a hold")


def test_overdue_sweep_skips_a_requirement_on_hold(req, freeze, hr, admin):
    hold = services.request_hold(actor=hr, req_id=req.pk, reason="Budget approval pending")
    services.decide_hold(actor=admin, hold_id=hold.pk, decision="APPROVE")
    freeze(ist(2026, 12, 30))
    assert services.flag_overdue() == {"flagged": 0}


# ---- H10 matrix
# -----------------------------------------------------------------------------------
def test_matrix_versions_total_075_admin_only_and_not_retroactive(req, freeze, admin, boss, hr):
    from datetime import date

    eff = date(2026, 12, 15)
    with pytest.raises(HiringNotAllowed):
        services.create_matrix_version(
            actor=boss, jd="0.2", interview="0.3", close="0.25", effective_from=eff
        )
    with pytest.raises(HiringNotAllowed):
        services.create_matrix_version(
            actor=hr, jd="0.2", interview="0.3", close="0.25", effective_from=eff
        )
    for bad in (("0.3", "0.3", "0.3"), ("-0.1", "0.6", "0.25"), ("0.2501", "0.25", "0.25")):
        with pytest.raises(FieldValidationError):
            services.create_matrix_version(
                actor=admin, jd=bad[0], interview=bad[1], close=bad[2], effective_from=eff
            )
    with pytest.raises(FieldValidationError):
        services.create_matrix_version(
            actor=admin, jd="0.2", interview="0.3", close="0.25", effective_from=date(2026, 12, 1)
        )
    m2 = services.create_matrix_version(
        actor=admin, jd="0.2", interview="0.3", close="0.25", effective_from=eff
    )
    assert (
        m2.version == 2
        and m2.total
        == m2.jd_weight + m2.interview_weight + m2.close_weight
        == __import__("decimal").Decimal("0.750")
    )
    req.refresh_from_db()
    assert req.matrix.version == 1  # an existing requirement keeps its version
    from django.db import connection

    with connection.cursor() as c, pytest.raises(DatabaseError):
        c.execute("UPDATE hr_hiring_matrix_version SET jd_weight=0.5 WHERE version=1")
