"""RM policy v3 metrics R01-R16 measured from operational records (18 Oct implementation).

Everything happens in November 2026 (company calendar: Sundays off, 1st and 3rd Saturdays
working; working window 09:30-18:30, D-13). Each metric is computed exactly as the KRA engine
does (apps.performance.metrics.compute with a month context)."""

from datetime import date, datetime
from fractions import Fraction

import pytest
import time_machine

from apps.accounts import roles
from apps.calendars.services import add_working_seconds, working_seconds_between
from apps.clients import conversion, portfolio
from apps.clients.models import Client, KycStatus
from apps.clients.tests.workflow import final_admin, legacy_recommend, submit_unchanged
from apps.core.timeutils import IST
from apps.crm import dashboards
from apps.crm import services as crm
from apps.leads import services as leads
from apps.org.tests.factories import EmployeeFactory
from apps.performance import metrics
from apps.verification.tests.support import complete_kyc, verifier_for

pytestmark = pytest.mark.django_db


def _verifiers(people):
    """P1 (27 Oct 2026): one verifier per department for the test (the Operations one is the
    MIS Executive filed under Operations)."""
    return people.setdefault("verifiers", {"OPS": people["mis"]})


def _ops_mis(make_user, email):
    """P1 (27 Oct 2026): MIS verifies through its department - filed under Operations."""
    user = make_user(roles.MIS_EXECUTIVE, email=email)
    EmployeeFactory(user=user, email=email, full_name="Mira MIS")
    return user


def ist(*parts):
    return datetime(*parts, tzinfo=IST)


def at(*parts):
    return time_machine.travel(ist(*parts), tick=False)


@pytest.fixture
def people(make_user):
    rm = EmployeeFactory(
        user=make_user(roles.RELATIONSHIP_MANAGER, email="rm@example.com"), full_name="Ravi RM"
    )
    return {
        "rm": rm,
        "dm": make_user(roles.DIGITAL_MARKETING_EXECUTIVE, email="dm@example.com"),
        "mis": _ops_mis(make_user, "mis@example.com"),
        "admin": make_user(roles.ADMIN, email="admin2@example.com"),
    }


def _lead(people, phone, source="META_ADS", when=(2026, 11, 2, 9, 0)):
    with at(*when):
        lead = leads.create_lead(
            actor=people["dm"], data={"name": "L", "phone": phone, "source": source}
        )
        return leads.assign_lead(
            actor=people["dm"], lead_id=lead.pk, rm_id=people["rm"].pk, version=lead.version
        )


def _call(people, lead, when, outcome="NO_ANSWER"):
    with at(*when):
        return leads.log_call(actor=people["rm"].user, lead_id=lead.pk, outcome=outcome)


def _client(people, phone, when=(2026, 11, 2, 9, 30)):
    lead = _lead(people, phone, source="REFERRAL", when=when)
    with at(*when):
        return conversion.convert(
            actor=people["rm"].user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": "C", "mobile": phone},
        )


def _verified_txn(people, client, category, amount, day, frequency="ONE_TIME", ref=None):
    with at(day.year, day.month, day.day, 12, 0):
        # P1/K2 (27-28 Oct 2026): business is submitted and verified only after KYC (the gates).
        # A test that set the KYC date itself keeps it.
        client.refresh_from_db()
        if client.kyc_status != KycStatus.COMPLETED:
            complete_kyc(client, on=day)
        txn = crm.submit_transaction(
            actor=people["rm"].user,
            client_id=client.pk,
            product_category=category,
            transaction_date=day,
            amount=amount,
            frequency=frequency,
            external_ref=ref or f"{category}-{amount}-{day}",
        )
        verifier = verifier_for(txn, _verifiers(people))
        return crm.decide_transaction(
            actor=verifier,
            txn_id=txn.pk,
            version=txn.version,
            decision="VERIFIED",
            evidence_ref="RTA",
        )


def _measure(people, code, year=2026, month=11, now=(2026, 12, 1, 9, 0)):
    with at(*now):
        ctx = dashboards.month_context(people["rm"], year, month)
        return metrics.compute(code, ctx)


def test_catalogue_has_the_sixteen_policy_metrics():
    codes = [m["code"] for m in metrics.catalogue()]
    assert [c for c in codes if c.startswith("RM_")] == [f"RM_R{n:02d}" for n in range(1, 17)]


