# ruff: noqa: F401, F811  (the shared `people` fixture is imported, then requested by name)
"""R05 meeting-to-closure with the user-selected closure definition (26 Oct 2026).

R05 = closures in the month / counted meetings in the month x 100, uncapped; zero counted meetings
scores 0 (D-08). A closure is a distinct (client, product category) pair with at least one
VERIFIED (so never reversed, submitted or rejected) business transaction of this RM dated in the
period - the same transaction rules as R01-R04. A WON opportunity on its own is not a closure.
The meeting denominator (`_meetings`, shared with R11) is unchanged.

The 25 % target stays an unapproved placeholder; nothing here touches plan configuration."""

from datetime import date, datetime
from fractions import Fraction

import pytest

from apps.accounts import roles
from apps.clients import conversion
from apps.core.timeutils import IST
from apps.crm import daily, dashboards
from apps.crm import services as crm
from apps.leads import services as leads
from apps.org.tests.factories import EmployeeFactory
from apps.performance import metrics
from apps.performance.metrics import rm as rm_metrics
from apps.verification.tests.support import complete_kyc, verifier_for

from .test_rm_metrics import (
    _client,
    _lead,
    _measure,
    _ops_mis,
    _verified_txn,
    _verifiers,
    at,
    people,
)

pytestmark = pytest.mark.django_db


def _won(people, *, client=None, lead=None, category="SIP", when=(2026, 11, 10, 15, 0)):
    with at(*when):
        opp = crm.create_opportunity(
            actor=people["rm"].user,
            product_category=category,
            client_id=client.pk if client else None,
            lead_id=lead.pk if lead else None,
        )
        return crm.close_opportunity(
            actor=people["rm"].user, opportunity_id=opp.pk, version=opp.version, stage="WON"
        )


def _meeting(people, client, when=(2026, 11, 9, 11, 0), mode="IN_PERSON", kind="MEETING_EXISTING"):
    with at(*when):
        return crm.log_activity(
            actor=people["rm"].user,
            client_id=client.pk,
            kind=kind,
            mode=mode,
            purpose="Review",
            outcome="OK",
        )


def _submitted(people, client, category, day, ref):
    with at(day.year, day.month, day.day, 12, 0):
        client.refresh_from_db()
        if client.kyc_status != "COMPLETED":  # K2 (28 Oct 2026): business waits for KYC
            complete_kyc(client, on=day)
        return crm.submit_transaction(
            actor=people["rm"].user,
            client_id=client.pk,
            product_category=category,
            transaction_date=day,
            amount="100000",
            external_ref=ref,
        )


def _closures(value):
    return [(c["client_id"], c["product_category_id"]) for c in value.detail["closures"]]


# --- the reproduction: a WON opportunity was counted as a closure ---------------------------------


def test_won_opportunities_without_verified_business_are_not_closures(people):
    """The local October case: two WON opportunities for one client and one counted meeting gave
    200 % under the old numerator. Neither has qualifying verified business, so 0 closures."""
    client = _client(people, "9810000001")
    _meeting(people, client)
    _won(people, client=client, category="SIP", when=(2026, 11, 10, 15, 0))
    _won(people, client=client, category="LIFE_INS", when=(2026, 11, 11, 15, 0))
    value = _measure(people, "RM_R05")
    assert (value.detail["numerator"], value.detail["denominator"]) == (0, 1)
    assert value.actual == Fraction(0)
    assert value.detail["closures"] == []


# --- the numerator ------------------------------------------------------------------------------


def test_one_verified_booking_is_one_closure(people):
    client = _client(people, "9810000002")
    _meeting(people, client)
    txn = _verified_txn(people, client, "SIP", "5000", date(2026, 11, 12), frequency="MONTHLY")
    value = _measure(people, "RM_R05")
    assert value.actual == Fraction(100)
    assert value.detail["closures"] == [
        {
            "client_id": client.pk,
            "product_category_id": txn.product_category_id,
            "transaction_ids": [txn.pk],
        }
    ]


