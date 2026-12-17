"""Round 3 (WS-C, C4): incentive slabs and minimums on REAL verified transactions (no
monkeypatching of compute_lines / check_minimums), at the exact policy boundaries.

Seeded RM_INCENTIVE values (policy v3 s9, still placeholders until an Admin confirms them):
slabs on net commission credited - below 50,000 nil; 50,000 to < 1,00,000 at 10%; 1,00,000 to
< 2,00,000 at 15%; 2,00,000 and above at 20% (flat on the total). Minimums - SIP 1,00,000;
lumpsum 25,00,000; 2 insurance policies; loan 30,00,000. Only VERIFIED transactions of the RM in
the month count: a NULL commission is not credited yet, and SUBMITTED / REJECTED / REVERSED
transactions, other months and other RMs never count. Test-only."""

from datetime import date, datetime
from decimal import Decimal

import pytest
import time_machine

from apps.clients import conversion
from apps.core.timeutils import IST
from apps.crm import services as crm
from apps.incentives import services
from apps.incentives.models import IncentivePlan
from apps.leads import services as leads
from apps.verification.tests.support import complete_kyc, verifier_for

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def world(admin2, dm, mis, rm_emp, rm2_emp):
    plan = IncentivePlan.objects.get(code="RM_INCENTIVE")
    with time_machine.travel(datetime(2026, 12, 1, 9, 0, tzinfo=IST), tick=False):
        services.confirm_plan_values(actor=admin2, plan_id=plan.pk, note="approved for the test")
        plan = services.activate_plan(actor=admin2, plan_id=plan.pk)
    phones = iter(range(9300000001, 9300000099))
    verifiers = {"OPS": mis}

    def client_of(emp):
        phone = str(next(phones))
        with time_machine.travel(datetime(2026, 11, 2, 10, 0, tzinfo=IST), tick=False):
            lead = leads.create_lead(
                actor=dm, data={"name": "C", "phone": phone, "source": "REFERRAL"}
            )
            lead = leads.assign_lead(actor=dm, lead_id=lead.pk, rm_id=emp.pk, version=lead.version)
            client = conversion.convert(
                actor=emp.user,
                lead_id=lead.pk,
                version=lead.version,
                data={"name": "C", "mobile": phone},
            )
        return complete_kyc(client)  # P1 (27 Oct 2026): the KYC gate at verification

    clients = {rm_emp.pk: client_of(rm_emp), rm2_emp.pk: client_of(rm2_emp)}
    refs = iter(range(1, 1000))

    def txn(
        category,
        amount,
        *,
        emp=rm_emp,
        day=date(2026, 12, 10),
        status="VERIFIED",
        commission=None,
        frequency=None,
    ):
        with time_machine.travel(datetime(2027, 1, 3, 12, 0, tzinfo=IST), tick=False):
            kwargs = {"frequency": frequency} if frequency else {}
            row = crm.submit_transaction(
                actor=emp.user,
                client_id=clients[emp.pk].pk,
                product_category=category,
                transaction_date=day,
                amount=amount,
                external_ref=f"REF-{next(refs)}",
                **kwargs,
            )
            if status == "SUBMITTED":
                return row
            who = verifier_for(row, verifiers)  # P1: the department owning the bucket
            row = crm.decide_transaction(
                actor=who,
                txn_id=row.pk,
                version=row.version,
                decision="REJECTED" if status == "REJECTED" else "VERIFIED",
                evidence_ref="RTA",
                note="No proof" if status == "REJECTED" else "",
            )
            if status == "REJECTED":
                return row
            if commission is not None:
                row = crm.record_commission(
                    actor=who, txn_id=row.pk, version=row.version, credited=commission
                )
            if status == "REVERSED":
                row = crm.reverse_transaction(
                    actor=who, txn_id=row.pk, version=row.version, reason="Cheque bounced"
                )
            return row

    return plan, txn


def _line(plan, emp):
    lines = services.compute_lines(plan, emp, 2026, 12)
    assert len(lines) == 1 and lines[0]["bucket"] == "ALL" and lines[0]["basis"] == "COMMISSION"
    return lines[0]


