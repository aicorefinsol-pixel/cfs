# ruff: noqa: F401, F811  (the shared `people` fixture is imported, then requested by name)
"""Batch 1 (26 Oct 2026): RM metrics measured as of their cutoff, and deterministic evidence.

- R06: the last follow-up is the latest linked activity logged BEFORE the cutoff (a later activity
  never refreshes a past month); a correction counts from the moment it was logged.
- R13 / R16: the clients audited are the ones the RM held, and that were active, at the cutoff
  (assignment and activation history), not the current owner or status.
- R16: field completeness is judged at the cutoff from the field-presence history (29 Oct
  2026; it replaced "values current at calculation").
- Evidence: count-only metrics now store sorted ids / keys (ids and dates only)."""

import json
from datetime import date, datetime
from fractions import Fraction

import pytest

from apps.accounts import roles
from apps.clients import conversion, portfolio
from apps.clients import services as client_services
from apps.clients.tests.workflow import recommend_and_decide, submit_unchanged
from apps.core.timeutils import IST
from apps.crm import daily, dashboards
from apps.crm import services as crm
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
    people,
)

pytestmark = pytest.mark.django_db

OCT_CLOSE = (2026, 11, 1, 9, 0)  # October measured just after its month end


def _second_rm(make_user, email="rm2@example.com"):
    return EmployeeFactory(
        user=make_user(roles.RELATIONSHIP_MANAGER, email=email), full_name="Second RM"
    )


def _measure_for(employee, code, month=10, now=(2026, 11, 6, 9, 0)):
    with at(*now):
        return metrics.compute(code, dashboards.month_context(employee, 2026, month))


def _opportunity(people, client, when=(2026, 10, 2, 10, 0)):
    with at(*when):
        return crm.create_opportunity(
            actor=people["rm"].user, client_id=client.pk, product_category="SIP"
        )


def _activity(people, client, when, opportunity=None, corrects=None, kind="PHONE_CALL"):
    with at(*when):
        return crm.log_activity(
            actor=people["rm"].user,
            client_id=client.pk,
            kind=kind,
            occurred_at=datetime(*when, tzinfo=IST) if corrects else None,
            opportunity_id=opportunity.pk if opportunity else None,
            corrects_id=corrects.pk if corrects else None,
        )


# --- R06 ------------------------------------------------------------------------------------------


def test_r06_an_activity_after_the_cutoff_does_not_refresh_a_past_month(people):
    """The defect: a linked follow-up logged on 3 Nov made October's stale opportunity fresh."""
    client = _client(people, "9830000001", when=(2026, 10, 1, 10, 0))
    opp = _opportunity(people, client)
    before = _measure(people, "RM_R06", month=10, now=OCT_CLOSE)
    _activity(people, client, (2026, 11, 3, 10, 0), opportunity=opp)
    after = _measure(people, "RM_R06", month=10, now=(2026, 11, 4, 9, 0))
    assert before.actual == after.actual == Fraction(100)
    assert after.detail["stale_opportunity_ids"] == [opp.pk]
    opp.refresh_from_db()
    assert opp.last_activity_at is not None  # still kept for display


def test_r06_an_activity_before_the_cutoff_refreshes(people):
    client = _client(people, "9830000002", when=(2026, 10, 1, 10, 0))
    opp = _opportunity(people, client)
    _activity(people, client, (2026, 10, 28, 10, 0), opportunity=opp)  # within 7 days of 1 Nov
    value = _measure(people, "RM_R06", month=10, now=(2026, 11, 4, 9, 0))
    assert value.actual == Fraction(0) and value.detail["stale_opportunity_ids"] == []


def test_r06_a_correction_logged_before_the_cutoff_supersedes_the_original(people):
    client = _client(people, "9830000003", when=(2026, 10, 1, 10, 0))
    opp = _opportunity(people, client)
    original = _activity(people, client, (2026, 10, 28, 10, 0), opportunity=opp)
    # Corrected on 29 Oct into a client-level activity (no longer linked to the opportunity).
    _activity(people, client, (2026, 10, 29, 10, 0), corrects=original)
    value = _measure(people, "RM_R06", month=10, now=(2026, 11, 4, 9, 0))
    assert value.actual == Fraction(100)  # only the 2 Oct opening remains: stale


def test_r06_a_correction_logged_after_the_cutoff_does_not_change_the_past(people):
    client = _client(people, "9830000004", when=(2026, 10, 1, 10, 0))
    opp = _opportunity(people, client)
    original = _activity(people, client, (2026, 10, 28, 10, 0), opportunity=opp)
    _activity(people, client, (2026, 11, 2, 10, 0), corrects=original)  # after 1 Nov
    value = _measure(people, "RM_R06", month=10, now=(2026, 11, 4, 9, 0))
    assert value.actual == Fraction(0)  # what was known at the cutoff: fresh