def test_two_verified_bookings_of_one_client_and_category_are_one_closure(people):
    client = _client(people, "9810000003")
    _meeting(people, client)
    first = _verified_txn(people, client, "PMS", "2500000", date(2026, 11, 4), ref="PMS-1")
    second = _verified_txn(people, client, "PMS", "2600000", date(2026, 11, 20), ref="PMS-2")
    value = _measure(people, "RM_R05")
    assert value.detail["numerator"] == 1 and value.actual == Fraction(100)
    assert value.detail["closures"][0]["transaction_ids"] == sorted([first.pk, second.pk])


def test_different_categories_of_one_client_are_separate_closures(people):
    client = _client(people, "9810000004")
    _meeting(people, client)
    _verified_txn(people, client, "SIP", "5000", date(2026, 11, 5), frequency="MONTHLY")
    _verified_txn(people, client, "HEALTH_INS", "15000", date(2026, 11, 6), frequency="ANNUAL")
    value = _measure(people, "RM_R05")
    assert value.detail["numerator"] == 2
    assert value.actual == Fraction(200)  # two distinct closures / one meeting, not capped


def test_submitted_and_rejected_business_is_not_a_closure(people):
    client = _client(people, "9810000005")
    _meeting(people, client)
    _submitted(people, client, "LUMPSUM_MF", date(2026, 11, 7), "PENDING-1")
    rejected = _submitted(people, client, "PMS", date(2026, 11, 8), "REJECT-1")
    with at(2026, 11, 8, 15, 0):
        verifier = verifier_for(rejected, _verifiers(people))
        crm.decide_transaction(
            actor=verifier,
            txn_id=rejected.pk,
            version=rejected.version,
            decision="REJECTED",
            note="Folio not found",
        )
    value = _measure(people, "RM_R05")
    assert value.detail["numerator"] == 0 and value.actual == Fraction(0)


def test_reversed_business_is_not_a_closure_and_a_later_reversal_drops_it(people):
    client = _client(people, "9810000006")
    _meeting(people, client)
    txn = _verified_txn(people, client, "LOAN", "3000000", date(2026, 11, 6))
    assert _measure(people, "RM_R05", now=(2026, 11, 20, 9, 0)).detail["numerator"] == 1
    with at(2026, 11, 25, 10, 0):  # canonical reversal: VERIFIED -> REVERSED
        verifier = verifier_for(txn, _verifiers(people))
        reversed_txn = crm.reverse_transaction(
            actor=verifier, txn_id=txn.pk, version=txn.version, reason="Disbursal cancelled"
        )
    assert reversed_txn.status == "REVERSED"
    value = _measure(people, "RM_R05")  # the recalculation no longer counts it
    assert value.detail["numerator"] == 0 and value.actual == Fraction(0)


def test_only_bookings_dated_inside_the_month_count(people):
    client = _client(people, "9810000007", when=(2026, 10, 20, 10, 0))
    _meeting(people, client, when=(2026, 11, 2, 11, 0))
    _verified_txn(people, client, "SIP", "5000", date(2026, 10, 31), frequency="MONTHLY")
    _verified_txn(people, client, "PMS", "2500000", date(2026, 12, 1))
    first = _verified_txn(people, client, "BONDS", "500000", date(2026, 11, 1))
    last = _verified_txn(people, client, "AIF", "1000000", date(2026, 11, 30))
    value = _measure(people, "RM_R05", now=(2026, 12, 2, 9, 0))
    assert sorted(t for c in value.detail["closures"] for t in c["transaction_ids"]) == sorted(
        [first.pk, last.pk]
    )
    assert value.actual == Fraction(200)


def test_meetings_follow_ist_day_boundaries(people):
    client = _client(people, "9810000008", when=(2026, 10, 20, 10, 0))
    _verified_txn(people, client, "SIP", "5000", date(2026, 11, 12), frequency="MONTHLY")
    _meeting(people, client, when=(2026, 10, 31, 23, 50))  # October in IST
    assert _measure(people, "RM_R05").detail["denominator"] == 0
    _meeting(people, client, when=(2026, 11, 30, 23, 50))  # still November in IST
    _meeting(people, client, when=(2026, 12, 1, 0, 10))  # December in IST
    value = _measure(people, "RM_R05", now=(2026, 12, 2, 9, 0))
    assert value.detail["meetings"] == [[client.pk, "2026-11-30"]]
    assert value.actual == Fraction(100)


