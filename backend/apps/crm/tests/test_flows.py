# ruff: noqa: F401, F811  (shared fixtures are imported, then requested by name)
"""Phase 3: GET /api/v1/crm/flows/ - read-only verified-transaction flows (31 Oct 2026).

Only VERIFIED LUMPSUM_MF / PMS / AIF / BONDS count as investment inflows. SIP (run-rate),
insurance, loan and unclassified business stay separate. Outflows are "not recorded" and Net Flow
"unavailable" - never zero. As-of reports rebuild the state from verified_at / reversed_at. RM
attribution is the RM stored on the transaction. Scope is the transaction list's own."""

from datetime import UTC, date, datetime, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal

import pytest
import time_machine
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounts import roles
from apps.clients import services as client_services
from apps.core.timeutils import IST
from apps.crm.models import BusinessTransaction, ProductCategory
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db
URL = "/api/v1/crm/flows/"
D = Decimal
WIDE = {"start_date": "2026-01-01", "end_date": "2026-12-31"}


def ist(*parts):
    return datetime(*parts, tzinfo=IST)


def _txn(
    client,
    category,
    amount,
    day,
    *,
    status="VERIFIED",
    verifier=None,
    verified_at=None,
    reversed_at=None,
    ref=None,
    annualized=None,
    frequency="ONE_TIME",
    emp=None,
):
    """A transaction written directly (so verified_at / reversed_at are exact); the service
    rules are covered by crm/tests/test_crm.py."""
    emp = emp or client.assigned_rm
    cat = ProductCategory.objects.get(code=category)
    extra = {}
    if status in ("VERIFIED", "REVERSED", "REJECTED"):
        extra.update(
            verified_by=verifier,
            verified_at=verified_at or ist(day.year, day.month, day.day, 12, 0),
        )
    if status in ("VERIFIED", "REVERSED"):
        extra.update(evidence_ref="EVD-1")
    if status == "REJECTED":
        extra.update(decision_note="Not supported")
    if status == "REVERSED":
        extra.update(
            reversed_by=verifier,
            reversed_at=reversed_at or ist(2026, 10, 20, 12, 0),
            reversal_reason="Entered in error",
        )
    return BusinessTransaction.objects.create(
        client=client,
        rm=emp,
        product_category=cat,
        transaction_date=day,
        amount=D(amount),
        annualized_amount=D(annualized or amount),
        frequency=frequency,
        external_ref=ref or f"{category}-{amount}-{day}-{status}",
        submitted_by=verifier,
        status=status,
        **extra,
    )


def _get(c, **params):
    r = c.get(URL, params)
    assert r.status_code == 200, r.content
    return r.json()


@pytest.fixture
def admin(admin_user):
    return admin_user


@pytest.fixture
def book(client_obj, admin, rm_emp):
    """One client of rm1 with a verified transaction in every classification."""
    c = client_obj
    rows = {
        "mf": _txn(c, "LUMPSUM_MF", "100000", date(2026, 10, 5), verifier=admin),
        "pms": _txn(c, "PMS", "250000", date(2026, 10, 6), verifier=admin),
        "aif": _txn(c, "AIF", "300000", date(2026, 10, 7), verifier=admin),
        "bonds": _txn(c, "BONDS", "50000", date(2026, 10, 8), verifier=admin),
        "sip": _txn(
            c,
            "SIP",
            "5000",
            date(2026, 10, 9),
            verifier=admin,
            frequency="MONTHLY",
            annualized="60000",
        ),
        "health": _txn(c, "HEALTH_INS", "20000", date(2026, 10, 10), verifier=admin),
        "life": _txn(
            c,
            "LIFE_INS",
            "10000",
            date(2026, 10, 11),
            verifier=admin,
            frequency="QUARTERLY",
            annualized="40000",
        ),
        "loan": _txn(c, "LOAN", "700000", date(2026, 10, 12), verifier=admin),
        "other": _txn(c, "OTHER", "1234", date(2026, 10, 13), verifier=admin),
    }
    return rows