def test_r06_na_and_current_month_behaviour_are_unchanged(people):
    assert _measure(people, "RM_R06", month=10, now=OCT_CLOSE).na_reason == "NO_OPEN_OPPORTUNITIES"
    client = _client(people, "9830000005", when=(2026, 11, 2, 9, 30))
    opp = _opportunity(people, client, when=(2026, 11, 2, 10, 0))
    _activity(people, client, (2026, 11, 20, 10, 0), opportunity=opp)
    running = _measure(people, "RM_R06", month=11, now=(2026, 11, 25, 9, 0))
    assert running.actual == Fraction(0)  # the activity is before the running cutoff (now)


def test_r06_tracker_on_a_past_date_ignores_later_activity(people):
    client = _client(people, "9830000006", when=(2026, 10, 1, 10, 0))
    opp = _opportunity(people, client)
    _activity(people, client, (2026, 11, 3, 10, 0), opportunity=opp)
    now = datetime(2026, 11, 4, 9, 0, tzinfo=IST)
    with at(2026, 11, 4, 9, 0):
        body = daily.rm_day_summary(people["rm"], date(2026, 10, 30), now=now)
    row = next(r for r in body["metrics"] if r["code"] == "RM_R06")
    assert row["month_to_date"]["actual"] == daily._num(Fraction(100))


# --- R13 ------------------------------------------------------------------------------------------


def _due_in_october(people, phone):
    client = _client(people, phone, when=(2026, 7, 3, 10, 0))
    assert portfolio.review_due_date(client) == date(2026, 10, 3)
    return client


def test_r13_a_reassignment_after_the_cutoff_keeps_the_month_with_the_old_rm(people, make_user):
    other = _second_rm(make_user)
    client = _due_in_october(people, "9830000011")
    with at(2026, 11, 5, 10, 0):
        client_services.reassign(
            actor=people["admin"], client_id=client.pk, rm_id=other.pk, reason="Territory change"
        )
    mine = _measure_for(people["rm"], "RM_R13")
    theirs = _measure_for(other, "RM_R13")
    assert mine.actual == Fraction(0) and mine.detail["due_client_ids"] == [client.pk]
    assert theirs.na_reason == "NO_REVIEWS_DUE"
    assert mine.detail["attribution"] == rm_metrics.ATTRIBUTION_AT_CUTOFF
    # November follows the new owner (held at the November cutoff).
    assert _measure_for(other, "RM_R13", month=11, now=(2026, 12, 2, 9, 0)).detail[
        "due_client_ids"
    ] == [client.pk]


def test_r13_a_reassignment_before_the_cutoff_moves_the_client(people, make_user):
    other = _second_rm(make_user)
    client = _due_in_october(people, "9830000012")
    with at(2026, 10, 20, 10, 0):
        client_services.reassign(
            actor=people["admin"], client_id=client.pk, rm_id=other.pk, reason="Leave cover"
        )
    assert _measure_for(people["rm"], "RM_R13").na_reason == "NO_REVIEWS_DUE"
    assert _measure_for(other, "RM_R13").detail["due_client_ids"] == [client.pk]


def test_r13_deactivation_after_the_cutoff_keeps_the_month(people):
    client = _due_in_october(people, "9830000013")
    with at(2026, 11, 3, 10, 0):
        client_services.set_active(
            actor=people["admin"], client_id=client.pk, active=False, reason="Client paused"
        )
    assert _measure_for(people["rm"], "RM_R13").detail["due_client_ids"] == [client.pk]
    assert (
        _measure_for(people["rm"], "RM_R13", month=11, now=(2026, 12, 2, 9, 0)).na_reason
        == "NO_REVIEWS_DUE"
    )  # inactive at the November cutoff


def test_r13_deactivation_before_and_reactivation_after_the_cutoff(people):
    client = _due_in_october(people, "9830000014")
    with at(2026, 10, 10, 10, 0):
        client_services.set_active(
            actor=people["admin"], client_id=client.pk, active=False, reason="Client paused"
        )
    with at(2026, 11, 3, 10, 0):
        client_services.set_active(
            actor=people["admin"], client_id=client.pk, active=True, reason="Client resumed"
        )
    assert _measure_for(people["rm"], "RM_R13").na_reason == "NO_REVIEWS_DUE"  # inactive then
    assert _measure_for(people["rm"], "RM_R13", month=11, now=(2026, 12, 2, 9, 0)).detail[
        "due_client_ids"
    ] == [client.pk]


