# ruff: noqa: F811  (the shared fixtures are imported, then requested by name)
"""Daily Progress API: who may read whose day, the employee's own remarks (audited, versioned,
locked once the month is finalized), that nothing else is ever written, and the scheduling
decision (a management command and a task, no Beat entry).

Month: June 2027, see daily_progress_support."""

from datetime import date

import pytest
from django.conf import settings
from django.core.management import call_command

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.errors import ConflictError
from apps.org.tests.factories import EmployeeFactory
from apps.performance import daily_progress as daily
from apps.performance import services
from apps.performance.models import KPI, DailyProgressRemark, MonthlyPerformance
from apps.performance.tests.daily_progress_support import (  # noqa: F401
    AFTER_MONTH,
    FULL_LEAVE,
    at,
    cast,
    full,
    ist,
    make_client,
    module_on,
    new_rm,
    people,
    request_leave,
    rm_env,
    staff,
    verified_sip,
    world,
)
from apps.tasks.tests.conftest import new_task  # noqa: F401  (shared fixture)

pytestmark = pytest.mark.django_db
ME = "/api/v1/performance/daily/me/"
SUMMARY = "/api/v1/performance/daily/me/summary/"
REMARKS = "/api/v1/performance/daily/me/remarks/"
TEAM = "/api/v1/performance/daily/employees/"
ACCESS = "/api/v1/performance/daily/access/"
DAY = "2027-06-18"


def get(client_for, user, url, day=DAY, **params):
    """GET as `user`, with the login made at the frozen time too (so the session is valid)."""
    with at(2027, 6, 30, 20, 0):
        client = client_for(user) if user is not None else client_for
        return client.get(url, {"date": day, **params} if day else params)


def put(client_for, user, body):
    with at(2027, 6, 30, 20, 0):
        return client_for(user).put(REMARKS, body, format="json")


def kpi_id(code):
    return KPI.objects.get(code=code).pk


@pytest.fixture
def cast_of_roles(rm_env, make_user):
    """One login per role that matters for who-reads-whom."""
    other_rm = new_rm(rm_env, "rm-other@example.com", "Other RM")
    ops = make_user(roles.OPERATIONS_MANAGER, email="opsmgr@example.com")
    EmployeeFactory(user=ops, email="opsmgr@example.com", full_name="Ops Manager")
    plain = make_user(roles.EMPLOYEE, email="plain@example.com")
    EmployeeFactory(user=plain, email="plain@example.com", full_name="Plain Employee")
    return {
        "rm": rm_env.rm.user,
        "other_rm": other_rm.user,
        "other_rm_employee": other_rm,
        "ops": ops,
        "plain": plain,
        "dm": rm_env.people["dm"],
        "hr": rm_env.people["hr"],
        "admin": make_user(roles.ADMIN, email="admin-only@example.com"),
        "boss": rm_env.people["boss"],  # Admin + Boss, as in the existing KRA tests
        "boss_only": make_user(roles.BOSS, email="boss-only@example.com"),
    }


# --- authorization --------------------------------------------------------------------------


def test_an_employee_sees_their_own_day_and_only_that(rm_env, client_for):
    r = get(client_for, rm_env.rm.user, ME)
    assert r.status_code == 200, r.content
    body = r.json()
    assert body["employee"]["id"] == rm_env.rm.pk and body["date"] == DAY
    assert body["plan"]["state"] == "ACTIVE" and body["formula_version"] == "daily-progress/1"
    # an employee parameter is not an input of /me: it is ignored, never honoured
    other = new_rm(rm_env, "rm-other2@example.com", "Other RM")
    r = get(client_for, rm_env.rm.user, ME, employee=other.pk)
    assert r.json()["employee"]["id"] == rm_env.rm.pk


@pytest.mark.parametrize(
    ("who", "expected"),
    [
        ("rm", 403),  # even the person themself has no business with the by-id route
        ("other_rm", 403),
        ("ops", 403),  # the Operations Manager has no access to KRA figures (P11)
        ("plain", 403),
        ("dm", 403),
        ("hr", 200),
        ("admin", 200),
        ("boss", 200),  # Boss on top of Admin, as for the monthly KRA
        ("boss_only", 404),  # a KRA reader whose employee scope does not include the RM
    ],
)
def test_who_may_read_another_employees_day(rm_env, client_for, cast_of_roles, who, expected):
    r = get(client_for, cast_of_roles[who], f"{TEAM}{rm_env.rm.pk}/")
    assert r.status_code == expected, (who, r.content)
    if expected == 200:
        assert r.json()["employee"]["id"] == rm_env.rm.pk
        # reading someone else's day never opens remarking
        assert not any(k["can_remark"] for k in r.json()["kpis"] + r.json()["unsupported_kpis"])


