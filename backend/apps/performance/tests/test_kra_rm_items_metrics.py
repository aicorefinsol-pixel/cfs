"""Coordinated KRA / RM metrics implementation (23 Oct 2026): metric-level behaviour of items
A (R06 opportunity link), B (R10 per-assignment SLA), C (R16 configuration), H (R14 reversals),
I (voided duplicate calls never count), J (event vs server time) and K (future month).

November 2026 on the company calendar: Sundays off, 1st and 3rd Saturdays working, working
window 09:30-18:30. Mon 2 Nov is a working day; Sat 14 Nov (2nd Saturday) and Sun 15 Nov are
off; Mon 30 Nov is the month's last working day."""
# ruff: noqa: F811  (the shared `people` fixture is imported, then requested by name)

from datetime import date
from fractions import Fraction

import pytest

from apps.accounts import roles
from apps.calendars import services as calendar
from apps.core.errors import FieldValidationError
from apps.crm import dashboards
from apps.crm import services as crm
from apps.crm.models import Opportunity
from apps.leads import services as leads
from apps.org.tests.factories import EmployeeFactory
from apps.performance import metrics
from apps.performance.metrics import rm as rm_metrics
from apps.verification.tests.support import complete_kyc, verifier_for

from .test_rm_metrics import (
    _call,
    _client,
    _lead,
    _measure,
    _verified_txn,
    _verifiers,
    at,
    ist,
    people,  # noqa: F401  (shared fixture)
)

pytestmark = pytest.mark.django_db


def _rm2(make_user):
    return EmployeeFactory(
        user=make_user(roles.RELATIONSHIP_MANAGER, email="rm2@example.com"), full_name="Second RM"
    )


def _reassign(people, lead, rm, when):
    with at(*when):
        lead.refresh_from_db()
        return leads.assign_lead(
            actor=people["dm"],
            lead_id=lead.pk,
            rm_id=rm.pk,
            version=lead.version,
            reason="Workload",
        )


def _measure_for(employee, code, year=2026, month=11, now=(2026, 12, 1, 9, 0)):
    with at(*now):
        return metrics.compute(code, dashboards.month_context(employee, year, month))


def _pair(value):
    return value.detail["numerator"], value.detail["denominator"]


# --- B: R10 per-assignment SLA ----------------------------------------------------------------


def test_r10_reassignment_before_the_deadline_is_not_a_miss_for_the_first_rm(people, make_user):
    rm2 = _rm2(make_user)
    lead = _lead(people, "9400000001", when=(2026, 11, 2, 10, 0))  # deadline 12:00
    _reassign(people, lead, rm2, (2026, 11, 2, 10, 30))
    with at(2026, 11, 2, 10, 45):  # only B calls
        leads.log_call(actor=rm2.user, lead_id=lead.pk, outcome="NO_ANSWER")
    a = _measure(people, "RM_R10")
    b = _measure_for(rm2, "RM_R10")
    assert a.actual is None and a.na_reason == "NO_ASSIGNMENTS"  # RELEASED: not counted
    assert a.detail["released"] == 1 and len(a.detail["released_assignment_ids"]) == 1
    assert _pair(b) == (1, 1)  # B's own assignment
    # The other RM's call never satisfies the first RM's assignment.
    assert a.detail["on_time_assignment_ids"] == []


def test_r10_a_miss_already_due_before_the_reassignment_is_kept(people, make_user):
    rm2 = _rm2(make_user)
    lead = _lead(people, "9400000002", when=(2026, 11, 2, 10, 0))  # deadline 12:00
    _reassign(people, lead, rm2, (2026, 11, 2, 15, 0))  # after the deadline
    a = _measure(people, "RM_R10")
    assert _pair(a) == (0, 1) and len(a.detail["missed_assignment_ids"]) == 1


def test_r10_a_b_a_judges_every_assignment_separately(people, make_user):
    rm2 = _rm2(make_user)
    lead = _lead(people, "9400000003", when=(2026, 11, 2, 10, 0))
    _call(people, lead, (2026, 11, 2, 10, 15))  # A1 on time
    _reassign(people, lead, rm2, (2026, 11, 3, 10, 0))  # B: no call, > 2 h
    _reassign(people, lead, people["rm"], (2026, 11, 4, 10, 0))  # A2
    _call(people, lead, (2026, 11, 4, 14, 0))  # 4 h later: late
    assert _pair(_measure(people, "RM_R10")) == (1, 2)
    assert _pair(_measure_for(rm2, "RM_R10")) == (0, 1)


