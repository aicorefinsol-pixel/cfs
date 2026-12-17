"""RM daily KPI tracker (24 Oct 2026; docs/RM-DAILY-KPI-TRACKER-DESIGN.md):
GET /api/v1/crm/dashboard/me/day/?date=YYYY-MM-DD.

December 2026 on the company calendar (Sundays off; 1st and 3rd Saturdays working; window
09:30-18:30 IST). The seeded RM_KRA v1 plan is activated for December as in
performance/tests/test_rm_plan_end_to_end.py: R08 = 20 calls per working day, R11 = 2 meetings
per working day, R01 = 200000 per month, R06 lower-is-better 10%, R15 95%."""
# ruff: noqa: F811  (the shared `people` fixture is imported, then requested by name)

from datetime import date, datetime

import pytest
import time_machine

from apps.accounts import roles
from apps.calendars import services as calendar
from apps.calendars.models import BusinessCalendar
from apps.clients import conversion
from apps.core.timeutils import IST
from apps.crm import daily
from apps.crm import services as crm
from apps.leads import services as leads
from apps.org.models import Employee
from apps.org.tests.factories import EmployeeFactory
from apps.performance import config_services as svc
from apps.performance.models import KPI
from apps.performance.tests.test_rm_plan_end_to_end import (  # noqa: F401
    _activate_rm_plan,
    _activate_rm_plan_with_placeholder,
    _end_override,
    people,
)
from apps.verification.tests.support import complete_kyc

pytestmark = pytest.mark.django_db
URL = "/api/v1/crm/dashboard/me/day/"


def ist(*parts):
    return datetime(*parts, tzinfo=IST)


def at(*parts):
    return time_machine.travel(ist(*parts), tick=False)


def _joined(people, joined=date(2026, 1, 1), left=None):
    Employee.objects.filter(pk=people["rm"].pk).update(date_of_joining=joined, date_of_leaving=left)
    people["rm"].refresh_from_db()


def _lead(people, phone, when=(2026, 12, 1, 9, 30), source="META_ADS", rm=None):
    rm = rm or people["rm"]
    with at(*when):
        lead = leads.create_lead(
            actor=people["dm"], data={"name": "L", "phone": phone, "source": source}
        )
        return leads.assign_lead(
            actor=people["dm"], lead_id=lead.pk, rm_id=rm.pk, version=lead.version
        )


def _call(people, lead, when, followup=None, user=None):
    with at(*when):
        return leads.log_call(
            actor=user or people["rm"].user,
            lead_id=lead.pk,
            outcome="NO_ANSWER",
            next_followup_at=ist(*followup) if followup else None,
        )


def _get(client_for, people, day, now=(2026, 12, 20, 20, 0), user=None):
    with at(*now):
        return client_for(user or people["rm"].user).get(URL, {"date": day} if day else {})


def _metric(body, code):
    return next(m for m in body["metrics"] if m["code"] == code)


@pytest.fixture
def active(people):
    _activate_rm_plan(people)
    _joined(people)
    return people


# --- contract, scope and permissions ----------------------------------------------------------


def test_response_shape_and_all_sixteen_metrics(active, client_for):
    r = _get(client_for, active, "2026-12-02")
    assert r.status_code == 200, r.content
    body = r.json()
    assert body["date"] == "2026-12-02" and body["period_state"] == "PAST"
    assert body["timezone"] == "Asia/Kolkata" and body["is_working_day"] is True
    assert body["plan"]["state"] == "ACTIVE"
    assert [m["code"] for m in body["metrics"]] == [f"RM_R{n:02d}" for n in range(1, 17)]
    assert set(_metric(body, "RM_R08")) == {
        "code",
        "label",
        "unit",
        "direction",
        "day",
        "month_to_date",
        "target",
    }
    assert set(body["activity"]) == {"lead_calls", "client_activities", "transactions"}
    assert body["follow_ups"]["completion_tracked"] is False
    assert body["follow_ups"]["queue"] is None  # live queue only for today


