"""Employee Activity (CFS Monitor, Admin only). The records are made through the real services on
the December 2026 company calendar, with the seeded RM plan (R08 = 20 calls and R11 = 2 meetings
per working day), so every expected figure is one the KRA engine would also give."""
# ruff: noqa: F811  (the shared fixtures are imported, then requested by name)

import io
from datetime import date

import pytest
from openpyxl import load_workbook

from apps.accounts import roles
from apps.clients.models import PortfolioReview, ReviewStatus
from apps.crm import employee_activity as activity
from apps.crm import schedule
from apps.crm import services as crm
from apps.crm.models import CallLink, Opportunity
from apps.crm.tests.test_rm_daily_tracker import (  # noqa: F401
    _call,
    _client,
    _lead,
    active,
    at,
    ist,
    people,
)
from apps.leads import services as leads
from apps.org.tests.factories import EmployeeFactory
from apps.performance import config_services as config
from apps.performance import target_resolution as tr
from apps.performance.metrics.rm import _meetings, r08_calls
from apps.performance.models import KPI
from apps.sourcing.models import SourcedProspect, SourcingContact, SourcingFollowUp
from apps.tasks.models import Task, TaskSource, TaskStatus

pytestmark = pytest.mark.django_db
BASE = "/api/v1/operations/employee-activity/"
NOW = (2026, 12, 4, 12, 0)  # a Friday
DAY = {"date_from": "2026-12-02", "date_to": "2026-12-02"}
TABS = ("calls/", "meetings/", "follow-ups/", "pipeline/", "clients/", "reviews/")


@pytest.fixture
def admin(make_user):
    return make_user(roles.ADMIN, email="only-admin@example.com")


@pytest.fixture
def get(client_for, admin, people):
    """GET as the Admin, about the RM of `people` unless another employee is given."""

    def _get(tab="", params=None, emp=None, now=NOW, user=None):
        with at(*now):
            r = client_for(user or admin).get(
                f"{BASE}{(emp or people['rm']).pk}/{tab}", params if params is not None else DAY
            )
        return r

    return _get


def _rows(response):
    assert response.status_code == 200, response.content
    return response.json()["results"]


def _activity(people, client, when, kind="PHONE_CALL", followup=None, **kw):
    if kind != "PHONE_CALL":
        kw = {"mode": "IN_PERSON", "purpose": "Review", "outcome": "Agreed", **kw}
    with at(*when):
        return crm.log_activity(
            actor=people["rm"].user,
            client_id=client.pk,
            kind=kind,
            next_followup_at=ist(*followup) if followup else None,
            **kw,
        )


def _prospect(people, **kw):
    return SourcedProspect.objects.create(
        product="SIP",
        name="Business Person",
        name_key="business person",
        processing_department=people["rm"].department,
        processing_employee=people["rm"],
        assigned_rm=people["rm"],
        workflow="RM_FIRST",
        status="IN_PROGRESS",
        created_by=people["rm"].user,
        **kw,
    )


# --- access -----------------------------------------------------------------------------------


def test_only_the_admin_may_read_any_part_of_it(people, admin, client_for, make_user, api_client):
    pk = people["rm"].pk
    urls = [BASE, f"{BASE}{pk}/", f"{BASE}{pk}/export/excel/", *(f"{BASE}{pk}/{t}" for t in TABS)]
    refused = [people["rm"].user, people["hr"], people["mis"], people["dm"]]
    for role in (roles.EMPLOYEE, roles.OPERATIONS_MANAGER):
        refused.append(make_user(role, email=f"{role[:3].lower()}@example.com"))
    for url in urls:
        for user in refused:  # the RM is refused their own page too: this is a monitoring screen
            assert client_for(user).get(url).status_code == 403, (url, user.email)
        assert api_client.get(url).status_code in (401, 403)
        assert client_for(admin).get(url).status_code == 200


def test_an_admin_with_marketing_access_gets_the_generic_refusal(people, get, make_user):
    both = make_user(roles.ADMIN, roles.DIGITAL_MARKETING_EXECUTIVE, email="both@example.com")
    for tab in ("", *TABS, "export/excel/"):
        r = get(tab, user=both)
        assert r.status_code == 403 and r.json()["code"] == "summary_unavailable"


def test_it_is_read_only_and_unknown_or_non_rm_employees_are_not_found(
    people, get, client_for, admin
):
    url = f"{BASE}{people['rm'].pk}/"
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client_for(admin), method)(url, {}).status_code == 405
    assert client_for(admin).get(f"{BASE}999999/").status_code == 404
    assert get(emp=EmployeeFactory(full_name="Not an RM")).status_code == 404