# --- classification ---------------------------------------------------------------------------


def test_only_verified_investment_categories_are_investment_inflows(client_for, rm_emp, book):
    body = _get(client_for(rm_emp.user), **WIDE)
    inflows = body["investment_inflows"]
    assert D(inflows["total"]) == D("700000") and inflows["count"] == 4
    assert {c["category"]: D(c["total"]) for c in inflows["by_category"]} == {
        "LUMPSUM_MF": D("100000"),
        "PMS": D("250000"),
        "AIF": D("300000"),
        "BONDS": D("50000"),
    }
    ids = {t["id"] for t in inflows["transactions"]}
    assert ids == {book[k].pk for k in ("mf", "pms", "aif", "bonds")}


def test_sip_is_a_separate_run_rate_never_added_to_inflows(client_for, rm_emp, book):
    body = _get(client_for(rm_emp.user), **WIDE)
    assert D(body["sip_run_rate"]["monthly_run_rate_total"]) == D("5000")
    assert body["sip_run_rate"]["count"] == 1
    assert "not cash received" in body["sip_run_rate"]["definition"].lower()
    assert D(body["investment_inflows"]["total"]) == D("700000")  # SIP not included


def test_insurance_and_loan_are_separate_business_booked_figures(client_for, rm_emp, book):
    body = _get(client_for(rm_emp.user), **WIDE)
    insurance, loan = body["insurance_booked"], body["loan_booked"]
    assert D(insurance["premium_total"]) == D("30000") and insurance["count"] == 2
    assert D(insurance["annualized_premium_total"]) == D("60000")  # 20000 + 40000 annualised
    assert {c["category"] for c in insurance["by_category"]} == {"HEALTH_INS", "LIFE_INS"}
    assert D(loan["total"]) == D("700000") and loan["count"] == 1
    assert D(body["investment_inflows"]["total"]) == D("700000")  # a loan is not an inflow


def test_other_is_unclassified_and_is_never_an_inflow(client_for, rm_emp, book):
    body = _get(client_for(rm_emp.user), **WIDE)
    assert D(body["unclassified_business"]["total"]) == D("1234")
    assert [t["category"] for t in body["unclassified_business"]["transactions"]] == ["OTHER"]
    all_inflow_ids = {t["id"] for t in body["investment_inflows"]["transactions"]}
    assert book["other"].pk not in all_inflow_ids


# --- eligibility ------------------------------------------------------------------------------


def test_submitted_rejected_and_reversed_transactions_are_excluded(
    client_for, rm_emp, client_obj, admin
):
    _txn(client_obj, "PMS", "10", date(2026, 10, 5), verifier=admin)
    _txn(client_obj, "PMS", "20", date(2026, 10, 5), status="SUBMITTED", verifier=admin)
    _txn(client_obj, "PMS", "30", date(2026, 10, 5), status="REJECTED", verifier=admin)
    _txn(client_obj, "PMS", "40", date(2026, 10, 5), status="REVERSED", verifier=admin)
    body = _get(client_for(rm_emp.user), **WIDE)
    assert D(body["investment_inflows"]["total"]) == D("10")
    assert body["investment_inflows"]["count"] == 1
    # a reversal is a correction, not a redemption: outflows stay "not recorded"
    assert body["outflows"]["total"] is None


def test_the_period_uses_the_transaction_date(client_for, rm_emp, client_obj, admin):
    _txn(client_obj, "PMS", "10", date(2026, 9, 30), verifier=admin)
    _txn(client_obj, "PMS", "20", date(2026, 10, 1), verifier=admin)
    _txn(client_obj, "PMS", "40", date(2026, 10, 31), verifier=admin)
    _txn(client_obj, "PMS", "80", date(2026, 11, 1), verifier=admin)
    body = _get(client_for(rm_emp.user), start_date="2026-10-01", end_date="2026-10-31")
    assert D(body["investment_inflows"]["total"]) == D("60")  # both boundary days included


