"""RM KRA metrics deep audit (24 Oct 2026): regression tests for the confirmed defects, the
reproduced local observations (R05, R10), the response-attribution write path, and the
consistency between the RM daily tracker and the KRA month calculation.

Confirmed defects fixed here (each test failed before the fix):
- R14 counted the same client-category pair twice when the client booked the new category twice
  in the month (SELECT DISTINCT also covered the model's default ordering columns);
- the daily tracker attached a plan line's target to a system metric even when the line is not
  measured by a system metric (KRA reads a METRIC component only).
Pinned behaviour: R05 can exceed 100 % (closures / meetings, D-08; since 26 Oct a closure is a
verified client-category booking, M-11, see test_r05_verified_closures.py); R10 judges a lead
converted before its deadline without a logged call as MISSED (only reassignment ends an
assignment)."""
# ruff: noqa: F401, F811  (the shared `people` fixture is imported, then requested by name)

from datetime import date, datetime
from fractions import Fraction

import pytest

from apps.clients import conversion
from apps.core.timeutils import IST
from apps.crm import daily, dashboards
from apps.crm import services as crm
from apps.leads import services as leads
from apps.leads.errors import LeadNotFound
from apps.leads.models import LeadCall
from apps.performance import metrics
from apps.verification.tests.support import complete_kyc, verifier_for

from .test_rm_metrics import (
    _call,
    _client,
    _lead,
    _measure,
    _verified_txn,
    _verifiers,
    at,
    people,
)

pytestmark = pytest.mark.django_db


def _pair(value):
    return value.detail["numerator"], value.detail["denominator"]


# --- R14: confirmed defect -----------------------------------------------------------------------


def test_r14_two_bookings_of_one_new_category_are_one_cross_sell(people):
    client = _client(people, "9800000001", when=(2026, 9, 1, 10, 0))
    _verified_txn(people, client, "PMS", "2500000", date(2026, 11, 4), ref="PMS-A")
    _verified_txn(people, client, "PMS", "2600000", date(2026, 11, 9), ref="PMS-B")
    value = _measure(people, "RM_R14")
    assert value.actual == Fraction(1)  # was 2 before the fix
    assert len(value.detail["client_category_pairs"]) == 1


def test_r14_counts_each_distinct_client_category_pair(people):
    one = _client(people, "9800000002", when=(2026, 9, 1, 10, 0))
    two = _client(people, "9800000003", when=(2026, 9, 1, 10, 5))
    _verified_txn(people, one, "PMS", "2500000", date(2026, 11, 4), ref="P1")
    _verified_txn(
        people, one, "HEALTH_INS", "15000", date(2026, 11, 5), frequency="ANNUAL", ref="H1"
    )
    _verified_txn(people, two, "PMS", "2500000", date(2026, 11, 6), ref="P2")
    value = _measure(people, "RM_R14")
    assert value.actual == Fraction(3)
    assert len({tuple(p) for p in value.detail["client_category_pairs"]}) == 3


# --- R01-R04: only currently VERIFIED business counts ---------------------------------------------


def test_r01_drops_a_booking_reversed_after_verification(people):
    client = _client(people, "9800000004")
    txn = _verified_txn(people, client, "SIP", "5000", date(2026, 11, 3), frequency="MONTHLY")
    assert _measure(people, "RM_R01").actual == Fraction(5000)
    with at(2026, 11, 10, 10, 0):
        verifier = verifier_for(txn, _verifiers(people))
        crm.reverse_transaction(
            actor=verifier, txn_id=txn.pk, version=txn.version, reason="Bounced"
        )
    value = _measure(people, "RM_R01")
    assert value.actual == Fraction(0) and value.detail["transactions"] == 0


# --- R10: local observation reproduced; attribution write path -----------------------------------