def test_bad_parameters_are_refused(people, get):
    for params in (
        {"date_from": "2026-13-01"},
        {"date_from": "yesterday"},
        {"date_from": "2019-12-31"},
        {"date_from": "2026-12-03", "date_to": "2026-12-02"},
        {"date_from": "2026-01-01", "date_to": "2026-12-02"},
    ):
        assert get(params=params).status_code == 400, params
    assert get("calls/", {"party": "OTHER"}).status_code == 400
    assert get("follow-ups/", {"status": "DONE"}).status_code == 400
    assert get("follow-ups/", {"scope": "ALL"}).status_code == 400


# --- calls ------------------------------------------------------------------------------------


def test_lead_and_client_calls_both_appear_with_their_details(active, get):
    lead, client = _lead(active, "9600000001"), _client(active, "9600000002")
    with at(2026, 12, 2, 10, 0):
        leads.log_call(
            actor=active["rm"].user,
            lead_id=lead.pk,
            outcome="NO_ANSWER",
            notes="Try after lunch",
            next_followup_at=ist(2026, 12, 7, 11, 0),
        )
    _activity(active, client, (2026, 12, 2, 11, 0), outcome="Spoke", notes="Wants a review")
    newest, oldest = _rows(get("calls/"))
    assert (newest["party"], newest["party_name"], newest["outcome"], newest["notes"]) == (
        "CLIENT",
        "C",
        "Spoke",
        "Wants a review",
    )
    assert newest["next_followup_at"] is None and newest["followup_status"] == ""
    assert (oldest["party"], oldest["outcome"], oldest["notes"]) == (
        "LEAD",
        "No answer",
        "Try after lunch",
    )
    assert oldest["next_followup_at"].startswith("2026-12-07T11:00")
    assert oldest["followup_status"] == "UPCOMING"
    assert {r["employee_name"] for r in (newest, oldest)} == {"Ravi RM"}
    assert [r["party"] for r in _rows(get("calls/", {**DAY, "party": "LEAD"}))] == ["LEAD"]
    calls = get().json()["summary"]["calls"]
    assert (calls["total"], calls["lead"], calls["client"]) == (2, 1, 1)


def test_a_call_belongs_to_the_employee_who_made_it_even_after_reassignment(active, get, make_user):
    rm2 = EmployeeFactory(user=make_user(roles.RELATIONSHIP_MANAGER, email="rm2@example.com"))
    lead = _lead(active, "9600000003")
    _call(active, lead, (2026, 12, 2, 10, 0), followup=(2026, 12, 3, 10, 0))
    with at(2026, 12, 2, 12, 0):
        lead.refresh_from_db()
        leads.assign_lead(
            actor=active["dm"],
            lead_id=lead.pk,
            rm_id=rm2.pk,
            version=lead.version,
            reason="Workload is being shared",
        )
    _call(active, lead, (2026, 12, 2, 13, 0), user=rm2.user)
    assert len(_rows(get("calls/"))) == 1 and len(_rows(get("calls/", emp=rm2))) == 1
    assert get().json()["summary"]["calls"]["total"] == 1
    # the lead is now in the other RM's pipeline, and the old follow-up is nobody's to do
    assert _rows(get("pipeline/")) == [] and len(_rows(get("pipeline/", emp=rm2))) == 1
    (row,) = _rows(get("follow-ups/", {"date_from": "2026-12-03"}))
    assert (row["status"], row["reason"]) == ("CANCELLED", "Lead reassigned")


def test_voided_and_corrected_calls_are_gone_and_linked_rows_count_once(active, get):
    lead, client = _lead(active, "9600000004"), _client(active, "9600000005")
    first = _call(active, lead, (2026, 12, 2, 10, 0))
    again = _call(active, lead, (2026, 12, 2, 10, 1))
    with at(2026, 12, 2, 10, 5):
        leads.void_duplicate_call(
            actor=active["rm"].user,
            lead_id=lead.pk,
            call_id=again.pk,
            duplicate_of_id=first.pk,
            reason="The same call was logged twice",
        )
    wrong = _activity(active, client, (2026, 12, 2, 11, 0), notes="wrong")
    right = _activity(active, client, (2026, 12, 2, 11, 5), notes="right", corrects_id=wrong.pk)
    prospect = _prospect(active, existing_client=client)
    with at(2026, 12, 2, 11, 6):
        contact = SourcingContact.objects.create(
            prospect=prospect,
            contacted_at=ist(2026, 12, 2, 11, 0),
            mode="CALL",
            outcome="INTERESTED",
            notes="same call",
            caller=active["rm"],
            logged_by=active["rm"].user,
        )
    for source, pk in (("RM_ACTIVITY", right.pk), ("SOURCING_CONTACT", contact.pk)):
        CallLink.objects.create(
            source=source,
            source_id=pk,
            canonical_key="one-call",
            created_by=active["rm"].user,
        )
    rows = _rows(get("calls/"))
    assert [(r["source"], r["counted"]) for r in rows] == [
        ("SOURCING_CONTACT", False),
        ("RM_ACTIVITY", True),
        ("LEAD_CALL", True),
    ]
    assert rows[0]["party"] == "CLIENT"  # a Business Lead raised for an existing client
    assert get().json()["summary"]["calls"]["total"] == 2