def test_another_rms_business_never_counts(people, make_user):
    other = EmployeeFactory(
        user=make_user(roles.RELATIONSHIP_MANAGER, email="rm2@example.com"), full_name="Other RM"
    )
    with at(2026, 11, 2, 9, 30):
        lead = leads.create_lead(
            actor=people["dm"], data={"name": "O", "phone": "9810000019", "source": "REFERRAL"}
        )
        lead = leads.assign_lead(
            actor=people["dm"], lead_id=lead.pk, rm_id=other.pk, version=lead.version
        )
        theirs = conversion.convert(
            actor=other.user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": "O", "mobile": "9810000019"},
        )
    with at(2026, 11, 5, 12, 0):
        complete_kyc(theirs)  # P1/K2 (27-28 Oct 2026): the KYC gates at submission and verification
        txn = crm.submit_transaction(
            actor=other.user,
            client_id=theirs.pk,
            product_category="SIP",
            transaction_date=date(2026, 11, 5),
            amount="5000",
            frequency="MONTHLY",
            external_ref="OTHER-SIP",
        )
        crm.decide_transaction(
            actor=verifier_for(txn, _verifiers(people)),
            txn_id=txn.pk,
            version=txn.version,
            decision="VERIFIED",
            evidence_ref="RTA",
        )
    mine = _client(people, "9810000009")
    _meeting(people, mine)
    value = _measure(people, "RM_R05")
    assert value.detail["numerator"] == 0
    assert _measure(people, "RM_R05").detail["closures"] == []


def test_a_lead_opportunity_counts_only_through_the_converted_clients_verified_booking(people):
    lead = _lead(people, "9810000010", source="REFERRAL", when=(2026, 11, 2, 9, 30))
    _won(people, lead=lead, category="SIP", when=(2026, 11, 3, 11, 0))
    meeting_client = _client(people, "9810000011")
    _meeting(people, meeting_client)
    lead.refresh_from_db()
    assert _measure(people, "RM_R05").detail["numerator"] == 0  # the WON lead opportunity alone
    with at(2026, 11, 12, 10, 0):
        converted = conversion.convert(
            actor=people["rm"].user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": "L", "mobile": "9810000010"},
        )
    _verified_txn(people, converted, "SIP", "5000", date(2026, 11, 13), frequency="MONTHLY")
    value = _measure(people, "RM_R05")
    assert _closures(value) == [(converted.pk, value.detail["closures"][0]["product_category_id"])]


# --- the denominator (unchanged) ------------------------------------------------------------------


def test_zero_meetings_scores_zero_even_with_verified_closures(people):
    client = _client(people, "9810000012")
    _verified_txn(people, client, "SIP", "5000", date(2026, 11, 5), frequency="MONTHLY")
    value = _measure(people, "RM_R05")
    assert value.actual == Fraction(0)  # D-08: not N/A, and never numerator / 0
    assert value.detail["zero_when_empty"] is True
    assert (value.detail["numerator"], value.detail["denominator"]) == (1, 0)


def test_corrected_duplicate_and_telephonic_meetings_stay_excluded(people):
    client = _client(people, "9810000013")
    _verified_txn(people, client, "SIP", "5000", date(2026, 11, 5), frequency="MONTHLY")
    _meeting(people, client, when=(2026, 11, 9, 11, 0))
    _meeting(people, client, when=(2026, 11, 9, 16, 0))  # same client, same IST day: one
    _meeting(people, client, when=(2026, 11, 10, 11, 0), mode="TELEPHONIC")  # never a meeting
    wrong = _meeting(people, client, when=(2026, 11, 11, 11, 0))
    with at(2026, 11, 11, 12, 0):  # the 11 Nov "meeting" was really a phone call
        crm.log_activity(
            actor=people["rm"].user,
            client_id=client.pk,
            kind="PHONE_CALL",
            occurred_at=datetime(2026, 11, 11, 11, 0, tzinfo=IST),
            corrects_id=wrong.pk,
        )
    value = _measure(people, "RM_R05")
    assert value.detail["meetings"] == [[client.pk, "2026-11-09"]]
    assert value.actual == Fraction(100)