def test_the_default_period_is_the_current_ist_month(client_for, rm_emp, client_obj, admin):
    _txn(client_obj, "PMS", "10", date(2026, 10, 31), verifier=admin)
    _txn(client_obj, "PMS", "20", date(2026, 11, 1), verifier=admin)
    with time_machine.travel(datetime(2026, 10, 31, 19, 0, tzinfo=UTC), tick=False):
        c = client_for(rm_emp.user)  # 00:30 IST on 1 Nov
        body = _get(c)
    assert body["scope"]["start_date"] == "2026-11-01" and body["scope"]["end_date"] == "2026-11-30"
    assert D(body["investment_inflows"]["total"]) == D("20")


# --- as-of reporting --------------------------------------------------------------------------


def test_an_as_of_report_before_a_reversal_still_includes_the_transaction(
    client_for, rm_emp, client_obj, admin
):
    txn = _txn(
        client_obj,
        "BONDS",
        "100",
        date(2026, 10, 1),
        status="REVERSED",
        verifier=admin,
        verified_at=ist(2026, 10, 2, 10, 0),
        reversed_at=ist(2026, 10, 20, 10, 0),
    )
    c = client_for(rm_emp.user)
    before = _get(c, as_of="2026-10-10", **WIDE)
    assert [t["id"] for t in before["investment_inflows"]["transactions"]] == [txn.pk]
    assert before["investment_inflows"]["transactions"][0]["reversed_at"] is not None
    after = _get(c, as_of="2026-10-20", **WIDE)  # reversed on that day: no longer counts
    assert after["investment_inflows"]["count"] == 0
    assert _get(c, **WIDE)["investment_inflows"]["count"] == 0  # current: reversed


def test_an_as_of_report_excludes_what_was_not_yet_verified(client_for, rm_emp, client_obj, admin):
    _txn(
        client_obj,
        "BONDS",
        "100",
        date(2026, 10, 1),
        verifier=admin,
        verified_at=ist(2026, 10, 9, 10, 0),
    )
    c = client_for(rm_emp.user)
    assert _get(c, as_of="2026-10-08", **WIDE)["investment_inflows"]["count"] == 0
    assert _get(c, as_of="2026-10-09", **WIDE)["investment_inflows"]["count"] == 1


def test_an_as_of_report_never_counts_a_rejected_transaction(client_for, rm_emp, client_obj, admin):
    _txn(client_obj, "BONDS", "100", date(2026, 10, 1), status="REJECTED", verifier=admin)
    assert (
        _get(client_for(rm_emp.user), as_of="2026-10-30", **WIDE)["investment_inflows"]["count"]
        == 0
    )


def test_the_as_of_cutoff_follows_the_ist_day(client_for, rm_emp, client_obj, admin):
    """A date means the END of that IST day: 23:50 IST on 30 Sep (18:20 UTC) is inside it,
    00:10 IST on 1 Oct (18:40 UTC, still 30 Sep in UTC) is not."""
    inside = _txn(
        client_obj,
        "BONDS",
        "1",
        date(2026, 9, 20),
        verifier=admin,
        ref="IN",
        verified_at=datetime(2026, 9, 30, 18, 20, tzinfo=UTC),
    )
    outside = _txn(
        client_obj,
        "BONDS",
        "2",
        date(2026, 9, 20),
        verifier=admin,
        ref="OUT",
        verified_at=datetime(2026, 9, 30, 18, 40, tzinfo=UTC),
    )
    c = client_for(rm_emp.user)
    ids = lambda **p: {  # noqa: E731
        t["id"] for t in _get(c, **p)["investment_inflows"]["transactions"]
    }
    assert ids(as_of="2026-09-30", **WIDE) == {inside.pk}
    assert ids(as_of="2026-10-01", **WIDE) == {inside.pk, outside.pk}
    assert ids(as_of="2026-09-30T23:55:00", **WIDE) == {inside.pk}  # a naive date-time is IST