def test_r01_r04_only_verified_business_counts(people):
    client = _client(people, "9000000001")
    _verified_txn(people, client, "SIP", "5000", date(2026, 11, 3), frequency="MONTHLY")
    _verified_txn(people, client, "PMS", "2500000", date(2026, 11, 4))
    _verified_txn(people, client, "LIFE_INS", "10000", date(2026, 11, 5), frequency="QUARTERLY")
    _verified_txn(people, client, "LOAN", "3000000", date(2026, 11, 6))
    with at(2026, 11, 7, 12, 0):  # submitted only: never counts
        crm.submit_transaction(
            actor=people["rm"].user,
            client_id=client.pk,
            product_category="LUMPSUM_MF",
            transaction_date=date(2026, 11, 7),
            amount="999999",
            external_ref="PENDING-1",
        )
    assert _measure(people, "RM_R01").actual == Fraction(5000)
    assert _measure(people, "RM_R02").actual == Fraction(2500000)
    assert _measure(people, "RM_R03").actual == Fraction(40000)  # annualised premium
    assert _measure(people, "RM_R04").actual == Fraction(3000000)


def test_r05_zero_meetings_scores_zero_and_r11_counts_one_per_client_per_day(people):
    assert _measure(people, "RM_R05").actual == Fraction(0)  # D-08 exception, not N/A
    client = _client(people, "9000000002")
    for hour in (11, 15):  # two meetings, same client, same day: one counted
        with at(2026, 11, 9, hour, 0):
            crm.log_activity(
                actor=people["rm"].user,
                client_id=client.pk,
                kind="MEETING_EXISTING",
                mode="IN_PERSON",
                purpose="Review",
                outcome="OK",
            )
    with at(2026, 11, 10, 11, 0):
        crm.log_activity(
            actor=people["rm"].user,
            client_id=client.pk,
            kind="MEETING_EXISTING",
            mode="TELEPHONIC",
            purpose="Call",
            outcome="OK",
        )  # not a meeting
        opp = crm.create_opportunity(
            actor=people["rm"].user, client_id=client.pk, product_category="SIP"
        )
        crm.close_opportunity(
            actor=people["rm"].user, opportunity_id=opp.pk, version=1, stage="WON"
        )
    assert _measure(people, "RM_R11").actual == Fraction(1)
    # R05 closure definition of 26 Oct (M-11, user-selected): a WON opportunity alone is not a
    # closure; the verified booking of the same client and category is (1 closure / 1 meeting).
    assert _measure(people, "RM_R05").actual == Fraction(0)
    _verified_txn(people, client, "SIP", "5000", date(2026, 11, 10), frequency="MONTHLY")
    assert _measure(people, "RM_R05").actual == Fraction(100)


def test_r06_stale_pipeline_is_lower_is_better_and_na_without_open_opportunities(people):
    assert _measure(people, "RM_R06").na_reason == "NO_OPEN_OPPORTUNITIES"
    client = _client(people, "9000000003")
    with at(2026, 11, 2, 10, 0):
        stale = crm.create_opportunity(
            actor=people["rm"].user, client_id=client.pk, product_category="SIP"
        )
        crm.create_opportunity(actor=people["rm"].user, client_id=client.pk, product_category="PMS")
    with at(2026, 11, 27, 10, 0):  # touches the second one only
        crm.log_activity(
            actor=people["rm"].user,
            client_id=client.pk,
            kind="PHONE_CALL",
            opportunity_id=stale.pk + 1,
        )
    value = _measure(people, "RM_R06")
    assert value.actual == Fraction(50)  # 1 stale of 2 open
    assert metrics.achievement(value.actual, Fraction(10), "LOWER") == Fraction(20)
    assert metrics.achievement(Fraction(5), Fraction(10), "LOWER") == Fraction(100)


def test_r07_needs_kyc_and_first_verified_booking_in_the_month(people):
    client = _client(people, "9000000004")
    # P1 (27 Oct 2026): a verification needs a completed KYC (the gate), so "KYC not complete in
    # the month" now means KYC completed only after the month ended.
    complete_kyc(client, on=date(2026, 12, 5))
    _verified_txn(people, client, "SIP", "2000", date(2026, 11, 12), frequency="MONTHLY")
    assert _measure(people, "RM_R07").actual == Fraction(0)  # KYC not complete in November
    Client.objects.filter(pk=client.pk).update(
        kyc_status=KycStatus.COMPLETED, kyc_completed_on=date(2026, 11, 20)
    )
    assert _measure(people, "RM_R07").actual == Fraction(1)
    _verified_txn(people, client, "PMS", "2500000", date(2026, 12, 2))
    assert _measure(people, "RM_R07", month=12, now=(2027, 1, 1, 9, 0)).actual == Fraction(0)