def test_default_date_is_today_in_ist(active, client_for):
    # 30 Nov 19:00 UTC is already 1 Dec 00:30 in IST.
    with time_machine.travel("2026-11-30T19:00:00Z", tick=False):
        r = client_for(active["rm"].user).get(URL)
    assert r.status_code == 200 and r.json()["date"] == "2026-12-01"
    assert r.json()["period_state"] == "TODAY"


def test_other_roles_and_anonymous_cannot_read_it(active, client_for, make_user, api_client):
    for role in (roles.DIGITAL_MARKETING_EXECUTIVE, roles.HR, roles.EMPLOYEE):
        user = make_user(role, email=f"{role.replace(' ', '').lower()}@example.com")
        assert client_for(user).get(URL).status_code == 403
    assert client_for(active["boss"]).get(URL).status_code == 403  # overview perm is not enough
    assert api_client.get(URL).status_code in (401, 403)


def test_an_rm_without_an_employee_record_gets_a_clear_404(client_for, make_user):
    user = make_user(roles.RELATIONSHIP_MANAGER, email="rm-nolink@example.com")
    r = client_for(user).get(URL)
    assert r.status_code == 404 and r.json()["code"] == "no_employee_record"


def test_only_the_signed_in_rms_own_records_are_counted(active, client_for, make_user):
    rm2 = EmployeeFactory(user=make_user(roles.RELATIONSHIP_MANAGER, email="rm2@example.com"))
    mine = _lead(active, "9600000001")
    theirs = _lead(active, "9600000002", rm=rm2)
    _call(active, mine, (2026, 12, 2, 10, 0))
    _call(active, theirs, (2026, 12, 2, 10, 5), user=rm2.user)
    _call(active, theirs, (2026, 12, 2, 10, 6), user=rm2.user)
    with at(2026, 12, 20, 20, 0):  # an employee parameter is ignored: there is no such input
        r = client_for(active["rm"].user).get(URL, {"date": "2026-12-02", "employee": rm2.pk})
    body = r.json()
    assert body["activity"]["lead_calls"]["total"] == 1
    assert _metric(body, "RM_R08")["day"]["actual"] == "1.0"


def test_invalid_and_future_dates(active, client_for):
    assert _get(client_for, active, "2026-13-01").status_code == 400
    assert _get(client_for, active, "yesterday").status_code == 400
    assert _get(client_for, active, "2019-12-31").status_code == 400
    future = _get(client_for, active, "2026-12-21", now=(2026, 12, 20, 20, 0))
    assert future.status_code == 200
    body = future.json()
    assert body["period_state"] == "FUTURE" and body["metrics"] == []
    assert body["activity"] is None and body["follow_ups"] is None


# --- targets ----------------------------------------------------------------------------------


def test_a_per_working_day_target_gives_remaining_and_progress(active, client_for):
    lead = _lead(active, "9600000010")
    for minute in range(5):
        _call(active, lead, (2026, 12, 2, 11, minute))
    r08 = _metric(_get(client_for, active, "2026-12-02").json(), "RM_R08")
    assert r08["target"]["state"] == "CONFIGURED" and r08["target"]["source"] == "PLAN"
    assert r08["target"]["basis"] == "PER_WORKING_DAY"
    assert (
        r08["day"]["actual"],
        r08["day"]["target"],
        r08["day"]["remaining"],
        r08["day"]["progress_pct"],
        r08["day"]["status"],
    ) == ("5.0", "20.0", "15.0", "25.0", "IN_PROGRESS")
    idle = _metric(_get(client_for, active, "2026-12-03").json(), "RM_R08")
    assert idle["day"]["status"] == "NOT_STARTED" and idle["day"]["remaining"] == "20.0"