def test_r10_uses_the_server_logging_time_not_the_stated_call_time(people):
    lead = _lead(people, "9400000004", when=(2026, 11, 2, 10, 0))  # deadline 12:00
    with at(2026, 11, 2, 13, 0):  # logged late ...
        leads.log_call(
            actor=people["rm"].user,
            lead_id=lead.pk,
            outcome="NO_ANSWER",
            called_at=ist(2026, 11, 2, 11, 0),
        )  # ... says 11:00
    assert _pair(_measure(people, "RM_R10")) == (0, 1)


def test_r10_month_end_assignment_is_pending_then_judged_in_its_own_month(people):
    lead = _lead(people, "9400000005", when=(2026, 11, 30, 17, 30))  # deadline Tue 1 Dec 10:30
    pending = _measure(people, "RM_R10", now=(2026, 11, 30, 18, 0))
    assert pending.actual is None and pending.detail["pending"] == 1
    assert pending.detail["pending_assignment_ids"]
    # After the deadline (and with no call) it is a miss of NOVEMBER, never of December.
    judged = _measure(people, "RM_R10", now=(2026, 12, 2, 9, 0))
    assert _pair(judged) == (0, 1) and judged.detail["pending"] == 0
    december = _measure(people, "RM_R10", month=12, now=(2027, 1, 2, 9, 0))
    assert december.na_reason == "NO_ASSIGNMENTS"
    # A call on 1 Dec before 10:30 makes it on time - still counted in November.
    _call(people, lead, (2026, 12, 1, 10, 15))
    assert _pair(_measure(people, "RM_R10", now=(2026, 12, 2, 9, 0))) == (1, 1)


def test_r10_deadline_skips_weekends_and_holidays(people):
    with at(2026, 11, 1, 9, 0):
        calendar.add_day(
            actor=people["admin"], day=date(2026, 11, 16), kind="HOLIDAY", name="Test holiday"
        )
    lead = _lead(people, "9400000006", when=(2026, 11, 13, 17, 30))  # Fri, 1 h left
    # Sat 14 (2nd Saturday) and Sun 15 are off, Mon 16 is a holiday: deadline Tue 17 10:30.
    _call(people, lead, (2026, 11, 17, 10, 15))
    assert _pair(_measure(people, "RM_R10")) == (1, 1)


def test_r10_is_deterministic(people):
    lead = _lead(people, "9400000007", when=(2026, 11, 3, 10, 0))
    _call(people, lead, (2026, 11, 3, 11, 0))
    _lead(people, "9400000008", when=(2026, 11, 3, 10, 5))
    first, second = _measure(people, "RM_R10"), _measure(people, "RM_R10")
    assert first.actual == second.actual and first.detail == second.detail


# --- C: CLIENT_REQUIRED_FIELDS ------------------------------------------------------------------


def _complete_client(people):
    """R16 (29 Oct 2026): completed through the tracked services (field-presence history)."""
    from apps.verification.tests.support import complete_client_details

    client = _client(people, "9400000020")
    with at(2026, 11, 3, 10, 0):
        return complete_client_details(people["admin"], client)


@pytest.mark.parametrize(
    "value, fragment",
    [
        ("name", "list or tuple"),  # a string would be split into characters
        ({"name": 1}, "list or tuple"),
        ([], "at least one"),
        (["name", "mobil"], "unknown field"),  # typo
        (["name", 7], "unknown field"),
        (["name", "name"], "more than once"),
    ],
)
def test_r16_refuses_a_malformed_setting_instead_of_scoring_zero(people, settings, value, fragment):
    _complete_client(people)
    settings.CLIENT_REQUIRED_FIELDS = value
    result = _measure(people, "RM_R16")
    assert result.actual is None and result.na_reason == rm_metrics.CONFIG_INVALID
    assert fragment in result.detail["error"]
    from apps.performance.checks import check_client_required_fields

    errors = check_client_required_fields(None)
    assert [e.id for e in errors] == ["performance.E001"] and fragment in errors[0].msg


def test_r16_valid_and_default_settings_measure_normally(people, settings):
    client = _complete_client(people)
    settings.CLIENT_REQUIRED_FIELDS = ("name", "mobile")
    value = _measure(people, "RM_R16")
    assert value.actual == Fraction(100) and value.detail["complete_client_ids"] == [client.pk]
    del settings.CLIENT_REQUIRED_FIELDS
    assert _measure(people, "RM_R16").detail["required_fields"] == list(
        rm_metrics.CLIENT_REQUIRED_FIELDS_DEFAULT
    )
    from apps.performance.checks import check_client_required_fields

    assert check_client_required_fields(None) == []


# --- H: R14 reversals -------------------------------------------------------------------------


