"""Numerical before/after regression: a complete redemption lifecycle changes NOTHING in the RM KRA
metrics R01-R16 or in the incentive calculation.

Method: build ONE controlled November 2026 dataset (the same builders the metric tests use) that
gives all sixteen metrics a real input; capture every metric (value, N/A reason and the evidence
counts it was derived from), the full KRA live preview and the incentive lines / minimums /
statement; run a complete redemption lifecycle for one of the RM's clients INSIDE the measured month
(requests, approvals, partial executions, verification, rejection, void, a recorded same-person
exception, an already-executed request, closure); recompute everything at the same frozen instant
and require EXACT equality. A control test proves the comparison is not vacuous: a genuine verified
inflow DOES change the figures."""

from datetime import date
from fractions import Fraction

import pytest

from apps.accounts import roles
from apps.clients.tests.workflow import final_admin, submit_unchanged
from apps.crm import dashboards
from apps.crm import services as crm
from apps.incentives import services as incentive_services
from apps.incentives.models import IncentivePlan
from apps.leads import services as leads
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.performance import kra_preview, metrics
from apps.performance.tests.test_rm_metrics import (  # noqa: F401  (builders + the people fixture)
    _call,
    _client,
    _lead,
    _verified_txn,
    at,
    ist,
    people,
)
from apps.redemptions import executions, services
from apps.verification.tests.support import complete_client_details, verifier_for

pytestmark = pytest.mark.django_db
CODES = [f"RM_R{n:02d}" for n in range(1, 17)]
NOW = (2026, 12, 1, 9, 0)  # the instant at which November is measured, before and after
GOOD_EXCEPTION = {
    "exception_reason": "Only one Operations member is on duty today",
    "exception_reference": "Leave note 14 Nov",
}


# --- the controlled dataset -----------------------------------------------------------------------