def test_month_to_date_and_monthly_targets_use_the_company_calendar(active, client_for):
    body = _get(client_for, active, "2026-12-10").json()
    to_date = len(calendar.working_days(date(2026, 12, 1), date(2026, 12, 10)))
    whole = len(calendar.working_days(date(2026, 12, 1), date(2026, 12, 31)))
    r08 = _metric(body, "RM_R08")["month_to_date"]
    assert r08["target_to_date"] == f"{20.0 * to_date}"
    assert r08["monthly_target"] == f"{20.0 * whole}"
    assert body["month"]["eligible_working_days_to_date"] == to_date
    assert body["month"]["eligible_working_days"] == whole


def test_an_employee_override_takes_precedence(active, client_for):
    with at(2026, 11, 20, 10, 0):
        row = svc.create_target_override(
            actor=active["hr"],
            employee=active["rm"],
            kpi=KPI.objects.get(code="RM_R08"),
            target_value="12",
            effective_from=date(2026, 12, 1),
            reason="Ramp-up month",
        )
        # 29 Oct 2026: only an approved override is used; another approver decides.
        row = svc.decide_target_override(
            actor=active["boss"], override=row, decision="APPROVED", note="Approved for the test"
        )
    r08 = _metric(_get(client_for, active, "2026-12-02").json(), "RM_R08")
    assert r08["target"]["source"] == "OVERRIDE" and r08["target"]["override_id"] == row.pk
    assert r08["day"]["target"] == "12.0"
    # Ended before the month's last day (the plan resolution day, D9): the plan target again,
    # exactly as the KRA engine resolves it.
    with at(2026, 11, 21, 10, 0):
        _end_override(active, row, date(2026, 12, 15))
    r08 = _metric(_get(client_for, active, "2026-12-02").json(), "RM_R08")
    assert r08["target"]["source"] == "PLAN" and r08["day"]["target"] == "20.0"


def test_no_active_plan_measures_but_never_shows_a_target(people, client_for):
    _joined(people)  # RM_KRA is still DRAFT: nothing resolves
    lead = _lead(people, "9600000020")
    _call(people, lead, (2026, 12, 2, 10, 0))
    body = _get(client_for, people, "2026-12-02").json()
    assert body["plan"]["state"] == "NO_PLAN"
    r08 = _metric(body, "RM_R08")
    assert r08["target"]["state"] == "NO_ACTIVE_PLAN"
    assert r08["day"]["actual"] == "1.0" and r08["day"]["status"] == "TARGET_NOT_CONFIGURED"
    assert r08["day"]["target"] is None and r08["day"]["remaining"] is None
    assert all(
        m["month_to_date"]["status"] in ("TARGET_NOT_CONFIGURED", "NOT_APPLICABLE")
        for m in body["metrics"]
    )


@pytest.fixture
def active_with_r11_placeholder(people):
    # The placeholder is set while the plan is still a DRAFT (the database no longer lets an
    # ACTIVE plan's lines be edited), then the plan is switched to ACTIVE.
    _activate_rm_plan_with_placeholder(people, "RM_R11")
    _joined(people)
    return people


def test_a_placeholder_target_is_not_a_live_target(active_with_r11_placeholder, client_for):
    active = active_with_r11_placeholder
    r11 = _metric(_get(client_for, active, "2026-12-02").json(), "RM_R11")
    assert r11["target"]["state"] == "PLACEHOLDER" and r11["target"]["value"] is None
    assert r11["day"]["status"] == "TARGET_NOT_CONFIGURED"


def test_a_per_month_target_has_no_daily_target(active, client_for):
    _sip(active, "50000", date(2026, 12, 2))
    r01 = _metric(_get(client_for, active, "2026-12-02").json(), "RM_R01")
    assert r01["day"]["actual"] == "50000.0" and r01["day"]["status"] == "MONTHLY_TARGET_ONLY"
    assert r01["day"]["target"] is None
    mtd = r01["month_to_date"]
    assert mtd["target_to_date"] is None and mtd["monthly_target"] == "200000.0"
    assert (mtd["remaining"], mtd["progress_pct"], mtd["status"]) == (
        "150000.0",
        "25.0",
        "IN_PROGRESS",
    )


