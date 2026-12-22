"""Dec 2026: RM IAP -> Digital Marketing handover (HR IAP style): scheduling creates one pamphlet
task for the DM coordinator, the RM attaches the real attendance sheet after the session, the
session is filed and the existing R12 rule is read at once (eligible counts, ineligible earns
nothing), duplicates are prevented, files are private, and history stays untouched."""

from datetime import datetime

import pytest
import time_machine
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.timeutils import IST
from apps.crm import dashboards, iap_handover
from apps.crm import services as crm
from apps.crm.models import IapHandover, IapScheduledSession, IapScheduleStatus, IapSession
from apps.hr_iap import services as hr_services
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.performance import metrics
from apps.tasks.models import Task
from apps.tasks.tests.conftest import private_media  # noqa: F401  (private MEDIA_ROOT per test)

pytestmark = pytest.mark.django_db
PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"
PDF2 = b"%PDF-1.7\n2 0 obj\n<<>>\nendobj\n"
NOW = (2026, 11, 2, 9, 0)
AFTER = (2026, 11, 6, 10, 0)  # the day after the session


def at(*parts):
    return time_machine.travel(datetime(*parts, tzinfo=IST), tick=False)


def iso(*parts):
    return datetime(*parts, tzinfo=IST).isoformat()


@pytest.fixture
def rm(rm_emp, client_for):
    return client_for(rm_emp.user)


@pytest.fixture
def iap(rm_emp):
    with at(2026, 11, 1, 10, 0):
        return crm.create_iap(actor=rm_emp.user, company="Acme Hospital")


@pytest.fixture
def dm_dept():
    dept, _ = Department.objects.get_or_create(code="DM", defaults={"name": "Digital Marketing"})
    if not dept.is_live:
        dept.is_live = True
        dept.save()
    return dept


@pytest.fixture
def coordinator(make_user, dm_dept):
    admin = make_user(roles.ADMIN, email="h-admin@example.com")
    user = make_user(roles.DIGITAL_MARKETING_EXECUTIVE, email="h-coord@example.com")
    emp = EmployeeFactory(user=user, email=user.email, department=dm_dept, full_name="Chitra DM")
    hr_services.set_dm_coordinator(actor=admin, employee_id=emp.pk)
    return emp


def _schedule(api, iap, start=(2026, 11, 5, 15, 0), end=(2026, 11, 5, 17, 0), when=NOW):
    body = {
        "starts_at": iso(*start),
        "ends_at": iso(*end),
        "topic": "Retirement planning",
        "venue": "Auditorium",
        "mode": "IN_PERSON",
        "expected_attendees": 40,
    }
    with at(*when):
        return api.post(f"/api/v1/crm/iaps/{iap.pk}/schedule/", body, format="json")


def _submit(
    api,
    plan,
    *,
    content=PDF,
    name="sheet.pdf",
    attendees=38,
    held_on="2026-11-05",
    when=AFTER,
    **extra,
):
    body = {
        "version": plan["version"],
        "held_on": held_on,
        "attendee_count": attendees,
        "file": SimpleUploadedFile(name, content, content_type="application/pdf"),
        **extra,
    }
    with at(*when):
        return api.post(
            f"/api/v1/crm/iap-schedule/{plan['id']}/handover/", body, format="multipart"
        )


def test_scheduling_creates_one_dm_task_for_the_coordinator(rm, iap, coordinator, dm_dept):
    response = _schedule(rm, iap)
    assert response.status_code == 201, response.content
    body = response.json()
    task = Task.objects.get()
    assert task.assigned_to_id == coordinator.pk and task.department_id == dm_dept.pk
    assert "Prepare IAP Pamphlet" in task.title and "Acme Hospital" in task.title
    assert body["dm_task"]["id"] == task.pk
    assert AuditLog.objects.filter(action="crm.iap_dm_task_created").count() == 1
    # the plan alone credits nothing
    assert not IapSession.objects.exists()


def test_the_task_is_never_created_twice(rm, iap, coordinator, rm_emp):
    plan = _schedule(rm, iap).json()
    scheduled = IapScheduledSession.objects.get(pk=plan["id"])
    first = iap_handover.ensure_dm_task(actor=rm_emp.user, scheduled=scheduled)
    again = iap_handover.ensure_dm_task(actor=rm_emp.user, scheduled=scheduled)
    assert first.pk == again.pk and Task.objects.count() == 1


def test_scheduling_still_works_when_digital_marketing_is_not_configured(rm, iap):
    response = _schedule(rm, iap)
    assert response.status_code == 201 and response.json()["dm_task"] is None
    assert not Task.objects.exists()
    assert AuditLog.objects.filter(action="crm.iap_dm_task_pending").exists()