def test_an_as_of_report_changes_no_transaction(client_for, rm_emp, client_obj, admin):
    _txn(client_obj, "BONDS", "100", date(2026, 10, 1), verifier=admin)
    before = list(BusinessTransaction.objects.values())
    _get(client_for(rm_emp.user), as_of="2026-10-30", **WIDE)
    assert list(BusinessTransaction.objects.values()) == before


# --- month / quarter --------------------------------------------------------------------------


def test_quarterly_series_follows_calendar_quarters(client_for, rm_emp, client_obj, admin):
    for day, amount in (
        (date(2026, 9, 30), "1"),
        (date(2026, 10, 1), "2"),
        (date(2026, 12, 31), "4"),
        (date(2027, 1, 1), "8"),
    ):
        _txn(client_obj, "PMS", amount, day, verifier=admin)
    body = _get(
        client_for(rm_emp.user), start_date="2026-07-01", end_date="2027-03-31", group_by="quarter"
    )
    periods = {p["label"]: p for p in body["periods"]}
    assert list(periods) == ["Q3 2026 (Jul–Sep)", "Q4 2026 (Oct–Dec)", "Q1 2027 (Jan–Mar)"]
    totals = [D(p["investment_inflows"]["total"]) for p in periods.values()]
    assert totals == [D("1"), D("6"), D("8")]
    assert D(body["investment_inflows"]["total"]) == D("15")  # the series reconciles with the total


def test_monthly_series_includes_empty_months_and_clips_the_ends(
    client_for, rm_emp, client_obj, admin
):
    _txn(client_obj, "PMS", "5", date(2026, 10, 15), verifier=admin)
    _txn(client_obj, "PMS", "7", date(2026, 12, 15), verifier=admin)
    body = _get(
        client_for(rm_emp.user), start_date="2026-10-10", end_date="2026-12-20", group_by="month"
    )
    assert [p["label"] for p in body["periods"]] == ["Oct 2026", "Nov 2026", "Dec 2026"]
    assert body["periods"][0]["start_date"] == "2026-10-10"
    assert body["periods"][2]["end_date"] == "2026-12-20"
    assert [p["investment_inflows"]["count"] for p in body["periods"]] == [1, 0, 1]


# --- attribution ------------------------------------------------------------------------------


def test_the_stored_rm_is_kept_after_the_client_is_reassigned(
    client_for, rm_emp, rm2_emp, client_obj, admin
):
    txn = _txn(client_obj, "PMS", "100", date(2026, 10, 5), verifier=admin)
    client_services.reassign(
        actor=admin, client_id=client_obj.pk, rm_id=rm2_emp.pk, reason="Territory change"
    )
    body = _get(client_for(admin), **WIDE)
    assert [(r["rm"], D(r["total"])) for r in body["investment_inflows"]["by_rm"]] == [
        (rm_emp.pk, D("100"))
    ]  # not the client's current RM
    assert body["investment_inflows"]["transactions"][0]["rm"] == rm_emp.pk
    BusinessTransaction.objects.get(pk=txn.pk)
    assert _get(client_for(rm2_emp.user), **WIDE)["investment_inflows"]["count"] == 0
    assert _get(client_for(rm_emp.user), **WIDE)["investment_inflows"]["count"] == 1


def test_verification_lag_is_informational_only(client_for, rm_emp, client_obj, admin):
    _txn(
        client_obj,
        "PMS",
        "100",
        date(2026, 10, 1),
        verifier=admin,
        verified_at=ist(2026, 10, 10, 12, 0),
    )
    row = _get(client_for(rm_emp.user), **WIDE)["investment_inflows"]["transactions"][0]
    assert row["verification_lag_days"] == 9 and row["rm"] == rm_emp.pk


# --- permissions and filters ------------------------------------------------------------------


