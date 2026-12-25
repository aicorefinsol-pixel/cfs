"""HR and Digital Marketing."""
# ruff: noqa: F811  (fixtures are imported from the other apps' tests, then requested by name)

from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.accounts import roles
from apps.hr_hiring import services as hiring
from apps.hr_hiring.tests.conftest import do_stage, finish
from apps.hr_iap.models import HrIapEvent
from apps.hr_iap.tests.conftest import (  # noqa: F401
    PDF,
    confirmed,
    coordinator,
    dm_dept,
    event,
    held,
    hr,
    hr_two,
    private_media,
    prospect,
    prospect_data,
    submitted,
)
from apps.hr_performance import services as monthly
from apps.leads import services as leads
from apps.org.models import Department, EmployeeDailyLogin
from apps.org.tests.factories import EmployeeFactory
from apps.tasks.models import Task, TaskCategory

from .support import around, cells, detail, facts, kinds, kpi, records, table, today, workbook

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin(make_user):
    return make_user(roles.ADMIN, email="hr-admin@example.com")


@pytest.fixture
def requirement(admin, hr, private_media):
    return hiring.create_requirement(
        actor=admin,
        title="Senior RM",
        department_id=Department.objects.get(code="OPS").pk,
        vacancies=2,
        jd_details="Wealth RM",
        hr_owner_id=hr.employee.pk,
    )


def test_hiring_work_belongs_to_the_hr_employee_who_did_it(requirement, hr, hr_two, admin_api):
    do_stage(hr, requirement, "JD", "jd.pdf", b"1")
    hema = hr.employee
    body = detail(admin_api, hema)
    assert (body["role"], kpi(body, "stages"), kpi(body, "open_requirements")) == ("HR", 1, 1)
    (line,) = cells(admin_api, hema, "hiring", "requirements")
    assert (line["reference"], line["filled"]) == (requirement.ref, "0 / 2")
    assert line["files"][0]["by"] == hema.full_name
    assert admin_api.get(line["files"][0]["url"]).status_code == 200
    assert kinds(admin_api, hema) == ["Hiring requirement"]
    assert detail(admin_api, hr_two.employee)["pending"]["open"] == 0


def test_a_closed_requirement_counts_every_position_and_leaves_pending(requirement, hr, admin_api):
    finish(hr, requirement)
    body = detail(admin_api, hr.employee)
    assert (kpi(body, "positions"), kpi(body, "open_requirements")) == (2, 0)
    assert body["pending"]["open"] == 0


def test_a_planned_iap_is_never_a_held_iap(confirmed, hr, admin_api):
    soon = {"date_from": today(), "date_to": today() + timedelta(days=20)}
    body = detail(admin_api, hr.employee, **soon)
    assert (kpi(body, "iaps"), kpi(body, "open_events")) == (0, 1)
    (row,) = cells(admin_api, hr.employee, "iaps", "events", **soon)
    assert row["held"] is None and row["attended"] is None
    assert len(cells(admin_api, hr.employee, "iaps", "calls", **around())) == 1
    # its day passed and nobody recorded the session: overdue, still not held
    HrIapEvent.objects.update(event_date=today() - timedelta(days=1))
    late = detail(admin_api, hr.employee, **around())
    assert (kpi(late, "iaps"), late["pending"]["overdue"]) == (0, 1)


def test_a_held_iap_counts_on_its_actual_day(held, hr, admin_api):
    body = detail(admin_api, hr.employee, **around())
    assert kpi(body, "iaps") == 1
    by_day = {d["date"]: d["actions"]["iaps"] for d in body["daily"]}
    assert by_day == {str(today()): 0, str(today() - timedelta(days=1)): 1}


def test_attendance_shows_the_login_and_never_invents_hours(hr, admin_api):
    first = timezone.now()
    EmployeeDailyLogin.objects.create(
        employee=hr.employee, work_date=today(), first_login_at=first, is_valid=True
    )
    (day,) = cells(admin_api, hr.employee, "attendance", "days")
    assert day["status"] == "Logged in" and day["first_login_at"] is not None
    assert day["logout"] == day["hours"] == "Not recorded"
    tab = next(t for t in detail(admin_api, hr.employee)["tabs"] if t["key"] == "attendance")
    # the screen's filter uses these words too: a login is never "completed"
    assert tab["views"][0]["state_labels"]["DONE"] == "Logged in"
    sheet = workbook(admin_api, hr.employee)[tab["views"][0]["label"]]
    assert [r["Status"] for r in table(sheet)] == ["Logged in"]
    assert "It is not attendance" in facts(sheet)["Note"]