def test_ratios_and_lower_is_better_get_a_status_but_no_remaining(active, client_for):
    client = _client(active, "9600000030")
    with at(2026, 12, 2, 10, 0):  # logged the same IST day: R15 100%
        crm.log_activity(actor=active["rm"].user, client_id=client.pk, kind="PHONE_CALL")
        crm.create_opportunity(actor=active["rm"].user, client_id=client.pk, product_category="SIP")
    body = _get(client_for, active, "2026-12-02").json()
    r15 = _metric(body, "RM_R15")
    assert r15["day"]["status"] == "MONTHLY_TARGET_ONLY"  # 95% is a per-month target
    assert r15["month_to_date"]["status"] == "ACHIEVED"
    assert r15["month_to_date"]["remaining"] is None
    assert r15["month_to_date"]["progress_pct"] is None
    r06 = _metric(body, "RM_R06")
    assert r06["direction"] == "LOWER"
    assert r06["month_to_date"]["status"] == "WITHIN_TARGET"  # fresh opportunity: 0% stale
    assert r06["month_to_date"]["remaining"] is None


def test_metrics_without_a_day_meaning_are_month_to_date_only(active, client_for):
    body = _get(client_for, active, "2026-12-02").json()
    for code in ("RM_R05", "RM_R06", "RM_R07", "RM_R10", "RM_R13", "RM_R14", "RM_R16"):
        day = _metric(body, code)["day"]
        assert day["measurable"] is False and day["status"] == "NOT_MEASURED_FOR_DAY"
        assert day["actual"] is None and day["reason"]


def test_a_zero_denominator_is_not_applicable(active, client_for):
    r09 = _metric(_get(client_for, active, "2026-12-02").json(), "RM_R09")
    assert r09["day"]["actual"] is None and r09["day"]["status"] == "NOT_APPLICABLE"
    assert r09["day"]["na_reason"] == "NO_DIGITAL_LEAD_DAYS_DUE"


# --- calendar, employment, IST boundaries ----------------------------------------------------


def test_sunday_and_holiday_have_no_daily_target(active, client_for):
    sunday = _metric(_get(client_for, active, "2026-12-06").json(), "RM_R08")
    assert sunday["day"]["status"] == "NOT_A_WORKING_DAY" and sunday["day"]["target"] is None
    with at(2026, 11, 1, 9, 0):
        calendar.add_day(
            actor=active["boss"], day=date(2026, 12, 8), kind="HOLIDAY", name="Test holiday"
        )
    body = _get(client_for, active, "2026-12-08").json()
    assert body["is_working_day"] is False
    assert _metric(body, "RM_R08")["day"]["status"] == "NOT_A_WORKING_DAY"


def test_before_joining_there_is_no_target_and_no_eligible_day(people, client_for):
    _activate_rm_plan(people)
    _joined(people, joined=date(2026, 12, 15))
    body = _get(client_for, people, "2026-12-10").json()
    r08 = _metric(body, "RM_R08")
    assert body["employed_on_date"] is False
    assert r08["day"]["status"] == "NOT_EMPLOYED"
    assert r08["month_to_date"]["status"] == "NO_ELIGIBLE_WORKING_DAYS"
    assert body["month"]["eligible_working_days_to_date"] == 0


def test_ist_midnight_boundaries(active, client_for):
    lead = _lead(active, "9600000040")
    _call(active, lead, (2026, 12, 2, 23, 50))
    _call(active, lead, (2026, 12, 3, 0, 10))
    day2 = _get(client_for, active, "2026-12-02").json()
    day3 = _get(client_for, active, "2026-12-03").json()
    assert day2["activity"]["lead_calls"]["total"] == 1
    assert day3["activity"]["lead_calls"]["total"] == 1
    assert _metric(day3, "RM_R08")["month_to_date"]["actual"] == "2.0"