def test_reschedule_and_cancel_comment_on_the_task(rm, iap, coordinator):
    plan = _schedule(rm, iap).json()
    with at(*NOW):
        moved = rm.post(
            f"/api/v1/crm/iap-schedule/{plan['id']}/reschedule/",
            {
                "version": plan["version"],
                "starts_at": iso(2026, 11, 6, 15, 0),
                "ends_at": iso(2026, 11, 6, 17, 0),
            },
            format="json",
        )
    assert moved.status_code == 200, moved.content
    assert Task.objects.count() == 1  # the same task, not a second one
    with at(*NOW):
        cancelled = rm.post(
            f"/api/v1/crm/iap-schedule/{plan['id']}/cancel/",
            {"version": moved.json()["version"], "reason": "Venue closed"},
            format="json",
        )
    assert cancelled.status_code == 200 and Task.objects.count() == 1


def test_handover_files_the_session_and_credits_r12_at_once(rm, iap, coordinator, rm_emp):
    plan = _schedule(rm, iap).json()
    response = _submit(rm, plan)
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == IapScheduleStatus.FILED
    handover = body["handover"]
    assert handover["r12_counts"] is True and handover["r12_reason"] == ""
    assert handover["original_filename"] == "sheet.pdf"
    session = IapSession.objects.get()
    assert session.attendee_count == 38 and session.engagement_id == iap.pk
    assert session.lead_list_evidence_ref == iap_handover.LEAD_LIST_NOT_REQUIRED
    stored = IapHandover.objects.get()
    assert stored.session_id == session.pk and stored.sha256 and stored.submitted_by_id
    assert AuditLog.objects.filter(action="crm.iap_handover_submitted").count() == 1
    assert AuditLog.objects.filter(action="crm.iap_r12_credit").count() == 1
    # the existing R12 metric counts it, without any HR verification step
    with at(2026, 11, 6, 11, 0):
        value = metrics.compute("RM_R12", dashboards.month_context(rm_emp, 2026, 11))
    assert value.actual == 1


def test_an_ineligible_session_is_recorded_but_earns_nothing(rm, iap, coordinator):
    plan = _schedule(rm, iap).json()
    response = _submit(rm, plan, attendees=2)
    assert response.status_code == 200, response.content
    handover = response.json()["handover"]
    assert handover["r12_counts"] is False and "below the minimum" in handover["r12_reason"]
    assert AuditLog.objects.filter(action="crm.iap_r12_no_credit").count() == 1
    assert not AuditLog.objects.filter(action="crm.iap_r12_credit").exists()


def test_a_late_filing_earns_nothing(rm, iap, coordinator):
    plan = _schedule(rm, iap).json()
    response = _submit(rm, plan, when=(2026, 11, 20, 10, 0))
    assert response.status_code == 200, response.content
    handover = response.json()["handover"]
    assert handover["r12_counts"] is False and "hours" in handover["r12_reason"]


def test_a_double_submit_is_idempotent(rm, iap, coordinator):
    plan = _schedule(rm, iap).json()
    first = _submit(rm, plan)
    again = _submit(rm, plan)  # a retry with the old version
    assert first.status_code == 200 and again.status_code == 200
    assert IapHandover.objects.count() == 1 and IapSession.objects.count() == 1
    assert AuditLog.objects.filter(action="crm.iap_handover_submitted").count() == 1


def test_the_same_sheet_cannot_be_filed_twice_for_the_same_iap_and_day(
    rm, iap, coordinator, rm_emp
):
    plan = _schedule(rm, iap).json()
    other = _schedule(rm, iap, start=(2026, 11, 5, 10, 0), end=(2026, 11, 5, 12, 0)).json()
    assert _submit(rm, plan).status_code == 200
    duplicate = _submit(rm, other)
    assert duplicate.status_code == 409, duplicate.content
    assert duplicate.json()["code"] == "iap_session_duplicate"
    assert IapSession.objects.count() == 1


def test_a_different_sheet_for_a_second_batch_needs_confirmation(rm, iap, coordinator):
    plan = _schedule(rm, iap).json()
    other = _schedule(rm, iap, start=(2026, 11, 5, 10, 0), end=(2026, 11, 5, 12, 0)).json()
    assert _submit(rm, plan).status_code == 200
    # filed through a plan: a different sheet is a different batch, no extra confirmation
    assert _submit(rm, other, content=PDF2, name="batch2.pdf").status_code == 200
    assert IapSession.objects.count() == 2


def test_the_sheet_must_be_a_real_pdf_or_image(rm, iap, coordinator):
    plan = _schedule(rm, iap).json()
    assert _submit(rm, plan, content=b"hello", name="sheet.pdf").status_code == 400
    assert _submit(rm, plan, content=PDF, name="sheet.txt").status_code == 400
    assert not IapSession.objects.exists() and not IapHandover.objects.exists()


