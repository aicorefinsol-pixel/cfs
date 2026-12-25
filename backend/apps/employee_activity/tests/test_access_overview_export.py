"""Who may read it, the overview, the KRA tab and the workbook."""
# ruff: noqa: F811  (the shared `people` / `active` fixtures are imported, then requested by name)

from datetime import date, timedelta

import pytest

from apps.accounts import roles
from apps.crm.tests.test_rm_daily_tracker import (  # noqa: F401
    _call,
    _lead,
    active,
    at,
    people,
)
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.performance.models import KPIWeight

from .support import BASE, around, detail, facts, get, header_row, records, table, workbook

pytestmark = pytest.mark.django_db
RM_URL = "/api/v1/operations/employee-activity/"
CODES = {
    "HR": ("HR", roles.HR),
    "LOAN": ("LOAN", roles.LOAN),
    "INSURANCE": ("INS", roles.INSURANCE),
    "MARKETING": ("DM", roles.DIGITAL_MARKETING_EXECUTIVE),
    "OPERATIONS": ("OPS", roles.EMPLOYEE),
}


@pytest.fixture
def staff(make_user):
    out = {}
    for role, (code, group) in CODES.items():
        user = make_user(group, email=f"{code.lower()}@example.com")
        out[role] = EmployeeFactory(
            user=user, full_name=f"{code} One", department=Department.objects.get(code=code)
        )
    return out


def paths(employee):
    one = f"{BASE}{employee.pk}/"
    return [BASE, one, f"{one}records/duties/scheduled/", f"{one}kra/", f"{one}export/excel/"]


@pytest.mark.parametrize(
    "role",
    [
        roles.RELATIONSHIP_MANAGER,
        roles.HR,
        roles.LOAN,
        roles.INSURANCE,
        roles.DIGITAL_MARKETING_EXECUTIVE,
        roles.OPERATIONS_MANAGER,
        roles.EMPLOYEE,
    ],
)
def test_only_the_admin_reads_any_of_it(role, staff, client_for, make_user):
    caller = client_for(make_user(role, email="caller@example.com"))
    for path in paths(staff["HR"]):
        assert caller.get(path).status_code == 403, path


def test_not_signed_in_or_not_a_read_is_refused(staff, api_client, admin_api):
    for path in paths(staff["HR"]):
        assert api_client.get(path).status_code in (401, 403)
        assert admin_api.post(path, {}).status_code == 405


def test_every_department_has_a_row_a_page_and_a_workbook(staff, admin_api):
    EmployeeFactory(full_name="Gone", is_active=False)
    rows = {r["employee"]["full_name"]: r for r in get(admin_api)["employees"]}
    assert {r["role"] for r in rows.values()} == set(CODES) and "Gone" not in rows
    for role, employee in staff.items():
        body = detail(admin_api, employee)
        assert body["role"] == role == rows[employee.full_name]["role"]
        assert body["tabs"][0]["key"] == "duties" and body["tabs"][-1]["key"] == "pending"
        for tab in body["tabs"]:
            for view in tab["views"]:
                page = records(admin_api, employee, tab["key"], view["key"])
                keys = [c["key"] for c in page["columns"]]
                assert "status" in keys and len(set(keys)) == len(keys)
        sheets = workbook(admin_api, employee).sheetnames
        assert sheets[:3] == ["Summary", "Daily", "Scheduled duties"]
        assert {"Pending items"} | {v["label"][:31] for t in body["tabs"] for v in t["views"]} <= (
            set(sheets)
        )


def test_filters_and_bad_requests(staff, admin_api):
    hr = staff["HR"]
    only = get(admin_api, department=hr.department_id)["employees"]
    assert [r["employee"]["id"] for r in only] == [hr.pk]
    assert len(get(admin_api, employee=staff["LOAN"].pk)["employees"]) == 1
    one = f"{BASE}{hr.pk}/"
    for path, query, status in (
        (BASE, {"date_from": "nonsense"}, 400),
        (one, {"date_from": "2026-12-02", "date_to": "2026-12-01"}, 400),
        (one, {"date_from": "2026-01-01", "date_to": "2026-12-01"}, 400),
        (f"{one}records/duties/scheduled/", {"state": "LATE"}, 400),
        (f"{one}records/duties/nope/", {}, 404),
        (f"{one}records/cases/cases/", {}, 404),  # another role's tab
        (f"{BASE}999999/", {}, 404),
    ):
        assert admin_api.get(path, query).status_code == status, (path, query)


def test_the_overview_query_count_does_not_grow_with_duties(
    staff, admin_api, django_assert_max_num_queries
):
    with django_assert_max_num_queries(130):
        get(admin_api)


# --- KRA ----------------------------------------------------------------------------------------


def _line_of(api, rm, day, code="RM_R01"):
    return next(x for x in get(api, f"{rm.pk}/kra/", **day)["lines"] if x["code"] == code)