@pytest.mark.parametrize(
    "commission, rate, payout",
    [
        ("49999.99", None, "0"),
        ("50000.00", "10.0000", "5000.00"),
        ("99999.99", "10.0000", "10000.00"),  # 9,999.999 rounds half-up to the paisa
        ("100000.00", "15.0000", "15000.00"),
        ("199999.99", "15.0000", "30000.00"),  # 29,999.9985 -> 30,000.00
        ("200000.00", "20.0000", "40000.00"),
    ],
)
def test_commission_slab_boundaries(world, rm_emp, commission, rate, payout):
    plan, txn = world
    txn("LUMPSUM_MF", "100000", commission=commission)
    line = _line(plan, rm_emp)
    assert D(line["total"]) == D(commission)
    assert line["rate_pct"] == rate
    assert D(line["payout"]) == D(payout)


def test_only_verified_credited_commission_of_this_rm_and_month_counts(world, rm_emp, rm2_emp):
    plan, txn = world
    counted = txn("LUMPSUM_MF", "100000", commission="60000")
    uncredited = txn("LUMPSUM_MF", "100000")  # verified, NULL commission
    txn("LUMPSUM_MF", "100000", status="SUBMITTED")
    txn("LUMPSUM_MF", "100000", status="REJECTED")
    txn("LUMPSUM_MF", "100000", commission="90000", status="REVERSED")
    txn("LUMPSUM_MF", "100000", commission="90000", day=date(2026, 11, 30))  # other month
    txn("LUMPSUM_MF", "100000", commission="90000", emp=rm2_emp)  # other RM
    line = _line(plan, rm_emp)
    assert D(line["total"]) == D("60000")
    assert sorted(line["transaction_ids"]) == sorted([counted.pk, uncredited.pk])
    assert D(line["payout"]) == D("6000.00")
    # the NULL-commission transaction is listed as verified business but adds nothing; a
    # reversed transaction (credited 90,000) never lifts the RM into the 15% slab
    assert line["rate_pct"] == "10.0000"


def _minimums(plan, emp):
    return {row["bucket"]: row for row in services.check_minimums(plan, emp, 2026, 12)}


def test_minimum_boundaries_on_real_transactions(world, rm_emp):
    plan, txn = world
    txn("SIP", "99999.99", frequency="MONTHLY")
    txn("LUMPSUM_MF", "2499999.99")
    txn("HEALTH_INS", "25000")
    txn("LOAN", "2999999.99")
    txn("LIFE_INS", "40000", status="REVERSED")  # a reversed policy is not a policy
    below = _minimums(plan, rm_emp)
    assert {b: r["met"] for b, r in below.items()} == {
        "SIP": False,
        "LUMPSUM": False,
        "INSURANCE": False,
        "LOAN": False,
    }
    assert below["INSURANCE"]["value"] == "1"
    txn("SIP", "0.01", frequency="MONTHLY")
    txn("PMS", "0.01")  # PMS counts in the lumpsum bucket
    txn("LIFE_INS", "30000")
    txn("LOAN", "0.01")
    at = _minimums(plan, rm_emp)
    assert {b: r["met"] for b, r in at.items()} == {
        "SIP": True,
        "LUMPSUM": True,
        "INSURANCE": True,
        "LOAN": True,
    }
    assert (D(at["SIP"]["value"]), D(at["LUMPSUM"]["value"]), D(at["LOAN"]["value"])) == (
        D("100000.00"),
        D("2500000.00"),
        D("3000000.00"),
    )


def test_an_eligible_statement_from_real_data(world, admin2, rm_emp):
    plan, txn = world
    IncentivePlan.objects.filter(pk=plan.pk).update(requires_finalized_kra=False)
    txn("SIP", "100000", frequency="MONTHLY", commission="20000")
    txn("LUMPSUM_MF", "2500000", commission="80000")
    txn("HEALTH_INS", "25000")  # commission not credited yet: NULL
    txn("LIFE_INS", "30000")
    txn("LOAN", "3000000", commission="0")  # credited as zero (never negative)
    statement = services.calculate(actor=admin2, employee_id=rm_emp.pk, year=2026, month=12)
    assert statement.eligible, statement.ineligible_reason
    # 1,00,000 net commission -> 15% = 15,000, plus the 5,000 activation bonus
    assert statement.total_amount == D("20000.00")


def test_a_statement_is_ineligible_until_the_kra_month_is_finalized(world, admin2, rm_emp):
    plan, txn = world
    txn("SIP", "100000", frequency="MONTHLY", commission="300000")
    statement = services.calculate(actor=admin2, employee_id=rm_emp.pk, year=2026, month=12)
    assert not statement.eligible and statement.total_amount == 0
    assert "not finalized" in statement.ineligible_reason