def test_handover_is_blocked_until_digital_marketing_is_configured(rm, iap):
    plan = _schedule(rm, iap).json()
    response = _submit(rm, plan)
    assert response.status_code >= 400
    assert not IapSession.objects.exists() and not IapHandover.objects.exists()


def test_handover_before_the_session_start_is_refused(rm, iap, coordinator):
    plan = _schedule(rm, iap).json()
    response = _submit(rm, plan, when=NOW)
    assert response.status_code == 409 and not IapSession.objects.exists()


def test_only_the_owner_rm_can_hand_over(rm, iap, coordinator, rm2_emp, client_for):
    plan = _schedule(rm, iap).json()
    other = client_for(rm2_emp.user)
    assert _submit(other, plan).status_code == 404
    assert not IapSession.objects.exists()


def test_sheet_download_is_private(rm, iap, coordinator, rm2_emp, client_for, make_user):
    plan = _schedule(rm, iap).json()
    done = _submit(rm, plan).json()
    url = done["handover"]["download_url"]
    assert rm.get(url).status_code == 200
    assert client_for(rm2_emp.user).get(url).status_code == 404  # another RM
    assert client_for(coordinator.user).get(url).status_code == 200  # Digital Marketing
    assert (
        client_for(make_user(roles.ADMIN, email="dl-admin@example.com")).get(url).status_code == 200
    )
    anon = rm.__class__()
    assert anon.get(url).status_code in (401, 403)


def test_historical_filed_sessions_are_unchanged(rm, iap, coordinator, rm_emp):
    with at(2026, 10, 10, 10, 0):
        old = crm.record_iap_session(
            actor=rm_emp.user,
            iap_id=iap.pk,
            held_on=datetime(2026, 10, 10).date(),
            attendee_count=50,
            attendance_evidence_ref="Signed sheet",
            lead_list_evidence_ref="Leads",
        )
    before = (old.attendee_count, old.attendance_evidence_ref, old.lead_list_evidence_ref)
    plan = _schedule(rm, iap).json()
    assert _submit(rm, plan).status_code == 200
    old.refresh_from_db()
    assert (old.attendee_count, old.attendance_evidence_ref, old.lead_list_evidence_ref) == before
    assert not hasattr(old, "handover")


# --- Dec 2026 corrections: the DM receives and opens the handover from the task ---------------


def _task_id(plan):
    return IapScheduledSession.objects.get(pk=plan["id"]).dm_task_id


def test_the_coordinator_is_notified_once_when_the_sheet_is_submitted(rm, iap, coordinator):
    from apps.notifications.models import Notification

    plan = _schedule(rm, iap).json()
    assert _submit(rm, plan).status_code == 200
    _submit(rm, plan)  # a retry
    rows = Notification.objects.filter(
        recipient=coordinator.user, dedup_key__startswith="rmiap-sheet:"
    )
    assert rows.count() == 1
    note = rows.get()
    assert note.task_id == _task_id(plan) and "Acme Hospital" in note.title


def test_the_dm_opens_the_handover_and_sheet_from_the_task_alone(rm, iap, coordinator, client_for):
    plan = _schedule(rm, iap).json()
    task_id = _task_id(plan)
    dm = client_for(coordinator.user)
    assert dm.get(f"/api/v1/crm/iap-tasks/{task_id}/handover/").status_code == 404  # none yet
    assert _submit(rm, plan).status_code == 200
    info = dm.get(f"/api/v1/crm/iap-tasks/{task_id}/handover/")
    assert info.status_code == 200, info.content
    body = info.json()
    assert body["attendee_count"] == 38 and body["original_filename"] == "sheet.pdf"
    assert body["download_url"] == f"/api/v1/crm/iap-tasks/{task_id}/attendance-sheet/"
    sheet = dm.get(body["download_url"])
    assert sheet.status_code == 200 and b"".join(sheet.streaming_content) == PDF
    assert AuditLog.objects.filter(action="crm.iap_attendance_sheet_downloaded").count() == 1


def test_unrelated_users_cannot_open_the_sheet_through_the_task(
    rm, iap, coordinator, client_for, make_user, rm2_emp
):
    plan = _schedule(rm, iap).json()
    task_id = _task_id(plan)
    assert _submit(rm, plan).status_code == 200
    url = f"/api/v1/crm/iap-tasks/{task_id}/attendance-sheet/"
    stranger = make_user(roles.EMPLOYEE, email="stranger@example.com")
    EmployeeFactory(user=stranger, email=stranger.email)
    assert client_for(stranger).get(url).status_code == 404
    assert client_for(rm2_emp.user).get(url).status_code == 404
    assert client_for(stranger).get(url.replace("attendance-sheet", "handover")).status_code == 404
    admin = make_user(roles.ADMIN, email="t-admin@example.com")
    assert client_for(admin).get(url).status_code == 200
    assert rm.__class__().get(url).status_code in (401, 403)