def test_iap_evidence_names_its_uploader_and_downloads_only_with_the_module_s_permission(
    submitted, hr, admin_api, client_for, make_user
):
    (event_row,) = cells(admin_api, hr.employee, "iaps", "events", **around())
    files = {f["name"]: f for f in event_row["files"]}
    assert set(files) == {"sheet.pdf", "leads.csv"}
    outsider = client_for(make_user(roles.LOAN, email="outsider@example.com"))
    for file in files.values():
        assert file["by"] == "Hema HR"
        response = admin_api.get(file["url"])
        assert response.status_code == 200 and "attachment" in response["Content-Disposition"]
        assert outsider.get(file["url"]).status_code in (403, 404)
    assert b"".join(admin_api.get(files["sheet.pdf"]["url"]).streaming_content) == PDF


def test_monthly_performance_evidence_downloads_and_names_its_uploader(
    hr, admin_api, client_for, make_user, private_media
):
    day = today()
    revision = monthly.open_draft(hr, day.year, day.month)
    monthly.add_entry(
        hr,
        revision.pk,
        {
            "held_on": day.isoformat(),
            "title": "IAP at Sharma Industries",
            "attendees": 30,
            "qualified_leads": 8,
            "appointments": 3,
        },
    )
    # one file for the IAP itself, one for the whole submission
    entry = revision.entries.get()
    upload = SimpleUploadedFile("attendance.pdf", PDF)
    monthly.add_evidence(hr, revision.pk, upload, entry_id=entry.pk)
    monthly.add_evidence(hr, revision.pk, SimpleUploadedFile("cover.pdf", PDF + b"%2\n"))
    monthly.submit(hr, revision.pk)
    found = [
        f
        for tab in detail(admin_api, hr.employee)["tabs"]
        for view in tab["views"]
        for r in cells(admin_api, hr.employee, tab["key"], view["key"])
        for f in r.get("files") or []
    ]
    assert [(f["name"], f["by"]) for f in found] == [
        ("attendance.pdf", "Hema HR"),
        ("cover.pdf (whole submission)", "Hema HR"),
    ]
    outsider = client_for(make_user(roles.LOAN, email="outsider@example.com"))
    for file in found:
        assert "/hr-performance/evidence/" in file["url"]
        response = admin_api.get(file["url"])
        assert response.status_code == 200
        assert b"".join(response.streaming_content).startswith(PDF)
        assert outsider.get(file["url"]).status_code in (403, 404)


# --- digital marketing -------------------------------------------------------------------------


@pytest.fixture
def team(make_user):
    out = {}
    for key, code, role in (
        ("dm", "DM", roles.DIGITAL_MARKETING_EXECUTIVE),
        ("dm2", "DM", roles.DIGITAL_MARKETING_EXECUTIVE),
        ("rm", "RM", roles.RELATIONSHIP_MANAGER),
    ):
        user = make_user(role, email=f"{key}@example.com")
        out[key] = EmployeeFactory(
            user=user,
            full_name=f"{key} person",
            department=Department.objects.get(code=code),
        )
    return out


def test_leads_added_and_handed_over_are_separate_facts(team, admin_api):
    dm, rm = team["dm"], team["rm"]
    lead = leads.create_lead(
        actor=dm.user, data={"name": "New Lead", "phone": "9876500001", "source": "META_ADS"}
    )
    assert kinds(admin_api, dm) == ["Lead without an RM"]
    # another Digital Marketing employee hands it over: the source keeps only what they did
    leads.assign_lead(actor=team["dm2"].user, lead_id=lead.pk, rm_id=rm.pk, version=lead.version)
    source, giver = detail(admin_api, dm), detail(admin_api, team["dm2"])
    assert (kpi(source, "leads"), kpi(source, "handover")) == (1, 0)
    assert (kpi(giver, "leads"), kpi(giver, "handover")) == (0, 1)
    (added,) = cells(admin_api, dm, "leads", "leads")
    assert (added["rm"], added["status"]) == (rm.full_name, "Assigned")
    (given,) = cells(admin_api, team["dm2"], "handover", "handover")
    assert given["status"] == "No call yet" and given["first_call_at"] is None
    leads.log_call(actor=rm.user, lead_id=lead.pk, outcome="NO_ANSWER")
    (given,) = cells(admin_api, team["dm2"], "handover", "handover")
    assert given["status"] == "Called by RM"
    assert kinds(admin_api, dm) == []


def test_content_work_comes_from_tasks_and_says_what_is_not_recorded(team, admin_api):
    dm, now = team["dm"], timezone.now()
    common = {
        "department": dm.department,
        "category": TaskCategory.objects.first(),
        "created_by": team["rm"].user,
        "assigned_to": dm,
        "assigned_by": team["rm"].user,
        "assigned_at": now,
    }
    Task.objects.create(title="Edit reel", status="COMPLETED", completed_at=now, **common)
    Task.objects.create(title="Plan carousel", **common)
    body = detail(admin_api, dm)
    assert kpi(body, "content") == 1 and body["pending"]["open"] == 1
    (work,) = cells(admin_api, dm, "content", "content")
    assert work["title"] == "Edit reel" and work["work"] is None
    assert "not recorded" in body["data_notes"][0]
    assert records(admin_api, dm, "duties", "assigned")["states"] == {"DONE": 1, "OPEN": 1}