def test_r10_reproduces_the_local_october_observation(people):
    """The four assignments reported from the local database (times converted UTC -> IST):
    three misses and one on-time response = 1 / 4 = 25 %."""
    a1 = _lead(people, "9800000011", when=(2026, 10, 15, 10, 42))  # no call
    a2 = _lead(people, "9800000012", when=(2026, 10, 15, 10, 50))  # called 19 Oct 20:58
    a3 = _lead(people, "9800000013", when=(2026, 10, 15, 11, 24))  # called 16:31 same day
    _call(people, a3, (2026, 10, 15, 16, 31))
    _call(people, a2, (2026, 10, 19, 20, 58))
    a4 = _lead(people, "9800000014", when=(2026, 10, 19, 21, 1))  # after hours
    _call(people, a4, (2026, 10, 19, 21, 5))  # before 20 Oct 11:30
    value = _measure(people, "RM_R10", month=10, now=(2026, 10, 24, 18, 0))
    assert _pair(value) == (1, 4) and value.actual == Fraction(25)
    assert value.detail["pending"] == 0 and value.detail["released"] == 0
    assert a1.pk  # (no call for the first lead)
    from apps.leads.models import LeadAssignment
    from apps.performance.metrics.rm import r10_outcome

    fourth = LeadAssignment.objects.get(lead=a4)
    outcome, deadline = r10_outcome(fourth, 7200, datetime(2026, 10, 24, 18, 0, tzinfo=IST))
    assert outcome == "ON_TIME" and deadline == datetime(2026, 10, 20, 11, 30, tzinfo=IST)


def test_r10_a_call_can_only_be_logged_by_the_current_rm_under_their_own_assignment(
    people, make_user
):
    from apps.accounts import roles
    from apps.org.tests.factories import EmployeeFactory

    rm2 = EmployeeFactory(user=make_user(roles.RELATIONSHIP_MANAGER, email="rm2-d@example.com"))
    lead = _lead(people, "9800000021", when=(2026, 11, 2, 10, 0))
    with pytest.raises(LeadNotFound), at(2026, 11, 2, 10, 30):
        leads.log_call(actor=rm2.user, lead_id=lead.pk, outcome="NO_ANSWER")
    with at(2026, 11, 2, 10, 45):
        lead.refresh_from_db()
        leads.assign_lead(
            actor=people["dm"],
            lead_id=lead.pk,
            rm_id=rm2.pk,
            version=lead.version,
            reason="Workload",
        )
    with at(2026, 11, 2, 11, 0):
        call = leads.log_call(actor=rm2.user, lead_id=lead.pk, outcome="NO_ANSWER")
    # The server attaches the call to the caller's own, current assignment - there is no input
    # for the assignment, the lead's RM or the logger.
    assert call.assignment.rm_id == rm2.pk and call.logged_by_id == rm2.user_id
    assert LeadCall.objects.filter(assignment__rm=people["rm"]).count() == 0
    first_rm = _measure(people, "RM_R10")
    assert first_rm.detail["released"] == 1 and first_rm.na_reason == "NO_ASSIGNMENTS"


def test_r10_a_lead_converted_before_its_deadline_without_a_call_is_a_miss(people):
    """Pinned current behaviour (business decision D-R10 in the audit): conversion does not end
    the assignment, and no call can be logged on a converted lead."""
    lead = _lead(people, "9800000031", source="REFERRAL", when=(2026, 11, 2, 10, 0))
    with at(2026, 11, 2, 10, 30):
        lead.refresh_from_db()
        conversion.convert(
            actor=people["rm"].user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": "C", "mobile": "9800000031"},
        )
    value = _measure(people, "RM_R10")
    assert _pair(value) == (0, 1) and value.detail["released"] == 0


# --- R05: local observation reproduced (documented formula, no cap) ------------------------------


def test_r05_closures_divided_by_counted_meetings_can_exceed_100(people):
    client = _client(people, "9800000041", when=(2026, 10, 1, 10, 0))
    with at(2026, 10, 19, 12, 0):
        crm.log_activity(
            actor=people["rm"].user,
            client_id=client.pk,
            kind="MEETING_EXISTING",
            mode="IN_PERSON",
            purpose="Review",
            outcome="OK",
        )
    # 26 Oct (M-11, user-selected): closures are verified client-category bookings, so the two
    # closures are two categories booked and verified for the client (not two WON opportunities).
    _verified_txn(people, client, "SIP", "5000", date(2026, 10, 20), frequency="MONTHLY")
    _verified_txn(people, client, "LIFE_INS", "20000", date(2026, 10, 24), frequency="ANNUAL")
    value = _measure(people, "RM_R05", month=10, now=(2026, 10, 24, 18, 0))
    assert _pair(value) == (2, 1) and value.actual == Fraction(200)  # not capped, not invented