def test_the_counts_are_the_kra_engines_own_counts(active, get):
    lead, client = _lead(active, "9600000006"), _client(active, "9600000007")
    for minute in range(3):
        _call(active, lead, (2026, 12, 2, 10, minute))
    _activity(active, client, (2026, 12, 2, 11, 0))
    for hour in (12, 13):
        _activity(active, client, (2026, 12, 2, hour, 0), kind="MEETING_EXISTING")
    data = activity.EmployeeActivity(active["rm"], date(2026, 12, 2), date(2026, 12, 2))
    summary = data.summary()
    assert summary["calls"]["total"] == r08_calls(data._ctx).actual == 4
    assert summary["meetings"]["completed"] == len(_meetings(data._ctx)) == 1


# --- meetings ---------------------------------------------------------------------------------


def test_meetings_show_notes_outcome_and_follow_up_and_count_once_per_client_day(active, get):
    client = _client(active, "9600000010")
    _activity(
        active,
        client,
        (2026, 12, 2, 11, 0),
        kind="MEETING_EXISTING",
        notes="Discussed SIP top-up",
        outcome="Will confirm",
        followup=(2026, 12, 8, 10, 0),
    )
    _activity(active, client, (2026, 12, 2, 15, 0), kind="MEETING_EXISTING", mode="VIDEO")
    _activity(active, client, (2026, 12, 2, 16, 0), kind="MEETING_EXISTING", mode="TELEPHONIC")
    phone, second, first = _rows(get("meetings/"))
    assert (first["notes"], first["outcome"], first["purpose"]) == (
        "Discussed SIP top-up",
        "Will confirm",
        "Review",
    )
    assert first["next_followup_at"].startswith("2026-12-08T10:00")
    assert [r["counted"] for r in (first, second, phone)] == [True, False, False]
    meetings = get().json()["summary"]["meetings"]
    assert (meetings["completed"], meetings["recorded"]) == (1, 3)
    assert _rows(get("calls/")) == []  # a meeting is never a call


def test_bookings_are_listed_but_never_counted_and_not_repeated_once_logged(active, get):
    client, lead = _client(active, "9600000011"), _lead(active, "9600000012")
    booked = {}
    with at(2026, 12, 1, 10, 0):
        for key, party in (("client", {"client": client.pk}), ("lead", {"lead": lead.pk})):
            hour = 10 if key == "client" else 14
            booked[key] = schedule.book_appointment(
                actor=active["rm"].user,
                starts_at=ist(2026, 12, 2, hour, 0),
                ends_at=ist(2026, 12, 2, hour + 1, 0),
                purpose="Planned",
                mode="IN_PERSON",
                **party,
            )
    rows = _rows(get("meetings/"))
    assert [(r["party"], r["status"], r["counted"]) for r in rows] == [
        ("LEAD", "SCHEDULED", False),
        ("CLIENT", "SCHEDULED", False),
    ]
    assert get().json()["summary"]["meetings"]["completed"] == 0
    with at(2026, 12, 2, 11, 30):
        for a in booked.values():
            if a.starts_at < ist(2026, 12, 2, 11, 30):
                schedule.complete_appointment(
                    actor=active["rm"].user, appointment_id=a.pk, version=a.version
                )
    _activity(active, client, (2026, 12, 2, 11, 40), kind="MEETING_EXISTING")
    rows = _rows(get("meetings/"))
    assert [(r["source"], r["party"]) for r in rows] == [
        ("APPOINTMENT", "LEAD"),
        ("RM_ACTIVITY", "CLIENT"),
    ]


# --- follow-ups -------------------------------------------------------------------------------