def test_r14_an_earlier_reversed_booking_is_still_booked_before(people):
    client = _client(people, "9400000030", when=(2026, 9, 1, 10, 0))
    old = _verified_txn(
        people, client, "HEALTH_INS", "12000", date(2026, 10, 6), frequency="ANNUAL"
    )
    with at(2026, 10, 20, 10, 0):
        verifier = verifier_for(old, _verifiers(people))
        crm.reverse_transaction(
            actor=verifier, txn_id=old.pk, version=old.version, reason="Cancelled in free-look"
        )
    _verified_txn(
        people, client, "HEALTH_INS", "15000", date(2026, 11, 7), frequency="ANNUAL", ref="HI-2"
    )
    value = _measure(people, "RM_R14")
    assert value.actual == Fraction(0) and value.detail["client_category_pairs"] == []


def test_r14_a_booking_reversed_later_loses_the_credit(people):
    client = _client(people, "9400000031", when=(2026, 9, 1, 10, 0))
    txn = _verified_txn(people, client, "PMS", "2500000", date(2026, 11, 4))
    assert _measure(people, "RM_R14").actual == Fraction(1)
    with at(2026, 11, 20, 10, 0):
        verifier = verifier_for(txn, _verifiers(people))
        crm.reverse_transaction(
            actor=verifier, txn_id=txn.pk, version=txn.version, reason="Bounced"
        )
    assert _measure(people, "RM_R14").actual == Fraction(0)


def test_r14_a_never_verified_earlier_transaction_is_not_a_booking(people):
    client = _client(people, "9400000032", when=(2026, 9, 1, 10, 0))
    with at(2026, 10, 6, 12, 0):  # submitted only, never verified
        complete_kyc(client)  # K2 (28 Oct 2026): business is submitted only after KYC
        crm.submit_transaction(
            actor=people["rm"].user,
            client_id=client.pk,
            product_category="PMS",
            transaction_date=date(2026, 10, 6),
            amount="2500000",
            external_ref="PMS-PENDING",
        )
    _verified_txn(people, client, "PMS", "2600000", date(2026, 11, 4), ref="PMS-2")
    value = _measure(people, "RM_R14")
    assert value.actual == Fraction(1)
    category = client.transactions.filter(external_ref="PMS-2").get().product_category_id
    assert value.detail["client_category_pairs"] == [[client.pk, category]]


# --- I: voided duplicate calls ----------------------------------------------------------------


def _void(people, lead, call, original, when=(2026, 11, 2, 12, 0)):
    with at(*when):
        return leads.void_duplicate_call(
            actor=people["rm"].user,
            lead_id=lead.pk,
            call_id=call.pk,
            duplicate_of_id=original.pk,
            reason="Logged the same call twice",
        )


def test_a_voided_duplicate_call_counts_for_no_metric(people):
    lead = _lead(people, "9400000040", when=(2026, 11, 2, 9, 0))
    first = _call(people, lead, (2026, 11, 2, 10, 0))
    dup = _call(people, lead, (2026, 11, 2, 10, 1))
    assert _measure(people, "RM_R08").detail["lead_calls"] == 2
    _void(people, lead, dup, first)
    assert _measure(people, "RM_R08").detail["lead_calls"] == 1
    r15 = _measure(people, "RM_R15")
    assert r15.detail["denominator"] == 1


def test_a_voided_first_call_no_longer_makes_r10_on_time(people):
    lead = _lead(people, "9400000041", when=(2026, 11, 2, 10, 0))  # deadline 12:00
    first = _call(people, lead, (2026, 11, 2, 10, 30))
    late = _call(people, lead, (2026, 11, 2, 15, 0))
    assert _pair(_measure(people, "RM_R10")) == (1, 1)
    # Voiding the EARLIER call is refused (the original must be earlier) ...
    with pytest.raises(FieldValidationError):
        _void(people, lead, first, late, when=(2026, 11, 2, 16, 0))
    # ... and voiding the later one leaves R10 on time.
    _void(people, lead, late, first, when=(2026, 11, 2, 16, 0))
    assert _pair(_measure(people, "RM_R10")) == (1, 1)


def test_a_voided_call_does_not_cover_an_r09_day(people):
    lead = _lead(people, "9400000042", when=(2026, 11, 2, 9, 0))  # Monday
    first = _call(people, lead, (2026, 11, 3, 10, 0))  # Tue covered
    dup = _call(people, lead, (2026, 11, 4, 10, 0))  # Wed covered ...
    before = _measure(people, "RM_R09", now=(2026, 11, 4, 23, 0))
    _void(people, lead, dup, first, when=(2026, 11, 4, 11, 0))  # ... until voided
    after = _measure(people, "RM_R09", now=(2026, 11, 4, 23, 0))
    assert before.detail["lead_days_due"] == after.detail["lead_days_due"] == 2
    assert before.actual == Fraction(100) and after.actual == Fraction(50)