# --- evidence -----------------------------------------------------------------------------------


def test_evidence_lists_closures_and_meetings_in_a_stable_order(people):
    one = _client(people, "9810000014", when=(2026, 11, 2, 9, 30))
    two = _client(people, "9810000015", when=(2026, 11, 2, 9, 40))
    _meeting(people, two, when=(2026, 11, 9, 11, 0))
    _meeting(people, one, when=(2026, 11, 10, 11, 0))
    _meeting(people, one, when=(2026, 11, 3, 11, 0))
    b = _verified_txn(people, two, "SIP", "5000", date(2026, 11, 6), frequency="MONTHLY", ref="S-2")
    a2 = _verified_txn(people, one, "PMS", "2600000", date(2026, 11, 8), ref="P-2")
    a1 = _verified_txn(people, one, "PMS", "2500000", date(2026, 11, 4), ref="P-1")
    first = _measure(people, "RM_R05").detail
    second = _measure(people, "RM_R05").detail
    assert first == second  # deterministic
    keys = [(c["client_id"], c["product_category_id"]) for c in first["closures"]]
    assert keys == sorted(keys) and len(keys) == 2
    assert first["closures"][0]["transaction_ids"] == sorted([a1.pk, a2.pk])
    assert first["closures"][1]["transaction_ids"] == [b.pk]
    assert first["meetings"] == sorted(first["meetings"])
    assert first["meetings"] == [
        [one.pk, "2026-11-03"],
        [one.pk, "2026-11-10"],
        [two.pk, "2026-11-09"],
    ]
    assert (first["numerator"], first["denominator"]) == (2, 3)
    assert first["closure_rule"] == rm_metrics.R05_CLOSURE_RULE
    import json

    json.dumps(first)  # JSON-safe as stored (ids, ISO dates and text only)


def test_the_engine_stores_the_evidence_and_scores_above_100_at_full_credit(make_user):
    """Engine path in a disposable test database only: the plan is confirmed and activated inside
    the test (as the seeded end-to-end test does); the live plan is never touched."""
    from decimal import Decimal as D

    from apps.org.models import Department
    from apps.performance import services
    from apps.performance.models import MonthlyComponentResult

    from .test_rm_plan_end_to_end import _activate_rm_plan
    from .test_rm_plan_end_to_end import at as e2e_at
    from .test_rm_plan_end_to_end import ist as e2e_ist

    rm = EmployeeFactory(
        user=make_user(roles.RELATIONSHIP_MANAGER, email="rm-e@example.com"),
        department=Department.objects.get(code="RM"),
    )
    team = {
        "rm": rm,
        "boss": make_user(roles.ADMIN, roles.BOSS, email="boss-e@example.com"),
        "hr": make_user(roles.HR, email="hr-e@example.com"),
        "dm": make_user(roles.DIGITAL_MARKETING_EXECUTIVE, email="dm-e@example.com"),
        "mis": _ops_mis(make_user, "mis-e@example.com"),
    }
    _activate_rm_plan(team)
    with e2e_at(2026, 12, 1, 10, 0):
        lead = leads.create_lead(
            actor=team["dm"], data={"name": "C", "phone": "9810000016", "source": "REFERRAL"}
        )
        lead = leads.assign_lead(
            actor=team["dm"], lead_id=lead.pk, rm_id=rm.pk, version=lead.version
        )
        client = conversion.convert(
            actor=rm.user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": "C", "mobile": "9810000016"},
        )
        crm.log_activity(
            actor=rm.user,
            client_id=client.pk,
            kind="MEETING_EXISTING",
            mode="IN_PERSON",
            purpose="Review",
            outcome="OK",
        )
    ids = []
    team_verifiers = {"OPS": team["mis"]}
    for day, category, freq in ((2, "SIP", "MONTHLY"), (3, "LIFE_INS", "ANNUAL")):
        with e2e_at(2026, 12, day, 12, 0):
            complete_kyc(client)  # P1/K2: the KYC gates; each bucket by its own department
            txn = crm.submit_transaction(
                actor=rm.user,
                client_id=client.pk,
                product_category=category,
                transaction_date=date(2026, 12, day),
                amount="10000",
                frequency=freq,
                external_ref=f"E-{category}",
            )
            ids.append(
                crm.decide_transaction(
                    actor=verifier_for(txn, team_verifiers),
                    txn_id=txn.pk,
                    version=txn.version,
                    decision="VERIFIED",
                    evidence_ref="RTA",
                ).pk
            )
    record = services.calculate_month(
        actor=None, employee=rm, year=2026, month=12, now=e2e_ist(2027, 1, 2, 9, 0)
    )
    score = record.kpi_scores.get(kpi__code="RM_R05")
    assert score.actual_value == D("200.0000") and score.target_value == D("25.0000")
    assert score.achievement_pct == D("800.000000")  # actual / target, never capped here
    assert score.auto_points == D("0.500000")  # the benchmark gives at most the full weight
    detail = MonthlyComponentResult.objects.get(kpi_score=score).metric_detail
    assert sorted(t for c in detail["closures"] for t in c["transaction_ids"]) == sorted(ids)
    assert detail["meetings"] == [[client.pk, "2026-12-01"]]
    assert (detail["numerator"], detail["denominator"]) == (2, 1)
    assert detail["actual_fraction"] == "200/1"