def test_every_follow_up_state_and_no_follow_up_is_a_call(active, get):
    def lead(n, due):
        x = _lead(active, f"96000001{n:02d}")
        _call(active, x, (2026, 12, 2, 10, n), followup=due)
        return x

    lead(1, (2026, 12, 3, 10, 0))  # passed, nothing happened since
    lead(2, (2026, 12, 4, 17, 0))  # later today
    lead(3, (2026, 12, 10, 10, 0))
    done = lead(4, (2026, 12, 3, 12, 0))
    _call(active, done, (2026, 12, 3, 12, 30))
    r = get("follow-ups/", {"date_from": "2026-12-03", "date_to": "2026-12-10"})
    rows = _rows(r)
    assert [x["status"] for x in rows] == [
        "OVERDUE",
        "COMPLETED_INFERRED",
        "DUE_TODAY",
        "UPCOMING",
    ]
    # nobody recorded it as done: it is never "completed", and has no completion time
    assert rows[1]["completed_at"] is None
    assert rows[1]["later_contact_at"].startswith("2026-12-03T12:30")
    body = get(params={"date_from": "2026-12-03", "date_to": "2026-12-10"}).json()
    counts = body["summary"]["follow_ups"]
    assert (counts["completed"], counts["completed_inferred"]) == (0, 1)
    third = {d["date"]: d for d in body["daily"]}["2026-12-03"]
    assert (third["follow_ups_completed"], third["follow_ups_completed_inferred"]) == (0, 1)
    span = {"date_from": "2026-12-03", "date_to": "2026-12-10"}
    assert _rows(get("follow-ups/", {**span, "status": "COMPLETED"})) == []
    assert len(_rows(get("follow-ups/", {**span, "status": "COMPLETED_INFERRED"}))) == 1
    book = load_workbook(io.BytesIO(get("export/excel/", span).content))
    assert [r[1] for r in list(book["Follow-ups"].values)[1:3]] == [
        "Overdue",
        "Contacted later (inferred)",
    ]
    # the date range is the DUE date: nothing was due on the day the calls were made
    assert _rows(get("follow-ups/")) == []
    open_now = _rows(get("follow-ups/", {**DAY, "scope": "OPEN_NOW"}))
    assert [x["status"] for x in open_now] == ["OVERDUE", "DUE_TODAY", "UPCOMING"]
    only = _rows(get("follow-ups/", {**DAY, "scope": "OPEN_NOW", "status": "OVERDUE"}))
    assert len(only) == 1
    due = get().json()["summary"]["follow_ups"]
    assert (due["due"], due["overdue_now"], due["due_today_now"], due["upcoming_now"]) == (
        0,
        1,
        1,
        1,
    )
    # four calls on the 2nd: the follow-ups themselves add none
    assert get().json()["summary"]["calls"]["total"] == 4


def test_client_and_business_lead_follow_ups(active, get):
    client = _client(active, "9600000020")
    _activity(active, client, (2026, 12, 2, 10, 0), followup=(2026, 12, 3, 10, 0))
    prospect = _prospect(active)
    with at(2026, 12, 2, 10, 0):
        for hour, status in ((11, "PENDING"), (12, "COMPLETED")):
            SourcingFollowUp.objects.create(
                prospect=prospect,
                due_at=ist(2026, 12, 3, hour, 0),
                assigned_employee=active["rm"],
                created_by=active["rm"].user,
                status=status,
                outcome="Sent papers" if status == "COMPLETED" else "",
                closed_at=ist(2026, 12, 3, 12, 5) if status == "COMPLETED" else None,
            )
    rows = _rows(get("follow-ups/", {"date_from": "2026-12-03"}))
    assert [(r["source"], r["party"], r["status"]) for r in rows] == [
        ("RM_ACTIVITY", "CLIENT", "OVERDUE"),
        ("SOURCING_FOLLOWUP", "LEAD", "OVERDUE"),
        ("SOURCING_FOLLOWUP", "LEAD", "COMPLETED"),
    ]
    assert rows[2]["notes"] == "Sent papers"
    # this one IS recorded as done, with its own time
    assert rows[2]["completed_at"].startswith("2026-12-03T12:05")
    assert rows[2]["later_contact_at"] is None
    SourcedProspect.objects.filter(pk=prospect.pk).update(status="CANCELLED")
    rows = _rows(get("follow-ups/", {"date_from": "2026-12-03"}))
    assert (rows[1]["status"], rows[1]["reason"]) == ("CANCELLED", "Business Lead closed")