def _build_dataset(people):  # noqa: F811 (shared fixture name)
    """Gives every metric R01-R16 an input. Returns the client used for the redemption lifecycle."""
    from apps.clients import portfolio

    rm = people["rm"].user
    c1 = _client(people, "9000000101")
    booked = {}
    for category, amount, day, frequency, ref in (
        ("SIP", "120000", date(2026, 11, 3), "MONTHLY", "N-SIP-1"),
        ("PMS", "2600000", date(2026, 11, 4), "ONE_TIME", "N-PMS-1"),
        ("LIFE_INS", "10000", date(2026, 11, 5), "QUARTERLY", "N-LIFE-1"),
        ("HEALTH_INS", "12000", date(2026, 11, 5), "ANNUAL", "N-HEALTH-1"),
        ("LOAN", "3100000", date(2026, 11, 6), "ONE_TIME", "N-LOAN-1"),
    ):
        booked[ref] = _verified_txn(people, c1, category, amount, day, frequency=frequency, ref=ref)
    with at(2026, 11, 8, 12, 0):  # the commission actually credited feeds the incentive slabs
        for ref, credited in (("N-SIP-1", "70000"), ("N-PMS-1", "80000")):
            txn = booked[ref]
            txn.refresh_from_db()
            crm.record_commission(
                actor=verifier_for(txn, people["verifiers"]),
                txn_id=txn.pk,
                version=txn.version,
                credited=credited,
            )
    with at(2026, 11, 7, 12, 0):  # submitted only: never counts
        crm.submit_transaction(
            actor=rm,
            client_id=c1.pk,
            product_category="LUMPSUM_MF",
            transaction_date=date(2026, 11, 7),
            amount="999999",
            external_ref="N-PENDING-1",
        )
    c2 = _client(people, "9000000102")  # R05 / R11
    for hour in (11, 15):
        with at(2026, 11, 9, hour, 0):
            crm.log_activity(
                actor=rm,
                client_id=c2.pk,
                kind="MEETING_EXISTING",
                mode="IN_PERSON",
                purpose="Review",
                outcome="OK",
            )
    with at(2026, 11, 10, 11, 0):
        crm.log_activity(
            actor=rm,
            client_id=c2.pk,
            kind="MEETING_EXISTING",
            mode="TELEPHONIC",
            purpose="Call",
            outcome="OK",
        )
        opp = crm.create_opportunity(actor=rm, client_id=c2.pk, product_category="SIP")
        crm.close_opportunity(actor=rm, opportunity_id=opp.pk, version=1, stage="WON")
    _verified_txn(people, c2, "SIP", "5000", date(2026, 11, 10), frequency="MONTHLY", ref="N-SIP-2")
    c3 = _client(people, "9000000103")  # R06 stale pipeline
    with at(2026, 11, 2, 10, 0):
        stale = crm.create_opportunity(actor=rm, client_id=c3.pk, product_category="SIP")
        crm.create_opportunity(actor=rm, client_id=c3.pk, product_category="PMS")
    with at(2026, 11, 27, 10, 0):
        crm.log_activity(actor=rm, client_id=c3.pk, kind="PHONE_CALL", opportunity_id=stale.pk + 1)
    c4 = _client(people, "9000000104")  # R07 new client with KYC and a first booking
    _verified_txn(people, c4, "SIP", "2000", date(2026, 11, 12), frequency="MONTHLY", ref="N-SIP-3")
    lead = _lead(people, "9100000101")  # R08 calls
    _call(people, lead, (2026, 11, 2, 10, 0))
    _call(people, lead, (2026, 11, 3, 10, 0))
    nine = _lead(people, "9100000102", when=(2026, 11, 2, 9, 0))  # R09 lead-days
    _call(people, nine, (2026, 11, 3, 11, 0))
    with at(2026, 11, 4, 12, 0):
        leads.request_closure(
            actor=rm,
            lead_id=nine.pk,
            reason="Not interested",
            evidence_kind="CALL_RECORDING",
            evidence_ref="REC-9",
        )
    with at(2026, 11, 6, 10, 0):
        nine.refresh_from_db()
        leads.decide_closure(
            actor=people["dm"],
            lead_id=nine.pk,
            decision="REJECT",
            version=nine.version,
            note="Call once more",
        )
    late = _lead(people, "9100000103", when=(2026, 11, 2, 18, 0))  # R10 response window
    _call(people, late, (2026, 11, 3, 10, 30))
    slow = _lead(people, "9100000104", when=(2026, 11, 2, 10, 0))
    _call(people, slow, (2026, 11, 2, 12, 31))
    with at(2026, 11, 2, 10, 0):  # R12 IAP sessions
        iap = crm.create_iap(actor=rm, company="Acme")
    for held, attendees, filed in (
        (date(2026, 11, 3), 5, (2026, 11, 4, 10, 0)),
        (date(2026, 11, 5), 4, (2026, 11, 5, 18, 0)),
    ):
        with at(*filed):
            crm.record_iap_session(
                actor=rm,
                iap_id=iap.pk,
                held_on=held,
                attendee_count=attendees,
                attendance_evidence_ref="S",
                lead_list_evidence_ref="L",
            )
    c5 = _client(people, "9000000105", when=(2026, 8, 3, 10, 0))  # R13 review coverage
    with at(2026, 11, 20, 10, 0):
        review = portfolio.create_review(actor=rm, client_id=c5.pk, review_date=date(2026, 11, 20))
        review = submit_unchanged(rm, review)
        portfolio.decide_review(
            actor=final_admin(),
            review_id=review.pk,
            decision="APPROVED",
            remarks="Reviewed",
            version=review.version,
        )
    c6 = _client(people, "9000000106", when=(2026, 10, 5, 10, 0))  # R14 cross-sell
    _verified_txn(people, c6, "SIP", "1000", date(2026, 10, 6), frequency="MONTHLY", ref="N-SIP-4")
    _verified_txn(people, c6, "SIP", "1000", date(2026, 11, 6), frequency="MONTHLY", ref="N-SIP-5")
    _verified_txn(
        people, c6, "HEALTH_INS", "12000", date(2026, 11, 7), frequency="ANNUAL", ref="N-HEALTH-2"
    )
    c7 = _client(people, "9000000107")  # R15 same-day logging / R16 completeness
    with at(2026, 11, 10, 10, 0):
        crm.log_activity(
            actor=rm, client_id=c7.pk, kind="PHONE_CALL", occurred_at=ist(2026, 11, 10, 9, 0)
        )
        crm.log_activity(
            actor=rm, client_id=c7.pk, kind="PHONE_CALL", occurred_at=ist(2026, 11, 9, 17, 0)
        )
    with at(2026, 11, 20, 10, 0):
        complete_client_details(people["admin"], c7)
    return c1