def test_r08_counts_lead_and_client_calls_without_a_duration_rule(people):
    lead = _lead(people, "9100000001")
    _call(people, lead, (2026, 11, 2, 10, 0))
    _call(people, lead, (2026, 11, 3, 10, 0))
    client = _client(people, "9000000005")
    with at(2026, 11, 4, 10, 0):
        crm.log_activity(actor=people["rm"].user, client_id=client.pk, kind="PHONE_CALL")
    value = _measure(people, "RM_R08")
    assert value.actual == Fraction(3)
    assert value.detail["duration_rule"].startswith("not applied")


def test_r09_lead_days_due_pause_on_denial_evidence_and_resume_on_rejection(people):
    lead = _lead(people, "9100000002", when=(2026, 11, 2, 9, 0))  # Monday
    _call(people, lead, (2026, 11, 3, 11, 0))  # Tue covered
    with at(2026, 11, 4, 12, 0):  # Wed: denial with evidence -> not due from Wed
        leads.request_closure(
            actor=people["rm"].user,
            lead_id=lead.pk,
            reason="Not interested",
            evidence_kind="CALL_RECORDING",
            evidence_ref="REC-9",
        )
    with at(2026, 11, 6, 10, 0):  # Fri: DME rejects -> due again from Fri
        lead.refresh_from_db()
        leads.decide_closure(
            actor=people["dm"],
            lead_id=lead.pk,
            decision="REJECT",
            version=lead.version,
            note="Call once more",
        )
    with at(2026, 11, 7, 23, 0):
        ctx = dashboards.month_context(people["rm"], 2026, 11)
        value = metrics.compute("RM_R09", ctx)
    # due: Tue 3, Fri 6, Sat 7 (1st Saturday is working? Nov 7 is the 1st Saturday) -> covered 1
    from apps.calendars.services import is_working_day

    due_days = [
        d for d in (date(2026, 11, 3), date(2026, 11, 6), date(2026, 11, 7)) if is_working_day(d)
    ]
    assert value.detail["lead_days_due"] == len(due_days)
    assert value.actual == Fraction(100, len(due_days))


def test_r09_ignores_non_digital_leads(people):
    _lead(people, "9100000003", source="REFERRAL")
    assert (
        _measure(people, "RM_R09", now=(2026, 11, 10, 9, 0)).na_reason == "NO_DIGITAL_LEAD_DAYS_DUE"
    )


def test_working_window_and_r10_two_working_hours(people):
    start = ist(2026, 11, 2, 18, 0)  # 30 minutes before close
    assert add_working_seconds(start, 7200) == ist(2026, 11, 3, 11, 0)
    assert add_working_seconds(ist(2026, 11, 2, 18, 30), 60) == ist(2026, 11, 3, 9, 31)
    assert working_seconds_between(ist(2026, 11, 2, 18, 0), ist(2026, 11, 3, 10, 0)) == 3600
    late_lead = _lead(people, "9100000004", when=(2026, 11, 2, 18, 0))
    _call(people, late_lead, (2026, 11, 3, 10, 30))  # 1.5 working hours: responded
    slow_lead = _lead(people, "9100000005", when=(2026, 11, 2, 10, 0))
    _call(people, slow_lead, (2026, 11, 2, 12, 31))  # 2h31: missed
    value = _measure(people, "RM_R10")
    assert value.actual == Fraction(50)


def test_r12_iap_minimum_attendees_and_filing_window(people):
    with at(2026, 11, 2, 10, 0):
        iap = crm.create_iap(actor=people["rm"].user, company="Acme")
    for held, attendees, filed in (
        (date(2026, 11, 3), 5, (2026, 11, 4, 10, 0)),
        (date(2026, 11, 5), 4, (2026, 11, 5, 18, 0)),
        (date(2026, 11, 9), 6, (2026, 11, 12, 10, 0)),
    ):
        with at(*filed):
            crm.record_iap_session(
                actor=people["rm"].user,
                iap_id=iap.pk,
                held_on=held,
                attendee_count=attendees,
                attendance_evidence_ref="S",
                lead_list_evidence_ref="L",
            )
    value = _measure(people, "RM_R12")
    assert value.actual == Fraction(1) and value.detail["min_attendees"] == 5