def test_the_kra_tab_reads_the_plan_the_override_and_its_dates(active, admin_api):
    rm, day = active["rm"], {"date_from": date(2026, 12, 2), "date_to": date(2026, 12, 2)}
    with at(2026, 12, 20, 20, 0):
        plan = get(admin_api, f"{rm.pk}/kra/", **day)
    assert plan["month"] == "2026-12-01" and plan["provisional"] is True
    lines = {x["code"]: x for x in plan["lines"]}
    assert len(lines) == 16 and lines["RM_R01"]["target_source"] == "PLAN"
    planned = lines["RM_R01"]["target"]
    assert planned == float(
        KPIWeight.objects.get(
            weight_version__configuration="RM_KRA", weight_version__version=1, kpi__code="RM_R01"
        ).target_value
    )

    from apps.performance import config_services

    with at(2026, 12, 3, 12, 0):
        override = config_services.create_target_override(
            actor=active["hr"],
            employee=rm,
            kpi=KPIWeight.objects.filter(kpi__code="RM_R01").first().kpi,
            target_value=planned / 2,
            effective_from=date(2026, 12, 1),
            reason="Joined mid-year",
        )
    with at(2026, 12, 20, 20, 0):  # only proposed: the plan still decides
        assert _line_of(admin_api, rm, day)["target_source"] == "PLAN"
        config_services.decide_target_override(
            actor=active["boss"], override=override, decision="APPROVED", note="Agreed"
        )
    with at(2026, 12, 20, 20, 0):
        line = _line_of(admin_api, rm, day)
    assert (line["target"], line["target_source"]) == (planned / 2, "OVERRIDE")
    assert (line["override_from"], line["override_to"]) == ("2026-12-01", None)


def test_no_plan_says_so_and_gives_no_target(staff, admin_api):
    body = get(admin_api, f"{staff['HR'].pk}/kra/")
    assert body["plan"] is None and body["lines"] == [] and "No KRA plan" in body["plan_reason"]


# --- RM: the existing screen stays, the shared parts are added ---------------------------------


def test_the_rm_figures_and_follow_ups_match_the_existing_rm_screen(active, admin_api):
    rm = active["rm"]
    lead = _lead(active, "9876500009")
    _call(active, lead, (2026, 12, 2, 11, 0), followup=(2026, 12, 3, 11, 0))
    day = {"date_from": "2026-12-02", "date_to": "2026-12-02"}
    with at(2026, 12, 4, 12, 0):
        old = admin_api.get(f"{RM_URL}{rm.pk}/", day).json()["summary"]
        (row,) = [r for r in get(admin_api, **day)["employees"] if r["employee"]["id"] == rm.pk]
        body = detail(admin_api, rm, **day)
        book = workbook(admin_api, rm, **day)
        filtered = workbook(admin_api, rm, party="CLIENT", **day)
    calls, meetings = row["headline"]
    assert (calls["value"], calls["target"]) == (old["calls"]["total"], 20.0) == (1, 20.0)
    assert meetings["value"] == old["meetings"]["completed"]
    assert row["role"] == "RM" and [t["key"] for t in body["tabs"]] == ["duties", "pending"]
    assert body["pending"] == {"open": 1, "overdue": old["follow_ups"]["overdue_now"]}
    # the existing workbook first and unchanged, then the shared sheets
    assert book.sheetnames[:8] == [
        "Summary",
        "Daily",
        "Calls",
        "Meetings",
        "Follow-ups",
        "Pipeline",
        "Clients (now)",
        "Portfolio Reviews",
    ]
    assert book.sheetnames[8:] == [
        "Scheduled duties",
        "Assigned tasks",
        "Work reports",
        "Pending items",
        "KRA Dec 2026",
    ]
    assert len(table(book["Pending items"])) == 1 and len(table(book["KRA Dec 2026"])) == 16
    assert (len(table(book["Calls"])), len(table(filtered["Calls"]))) == (1, 0)
    assert "Filter" not in facts(book["Calls"])
    assert facts(filtered["Calls"])["Filter"] == "Clients only"
    for sheet in book.worksheets[1:]:  # the RM sheets carry the same heading as the shared ones
        assert facts(sheet)["Employee"] == rm.full_name, sheet.title
        assert facts(sheet)["Selected dates"] == "02 Dec 2026 to 02 Dec 2026"
        assert sheet.auto_filter.ref.startswith(f"A{header_row(sheet)}:")


def test_exported_text_cannot_become_a_formula(staff, admin_api):
    from django.utils import timezone

    from apps.tasks.models import Task, TaskCategory

    hr = staff["HR"]
    Task.objects.create(
        title="=HYPERLINK(1)",
        department=hr.department,
        category=TaskCategory.objects.first(),
        created_by=hr.user,
        assigned_to=hr,
        assigned_by=hr.user,
        assigned_at=timezone.now(),
    )
    (line,) = table(workbook(admin_api, hr, **around())["Assigned tasks"])
    assert not line["Task"].startswith("=")
    assert line["Completed (IST)"] == "-"  # not completed: a dash, never an invented time
    assert timedelta(0) <= timezone.localtime().replace(tzinfo=None) - line["Assigned (IST)"]


def test_every_sheet_says_whose_it_is_for_which_dates_and_when(staff, admin_api):
    from django.utils import timezone

    hr, day = staff["HR"], around()
    for sheet in workbook(admin_api, hr, **day).worksheets[1:]:
        head = facts(sheet)
        assert (head["Employee"], head["Department"]) == ("HR One", hr.department.name)
        assert head["Selected dates"] == (
            f"{day['date_from']:%d %b %Y} to {day['date_to']:%d %b %Y}"
        )
        made = timezone.localtime().replace(tzinfo=None) - head["Generated (IST)"]
        assert timedelta(0) <= made < timedelta(minutes=5)
    summary = dict(workbook(admin_api, hr, **day)["Summary"].iter_rows(values_only=True))
    assert {"Duties pending", "Duties completed late", "Generated (IST)"} <= set(summary)