@pytest.mark.parametrize(
    ("who", "expected"),
    [("rm", 403), ("ops", 403), ("plain", 403), ("dm", 403), ("hr", 200), ("admin", 200)],
)
def test_who_may_list_the_team_summary(rm_env, client_for, cast_of_roles, who, expected):
    r = get(client_for, cast_of_roles[who], TEAM)
    assert r.status_code == expected, (who, r.content)
    if expected == 200:
        rows = {row["employee_id"]: row for row in r.json()["employees"]}
        assert rm_env.rm.pk in rows and rows[rm_env.rm.pk]["plan_state"] == "ACTIVE"
        assert {k["kpi_code"] for k in rows[rm_env.rm.pk]["kpis"]} >= {"RM_R01", "RM_R08"}


def test_the_access_endpoint_tells_what_the_caller_may_open(rm_env, client_for, cast_of_roles):
    assert get(client_for, cast_of_roles["rm"], ACCESS, day=None).json() == {
        "self": True,
        "employee_id": rm_env.rm.pk,
        "team": False,
    }
    hr = get(client_for, cast_of_roles["hr"], ACCESS, day=None).json()
    assert hr["self"] is False and hr["team"] is True  # HR reads others, has no own record here


def test_dm_can_read_only_the_safe_self_summary(rm_env, client_for, cast_of_roles):
    user = cast_of_roles["dm"]
    EmployeeFactory(
        user=user,
        email=user.email,
        full_name="Digital Marketing Employee",
        department=rm_env.rm.department,
        date_of_joining=date(2026, 1, 1),
    )

    response = get(client_for, user, SUMMARY)
    assert response.status_code == 200, response.content
    assert get(client_for, cast_of_roles["rm"], SUMMARY).status_code == 403
    assert response.json() == {
        "date": DAY,
        "tasks": {
            "completed_on_day": 0,
            "completed_month_to_date": 0,
            "overdue_now": 0,
            "open_now": 0,
        },
        "task_credit_status": "NO_ACTIVE_PLAN",
        "task_kpis": [],
    }

    # The full KRA daily view and other employees' data remain unavailable to DM.
    assert get(client_for, user, ME).status_code == 403
    assert get(client_for, user, TEAM).status_code == 403


def test_anonymous_callers_get_nothing(rm_env, api_client):
    for url in (ME, ACCESS, TEAM, f"{TEAM}{rm_env.rm.pk}/"):
        assert get(api_client, None, url).status_code in (401, 403), url
    with at(2027, 6, 30, 20, 0):
        assert api_client.put(REMARKS, {}, format="json").status_code in (401, 403)


def test_a_login_without_an_employee_record_has_no_daily_progress(client_for, cast_of_roles):
    r = get(client_for, cast_of_roles["hr"], ME)  # the test HR login is not linked to an employee
    assert r.status_code == 404 and r.json()["code"] == "not_in_daily_progress"


def test_future_and_malformed_dates_are_refused(rm_env, client_for):
    user = rm_env.rm.user
    assert get(client_for, user, ME, day="2027-07-01").status_code == 400  # after "today" (30 June)
    assert get(client_for, user, ME, day="yesterday").status_code == 400
    assert get(client_for, user, ME, day="2019-12-31").status_code == 400
    assert get(client_for, user, ME, day="2027-06-30").status_code == 200  # today


# --- remarks --------------------------------------------------------------------------------