def _measure_all(people):  # noqa: F811
    with at(*NOW):
        ctx = dashboards.month_context(people["rm"], 2026, 11)
        return {code: metrics.compute(code, ctx) for code in CODES}


def _comparable(values):
    return {code: (v.actual, v.na_reason, v.detail) for code, v in values.items()}


def _preview(people):  # noqa: F811
    with at(*NOW):
        return kra_preview.month_preview(people["rm"], 2026, 11, now=ist(*NOW))


# --- incentives -------------------------------------------------------------------------------


@pytest.fixture
def boss(make_user):
    return make_user(roles.ADMIN, roles.BOSS, email="boss-num@example.com")


@pytest.fixture
def active_plan(boss):
    plan = IncentivePlan.objects.get(code="RM_INCENTIVE")
    # test data only: the seeded draft starts on 1 Dec 2026; start it on 1 Nov so that the November
    # dataset is covered (the draft plan is editable; no production logic is touched)
    IncentivePlan.objects.filter(pk=plan.pk).update(effective_from=date(2026, 11, 1))
    incentive_services.confirm_plan_values(
        actor=boss, plan_id=plan.pk, note="approved for the test"
    )
    return incentive_services.activate_plan(actor=boss, plan_id=plan.pk)


def _incentive_figures(people, boss, plan):  # noqa: F811
    rm = people["rm"]
    with at(*NOW):
        statement = incentive_services.calculate(actor=boss, employee_id=rm.pk, year=2026, month=11)
        return {
            "minimums": incentive_services.check_minimums(plan, rm, 2026, 11),
            "lines": incentive_services.compute_lines(plan, rm, 2026, 11),
            "statement": (
                statement.plan_id,
                statement.kra_score,
                statement.eligible,
                statement.ineligible_reason,
                statement.total_amount,
                statement.lines,
            ),
        }


# --- the redemption lifecycle ---------------------------------------------------------------------


def _handlers(make_user):
    out = []
    for name in ("a", "b", "c"):
        email = f"ops-{name}-num@example.com"
        user = make_user(roles.EMPLOYEE, email=email)
        EmployeeFactory(user=user, email=email, department=Department.objects.get(code="OPS"))
        out.append(user)
    return out


