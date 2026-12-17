"""Insurance I04 (Dec 2026): first contact within 2 working hours of ASSIGNMENT, all sources."""

from datetime import datetime, timedelta

import pytest
from django.utils import timezone

from apps.core.timeutils import IST
from apps.performance import metrics
from apps.sourcing.models import SourcingAssignment

from .test_workflow import SUBMIT, _insurance_started, act, people, ws  # noqa: F401

pytestmark = pytest.mark.django_db


def _ctx(employee, cutoff):
    today = timezone.now().astimezone(IST).date()
    first = today.replace(day=1)
    nxt = (first + timedelta(days=32)).replace(day=1)
    start = datetime(first.year, first.month, 1, tzinfo=IST)
    end = datetime(nxt.year, nxt.month, 1, tzinfo=IST)
    return metrics.MetricContext(
        employee=employee,
        period_start=first,
        period_end=nxt - timedelta(days=1),
        start=start,
        end=end,
        cutoff=cutoff,
        now=cutoff,
    )


def _proc(pid):
    return (
        SourcingAssignment.objects.filter(prospect_id=pid, kind="PROCESSING").latest("id").employee
    )


def _far():
    """A cutoff well past any 2-working-hour window, still inside the month where possible."""
    return timezone.now() + timedelta(days=9)


def test_no_assigned_insurance_lead_is_not_applicable_never_zero(
    client_for, member, people, ins_type
):
    pid, api, mgr, _ = _insurance_started(client_for, member, people, ins_type)
    other = member("INS", name="Nobody Assigned").employee
    v = metrics.compute("INS_I04", _ctx(other, _far()))
    assert v.actual is None and v.na_reason == "ZERO_DENOMINATOR" and not v.applicable


def test_clock_starts_at_assignment_and_a_logged_call_within_the_window_is_on_time(
    client_for, member, people, ins_type
):
    pid, api, mgr, _ = _insurance_started(client_for, member, people, ins_type)
    emp = _proc(pid)
    now = timezone.now()
    # assigned, not yet contacted, window still open at the cutoff -> pending: not counted, not
    # failed
    v = metrics.compute("INS_I04", _ctx(emp, now))
    assert v.actual is None and v.detail["pending"] == 1 and v.detail["eligible"] == 0
    r = api.post(
        f"{SUBMIT}{pid}/contacts/",
        {
            "contacted_at": now - timedelta(minutes=1),
            "mode": "CALL",
            "outcome": "CONNECTED",
            "notes": "Spoke",
        },
        format="json",
    )
    assert r.status_code in (200, 201), r.content
    v = metrics.compute("INS_I04", _ctx(emp, _far()))
    assert (
        v.actual == 100
        and v.detail["contacted_in_time"] == 1
        and v.detail["leads"][0]["outcome"] == "IN_TIME"
    )


def test_uncontacted_lead_after_the_window_stays_in_the_denominator_as_late(
    client_for, member, people, ins_type
):
    pid, api, mgr, _ = _insurance_started(client_for, member, people, ins_type)
    v = metrics.compute("INS_I04", _ctx(_proc(pid), _far()))
    assert (
        v.actual == 0
        and v.detail["late"] == 1
        and v.detail["leads"][0]["outcome"] == "LATE_NOT_CONTACTED"
    )


def test_a_status_change_or_meeting_log_is_not_a_communication(
    client_for, member, people, ins_type
):
    pid, api, mgr, _ = _insurance_started(client_for, member, people, ins_type)
    api.post(
        f"{SUBMIT}{pid}/contacts/",
        {
            "contacted_at": timezone.now() - timedelta(minutes=1),
            "mode": "OTHER",
            "outcome": "CONNECTED",
            "notes": "internal note",
        },
        format="json",
    )
    v = metrics.compute("INS_I04", _ctx(_proc(pid), _far()))
    assert v.actual == 0 and v.detail["leads"][0]["first_contact_at"] is None


def test_not_interested_before_the_window_elapsed_is_excluded_not_failed(
    client_for, member, people, ins_type
):
    pid, api, mgr, _ = _insurance_started(client_for, member, people, ins_type)
    act(api, pid, "not-interested", {"reason": "Not looking now"})
    emp = _proc(pid)
    v = metrics.compute("INS_I04", _ctx(emp, timezone.now()))
    assert v.actual is None and v.detail["excluded"] == 1  # N/A, not zero and not a failure


def test_each_employee_is_measured_only_on_leads_assigned_to_them(
    client_for, member, people, ins_type
):
    pid, api, mgr, manager = _insurance_started(client_for, member, people, ins_type)
    stranger = member("INS", name="Other Processor").employee
    assert metrics.compute("INS_I04", _ctx(stranger, _far())).actual is None
    assert metrics.compute("INS_I04", _ctx(_proc(pid), _far())).detail["assigned"] == 1
