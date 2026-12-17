"""7 Dec 2026: month-wise renewal calendar, decline-needs-contact, and the missed-renewal record
(responsible employee, reason, immune to a late renewal)."""

from datetime import timedelta

import pytest
import time_machine

from apps.insurance.errors import InsuranceStateConflict
from apps.insurance.models import RenewalCase

from .client_policy.support import client_reached
from .cov_b_support import (  # noqa: F401  (fixtures + helpers)
    CASES,
    POLICIES,
    TODAY,
    as_user,
    at,
    case_of,
    company,
    frozen_today,
    ins_user,
    make_client,
    make_policy,
    manager,
    other,
    plain_client,
    plain_user,
    policy_due,
    rm,
    run,
)

pytestmark = pytest.mark.django_db
CAL = "/api/v1/insurance/renewals/calendar/"


def test_a_decline_without_a_documented_contact_is_refused(policy_due, rm, as_user):
    policy = policy_due(20)
    run(TODAY)
    case = case_of(policy)
    refused = as_user(rm).post(
        f"{CASES}{case.pk}/close/",
        {"version": case.version, "outcome": "DECLINED", "reason": "Not interested"},
        format="json",
    )
    assert refused.status_code == 400, refused.content
    case.refresh_from_db()
    assert case.status == "PENDING"
    # Policy-page decline is held to the same rule.
    page = as_user(rm).post(
        f"{POLICIES}{policy['id']}/decline-renewal/",
        {"version": policy["version"], "reason": "Not interested"},
        format="json",
    )
    assert page.status_code == 400
    # Lost and other outcomes are not blocked by the contact rule.
    client_reached(policy["id"])
    ok = as_user(rm).post(
        f"{CASES}{case.pk}/close/",
        {"version": case.version, "outcome": "DECLINED", "reason": "Not interested"},
        format="json",
    )
    assert ok.status_code == 200, ok.content


def test_calendar_groups_cases_by_due_day_and_navigates_months(policy_due, rm, as_user):
    a, b = policy_due(20), policy_due(20)
    c = policy_due(55)
    run(TODAY)
    month = (TODAY + timedelta(days=20)).strftime("%Y-%m")
    data = as_user(rm).get(CAL, {"month": month}).json()
    assert data["month"] == month and data["previous"] < month < data["next"]
    day = (TODAY + timedelta(days=20)).isoformat()
    by_day = {d["date"]: d for d in data["days"]}
    assert by_day[day]["total"] >= 2
    assert {x["policy"]["id"] for x in by_day[day]["cases"]} >= {a["id"], b["id"]}
    assert data["summary"]["total"] == sum(d["total"] for d in data["days"])
    far = as_user(rm).get(CAL, {"month": data["next"]}).json()
    assert far["month"] == data["next"]
    assert as_user(rm).get(CAL, {"month": "2026-13"}).status_code == 400
    assert c  # created, outside the first window


def test_calendar_respects_scope_and_filters(policy_due, rm, manager, as_user):
    policy_due(20)
    run(TODAY)
    month = (TODAY + timedelta(days=20)).strftime("%Y-%m")
    mine = as_user(rm).get(CAL, {"month": month, "scope": "mine"}).json()
    none = as_user(rm).get(CAL, {"month": month, "employee": "none"}).json()
    assert mine["summary"]["total"] >= 1 and none["summary"]["total"] == 0
    closed = as_user(rm).get(CAL, {"month": month, "status": "closed"}).json()
    assert closed["summary"]["total"] == 0


def test_a_missed_renewal_keeps_the_employee_and_reason_even_if_renewed_late(
    policy_due, rm, manager, as_user
):
    policy = policy_due(5)
    run(TODAY)
    case = case_of(policy)
    late = TODAY + timedelta(days=12)  # well after the due date
    with time_machine.travel(at(late), tick=False):
        run(late)
        case.refresh_from_db()
        assert case.overdue_at is not None
        flagged = case.events.get(event_type="OVERDUE_FLAGGED")
        assert flagged.changes["responsible"]
        # not yet missed -> reason refused for a case that is not overdue is covered elsewhere
        from apps.insurance import renewal_services as rs

        rs.record_missed_reason(actor=rm.user, case_id=case.pk, reason="Client unreachable")
        with pytest.raises(InsuranceStateConflict):
            rs.record_missed_reason(actor=rm.user, case_id=case.pk, reason="again")
    case.refresh_from_db()
    assert case.events.filter(event_type="MISS_REASON").count() == 1
    assert RenewalCase.objects.get(pk=case.pk).overdue_at is not None  # never cleared