def test_a_voided_duplicate_call_is_not_counted(active, client_for):
    lead = _lead(active, "9600000050")
    first = _call(active, lead, (2026, 12, 2, 10, 0))
    dup = _call(active, lead, (2026, 12, 2, 10, 1))
    with at(2026, 12, 2, 11, 0):
        leads.void_duplicate_call(
            actor=active["rm"].user,
            lead_id=lead.pk,
            call_id=dup.pk,
            duplicate_of_id=first.pk,
            reason="Saved the same call twice",
        )
    body = _get(client_for, active, "2026-12-02").json()
    assert body["activity"]["lead_calls"]["total"] == 1
    assert _metric(body, "RM_R08")["day"]["actual"] == "1.0"


def test_a_calendar_without_a_working_window_is_a_clear_409(active, client_for):
    _lead(active, "9600000060", when=(2026, 12, 2, 10, 0))  # R10 then needs working time
    BusinessCalendar.objects.filter(code="COMPANY").update(work_start=None, work_end=None)
    r = _get(client_for, active, "2026-12-02")
    assert r.status_code == 409 and r.json()["code"] == "calendar_misconfigured"


# --- daily work and follow-ups ---------------------------------------------------------------


def _client(people, phone, when=(2026, 12, 1, 9, 30)):
    lead = _lead(people, phone, when=when, source="REFERRAL")
    with at(*when):
        return conversion.convert(
            actor=people["rm"].user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": "C", "mobile": phone},
        )


def _sip(people, amount, day):
    client = _client(people, "9600000099")
    with at(day.year, day.month, day.day, 12, 0):
        complete_kyc(client)  # P1/K2 (27-28 Oct 2026): the KYC gates (submission, verification)
        txn = crm.submit_transaction(
            actor=people["rm"].user,
            client_id=client.pk,
            product_category="SIP",
            transaction_date=day,
            amount=amount,
            frequency="MONTHLY",
            external_ref="SIP-D",
        )
        crm.decide_transaction(
            actor=people["mis"], txn_id=txn.pk, version=1, decision="VERIFIED", evidence_ref="RTA"
        )


def test_daily_work_counts_calls_meetings_and_business(active, client_for):
    client = _client(active, "9600000070")
    lead = _lead(active, "9600000071")
    _call(active, lead, (2026, 12, 2, 10, 0))
    with at(2026, 12, 2, 16, 0):
        for hour in (11, 15):  # two meetings with one client on one day: one qualifies (R11)
            crm.log_activity(
                actor=active["rm"].user,
                client_id=client.pk,
                kind="MEETING_EXISTING",
                mode="IN_PERSON",
                purpose="Review",
                outcome="OK",
                occurred_at=ist(2026, 12, 2, hour - 1, 0),
            )
        crm.log_activity(actor=active["rm"].user, client_id=client.pk, kind="PHONE_CALL")
    body = _get(client_for, active, "2026-12-02").json()
    acts = body["activity"]
    assert acts["lead_calls"] == {
        "total": 1,
        "distinct_leads": 1,
        "connected": 0,
        "by_outcome": [{"outcome": "NO_ANSWER", "label": "No answer", "count": 1}],
    }
    assert acts["client_activities"]["meetings_logged"] == 2
    assert acts["client_activities"]["qualifying_meetings"] == 1
    assert acts["client_activities"]["calls"] == 1
    assert _metric(body, "RM_R11")["day"]["actual"] == "1.0"
    assert _metric(body, "RM_R08")["day"]["actual"] == "2.0"  # lead call + client call


def test_follow_ups_due_versus_action_recorded(active, client_for):
    due = _lead(active, "9600000080")
    _call(active, due, (2026, 12, 1, 10, 0), followup=(2026, 12, 3, 11, 0))
    late = _lead(active, "9600000081")
    _call(active, late, (2026, 12, 1, 10, 5), followup=(2026, 12, 2, 11, 0))
    moved = _lead(active, "9600000082")
    _call(active, moved, (2026, 12, 1, 10, 10), followup=(2026, 12, 3, 12, 0))
    _call(active, moved, (2026, 12, 2, 10, 0), followup=(2026, 12, 5, 12, 0))  # rescheduled
    before = _get(client_for, active, "2026-12-03").json()["follow_ups"]
    assert before["open_at_start"] == {"due_on_day": 1, "overdue": 1}
    assert before["action_recorded_on_day"] == {"due_on_day": 0, "overdue": 0}
    _call(active, due, (2026, 12, 3, 11, 30))
    after = _get(client_for, active, "2026-12-03").json()["follow_ups"]
    assert after["open_at_start"] == {"due_on_day": 1, "overdue": 1}
    assert after["action_recorded_on_day"] == {"due_on_day": 1, "overdue": 0}
    assert after["completion_tracked"] is False