@pytest.fixture
def two_rms(client_obj, rm_emp, rm2_emp, admin):
    from apps.clients.models import Client

    other = Client.objects.create(
        client_code="OTHER-1",
        name="Other Client",
        mobile_raw="OTH1",
        mobile_normalized="OTH1",
        assigned_rm=rm2_emp,
        onboarded_at=ist(2026, 5, 1, 10, 0),
        created_by=rm2_emp.user,
    )
    mine = _txn(client_obj, "PMS", "100", date(2026, 10, 5), verifier=admin)
    theirs = _txn(other, "PMS", "900", date(2026, 10, 5), verifier=admin)
    return {"mine": mine, "theirs": theirs, "other": other}


def test_an_rm_sees_only_their_own_transactions(client_for, rm_emp, rm2_emp, two_rms):
    mine = _get(client_for(rm_emp.user), **WIDE)["investment_inflows"]
    theirs = _get(client_for(rm2_emp.user), **WIDE)["investment_inflows"]
    assert [t["id"] for t in mine["transactions"]] == [two_rms["mine"].pk]
    assert [t["id"] for t in theirs["transactions"]] == [two_rms["theirs"].pk]


def test_client_and_rm_filters_never_widen_the_scope(
    client_for, rm_emp, rm2_emp, two_rms, client_obj
):
    c = client_for(rm_emp.user)
    asked_for_other_rm = _get(c, rm=rm2_emp.pk, **WIDE)
    assert asked_for_other_rm["investment_inflows"]["count"] == 0
    asked_for_other_client = _get(c, client=two_rms["other"].pk, **WIDE)
    assert asked_for_other_client["investment_inflows"]["count"] == 0
    assert _get(c, client=client_obj.pk, **WIDE)["investment_inflows"]["count"] == 1


def test_an_admin_sees_everything_and_can_narrow(client_for, admin, rm_emp, rm2_emp, two_rms):
    c = client_for(admin)
    assert _get(c, **WIDE)["investment_inflows"]["count"] == 2
    assert _get(c, rm=rm2_emp.pk, **WIDE)["investment_inflows"]["count"] == 1
    narrowed = _get(c, client=two_rms["other"].pk, **WIDE)["investment_inflows"]
    assert [t["id"] for t in narrowed["transactions"]] == [two_rms["theirs"].pk]
    one_category = _get(c, category="AIF", **WIDE)
    assert one_category["investment_inflows"]["count"] == 0


@pytest.mark.parametrize(
    "role", [roles.HR, roles.EMPLOYEE, roles.OPERATIONS_MANAGER, roles.DIGITAL_MARKETING_EXECUTIVE]
)
def test_roles_with_no_transaction_access_are_refused(client_for, make_user, role, two_rms):
    user = make_user(role, email=f"{role.replace(' ', '').lower()}@example.com")
    assert client_for(user).get(URL, WIDE).status_code == 403


def test_the_endpoint_needs_a_login(api_client, two_rms):
    assert api_client.get(URL, WIDE).status_code in (401, 403)


def test_a_department_verifier_sees_only_its_buckets(client_for, make_user, two_rms, admin):
    from apps.org.models import Department

    ins = make_user(roles.EMPLOYEE, email="ins@example.com")
    EmployeeFactory(user=ins, email=ins.email, department=Department.objects.get(code="INS"))
    client_obj = two_rms["mine"].client
    _txn(client_obj, "LIFE_INS", "500", date(2026, 10, 6), verifier=admin)
    body = _get(client_for(ins), **WIDE)  # the existing transaction list's department scope
    assert body["investment_inflows"]["count"] == 0
    assert body["insurance_booked"]["count"] == 1


def test_bad_filters_are_validation_errors(client_for, rm_emp, two_rms):
    c = client_for(rm_emp.user)
    for params in (
        {"category": "NOPE"},
        {"start_date": "2026-10-01"},
        {"start_date": "2026-10-10", "end_date": "2026-10-01"},
        {"as_of": "yesterday"},
        {"group_by": "week"},
        {"start_date": "2000-01-01", "end_date": "2026-12-31", "group_by": "month"},
    ):
        assert c.get(URL, params).status_code == 400, params


# --- totals, empty states, net flow -----------------------------------------------------------