def _full_lifecycle(people, client, handlers):  # noqa: F811
    """Every kind of redemption action, inside the measured month (20 Nov 2026)."""
    ops_a, ops_b, ops_c = handlers
    rm = people["rm"].user

    def execute(request, amount, ref, **kw):
        return executions.record_execution(
            actor=kw.pop("by", ops_b),
            request_id=request.pk,
            amount=amount,
            execution_date=date(2026, 11, 20),
            reference=ref,
        )

    def verify(ex, by=ops_c, **kw):
        return executions.verify_execution(actor=by, execution_id=ex.pk, version=ex.version, **kw)

    with at(2026, 11, 20, 10, 0):
        req = services.create_request(
            actor=rm,
            client_id=client.pk,
            product_category="LUMPSUM_MF",
            requested_amount="900000",
            note="Needs cash",
        )
        req = services.approve(
            actor=ops_a, request_id=req.pk, version=req.version, approved_amount="800000"
        )
        first = verify(execute(req, "300000", "NUM 1"))
        second = execute(req, "200000", "NUM 2")
        executions.reject_execution(
            actor=ops_c,
            execution_id=second.pk,
            version=second.version,
            reason="Amount differs from the statement",
        )
        third = verify(execute(req, "100000", "NUM 3"))
        executions.void_execution(
            actor=ops_b,
            execution_id=third.pk,
            version=third.version,
            reason="Verified against the wrong folio",
        )
        own = execute(req, "50000", "NUM 4", by=ops_a)
        verify(own, by=ops_a, **GOOD_EXCEPTION)  # a recorded same-person exception
        services.close(
            actor=ops_a, request_id=req.pk, version=req.version, reason="Client has what they need"
        )
        assert first.status == "VERIFIED"
        # an already-executed redemption, recorded with its prior external authorization
        done = services.create_request(
            actor=ops_a,
            client_id=client.pk,
            product_category="PMS",
            requested_amount="400000",
            source="OPS_RECORDED_EXECUTED",
            prior_auth_ref="Signed form 12",
            prior_auth_date=date(2026, 11, 10),
        )
        done = services.approve(
            actor=ops_b, request_id=done.pk, version=done.version, approved_amount="400000"
        )
        executions.record_execution(
            actor=ops_b,
            request_id=done.pk,
            amount="400000",
            execution_date=date(2026, 11, 12),
            reference="NUM 5",
        )
        # a returned, resubmitted and finally cancelled request
        extra = services.create_request(
            actor=rm, client_id=client.pk, product_category="AIF", requested_amount="10000"
        )
        extra = services.return_for_correction(
            actor=ops_a, request_id=extra.pk, version=extra.version, reason="Please correct"
        )
        extra = services.resubmit(
            actor=rm, request_id=extra.pk, version=extra.version, requested_amount="12000"
        )
        services.cancel(
            actor=rm, request_id=extra.pk, version=extra.version, reason="Client changed their mind"
        )


# --- the tests --------------------------------------------------------------------------------


def test_the_dataset_gives_every_metric_a_real_input(people):  # noqa: F811
    _build_dataset(people)
    values = _measure_all(people)
    assert values["RM_R01"].actual == Fraction(128000)  # 120000 + 5000 + 2000 + 1000 SIP
    assert values["RM_R02"].actual == Fraction(2600000)
    assert values["RM_R04"].actual == Fraction(3100000)
    informative = [c for c in CODES if values[c].applicable]
    missing = {c: values[c].na_reason for c in CODES if not values[c].applicable}
    assert len(informative) >= 13, missing


def test_r01_to_r16_are_exactly_equal_after_a_complete_redemption_lifecycle(  # noqa: F811
    people,
    make_user,
):
    client = _build_dataset(people)
    before = _comparable(_measure_all(people))
    _full_lifecycle(people, client, _handlers(make_user))
    after = _comparable(_measure_all(people))
    assert set(after) == set(CODES) == set(before)
    for code in CODES:
        assert after[code] == before[code], code  # value, N/A reason and evidence counts


def test_the_full_kra_preview_is_exactly_equal_after_the_lifecycle(people, make_user):  # noqa: F811
    client = _build_dataset(people)
    before = _preview(people)
    _full_lifecycle(people, client, _handlers(make_user))
    assert _preview(people) == before


def test_the_incentive_figures_are_exactly_equal_after_the_lifecycle(  # noqa: F811
    people,  # noqa: F811
    make_user,
    boss,
    active_plan,
):
    client = _build_dataset(people)
    before = _incentive_figures(people, boss, active_plan)
    assert before["lines"] and any(Fraction(line["payout"]) > 0 for line in before["lines"]), (
        "the dataset must produce real payouts for the comparison to mean anything"
    )
    _full_lifecycle(people, client, _handlers(make_user))
    after = _incentive_figures(people, boss, active_plan)
    assert after == before


def test_the_comparison_is_not_vacuous_a_real_verified_inflow_changes_the_figures(  # noqa: F811
    people,  # noqa: F811
    boss,
    active_plan,
):
    client = _build_dataset(people)
    metrics_before = _comparable(_measure_all(people))
    incentives_before = _incentive_figures(people, boss, active_plan)
    _verified_txn(
        people, client, "SIP", "50000", date(2026, 11, 15), frequency="MONTHLY", ref="N-SIP-CONTROL"
    )
    assert _comparable(_measure_all(people))["RM_R01"] != metrics_before["RM_R01"]
    assert _incentive_figures(people, boss, active_plan) != incentives_before