def test_the_live_queue_is_added_for_today_only(active, client_for):
    lead = _lead(active, "9600000090")
    _call(active, lead, (2026, 12, 2, 10, 0), followup=(2026, 12, 2, 16, 0))
    today = _get(client_for, active, "2026-12-02", now=(2026, 12, 2, 12, 0)).json()
    assert today["period_state"] == "TODAY"
    assert today["follow_ups"]["queue"] == {"overdue": 0, "today": 1, "upcoming": 0}


def test_a_converted_lead_has_no_open_follow_up(active, client_for):
    lead = _lead(active, "9600000091", source="REFERRAL")
    _call(active, lead, (2026, 12, 1, 10, 0), followup=(2026, 12, 3, 11, 0))
    with at(2026, 12, 2, 10, 0):
        lead.refresh_from_db()
        conversion.convert(
            actor=active["rm"].user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": "C", "mobile": "9600000091"},
        )
    body = _get(client_for, active, "2026-12-03").json()
    assert body["follow_ups"]["open_at_start"] == {"due_on_day": 0, "overdue": 0}


# --- unit: status rules -----------------------------------------------------------------------


def test_evaluate_rules():
    from fractions import Fraction as F

    assert daily.evaluate(F(5), "20", "HIGHER", "COUNT") == {
        "remaining": "15.0",
        "progress_pct": "25.0",
        "status": "IN_PROGRESS",
    }
    assert daily.evaluate(F(25), "20", "HIGHER", "COUNT")["status"] == "ACHIEVED"
    assert daily.evaluate(F(25), "20", "HIGHER", "COUNT")["remaining"] == "0.0"
    assert daily.evaluate(F(0), "20", "HIGHER", "COUNT")["status"] == "NOT_STARTED"
    assert daily.evaluate(F(80), "95", "HIGHER", "PERCENT") == {
        "remaining": None,
        "progress_pct": None,
        "status": "BELOW_TARGET",
    }
    assert daily.evaluate(F(12), "10", "LOWER", "PERCENT")["status"] == "ABOVE_TARGET"
    assert daily.evaluate(F(5), None, "HIGHER", "COUNT")["status"] == "TARGET_NOT_CONFIGURED"
    assert daily.evaluate(F(5), "0", "HIGHER", "COUNT")["status"] == "TARGET_NOT_CONFIGURED"


def test_the_monthly_dashboard_contract_is_unchanged(active, client_for):
    with at(2026, 12, 20, 20, 0):
        r = client_for(active["rm"].user).get("/api/v1/crm/dashboard/me/?year=2026&month=12")
    assert r.status_code == 200
    assert set(r.json()) == {
        "employee",
        "employee_name",
        "year",
        "month",
        "period_state",
        "metrics",
        "transactions",
        "open_opportunities",
        "note",
        # 29 Oct 2026: additive - the live KRA preview (actual vs target, not official).
        "kra",
    }
    assert len(r.json()["metrics"]) == 16


def test_reading_writes_nothing(active, client_for):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    _lead(active, "9600000095")
    with at(2026, 12, 20, 20, 0):
        api = client_for(active["rm"].user)  # the login itself is written before the capture
        with CaptureQueriesContext(connection) as ctx:
            assert api.get(URL, {"date": "2026-12-02"}).status_code == 200
    writes = [
        q["sql"]
        for q in ctx.captured_queries
        if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
    ]
    assert writes == []