# --- J: event time vs server time -------------------------------------------------------------


def test_r08_counts_by_server_time_and_r15_by_event_time(people):
    lead = _lead(people, "9400000050", when=(2026, 11, 30, 10, 0))
    with at(2026, 12, 1, 0, 30):  # logged after midnight for a call made on 30 Nov 23:00
        leads.log_call(
            actor=people["rm"].user,
            lead_id=lead.pk,
            outcome="NO_ANSWER",
            called_at=ist(2026, 11, 30, 23, 0),
        )
    nov_r08 = _measure(people, "RM_R08", now=(2026, 12, 2, 9, 0))
    dec_r08 = _measure(people, "RM_R08", month=12, now=(2027, 1, 2, 9, 0))
    assert nov_r08.detail["lead_calls"] == 0 and dec_r08.detail["lead_calls"] == 1
    nov_r15 = _measure(people, "RM_R15", now=(2026, 12, 2, 9, 0))
    assert _pair(nov_r15) == (0, 1)  # the event is in November; logged on another IST day


# --- A: R06 activity linked to an opportunity ---------------------------------------------------


def test_r06_only_the_linked_opportunity_is_refreshed(people, make_user):
    client = _client(people, "9400000060")
    with at(2026, 11, 2, 10, 0):
        sip = crm.create_opportunity(
            actor=people["rm"].user, client_id=client.pk, product_category="SIP"
        )
        pms = crm.create_opportunity(
            actor=people["rm"].user, client_id=client.pk, product_category="PMS"
        )
    with at(2026, 11, 20, 10, 0):  # client-level activity: refreshes nothing
        crm.log_activity(actor=people["rm"].user, client_id=client.pk, kind="PHONE_CALL")
    assert set(
        Opportunity.objects.filter(pk__in=[sip.pk, pms.pk]).values_list(
            "last_activity_at", flat=True
        )
    ) == {None}
    with at(2026, 11, 27, 10, 0):
        crm.log_activity(
            actor=people["rm"].user, client_id=client.pk, kind="PHONE_CALL", opportunity_id=sip.pk
        )
    sip.refresh_from_db()
    pms.refresh_from_db()
    assert sip.last_activity_at == ist(2026, 11, 27, 10, 0) and pms.last_activity_at is None
    value = _measure(people, "RM_R06")
    assert value.detail["stale_opportunity_ids"] == [pms.pk]


def test_an_activity_cannot_link_another_clients_opportunity(people):
    mine = _client(people, "9400000061")
    other = _client(people, "9400000062")
    with at(2026, 11, 2, 10, 0):
        theirs = crm.create_opportunity(
            actor=people["rm"].user, client_id=other.pk, product_category="SIP"
        )
        with pytest.raises(FieldValidationError) as exc:
            crm.log_activity(
                actor=people["rm"].user,
                client_id=mine.pk,
                kind="PHONE_CALL",
                opportunity_id=theirs.pk,
            )
    assert "opportunity" in exc.value.fields


def test_r06_stale_days_is_configurable(people, settings):
    client = _client(people, "9400000063")
    with at(2026, 11, 20, 10, 0):
        crm.create_opportunity(actor=people["rm"].user, client_id=client.pk, product_category="SIP")
    assert _measure(people, "RM_R06").actual == Fraction(100)  # 7 days: stale by 1 Dec
    settings.CRM_STALE_DAYS = 30
    value = _measure(people, "RM_R06")
    assert value.actual == Fraction(0) and value.detail["stale_days"] == 30


# --- K: future month (service level) ----------------------------------------------------------


def test_a_future_month_has_no_metrics_and_a_period_state(people):
    with at(2026, 11, 10, 10, 0):
        future = dashboards.rm_summary(people["rm"], 2026, 12)
        current = dashboards.rm_summary(people["rm"], 2026, 11)
        past = dashboards.rm_summary(people["rm"], 2026, 10)
    assert future["period_state"] == "FUTURE" and future["metrics"] == []
    assert current["period_state"] == "CURRENT" and len(current["metrics"]) == 16
    assert past["period_state"] == "CLOSED"


def test_r09_is_not_applicable_before_the_month_starts(people):
    value = _measure(people, "RM_R09", month=12, now=(2026, 11, 10, 10, 0))
    assert value.actual is None and value.na_reason == rm_metrics.PERIOD_NOT_STARTED