# --- daily tracker ------------------------------------------------------------------------------


def test_tracker_keeps_r05_month_to_date_only_and_matches_the_kra_month(people):
    assert "RM_R05" not in rm_metrics.DAY_MEASURABLE
    client = _client(people, "9810000017")
    _meeting(people, client)
    _verified_txn(people, client, "SIP", "5000", date(2026, 11, 5), frequency="MONTHLY")
    _verified_txn(people, client, "PMS", "2500000", date(2026, 11, 6))
    _won(people, client=client, category="LOAN")  # never a closure on its own
    now = datetime(2026, 12, 2, 9, 0, tzinfo=IST)
    with at(2026, 12, 2, 9, 0):
        kra = metrics.compute("RM_R05", dashboards.month_context(people["rm"], 2026, 11, now=now))
        body = daily.rm_day_summary(people["rm"], date(2026, 11, 30), now=now)
    row = next(r for r in body["metrics"] if r["code"] == "RM_R05")
    assert row["day"]["measurable"] is False
    assert row["day"]["reason"] == rm_metrics.MONTH_ONLY_REASON["RM_R05"]
    assert kra.actual == Fraction(200)
    assert row["month_to_date"]["actual"] == daily._num(kra.actual)
    assert row["month_to_date"]["na_reason"] == kra.na_reason == ""


# --- plan safeguards ----------------------------------------------------------------------------


def test_the_r05_target_stays_an_unapproved_placeholder_and_activation_stays_blocked(people):
    from apps.performance import config_services
    from apps.performance.models import KPIWeight, KPIWeightVersion

    plan = KPIWeightVersion.objects.get(configuration="RM_KRA", version=1)
    line = KPIWeight.objects.get(weight_version=plan, kpi__code="RM_R05")
    before = (plan.status, plan.effective_from, line.target_value, line.target_is_placeholder)
    client = _client(people, "9810000018")
    _meeting(people, client)
    _verified_txn(people, client, "SIP", "5000", date(2026, 11, 5), frequency="MONTHLY")
    _measure(people, "RM_R05")
    plan.refresh_from_db()
    line.refresh_from_db()
    assert (
        plan.status,
        plan.effective_from,
        line.target_value,
        line.target_is_placeholder,
    ) == before
    assert plan.status == "DRAFT" and line.target_is_placeholder is True
    assert str(line.target_value) in ("25", "25.00", "25.0000")
    problems = config_services.plan_activation_problems(plan)
    assert any(
        p.startswith(f"{line.label}:") and "placeholder awaiting approval" in p for p in problems
    )