def test_the_employee_saves_edits_and_the_remark_is_audited_and_versioned(rm_env, client_for):
    user = rm_env.rm.user
    body = {"date": DAY, "kpi": kpi_id("RM_R01"), "remark": "Client meeting moved to Monday"}
    r = put(client_for, user, body)
    assert r.status_code == 200, r.content
    assert (r.json()["version"], r.json()["remark"]) == (1, "Client meeting moved to Monday")
    shown = get(client_for, user, ME).json()
    row = next(k for k in shown["kpis"] if k["kpi_code"] == "RM_R01")
    assert row["remark"]["text"] == "Client meeting moved to Monday" and row["can_remark"] is True
    r = put(client_for, user, {**body, "remark": "Rescheduled", "version": 1})
    assert r.status_code == 200 and r.json()["version"] == 2
    stale = put(client_for, user, {**body, "remark": "Overwrite", "version": 1})
    assert stale.status_code == 409 and stale.json()["code"] == "stale"
    no_version = put(client_for, user, {**body, "remark": "Overwrite"})
    assert no_version.status_code == 409
    entries = AuditLog.objects.filter(action="daily_progress.remark_saved").order_by("id")
    assert entries.count() == 2
    assert entries[1].old_value["remark"] == "Client meeting moved to Monday"
    assert entries[1].new_value["version"] == 2 and entries[1].actor_user == rm_env.rm.user
    assert DailyProgressRemark.objects.filter(employee=rm_env.rm).count() == 1


def test_a_remark_may_explain_an_unsupported_line_too(rm_env, client_for):
    r = put(
        client_for,
        rm_env.rm.user,
        {"date": DAY, "kpi": kpi_id("RM_R09"), "remark": "Follow-ups are done in the evening"},
    )
    assert r.status_code == 200


def test_a_remark_needs_text_and_a_kpi_of_the_plan(rm_env, client_for):
    user = rm_env.rm.user
    assert (
        put(client_for, user, {"date": DAY, "kpi": kpi_id("RM_R01"), "remark": "  "}).status_code
        == 400
    )
    assert (
        put(
            client_for, user, {"date": DAY, "kpi": kpi_id("RM_R01"), "remark": "x" * 2001}
        ).status_code
        == 400
    )
    other_kpi = KPI.objects.exclude(code__startswith="RM_").first()
    r = put(client_for, user, {"date": DAY, "kpi": other_kpi.pk, "remark": "Not mine"})
    assert r.status_code == 404
    assert (
        put(
            client_for, user, {"date": "2027-07-01", "kpi": kpi_id("RM_R01"), "remark": "Future"}
        ).status_code
        == 400
    )
    assert not DailyProgressRemark.objects.exists()


def test_only_the_employee_can_write_their_own_remark(rm_env, client_for, cast_of_roles):
    body = {"date": DAY, "kpi": kpi_id("RM_R01"), "remark": "Written for someone else"}
    # through the API every caller writes only to their own record: HR has none -> refused
    assert put(client_for, cast_of_roles["hr"], body).status_code == 404
    # another employee writes to their own day, never to this one
    r = put(client_for, cast_of_roles["other_rm"], body)
    assert r.status_code == 200
    assert not DailyProgressRemark.objects.filter(employee=rm_env.rm).exists()
    assert DailyProgressRemark.objects.get().employee == cast_of_roles["other_rm_employee"]
    # and the service itself refuses anyone but the employee, whoever calls it
    for actor in (cast_of_roles["hr"], cast_of_roles["admin"], cast_of_roles["other_rm"]):
        with pytest.raises(daily.RemarkForbidden):
            daily.save_remark(
                actor=actor,
                employee=rm_env.rm,
                day=date(2027, 6, 18),
                kpi_id=kpi_id("RM_R01"),
                remark="x",
                now=AFTER_MONTH,
            )


def test_remarks_are_locked_once_the_month_is_finalized(rm_env, client_for):
    user = rm_env.rm.user
    body = {"date": DAY, "kpi": kpi_id("RM_R01"), "remark": "Before the close"}
    assert put(client_for, user, body).status_code == 200
    record = services.calculate_month(
        actor=None, employee=rm_env.rm, year=2027, month=6, now=ist(2027, 7, 1, 9, 0)
    )
    MonthlyPerformance.objects.filter(pk=record.pk).update(status="FINALIZED")
    refused = put(client_for, user, {**body, "remark": "After the close", "version": 1})
    assert refused.status_code == 409 and refused.json()["code"] == "month_finalized"
    new_day = put(client_for, user, {**body, "date": "2027-06-17", "remark": "New one"})
    assert new_day.status_code == 409 and new_day.json()["code"] == "month_finalized"
    shown = get(client_for, user, ME).json()
    assert shown["month_locked"] is True
    assert not any(k["can_remark"] for k in shown["kpis"] + shown["unsupported_kpis"])
    assert DailyProgressRemark.objects.get().remark == "Before the close"