def test_r13_a_review_dated_in_the_month_counts_when_approved_after_the_cutoff(people, make_user):
    boss = make_user(roles.ADMIN, roles.BOSS, email="boss-b1@example.com")
    client = _due_in_october(people, "9830000015")
    with at(2026, 10, 20, 10, 0):
        review = portfolio.create_review(
            actor=people["rm"].user, client_id=client.pk, review_date=date(2026, 10, 20)
        )
        review = submit_unchanged(people["rm"].user, review)
    with at(2026, 11, 2, 10, 0):  # Release B: Boss recommends, a non-Boss Admin approves
        recommend_and_decide(review, boss=boss)
    assert _measure_for(people["rm"], "RM_R13").actual == Fraction(100)


# --- R16 ------------------------------------------------------------------------------------------


def test_r16_audits_the_clients_held_and_active_at_the_cutoff(people, make_user):
    other = _second_rm(make_user)
    client = _client(people, "9830000021", when=(2026, 10, 2, 10, 0))
    with at(2026, 11, 5, 10, 0):
        client_services.reassign(
            actor=people["admin"], client_id=client.pk, rm_id=other.pk, reason="Territory change"
        )
    mine = _measure_for(people["rm"], "RM_R16")
    assert mine.detail["incomplete_client_ids"] + mine.detail["complete_client_ids"] == [client.pk]
    assert _measure_for(other, "RM_R16").na_reason == "NO_CLIENTS"
    assert mine.detail["attribution"] == rm_metrics.ATTRIBUTION_AT_CUTOFF
    assert mine.detail["field_basis"] == rm_metrics.R16_FIELD_BASIS


def test_r16_field_values_are_the_ones_at_the_cutoff_not_at_calculation(people, settings):
    """29 Oct 2026 (replaces the old limitation test): a field completed after the cutoff no
    longer improves a month that is recalculated later - the field-presence history is read at
    the cutoff; the later month sees the change."""
    settings.CLIENT_REQUIRED_FIELDS = ["name", "mobile", "email"]
    client = _client(people, "9830000022", when=(2026, 10, 2, 10, 0))
    assert _measure(people, "RM_R16", month=10, now=OCT_CLOSE).actual == Fraction(0)
    client.refresh_from_db()
    with at(2026, 11, 3, 10, 0):
        client_services.update_client(
            actor=people["rm"].user,
            client_id=client.pk,
            version=client.version,
            data={"email": "c@example.com"},
        )
    later = _measure(people, "RM_R16", month=10, now=(2026, 11, 4, 9, 0))
    assert later.actual == Fraction(0) and later.detail["incomplete_client_ids"] == [client.pk]
    november = _measure(people, "RM_R16", month=11, now=(2026, 12, 1, 9, 0))
    assert november.actual == Fraction(100)
    assert november.detail["complete_client_ids"] == [client.pk]


def test_clients_without_assignment_history_fall_back_to_the_current_owner(people):
    """A client written outside the conversion service has no assignment or activation history:
    its current owner and current status are the only facts available."""
    from apps.clients.models import Client

    def raw(code, active):
        return Client.objects.create(
            client_code=code,
            name="Raw",
            mobile_raw="9830000099",
            mobile_normalized=code,
            assigned_rm=people["rm"],
            onboarded_at=datetime(2026, 10, 2, 10, 0, tzinfo=IST),
            is_active=active,
            created_by=people["rm"].user,
        )

    active, inactive = raw("RAW-1", True), raw("RAW-2", False)
    converted = _client(people, "9830000023", when=(2026, 10, 2, 10, 0))
    held = rm_metrics._clients_held_at(people["rm"], datetime(2026, 11, 1, tzinfo=IST))
    assert held == {active.pk, converted.pk} and inactive.pk not in held


# --- evidence -------------------------------------------------------------------------------------


def test_r01_to_r04_store_the_transaction_ids(people):
    client = _client(people, "9830000031")
    one = _verified_txn(
        people, client, "SIP", "5000", date(2026, 11, 5), frequency="MONTHLY", ref="SIP-1"
    )
    two = _verified_txn(
        people, client, "SIP", "3000", date(2026, 11, 7), frequency="MONTHLY", ref="SIP-2"
    )
    gone = _verified_txn(
        people, client, "SIP", "9000", date(2026, 11, 8), frequency="MONTHLY", ref="SIP-3"
    )
    with at(2026, 11, 9, 10, 0):
        verifier = verifier_for(gone, _verifiers(people))
        crm.reverse_transaction(
            actor=verifier, txn_id=gone.pk, version=gone.version, reason="Mandate cancelled"
        )
    loan = _verified_txn(people, client, "LOAN", "3000000", date(2026, 11, 6))
    r01 = _measure(people, "RM_R01")
    assert r01.actual == Fraction(8000)
    assert r01.detail["transaction_ids"] == sorted([one.pk, two.pk])
    assert r01.detail["transactions"] == 2  # existing key kept
    assert _measure(people, "RM_R04").detail["transaction_ids"] == [loan.pk]
    assert _measure(people, "RM_R02").detail["transaction_ids"] == []