def test_nothing_is_invented_for_what_is_not_stored(active, get):
    """A booking has no outcome (a cancel reason is not one), a meeting has no next action and a
    call has no duration: they are absent or blank, never filled in."""
    lead = _lead(active, "9600000024")
    with at(2026, 12, 1, 10, 0):
        kept, dropped = (
            schedule.book_appointment(
                actor=active["rm"].user,
                starts_at=ist(2026, 12, 2, hour, 0),
                ends_at=ist(2026, 12, 2, hour + 1, 0),
                purpose="Planned",
                mode="VIDEO",
                lead=lead.pk,
            )
            for hour in (10, 14)
        )
        schedule.cancel_appointment(
            actor=active["rm"].user,
            appointment_id=dropped.pk,
            version=dropped.version,
            reason="Lead is travelling",
        )
    with at(2026, 12, 2, 11, 30):
        schedule.complete_appointment(
            actor=active["rm"].user, appointment_id=kept.pk, version=kept.version
        )
    _call(active, lead, (2026, 12, 2, 12, 0))
    cancelled, held = _rows(get("meetings/"))
    assert (held["status"], held["outcome"], held["next_followup_at"]) == ("HELD", "", None)
    assert (cancelled["status"], cancelled["outcome"]) == ("CANCELLED", "")
    assert cancelled["cancel_reason"] == "Lead is travelling"
    assert not {"next_action", "duration"} & set(held)
    assert not [k for k in _rows(get("calls/"))[0] if "duration" in k]


# --- date range, targets and responsibilities --------------------------------------------------


def test_the_range_uses_ist_days_and_the_daily_rows_add_up(active, get):
    lead, client = _lead(active, "9600000030"), _client(active, "9600000031")
    _call(active, lead, (2026, 12, 2, 0, 5))  # still 1 Dec in UTC
    _call(active, lead, (2026, 12, 2, 23, 55))
    _call(active, lead, (2026, 12, 3, 0, 5))
    _activity(active, client, (2026, 12, 3, 12, 0), kind="MEETING_EXISTING")
    assert len(_rows(get("calls/"))) == 2
    assert _rows(get("meetings/")) == []
    body = get(params={"date_from": "2026-12-02", "date_to": "2026-12-03"}).json()
    assert body["timezone"] == "Asia/Kolkata"
    assert [(d["date"], d["calls"], d["meetings"]) for d in body["daily"]] == [
        ("2026-12-03", 1, 1),
        ("2026-12-02", 2, 0),
    ]
    assert sum(d["calls"] for d in body["daily"]) == body["summary"]["calls"]["total"]
    assert get(params={}).json()["date_from"] == "2026-12-04"  # default: today
    single = get(params={"date_from": "2026-12-02"}).json()
    assert single["date_to"] == "2026-12-02"


def test_configured_targets_follow_the_working_days(active, get):
    body = get(params={"date_from": "2026-12-02", "date_to": "2026-12-06"}).json()
    # now is Friday the 4th: three working days so far; Saturday and Sunday are in the future
    assert body["summary"]["calls"]["target"] == {"value": 60.0, "state": "CONFIGURED"}
    assert body["summary"]["meetings"]["target"] == {"value": 6.0, "state": "CONFIGURED"}
    by_day = {d["date"]: d["calls_target"] for d in body["daily"]}
    assert by_day["2026-12-02"]["value"] == 20.0
    assert by_day["2026-12-06"] == {"value": None, "state": "FUTURE"}
    sunday = {"date_from": "2026-12-06", "date_to": "2026-12-06"}
    target = get(params=sunday, now=(2026, 12, 7, 9, 0)).json()["summary"]["calls"]["target"]
    assert target == {"value": None, "state": "NO_WORKING_DAYS"}


def _override(people, kpi, value, start, end=None, decide=True):
    with at(2026, 11, 20, 10, 0):
        row = config.create_target_override(
            actor=people["hr"],
            employee=people["rm"],
            kpi=KPI.objects.get(code=kpi),
            target_value=value,
            effective_from=start,
            effective_to=end,
            reason="Agreed ramp-up",
        )
        if decide:
            config.decide_target_override(
                actor=people["boss"], override=row, decision="APPROVED", note="Agreed for the test"
            )
    return row


def test_targets_are_the_employees_own_approved_ones_by_the_kra_date_rule(active, get):
    """R08 and R11 come from the plan until an APPROVED override of this employee applies. As in
    the KRA engine, the one in effect on the month's LAST day decides the whole month."""
    december, january = {**DAY}, {"date_from": "2027-01-04", "date_to": "2027-01-05"}

    def targets(params, now=NOW):
        s = get(params=params, now=now).json()["summary"]
        return s["calls"]["target"]["value"], s["meetings"]["target"]["value"]

    later = (2027, 1, 6, 12, 0)
    assert (targets(december), targets(january, later)) == ((20, 2), (40, 4))
    _override(active, "RM_R08", "12", date(2026, 12, 1), date(2026, 12, 31), decide=False)
    assert targets(december) == (20, 2)  # a proposal is not a target
    _override(active, "RM_R11", "3", date(2027, 1, 1))
    assert (targets(december), targets(january, later)) == ((20, 2), (40, 6))