def test_totals_reconcile_with_the_underlying_rows(client_for, admin, book, rm_emp):
    body = _get(client_for(admin), **WIDE)
    eligible = BusinessTransaction.objects.filter(status="VERIFIED", transaction_date__year=2026)
    for name, categories in (
        ("investment_inflows", ("LUMPSUM_MF", "PMS", "AIF", "BONDS")),
        ("sip_run_rate", ("SIP",)),
        ("loan_booked", ("LOAN",)),
        ("insurance_booked", ("HEALTH_INS", "LIFE_INS")),
        ("unclassified_business", ("OTHER",)),
    ):
        section = body[name]
        expected = sum(
            (t.amount for t in eligible.filter(product_category__code__in=categories)), D("0")
        )
        assert D(section["total"]) == expected, name
        assert sum(D(x["total"]) for x in section["by_category"]) == expected
        assert sum(D(x["total"]) for x in section["by_client"]) == expected
        assert sum(D(x["total"]) for x in section["by_rm"]) == expected
        assert sum(D(t["amount"]) for t in section["transactions"]) == expected
        assert section["count"] == len(section["transactions"])


def test_an_empty_period_shows_counts_of_zero_and_never_a_zero_outflow(
    client_for, rm_emp, client_obj
):
    body = _get(client_for(rm_emp.user), **WIDE)
    assert body["investment_inflows"]["count"] == 0
    assert body["investment_inflows"]["transactions"] == []
    assert body["outflows"]["status"] == "NOT_RECORDED" and body["outflows"]["total"] is None
    assert body["net_flow"]["value"] is None


def test_net_flow_stays_unavailable_even_with_inflows(client_for, rm_emp, book):
    body = _get(client_for(rm_emp.user), **WIDE)
    assert D(body["investment_inflows"]["total"]) > 0
    assert body["net_flow"] == {
        "status": "UNAVAILABLE",
        "label": "Unavailable — outflow data not recorded",
        "value": None,
    }
    assert body["outflows"]["label"] == "Not recorded"
    assert "not total portfolio valuation" in body["notice"].lower()


# --- read-only, KRA untouched, queries --------------------------------------------------------


def test_the_endpoint_is_read_only(client_for, admin, book):
    c = client_for(admin)
    for method in ("post", "put", "patch", "delete"):
        assert getattr(c, method)(URL, {}, format="json").status_code == 405
    count = BusinessTransaction.objects.count()
    _get(c, **WIDE)
    assert BusinessTransaction.objects.count() == count


def test_the_report_does_not_change_any_kra_metric(client_for, rm_emp, admin, book):
    from apps.crm import dashboards
    from apps.performance import metrics

    def snapshot():
        ctx = dashboards.month_context(rm_emp, 2026, 10, now=ist(2026, 11, 2, 9, 0))
        return {
            code: metrics.compute(code, ctx).actual
            for code in ("RM_R01", "RM_R02", "RM_R03", "RM_R04", "RM_R13")
        }

    before = snapshot()
    _get(client_for(admin), **WIDE)
    assert snapshot() == before
    assert before["RM_R02"] == 700000  # R02 still reads the verified lumpsum bucket as before


def _queries(c, **params):
    with CaptureQueriesContext(connection) as ctx:
        assert c.get(URL, {**WIDE, **params}).status_code == 200
    return len(ctx)


def test_the_number_of_queries_does_not_grow_with_the_number_of_transactions(
    client_for, admin, client_obj
):
    c = client_for(admin)
    _txn(client_obj, "PMS", "1", date(2026, 10, 1), verifier=admin)
    small = _queries(c, group_by="month")
    for i in range(30):
        _txn(
            client_obj,
            ("PMS", "AIF", "SIP", "LOAN", "OTHER", "HEALTH_INS")[i % 6],
            str(i + 2),
            date(2026, 10, 1) + timedelta(days=i % 28),
            verifier=admin,
            ref=f"R{i}",
            frequency="MONTHLY" if i % 6 == 2 else "ONE_TIME",
        )
    assert _queries(c, group_by="month") == small