def test_r05_zero_meetings_scores_zero_even_with_closures(people):
    client = _client(people, "9800000042", when=(2026, 10, 1, 10, 0))
    _verified_txn(people, client, "SIP", "5000", date(2026, 11, 5), frequency="MONTHLY")
    value = _measure(people, "RM_R05")
    assert value.detail["numerator"] == 1  # a verified closure exists (26 Oct definition)
    assert value.actual == Fraction(0) and value.detail["zero_when_empty"] is True


# --- corrections are never counted twice ----------------------------------------------------------


def test_r11_a_meeting_corrected_into_a_call_no_longer_counts(people):
    client = _client(people, "9800000051")
    with at(2026, 11, 9, 11, 0):
        meeting = crm.log_activity(
            actor=people["rm"].user,
            client_id=client.pk,
            kind="MEETING_EXISTING",
            mode="IN_PERSON",
            purpose="Review",
            outcome="OK",
        )
    assert _measure(people, "RM_R11").actual == Fraction(1)
    with at(2026, 11, 9, 12, 0):
        crm.log_activity(
            actor=people["rm"].user,
            client_id=client.pk,
            kind="PHONE_CALL",
            corrects_id=meeting.pk,
            occurred_at=datetime(2026, 11, 9, 11, 0, tzinfo=IST),
        )
    assert _measure(people, "RM_R11").actual == Fraction(0)
    r08 = _measure(people, "RM_R08")
    assert r08.detail["client_calls"] == 1  # the correction is one call, the original is gone


# --- the daily tracker and the KRA month read the same numbers ------------------------------------


def test_tracker_month_to_date_on_the_last_day_equals_the_kra_month(people):
    lead = _lead(people, "9800000061", when=(2026, 11, 2, 9, 0))
    _call(people, lead, (2026, 11, 3, 10, 0))
    client = _client(people, "9800000062")
    _verified_txn(people, client, "SIP", "5000", date(2026, 11, 3), frequency="MONTHLY")
    with at(2026, 11, 9, 11, 0):
        crm.log_activity(
            actor=people["rm"].user,
            client_id=client.pk,
            kind="MEETING_EXISTING",
            mode="VIDEO",
            purpose="Review",
            outcome="OK",
        )
    now = datetime(2026, 12, 2, 9, 0, tzinfo=IST)
    with at(2026, 12, 2, 9, 0):
        kra = {
            code: metrics.compute(code, dashboards.month_context(people["rm"], 2026, 11, now=now))
            for code in [f"RM_R{n:02d}" for n in range(1, 17)]
        }
        body = daily.rm_day_summary(people["rm"], date(2026, 11, 30), now=now)
    for row in body["metrics"]:
        expected = kra[row["code"]]
        assert row["month_to_date"]["actual"] == daily._num(expected.actual), row["code"]
        assert row["month_to_date"]["na_reason"] == expected.na_reason, row["code"]


def test_a_line_not_measured_by_a_system_metric_shows_no_tracker_target(make_user):
    from apps.accounts import roles
    from apps.org.models import Department
    from apps.org.tests.factories import EmployeeFactory
    from apps.performance import config_services as svc
    from apps.performance import target_resolution
    from apps.performance.models import KPIWeight

    from .test_rm_plan_end_to_end import _activate_rm_plan
    from .test_rm_plan_end_to_end import at as e2e_at

    team = {
        "rm": EmployeeFactory(
            user=make_user(roles.RELATIONSHIP_MANAGER, email="rm-x@example.com"),
            department=Department.objects.get(code="RM"),
        ),
        "boss": make_user(roles.ADMIN, roles.BOSS, email="boss-x@example.com"),
        "hr": make_user(roles.HR, email="hr-x@example.com"),
    }
    line = KPIWeight.objects.get(weight_version__configuration="RM_KRA", kpi__code="RM_R16")
    with e2e_at(2026, 10, 18, 12, 0):  # R16 measured by MIS-entered actuals instead
        svc.delete_component(actor=team["boss"], component=line.components.get())
        svc.create_component(
            actor=team["boss"],
            line=line,
            source_type="MANUAL_ACTUAL",
            label="MIS audit of client records",
        )
    _activate_rm_plan(team)
    targets = target_resolution.resolve_targets(team["rm"], date(2026, 12, 2))
    assert targets.plan_state == "ACTIVE"
    assert targets.for_metric("RM_R16").state == "NOT_IN_PLAN"  # was CONFIGURED (95 %)
    assert targets.for_metric("RM_R15").state == "CONFIGURED"