def test_an_approved_call_target_replaces_the_plans_only_for_its_own_months(active, get):
    _override(active, "RM_R08", "15", date(2026, 12, 20), date(2026, 12, 31))
    now = (2027, 1, 6, 12, 0)
    body = get(params={"date_from": "2026-12-30", "date_to": "2027-01-04"}, now=now).json()
    by_day = {d["date"]: d["calls_target"]["value"] for d in body["daily"]}
    # in effect on 31 December, so it is December's target; January is back on the plan's 20
    assert (by_day["2026-12-30"], by_day["2027-01-04"]) == (15, 20)
    assert body["summary"]["calls"]["target"]["value"] == sum(v for v in by_day.values() if v)
    early = get(params=DAY, now=now).json()["summary"]["calls"]["target"]["value"]
    with at(*now):
        engine = tr.resolve_targets(active["rm"], date(2026, 12, 2)).for_metric("RM_R08")
    assert (early, engine.source, engine.value) == (15, "OVERRIDE", 15)


def test_one_date_range_decides_calls_meetings_and_follow_ups_alike(active, get):
    """The same two IST days everywhere: tab, summary, daily rows and export. A record one
    minute outside either end is in none of them."""
    span = {"date_from": "2026-12-02", "date_to": "2026-12-03"}
    inside = ((2026, 12, 2, 0, 0), (2026, 12, 3, 23, 59))
    outside = ((2026, 12, 1, 23, 59), (2026, 12, 4, 0, 0))
    prospect = _prospect(active)
    for n, when in enumerate(inside + outside):
        client = _client(active, f"96000002{n:02d}")
        _activity(active, client, when)
        _activity(active, client, when, kind="MEETING_EXISTING")
        with at(2026, 12, 1, 9, 0):
            SourcingFollowUp.objects.create(
                prospect=prospect,
                due_at=ist(*when),
                assigned_employee=active["rm"],
                created_by=active["rm"].user,
                status="COMPLETED",
                outcome="Done",
                closed_at=ist(*when),
            )
    body = get(params=span).json()
    assert [len(_rows(get(t, span))) for t in ("calls/", "meetings/", "follow-ups/")] == [2, 2, 2]
    s = body["summary"]
    assert (s["calls"]["total"], s["meetings"]["completed"], s["follow_ups"]["due"]) == (2, 2, 2)
    for d in body["daily"]:
        assert (d["calls"], d["meetings"], d["follow_ups_due"]) == (1, 1, 1), d["date"]
    book = load_workbook(io.BytesIO(get("export/excel/", span).content))
    assert [book[n].max_row for n in ("Calls", "Meetings", "Follow-ups")] == [3, 3, 3]


def test_an_unconfigured_target_is_unavailable_never_zero(people, get):
    body = get().json()
    for part in ("calls", "meetings"):
        target = body["summary"][part]["target"]
        assert target["value"] is None and target["state"] != "CONFIGURED"
        assert body["daily"][0][f"{part}_target"]["value"] is None
    assert body["summary"]["calls"]["total"] == 0  # the actual is a real zero
    assert body["summary"]["responsibilities"] == {"completed": 0, "expected": None}


def test_a_month_without_a_target_makes_the_whole_range_unavailable(active, get):
    # November has no active plan (it starts on 1 December): no partial, lower-looking target
    body = get(params={"date_from": "2026-11-30", "date_to": "2026-12-02"}).json()
    assert body["summary"]["calls"]["target"]["value"] is None
    assert {d["date"]: d["calls_target"]["value"] for d in body["daily"]}["2026-12-02"] == 20.0


def test_responsibilities_are_the_scheduled_tasks_of_the_dates(active, get, monkeypatch):
    rows = [
        (date(2026, 12, 2), TaskStatus.COMPLETED),
        (date(2026, 12, 2), TaskStatus.PENDING),
        (date(2026, 12, 3), TaskStatus.COMPLETED),
    ]
    seen = {}

    class Fake:
        def filter(self, **kw):
            seen.update(kw)
            return self

        def exclude(self, **kw):
            seen["excluded"] = kw
            return self

        def values_list(self, *a):
            return rows

    monkeypatch.setattr(Task, "objects", Fake())
    data = activity.EmployeeActivity(
        active["rm"], date(2026, 12, 2), date(2026, 12, 3), ist(2026, 12, 4, 12, 0)
    )
    assert data._responsibilities == {date(2026, 12, 2): [1, 2], date(2026, 12, 3): [1, 1]}
    assert seen["source"] == TaskSource.SCHEDULED and seen["assigned_to"] == active["rm"]
    assert seen["excluded"] == {"status": TaskStatus.CANCELLED}


