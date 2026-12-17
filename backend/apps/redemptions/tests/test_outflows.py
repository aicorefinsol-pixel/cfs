"""Phase 5, package 4: the redemption outflow ledger and the Flow Report's outflow / Net Flow
extension. Only VERIFIED executions of the configured categories are outflows (one execution, one
row); the RM is the request's frozen RM; a void leaves the current totals and the as-of view uses
the real verification and void times; coverage follows OUTFLOW_RECORDING_START (6 Nov 2026):
NOT_RECORDED before it, PARTIAL across it, RECORDED from it. While REDEMPTIONS_ENABLED is off the
report is byte-for-byte what it was. Time is controlled (time_machine); nothing reads the clock."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
import time_machine

from apps.accounts import roles
from apps.clients import services as client_services
from apps.clients.models import PortfolioChange, PortfolioValue
from apps.core.timeutils import IST
from apps.crm import flows
from apps.crm.tests.test_flows import _txn
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.redemptions import outflows
from apps.redemptions.errors import DuplicateReference, RedemptionStateError
from apps.redemptions.models import PortfolioUpdateItem
from apps.redemptions.tests.exec_helpers import rec, reject, verify, void
from apps.redemptions.tests.pu_helpers import approved_request_for, at, verified_execution

pytestmark = pytest.mark.django_db
URL = "/api/v1/crm/flows/"
D = Decimal
NOV = {"start_date": date(2026, 11, 6), "end_date": date(2026, 11, 30)}
NOV_HTTP = {"start_date": "2026-11-06", "end_date": "2026-11-30"}


def ist(*parts):
    return datetime(*parts, tzinfo=IST)


@pytest.fixture
def enabled(settings):
    settings.REDEMPTIONS_ENABLED = True
    settings.OUTFLOW_RECORDING_START = date(2026, 11, 6)


@pytest.fixture
def handlers(ops_a, ops_b, ops_c):
    return ops_a, ops_b, ops_c


def report(user, *, when=24 * 20, **kwargs):
    """The Flow Report at a controlled instant (default 10 Dec 2026)."""
    params = {**NOV, **kwargs}
    with at(when):
        return flows.report(user, **params)


# --- the switch ------------------------------------------------------------------------------


def test_with_the_switch_off_the_report_is_exactly_what_it_was(
    kyc_client, rm_emp, handlers, admin_user, settings
):
    settings.OUTFLOW_RECORDING_START = date(2026, 11, 6)
    settings.REDEMPTIONS_ENABLED = False
    with at(0):
        verified_execution(rm_emp, kyc_client, handlers, "UTR OF0")
    body = report(admin_user, group_by="month")
    assert body["outflows"] == flows.OUTFLOWS and body["net_flow"] == flows.NET_FLOW
    assert body["outflows"]["status"] == "NOT_RECORDED" and body["outflows"]["total"] is None
    assert all("outflows" not in period for period in body["periods"])


def test_the_inflow_sections_are_identical_whether_or_not_outflows_are_on(
    kyc_client, rm_emp, handlers, admin_user, settings
):
    settings.OUTFLOW_RECORDING_START = date(2026, 11, 6)
    for category, amount, day in (
        ("LUMPSUM_MF", "100000", 10),
        ("PMS", "250000", 11),
        ("SIP", "5000", 12),
        ("HEALTH_INS", "20000", 13),
    ):
        _txn(kyc_client, category, amount, date(2026, 11, day), verifier=admin_user)
    with at(0):
        verified_execution(rm_emp, kyc_client, handlers, "UTR OF00")
    settings.REDEMPTIONS_ENABLED = False
    off = report(admin_user, group_by="month")
    settings.REDEMPTIONS_ENABLED = True
    on = report(admin_user, group_by="month")
    for key in (*flows.SECTIONS, "scope", "notice"):
        assert on[key] == off[key], key
    for period_on, period_off in zip(on["periods"], off["periods"], strict=True):
        assert {k: v for k, v in period_on.items() if k not in ("outflows", "net_flow")} == (
            period_off
        )


# --- the ledger ------------------------------------------------------------------------------


def test_a_verified_execution_is_one_outflow_with_its_frozen_references(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    with at(0):
        ex = verified_execution(rm_emp, kyc_client, handlers, "UTR OF1", amount="40000")
    out = report(admin_user)["outflows"]
    assert out["status"] == "RECORDED" and out["total"] == "40000.00" and out["count"] == 1
    row = out["transactions"][0]
    assert row["id"] == ex.pk and row["reference"] == "UTR OF1" and row["amount"] == "40000.00"
    assert row["client"] == kyc_client.pk and row["client_code"] == kyc_client.client_code
    assert row["rm"] == rm_emp.pk and row["rm_name"] == rm_emp.full_name
    assert row["category"] == "LUMPSUM_MF" and row["status"] == "VERIFIED"
    assert row["execution_date"] == "2026-11-20" and row["voided_at"] is None
    assert row["verified_at"] == ex.verified_at.isoformat()


def test_only_verified_executions_count(kyc_client, rm_emp, handlers, admin_user, enabled):
    with at(0):
        req = approved_request_for(rm_emp, kyc_client, handlers[0])
        rec(handlers[1], req, "10000", "UTR OF2")  # RECORDED: awaiting verification
        reject(handlers[2], rec(handlers[1], req, "20000", "UTR OF3"))  # REJECTED
        verify(handlers[2], rec(handlers[1], req, "30000", "UTR OF4"))  # VERIFIED
    out = report(admin_user)["outflows"]
    assert out["total"] == "30000.00" and out["count"] == 1


def test_a_duplicate_verification_or_reference_never_double_counts(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    with at(0):
        ex = verified_execution(rm_emp, kyc_client, handlers, "UTR OF5", amount="40000")
        with pytest.raises(RedemptionStateError):
            verify(handlers[2], ex)  # already verified
        with pytest.raises(DuplicateReference):
            rec(handlers[1], ex.request, "10000", "utr  of5")  # the same reference again
    out = report(admin_user)["outflows"]
    assert out["total"] == "40000.00" and out["count"] == 1
    assert len(out["transactions"]) == 1  # the portfolio-update items / events add no rows
    assert PortfolioUpdateItem.objects.count() == 1


def test_a_void_leaves_the_current_totals_but_not_the_history(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    with at(0):
        kept = verified_execution(rm_emp, kyc_client, handlers, "UTR OF6", amount="10000")
        gone = verified_execution(rm_emp, kyc_client, handlers, "UTR OF7", amount="40000")
    with at(48):
        void(handlers[1], gone)
    out = report(admin_user)["outflows"]
    assert out["total"] == "10000.00" and [t["id"] for t in out["transactions"]] == [kept.pk]
    gone.refresh_from_db()
    assert gone.status == "VOIDED" and gone.verified_at and gone.voided_at  # nothing rewritten


def test_the_as_of_view_uses_the_real_verification_and_void_times(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    with at(0):  # verified Fri 20 Nov, 10:00 IST
        ex = verified_execution(rm_emp, kyc_client, handlers, "UTR OF8", amount="40000")
    with at(48):  # voided Sun 22 Nov, 10:00 IST
        void(handlers[1], ex)

    def at_cutoff(*when):
        return report(admin_user, when=24 * 20, as_of=ist(*when))["outflows"]

    assert at_cutoff(2026, 11, 19, 12)["total"] == "0"  # before it was verified
    assert at_cutoff(2026, 11, 20, 9, 59)["count"] == 0  # a minute before
    assert at_cutoff(2026, 11, 20, 10, 1)["total"] == "40000.00"  # verified, not yet voided
    assert at_cutoff(2026, 11, 22, 9, 59)["total"] == "40000.00"
    assert at_cutoff(2026, 11, 22, 10, 1)["total"] == "0"  # voided by the cutoff
    assert report(admin_user)["outflows"]["total"] == "0"  # and the current view


# --- recording coverage ----------------------------------------------------------------------


def _two(kyc_client, rm_emp, handlers):
    with at(-24 * 14):  # 6 Nov 2026, the first recorded day
        first = verified_execution(rm_emp, kyc_client, handlers, "UTR OC1", amount="10000")
    with at(0):
        second = verified_execution(rm_emp, kyc_client, handlers, "UTR OC2", amount="20000")
    assert first.execution_date == date(2026, 11, 6)
    return first, second


def test_a_period_before_the_recording_start_is_not_recorded_never_zero(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    _two(kyc_client, rm_emp, handlers)
    for start, end in (
        (date(2026, 10, 1), date(2026, 11, 5)),
        (date(2026, 11, 5), date(2026, 11, 5)),
    ):
        body = report(admin_user, start_date=start, end_date=end)
        assert body["outflows"]["status"] == "NOT_RECORDED"
        assert body["outflows"]["total"] is None and body["outflows"]["count"] is None
        assert body["outflows"]["transactions"] == []
        assert body["net_flow"]["status"] == "UNAVAILABLE" and body["net_flow"]["value"] is None


def test_the_recording_start_day_itself_is_recorded(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    _two(kyc_client, rm_emp, handlers)
    body = report(admin_user, start_date=date(2026, 11, 6), end_date=date(2026, 11, 6))
    assert body["outflows"]["status"] == "RECORDED"
    assert body["outflows"]["count"] == 1 and body["outflows"]["total"] == "10000.00"


def test_a_period_crossing_the_start_is_partial_and_says_so(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    _two(kyc_client, rm_emp, handlers)
    _txn(kyc_client, "LUMPSUM_MF", "100000", date(2026, 10, 20), verifier=admin_user)
    body = report(admin_user, start_date=date(2026, 10, 1), end_date=date(2026, 11, 30))
    assert body["outflows"]["status"] == "PARTIAL" and body["outflows"]["label"] == (
        "Partially recorded"
    )
    assert body["outflows"]["total"] == "30000.00" and body["outflows"]["count"] == 2
    assert "incomplete" in body["outflows"]["note"]
    assert body["outflows"]["recording_start"] == "2026-11-06"
    assert body["net_flow"]["status"] == "PARTIAL" and body["net_flow"]["value"] == "70000.00"


def test_a_recorded_period_with_no_redemption_is_a_real_zero(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    _two(kyc_client, rm_emp, handlers)
    body = report(admin_user, start_date=date(2026, 12, 1), end_date=date(2026, 12, 31))
    assert body["outflows"]["status"] == "RECORDED"
    assert body["outflows"]["total"] == "0" and body["outflows"]["count"] == 0
    assert body["net_flow"]["status"] == "AVAILABLE" and body["net_flow"]["value"] == "0"


def test_the_recording_start_is_configurable_and_the_series_marks_each_period(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    _two(kyc_client, rm_emp, handlers)
    body = report(
        admin_user, start_date=date(2026, 10, 15), end_date=date(2026, 12, 15), group_by="month"
    )
    october, november, december = body["periods"]
    assert october["outflows"] == {"status": "NOT_RECORDED", "total": None, "count": None}
    assert october["net_flow"] == {"status": "UNAVAILABLE", "value": None}
    assert november["outflows"] == {"status": "PARTIAL", "total": "30000.00", "count": 2}
    assert december["outflows"] == {"status": "RECORDED", "total": "0", "count": 0}


# --- Net Flow --------------------------------------------------------------------------------


def test_net_flow_is_verified_investment_inflows_minus_verified_outflows(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    for category, amount, day in (("LUMPSUM_MF", "100000", 10), ("PMS", "250000", 11)):
        _txn(kyc_client, category, amount, date(2026, 11, day), verifier=admin_user)
    _txn(kyc_client, "AIF", "999", date(2026, 11, 12), status="SUBMITTED", verifier=admin_user)
    _txn(kyc_client, "BONDS", "888", date(2026, 11, 12), status="REVERSED", verifier=admin_user)
    _txn(kyc_client, "SIP", "5000", date(2026, 11, 13), verifier=admin_user)  # run-rate, not flow
    with at(0):
        verified_execution(rm_emp, kyc_client, handlers, "UTR ON1", amount="40000")
        verified_execution(rm_emp, kyc_client, handlers, "UTR ON2", amount="30000", category="PMS")
    body = report(admin_user)
    assert D(body["investment_inflows"]["total"]) == D("350000")
    assert body["outflows"]["total"] == "70000.00"
    assert body["net_flow"]["status"] == "AVAILABLE" and body["net_flow"]["value"] == "280000.00"
    assert body["net_flow"]["inflows"] == "350000.00" and body["net_flow"]["outflows"] == "70000.00"
    assert {c["category"]: c["total"] for c in body["outflows"]["by_category"]} == {
        "LUMPSUM_MF": "40000.00",
        "PMS": "30000.00",
    }
    pms = report(admin_user, category="PMS")  # one category on both sides
    assert pms["net_flow"]["value"] == "220000.00" and pms["outflows"]["count"] == 1
    assert report(admin_user, category="SIP")["outflows"]["total"] == "0"  # no SIP outflows


def test_only_the_configured_categories_are_outflows_and_net_flow_uses_the_same_ones(
    kyc_client, rm_emp, handlers, admin_user, enabled, settings
):
    _txn(kyc_client, "LUMPSUM_MF", "100000", date(2026, 11, 10), verifier=admin_user)
    _txn(kyc_client, "PMS", "250000", date(2026, 11, 11), verifier=admin_user)
    with at(0):
        verified_execution(rm_emp, kyc_client, handlers, "UTR ON3", amount="40000")
        verified_execution(rm_emp, kyc_client, handlers, "UTR ON4", amount="30000", category="PMS")
    settings.REDEMPTION_PORTFOLIO_UPDATE_CATEGORIES = ["PMS"]
    body = report(admin_user)
    assert body["outflows"]["total"] == "30000.00"
    assert body["net_flow"]["categories"] == ["PMS"] and body["net_flow"]["inflows"] == "250000.00"
    assert body["net_flow"]["value"] == "220000.00"
    assert D(body["investment_inflows"]["total"]) == D("350000")  # the inflow section is untouched


# --- attribution and scope -------------------------------------------------------------------


def test_the_rm_is_the_frozen_rm_of_the_request_even_after_a_reassignment(
    kyc_client, rm_emp, rm2_emp, handlers, admin_user, enabled
):
    with at(0):
        verified_execution(rm_emp, kyc_client, handlers, "UTR OA1", amount="40000")
        client_services.reassign(
            actor=admin_user, client_id=kyc_client.pk, rm_id=rm2_emp.pk, reason="Territory change"
        )
    body = report(admin_user)
    assert [r["rm"] for r in body["outflows"]["by_rm"]] == [rm_emp.pk]
    assert report(admin_user, rm=rm_emp.pk)["outflows"]["count"] == 1
    assert report(admin_user, rm=rm2_emp.pk)["outflows"]["count"] == 0


def test_totals_by_client_and_by_rm(kyc_client, rm_emp, handlers, admin_user, enabled):
    with at(0):
        verified_execution(rm_emp, kyc_client, handlers, "UTR OA2", amount="40000")
        verified_execution(rm_emp, kyc_client, handlers, "UTR OA3", amount="5000")
    out = report(admin_user)["outflows"]
    assert out["by_client"][0]["client_code"] == kyc_client.client_code
    assert out["by_client"][0]["total"] == "45000.00" and out["by_client"][0]["count"] == 2
    assert out["by_rm"][0]["total"] == "45000.00"
    assert report(admin_user, client=kyc_client.pk)["outflows"]["count"] == 2


def _get(user, client_for, **params):
    return client_for(user).get(URL, {**NOV_HTTP, **params})


def test_each_reader_sees_only_what_the_transaction_list_lets_them_see(
    kyc_client, rm_emp, rm2_emp, handlers, admin_user, ops_a, make_user, client_for, enabled
):
    with at(0):
        verified_execution(rm_emp, kyc_client, handlers, "UTR OP1", amount="40000")
    count = lambda response: response.json()["outflows"]["count"]  # noqa: E731
    assert count(_get(rm_emp.user, client_for)) == 1  # the RM of the redemption
    assert count(_get(rm2_emp.user, client_for)) == 0  # another RM: nothing of another RM's
    assert count(_get(admin_user, client_for)) == 1  # a view-all role
    assert count(_get(ops_a, client_for)) == 1  # an Operations (LUMPSUM bucket) verifier
    insurance = make_user(roles.EMPLOYEE, email="ins-verifier@example.com")
    EmployeeFactory(
        user=insurance,
        email="ins-verifier@example.com",
        department=Department.objects.get(code="INS"),
    )
    response = _get(insurance, client_for)  # an insurance verifier: not this bucket
    assert response.status_code == 200 and count(response) == 0
    hr = make_user(roles.HR, email="hr-flows@example.com")
    EmployeeFactory(user=hr, email="hr-flows@example.com")
    assert _get(hr, client_for).status_code == 403  # the report's own gate is unchanged


def test_the_filters_only_narrow_what_a_reader_may_see(
    kyc_client, rm_emp, rm2_emp, handlers, client_for, enabled
):
    with at(0):
        verified_execution(rm_emp, kyc_client, handlers, "UTR OP2", amount="40000")
    other_rm = client_for(rm2_emp.user)
    for params in ({"rm": rm_emp.pk}, {"client": kyc_client.pk}, {"category": "LUMPSUM_MF"}):
        body = other_rm.get(URL, {**NOV_HTTP, **params}).json()
        assert body["outflows"]["count"] == 0 and body["outflows"]["transactions"] == []


# --- read-only, concurrency ------------------------------------------------------------------


def test_the_ledger_never_touches_portfolio_values(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    with at(0):
        verified_execution(rm_emp, kyc_client, handlers, "UTR OR1", amount="90000")
    before = (PortfolioValue.objects.count(), PortfolioChange.objects.count())
    report(admin_user, group_by="month")
    assert (PortfolioValue.objects.count(), PortfolioChange.objects.count()) == before == (0, 0)


def test_a_report_during_a_transaction_sees_only_committed_verified_rows(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    with at(0):
        req = approved_request_for(rm_emp, kyc_client, handlers[0])
        ex = rec(handlers[1], req, "12000", "UTR OR2")
    assert report(admin_user)["outflows"]["count"] == 0  # recorded, not yet verified
    with time_machine.travel(ist(2026, 11, 20, 11), tick=False):
        verify(handlers[2], ex)
    assert report(admin_user)["outflows"]["count"] == 1
    assert outflows.coverage(date(2026, 11, 6), date(2026, 11, 6)) == "RECORDED"


# --- date basis, IST / UTC boundaries, coverage edges, switch on vs off (final additions) -------


def _record(
    rm_emp,
    kyc_client,
    handlers,
    ref,
    *,
    recorded_at,
    verified_at,
    execution_date=None,
    amount="40000",
):
    """Request, approve and record at `recorded_at`, verify at `verified_at`: real services, exact
    instants. `execution_date` defaults to the IST date of `recorded_at`."""
    extra = {} if execution_date is None else {"execution_date": execution_date}
    with time_machine.travel(recorded_at, tick=False):
        req = approved_request_for(rm_emp, kyc_client, handlers[0])
        ex = rec(handlers[1], req, amount, ref, **extra)
    with time_machine.travel(verified_at, tick=False):
        return verify(handlers[2], ex)


def _figures(body):
    return body["outflows"]["count"], body["outflows"]["total"]


def test_an_execution_verified_after_month_end_stays_in_its_execution_month(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    """Executed on 30 Nov, verified on 2 Dec. The period basis is the execution date (like the
    inflows' transaction date); the verification time only decides when it became known."""
    _record(
        rm_emp,
        kyc_client,
        handlers,
        "UTR OD1",
        execution_date=date(2026, 11, 30),
        recorded_at=ist(2026, 11, 30, 11),
        verified_at=ist(2026, 12, 2, 10),
    )
    nov = {"start_date": date(2026, 11, 6), "end_date": date(2026, 11, 30)}
    dec = {"start_date": date(2026, 12, 1), "end_date": date(2026, 12, 31)}
    assert _figures(report(admin_user, **nov)) == (1, "40000.00")  # current November
    assert _figures(report(admin_user, **dec)) == (0, "0")  # current December: not there
    month_end = date(2026, 11, 30)  # a date means the END of that IST day
    assert _figures(report(admin_user, as_of=month_end, **nov)) == (0, "0")  # not yet verified
    assert _figures(report(admin_user, as_of=ist(2026, 12, 2, 9, 59), **nov)) == (0, "0")
    assert _figures(report(admin_user, as_of=ist(2026, 12, 2, 10, 0), **nov)) == (1, "40000.00")
    assert _figures(report(admin_user, as_of=date(2026, 12, 3), **nov)) == (1, "40000.00")
    assert _figures(report(admin_user, as_of=date(2026, 12, 3), **dec)) == (0, "0")


def test_the_ist_utc_midnight_boundary_decides_the_period_and_the_as_of_inclusion(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    utc = lambda *p: datetime(*p, tzinfo=UTC)  # noqa: E731
    # 18:20 UTC is 23:50 IST on 30 Nov; 18:40 UTC is 00:10 IST on 1 Dec. Each is recorded (its
    # execution date is the IST date of that moment) and verified at the same instant.
    before = _record(
        rm_emp,
        kyc_client,
        handlers,
        "UTR OD2",
        recorded_at=utc(2026, 11, 30, 18, 20),
        verified_at=utc(2026, 11, 30, 18, 20),
        amount="10000",
    )
    after = _record(
        rm_emp,
        kyc_client,
        handlers,
        "UTR OD3",
        recorded_at=utc(2026, 11, 30, 18, 40),
        verified_at=utc(2026, 11, 30, 18, 40),
        amount="20000",
    )
    assert before.execution_date == date(2026, 11, 30) and after.execution_date == date(2026, 12, 1)
    assert before.verified_at.astimezone(IST).isoformat() == "2026-11-30T23:50:00+05:30"
    assert after.verified_at.astimezone(IST).isoformat() == "2026-12-01T00:10:00+05:30"
    wide = {"start_date": date(2026, 11, 6), "end_date": date(2026, 12, 31)}
    nov = {"start_date": date(2026, 11, 6), "end_date": date(2026, 11, 30)}
    dec = {"start_date": date(2026, 12, 1), "end_date": date(2026, 12, 31)}
    # the period follows the IST execution date
    assert _figures(report(admin_user, **nov)) == (1, "10000.00")
    assert _figures(report(admin_user, **dec)) == (1, "20000.00")
    # the as-of cutoff is exact at the UTC instants (verified_at <= cutoff, inclusive)
    for cutoff, expected in (
        (utc(2026, 11, 30, 18, 19, 59), (0, "0")),
        (utc(2026, 11, 30, 18, 20, 0), (1, "10000.00")),
        (utc(2026, 11, 30, 18, 39, 59), (1, "10000.00")),
        (utc(2026, 11, 30, 18, 40, 0), (2, "30000.00")),
    ):
        assert _figures(report(admin_user, as_of=cutoff, **wide)) == expected, cutoff
    # a date as-of is the END of that IST day: 30 Nov ends at 18:29:59.999999 UTC
    assert _figures(report(admin_user, as_of=date(2026, 11, 30), **wide)) == (1, "10000.00")
    assert _figures(report(admin_user, as_of=date(2026, 12, 1), **wide)) == (2, "30000.00")


def test_a_period_from_1_october_to_6_november_is_partial(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    with at(-24 * 14):  # Friday 6 Nov 2026, the first recorded day
        verified_execution(rm_emp, kyc_client, handlers, "UTR OD4", amount="10000")
    body = report(admin_user, start_date=date(2026, 10, 1), end_date=date(2026, 11, 6))
    assert (
        body["outflows"]["status"] == "PARTIAL"
        and outflows.coverage(date(2026, 10, 1), date(2026, 11, 6)) == "PARTIAL"
    )
    assert _figures(body) == (1, "10000.00") and body["net_flow"]["status"] == "PARTIAL"
    assert (
        report(admin_user, start_date=date(2026, 10, 1), end_date=date(2026, 11, 5))["outflows"][
            "status"
        ]
        == "NOT_RECORDED"
    )


def test_a_period_from_5_to_7_november_is_partial(
    kyc_client, rm_emp, handlers, admin_user, enabled
):
    with at(-24 * 14):  # 6 Nov
        verified_execution(rm_emp, kyc_client, handlers, "UTR OD5", amount="10000")
    with at(-24 * 13):  # 7 Nov
        verified_execution(rm_emp, kyc_client, handlers, "UTR OD6", amount="20000")
    body = report(admin_user, start_date=date(2026, 11, 5), end_date=date(2026, 11, 7))
    assert (
        body["outflows"]["status"] == "PARTIAL"
        and outflows.coverage(date(2026, 11, 5), date(2026, 11, 7)) == "PARTIAL"
    )
    assert _figures(body) == (2, "30000.00")  # only the recorded days; 5 Nov is not invented
    assert (
        report(admin_user, start_date=date(2026, 11, 5), end_date=date(2026, 11, 5))["outflows"][
            "status"
        ]
        == "NOT_RECORDED"
    )
    assert (
        report(admin_user, start_date=date(2026, 11, 6), end_date=date(2026, 11, 7))["outflows"][
            "status"
        ]
        == "RECORDED"
    )


def _normalized(body):
    return json.loads(json.dumps(body, default=str))


@pytest.mark.parametrize(
    "extra", [{}, {"group_by": "month"}, {"group_by": "quarter"}, {"as_of": date(2026, 11, 30)}]
)
def test_switching_the_flag_on_changes_only_outflows_and_net_flow(
    kyc_client, rm_emp, handlers, admin_user, settings, extra
):
    settings.OUTFLOW_RECORDING_START = date(2026, 11, 6)
    for category, amount, day in (
        ("LUMPSUM_MF", "100000", 10),
        ("PMS", "250000", 11),
        ("AIF", "300000", 12),
        ("BONDS", "50000", 13),
        ("SIP", "5000", 14),
        ("HEALTH_INS", "20000", 15),
        ("LOAN", "700000", 16),
        ("OTHER", "1234", 17),
    ):
        _txn(kyc_client, category, amount, date(2026, 11, day), verifier=admin_user)
    _txn(kyc_client, "PMS", "999", date(2026, 11, 18), status="SUBMITTED", verifier=admin_user)
    _txn(kyc_client, "AIF", "888", date(2026, 11, 19), status="REVERSED", verifier=admin_user)
    with at(0):
        verified_execution(rm_emp, kyc_client, handlers, "UTR OD7", amount="40000")
    query = {"start_date": date(2026, 10, 1), "end_date": date(2026, 12, 31), **extra}
    settings.REDEMPTIONS_ENABLED = False
    off = _normalized(report(admin_user, **query))
    settings.REDEMPTIONS_ENABLED = True
    on = _normalized(report(admin_user, **query))
    assert set(on) == set(off)  # no top-level field is added or removed
    assert {key for key in off if on[key] != off[key]} <= {"outflows", "net_flow", "periods"}
    for key in (*flows.SECTIONS, "scope", "notice"):  # every inflow figure, row and filter
        assert on[key] == off[key], key
    assert off["outflows"] == flows.OUTFLOWS and off["net_flow"] == flows.NET_FLOW
    assert on["outflows"]["status"] == "PARTIAL" and on["outflows"]["total"] == "40000.00"
    assert D(on["investment_inflows"]["total"]) == D("700000")  # only verified investment inflows
    if "group_by" in extra:  # the series differs only by the added outflow / Net Flow keys
        added = {"outflows", "net_flow"}
        assert [{k: v for k, v in p.items() if k not in added} for p in on["periods"]] == (
            off["periods"]
        )
        assert all(added <= set(p) for p in on["periods"])
    else:
        assert "periods" not in on