# --- a read model: nothing else is ever written ------------------------------------------------


def snapshot_of_the_world():
    from apps.leave.models import LeaveLedgerEntry, LeaveRequest, LeaveRequestDay
    from apps.performance.models import (
        ApprovedLeave,
        EmployeeTargetOverride,
        KPIWeight,
        MonthlyKPIScore,
    )
    from apps.tasks.models import Task

    return {
        model.__name__: sorted(map(repr, model.objects.order_by("pk").values()))
        for model in (
            Task,
            MonthlyPerformance,
            MonthlyKPIScore,
            KPIWeight,
            EmployeeTargetOverride,
            ApprovedLeave,
            LeaveRequest,
            LeaveRequestDay,
            LeaveLedgerEntry,
        )
    }


def test_no_task_no_target_no_leave_and_no_monthly_kra_record_is_ever_modified(
    rm_env, client_for, new_task
):
    task = new_task(rm_env.people["hr"], rm_env.rm, title="Daily progress must not touch me")
    request_leave(rm_env, full(FULL_LEAVE))
    client = make_client(rm_env)
    verified_sip(rm_env, client, date(2027, 6, 18), 5000, "N1")
    services.calculate_month(
        actor=None, employee=rm_env.rm, year=2027, month=6, now=ist(2027, 7, 1, 9, 0)
    )
    before = snapshot_of_the_world()
    assert before["Task"] and before["MonthlyPerformance"] and before["KPIWeight"]
    user = rm_env.rm.user
    assert get(client_for, user, ME).status_code == 200
    assert (
        put(
            client_for, user, {"date": DAY, "kpi": kpi_id("RM_R01"), "remark": "A remark"}
        ).status_code
        == 200
    )
    assert get(client_for, rm_env.people["hr"], f"{TEAM}{rm_env.rm.pk}/").status_code == 200
    assert get(client_for, rm_env.people["hr"], TEAM).status_code == 200
    daily.capture_day(date(2027, 6, 18), actor=rm_env.people["hr"], now=ist(2027, 6, 19, 10, 0))
    with at(2027, 6, 19, 0, 30):
        call_command("capture_daily_progress", "--date", "2027-06-17")
    assert snapshot_of_the_world() == before
    assert task.pk  # the task row itself was compared above, row for row


# --- scheduling decision, command and task ----------------------------------------------------


def test_the_close_is_a_command_and_a_scheduled_task_with_a_heartbeat_job(rm_env, capsys):
    from apps.command_center.heartbeat import JOBS
    from apps.performance.tasks import daily_progress_day_close

    name = "performance.daily_progress_day_close"
    assert name == daily_progress_day_close.name
    assert name in {e["task"] for e in settings.CELERY_BEAT_SCHEDULE.values()}
    assert name in JOBS
    with at(2027, 6, 19, 0, 30):
        result = daily_progress_day_close()
    assert result["status"] == "OK"
    assert any(day["date"] == "2027-06-18" and day["written"] >= 1 for day in result["closed"])
    with at(2027, 6, 19, 0, 40):
        call_command("capture_daily_progress", "--date", "2027-06-18")
    assert "0 written" in capsys.readouterr().out.splitlines()[-1]


def test_the_correction_command_needs_a_reason_and_a_real_difference(rm_env):
    from django.core.management.base import CommandError

    with at(2027, 6, 19, 0, 30):
        call_command("capture_daily_progress", "--date", "2027-06-18")
    args = (
        "--date",
        "2027-06-18",
        "--correct",
        "--employee",
        str(rm_env.rm.pk),
        "--operator",
        rm_env.people["hr"].email,
    )
    with at(2027, 6, 19, 1, 0), pytest.raises(CommandError):
        call_command("capture_daily_progress", *args)  # no reason
    with at(2027, 6, 19, 1, 0), pytest.raises(CommandError) as same:
        call_command("capture_daily_progress", *args, "--reason", "r")
    assert "nothing to correct" in str(same.value)
    with pytest.raises(ConflictError):
        daily.append_correction(
            actor=rm_env.people["hr"],
            employee=rm_env.rm,
            day=date(2027, 6, 18),
            reason="r",
            now=ist(2027, 6, 19, 1, 0),
        )