# --- pipeline and portfolio -------------------------------------------------------------------


def test_the_pipeline_shows_stage_last_contact_and_what_closed_in_the_range(active, get):
    lead = _lead(active, "9600000040")
    with at(2026, 12, 2, 10, 0):
        leads.log_call(
            actor=active["rm"].user,
            lead_id=lead.pk,
            outcome="NO_ANSWER",
            notes="Rang twice",
            next_followup_at=ist(2026, 12, 9, 10, 0),
        )
    client = _client(active, "9600000041", when=(2026, 12, 1, 9, 45))
    with at(2026, 12, 2, 9, 0):
        opp = crm.create_opportunity(
            actor=active["rm"].user,
            client_id=client.pk,
            product_category="SIP",
        )
    _activity(active, client, (2026, 12, 2, 9, 30), opportunity_id=opp.pk, outcome="Keen")
    prospect = _prospect(active)
    rows = {r["kind"]: r for r in _rows(get("pipeline/"))}
    assert set(rows) == {"LEAD", "CLIENT_OPPORTUNITY", "BUSINESS_LEAD"}
    row = rows["LEAD"]
    assert (row["ref"], row["result"]) == (lead.ref, "OPEN")
    assert (row["last_outcome"], row["last_note"]) == ("No answer", "Rang twice")
    assert row["next_followup_at"].startswith("2026-12-09T10:00")
    assert rows["CLIENT_OPPORTUNITY"]["last_outcome"] == "Keen"
    assert rows["BUSINESS_LEAD"]["ref"] == prospect.lead_no
    # the lead converted on 1 December appears only when that day is in the range
    params = {"date_from": "2026-12-01", "date_to": "2026-12-02"}
    results = [r["result"] for r in _rows(get("pipeline/", params))]
    assert results == ["OPEN", "OPEN", "OPEN", "CONVERTED"]
    counts = get(params=params).json()["summary"]["pipeline"]
    assert counts == {"open": 3, "converted": 1, "closed": 0}
    Opportunity.objects.filter(pk=opp.pk).update(stage="WON", closed_at=ist(2026, 12, 2, 18, 0))
    assert get().json()["summary"]["pipeline"] == {"open": 2, "converted": 1, "closed": 0}


def test_the_client_list_is_the_selected_employees_and_holds_no_private_field(
    active, get, make_user
):
    mine = _client(active, "9600000050")
    rm2 = EmployeeFactory(user=make_user(roles.RELATIONSHIP_MANAGER, email="rm2@example.com"))
    (row,) = _rows(get("clients/"))
    assert (row["client_code"], row["review_state"]) == (mine.client_code, "not_due")
    assert row["review_due_on"] == "2027-03-01"
    assert not {"pan", "mobile", "email", "source"} & set(row)
    assert _rows(get("clients/", emp=rm2)) == []
    assert get().json()["summary"]["portfolio"]["clients"] == 1
    assert get(emp=rm2).json()["summary"]["portfolio"]["clients"] == 0


def test_only_approved_reviews_are_completed(active, get):
    client = _client(active, "9600000051")
    user = active["rm"].user
    for day, status in ((2, ReviewStatus.APPROVED), (3, ReviewStatus.REJECTED)):
        PortfolioReview.objects.create(
            client=client,
            review_date=date(2026, 12, day),
            status=status,
            created_by=user,
            submitted_by=user,
            submitted_at=ist(2026, 12, day, 10, 0),
            decided_by=active["boss"],
            decided_at=ist(2026, 12, day, 11, 0),
            decision_remarks="Checked",
        )
    params = {"date_from": "2026-12-02", "date_to": "2026-12-03"}
    rows = _rows(get("reviews/", params))
    assert {(r["status"], r["completed"]) for r in rows} == {
        ("APPROVED", True),
        ("REJECTED", False),
    }
    body = get(params=params).json()
    folio = body["summary"]["portfolio"]
    assert (folio["reviews"], folio["reviews_completed"]) == (2, 1)
    assert {d["date"]: d["reviews_completed"] for d in body["daily"]} == {
        "2026-12-02": 1,
        "2026-12-03": 0,
    }
    assert len(_rows(get("reviews/"))) == 1