def test_r08_stores_typed_call_ids_and_excludes_voided_calls(people):
    lead = _lead(people, "9830000032")
    first = _call(people, lead, (2026, 11, 2, 10, 0))
    dup = _call(people, lead, (2026, 11, 2, 10, 5))
    with at(2026, 11, 2, 12, 0):
        leads.void_duplicate_call(
            actor=people["rm"].user,
            lead_id=lead.pk,
            call_id=dup.pk,
            duplicate_of_id=first.pk,
            reason="Logged the same call twice",
        )
    client = _client(people, "9830000033")
    activity = _activity(people, client, (2026, 11, 3, 10, 0))
    value = _measure(people, "RM_R08")
    assert value.actual == Fraction(2)
    assert value.detail["lead_call_ids"] == [first.pk]
    assert value.detail["client_activity_ids"] == [activity.pk]
    assert (value.detail["lead_calls"], value.detail["client_calls"]) == (1, 1)


def test_r09_stores_due_and_covered_lead_days(people):
    lead = _lead(people, "9830000034", when=(2026, 11, 2, 9, 0))  # META_ADS (digital)
    _call(people, lead, (2026, 11, 3, 10, 0))
    value = _measure(people, "RM_R09", now=(2026, 11, 5, 9, 0))
    due = value.detail["due_lead_days"]
    assert due == sorted(due) and [lead.pk, "2026-11-03"] in due
    assert value.detail["covered_lead_days"] == [[lead.pk, "2026-11-03"]]
    assert value.detail["lead_days_due"] == len(due)  # existing key kept


def test_r11_stores_the_meeting_keys_shared_with_r05(people):
    client = _client(people, "9830000035")
    for when in ((2026, 11, 9, 11, 0), (2026, 11, 9, 16, 0), (2026, 11, 12, 11, 0)):
        with at(*when):
            crm.log_activity(
                actor=people["rm"].user,
                client_id=client.pk,
                kind="MEETING_EXISTING",
                mode="IN_PERSON",
                purpose="P",
                outcome="O",
            )
    r11 = _measure(people, "RM_R11")
    assert r11.actual == Fraction(2)
    assert r11.detail["meetings"] == [[client.pk, "2026-11-09"], [client.pk, "2026-11-12"]]
    assert r11.detail["meetings"] == _measure(people, "RM_R05").detail["meetings"]


def test_r12_stores_all_and_counted_session_ids(people):
    with at(2026, 11, 2, 10, 0):
        iap = crm.create_iap(actor=people["rm"].user, company="Acme")
    sessions = []
    for held, attendees, filed in (
        (date(2026, 11, 3), 5, (2026, 11, 4, 10, 0)),
        (date(2026, 11, 5), 4, (2026, 11, 5, 18, 0)),
    ):
        with at(*filed):
            sessions.append(
                crm.record_iap_session(
                    actor=people["rm"].user,
                    iap_id=iap.pk,
                    held_on=held,
                    attendee_count=attendees,
                    attendance_evidence_ref="S",
                    lead_list_evidence_ref="L",
                )
            )
    value = _measure(people, "RM_R12")
    assert value.detail["session_ids"] == sorted(s.pk for s in sessions)
    assert value.detail["counted_session_ids"] == [sessions[0].pk]
    assert value.detail["sessions"] == 2


def test_r15_stores_typed_same_day_and_late_ids(people):
    client = _client(people, "9830000036")
    on_time = _activity(people, client, (2026, 11, 9, 11, 0))
    with at(2026, 11, 11, 10, 0):  # an activity of 10 Nov logged the next day
        late = crm.log_activity(
            actor=people["rm"].user,
            client_id=client.pk,
            kind="PHONE_CALL",
            occurred_at=datetime(2026, 11, 10, 17, 0, tzinfo=IST),
        )
    lead = _lead(people, "9830000037")
    call = _call(people, lead, (2026, 11, 3, 10, 0))
    value = _measure(people, "RM_R15")
    assert value.detail["same_day"] == sorted([["activity", on_time.pk], ["lead_call", call.pk]])
    assert value.detail["not_same_day"] == [["activity", late.pk]]
    assert (value.detail["numerator"], value.detail["denominator"]) == (2, 3)


def test_every_rm_metric_detail_is_deterministic_and_json_safe(people):
    client = _client(people, "9830000038")
    _verified_txn(people, client, "SIP", "5000", date(2026, 11, 5), frequency="MONTHLY")
    _activity(people, client, (2026, 11, 6, 10, 0))
    codes = [f"RM_R{n:02d}" for n in range(1, 17)]
    first = {code: _measure(people, code).detail for code in codes}
    second = {code: _measure(people, code).detail for code in codes}
    assert first == second
    json.dumps(first)  # ids, ISO dates, numbers and text only