def test_r13_review_coverage(people):
    client = _client(people, "9000000006", when=(2026, 8, 3, 10, 0))
    assert portfolio.review_due_date(client) == date(2026, 11, 3)
    assert _measure(people, "RM_R13").actual == Fraction(0)
    with at(2026, 11, 20, 10, 0):
        review = portfolio.create_review(
            actor=people["rm"].user, client_id=client.pk, review_date=date(2026, 11, 20)
        )
        review = submit_unchanged(people["rm"].user, review)
        # A submitted review is NOT a completed review ...
        assert _measure(people, "RM_R13").actual == Fraction(0)
        # ... only the Admin's acceptance is.
        portfolio.decide_review(
            actor=final_admin(),
            review_id=review.pk,
            decision="APPROVED",
            remarks="Reviewed",
            version=review.version,
        )
    assert _measure(people, "RM_R13").actual == Fraction(100)
    assert (
        _measure(people, "RM_R13", month=12, now=(2027, 1, 1, 9, 0)).na_reason == "NO_REVIEWS_DUE"
    )


def test_r13_a_rejected_or_returned_review_never_counts(people):
    """Release B (30 Oct 2026): only the Admin final APPROVAL completes a review for R13."""
    client = _client(people, "9000000016", when=(2026, 8, 3, 10, 0))
    with at(2026, 11, 20, 10, 0):
        review = portfolio.create_review(
            actor=people["rm"].user, client_id=client.pk, review_date=date(2026, 11, 20)
        )
        review = submit_unchanged(people["rm"].user, review)
        review = portfolio.return_review(
            actor=final_admin(),
            review_id=review.pk,
            version=review.version,
            reason="Statement missing",
            field_comments={"AUM": "Attach it"},
        )
        assert _measure(people, "RM_R13").actual == Fraction(0)  # returned
        portfolio.revise_review(
            actor=people["rm"].user, review_id=review.pk, version=review.version
        )
        review.refresh_from_db()
        review = submit_unchanged(people["rm"].user, review)
        review = legacy_recommend(review, final_admin())
        portfolio.decide_review(
            actor=final_admin(),
            review_id=review.pk,
            decision="REJECTED",
            remarks="Not supported",
            version=review.version,
        )
    assert _measure(people, "RM_R13").actual == Fraction(0)  # rejected


def test_r14_cross_sell_never_booked_category(people):
    client = _client(people, "9000000007", when=(2026, 10, 5, 10, 0))
    _verified_txn(people, client, "SIP", "1000", date(2026, 10, 6), frequency="MONTHLY")
    _verified_txn(
        people, client, "SIP", "1000", date(2026, 11, 6), frequency="MONTHLY", ref="SIP-2"
    )
    _verified_txn(people, client, "HEALTH_INS", "12000", date(2026, 11, 7), frequency="ANNUAL")
    assert _measure(people, "RM_R14").actual == Fraction(1)


def test_r15_same_ist_day_and_r16_required_fields(people):
    client = _client(people, "9000000008")
    with at(2026, 11, 10, 10, 0):
        crm.log_activity(
            actor=people["rm"].user,
            client_id=client.pk,
            kind="PHONE_CALL",
            occurred_at=ist(2026, 11, 10, 9, 0),
        )
        crm.log_activity(
            actor=people["rm"].user,
            client_id=client.pk,
            kind="PHONE_CALL",
            occurred_at=ist(2026, 11, 9, 17, 0),
        )  # logged next day
    assert _measure(people, "RM_R15").actual == Fraction(50)
    assert _measure(people, "RM_R16").actual == Fraction(0)
    # R16 (29 Oct 2026): completed through the tracked services (field-presence history); KYC
    # PENDING counts as "KYC status recorded", exactly as before.
    from apps.verification.tests.support import complete_client_details

    with at(2026, 11, 20, 10, 0):
        complete_client_details(people["admin"], client)
    assert _measure(people, "RM_R16").actual == Fraction(100)