def test_the_tab_figures_cover_every_row(active, get):
    lead, client = _lead(active, "9600000055"), _client(active, "9600000056")
    _call(active, lead, (2026, 12, 2, 10, 0))
    _call(active, lead, (2026, 12, 2, 10, 5), followup=(2026, 12, 3, 10, 0))
    _activity(active, client, (2026, 12, 2, 11, 0), outcome="Spoke at length")
    _activity(active, client, (2026, 12, 2, 12, 0), kind="MEETING_EXISTING")
    with at(2026, 12, 1, 10, 0):
        schedule.book_appointment(
            actor=active["rm"].user,
            starts_at=ist(2026, 12, 2, 16, 0),
            ends_at=ist(2026, 12, 2, 17, 0),
            purpose="Planned",
            mode="VIDEO",
            client=client.pk,
        )
    body = get("", {**DAY, "page_size": 1}).json()["insights"]
    assert body["calls"] == {
        "people": 2,
        "with_follow_up": 1,
        "by_outcome": [{"code": "NO_ANSWER", "label": "No answer", "count": 2}],
    }
    assert body["meetings"] == {
        "people": 1,
        "held": 1,
        "scheduled": 1,
        "not_held": 0,
        "cancelled": 0,
    }
    assert (body["pipeline"]["overdue"], body["pipeline"]["no_follow_up"]) == (1, 0)
    assert sum(s["count"] for s in body["pipeline"]["by_stage"]) == 1
    assert body["portfolio"] == {"overdue": 0, "due": 0, "in_progress": 0, "submitted": 0}
    typed, coded, _ = _rows(get("calls/"))
    assert (typed["outcome_code"], coded["outcome_code"]) == ("", "NO_ANSWER")


# --- overview, pagination and export ------------------------------------------------------------


def test_the_overview_lists_every_rm_with_the_same_figures(active, get, client_for, admin):
    lead = _lead(active, "9600000060")
    _call(active, lead, (2026, 12, 2, 10, 0))
    EmployeeFactory(full_name="No login")
    with at(*NOW):
        body = client_for(admin).get(BASE, DAY).json()
        dept = client_for(admin).get(BASE, {**DAY, "department": 999999}).json()
        one = client_for(admin).get(BASE, {**DAY, "employee": active["rm"].pk}).json()
    assert [r["employee"]["full_name"] for r in body["employees"]] == ["Ravi RM"]
    assert body["employees"][0]["summary"] == get().json()["summary"]
    assert dept["employees"] == [] and len(one["employees"]) == 1


def test_the_lists_are_paginated(active, get):
    lead = _lead(active, "9600000061")
    for minute in range(3):
        _call(active, lead, (2026, 12, 2, 10, minute))
    body = get("calls/", {**DAY, "page_size": 2}).json()
    assert body["count"] == 3 and len(body["results"]) == 2
    assert len(_rows(get("calls/", {**DAY, "page_size": 2, "page": 2}))) == 1


def test_the_excel_export_follows_the_screens_filters(active, get):
    lead, client = _lead(active, "9600000062"), _client(active, "9600000063")
    _call(active, lead, (2026, 12, 2, 10, 0), followup=(2026, 12, 3, 10, 0))
    _call(active, lead, (2026, 12, 3, 10, 0))  # outside the chosen day
    _activity(active, client, (2026, 12, 2, 11, 0), notes="=1+1")

    def book(**extra):
        r = get("export/excel/", {**DAY, **extra})
        assert r.status_code == 200
        assert "employee-activity-" in r["Content-Disposition"]
        return load_workbook(io.BytesIO(r.content))

    full = book()
    assert full.sheetnames == [
        "Summary",
        "Daily",
        "Calls",
        "Meetings",
        "Follow-ups",
        "Pipeline",
        "Clients (now)",
        "Portfolio Reviews",
    ]
    calls = list(full["Calls"].values)
    assert len(calls) == 3 and calls[1][7] == "'=1+1"  # never a formula
    assert calls[2][0].hour == 10  # naive IST
    summary = dict(row[:2] for row in full["Summary"].values)
    assert summary["Calls completed"] == 2 and summary["Calls target"] == 20
    assert summary["Responsibilities expected"] == "-"
    leads_only = list(book(party="LEAD")["Calls"].values)
    assert [r[3] for r in leads_only[1:]] == ["LEAD"]
    assert get("export/excel/", {**DAY, "party": "X"}).status_code == 400


def test_an_unavailable_target_is_a_dash_in_the_export(people, get):
    book = load_workbook(io.BytesIO(get("export/excel/").content))
    summary = dict(row[:2] for row in book["Summary"].values)
    assert summary["Calls target"] == "-" and summary["Meetings target"] == "-"
    assert summary["Calls completed"] == 0
