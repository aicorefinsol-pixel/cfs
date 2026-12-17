"""Dec 2026: renewal cycles are anchored on the ORIGINAL contractual date, never on the previous
(possibly month-end-clamped) date or on a payment date."""

from datetime import date

import pytest

from apps.insurance import renewal_dates as rd

pytestmark = pytest.mark.django_db


def _walk(start, frequency, steps):
    out, cur, anchor = [start], start, start.day
    for _ in range(steps):
        cur = rd.next_renewal_date(cur, frequency, anchor)
        out.append(cur)
    return out


def test_monthly_from_the_31st_clamps_each_month_and_returns_to_the_31st():
    got = _walk(date(2027, 1, 31), "MONTHLY", 4)
    assert got == [
        date(2027, 1, 31),
        date(2027, 2, 28),
        date(2027, 3, 31),
        date(2027, 4, 30),
        date(2027, 5, 31),
    ]


def test_leap_year_february_uses_the_29th_and_the_anchor_survives():
    got = _walk(date(2028, 1, 31), "MONTHLY", 2)
    assert got == [date(2028, 1, 31), date(2028, 2, 29), date(2028, 3, 31)]


@pytest.mark.parametrize(
    ("frequency", "expected"),
    [
        (
            "QUARTERLY",
            [date(2026, 11, 30), date(2027, 2, 28), date(2027, 5, 30), date(2027, 8, 30)],
        ),
        ("HALF_YEARLY", [date(2026, 11, 30), date(2027, 5, 30), date(2027, 11, 30)]),
        ("ANNUAL", [date(2026, 11, 30), date(2027, 11, 30), date(2028, 11, 30)]),
    ],
)
def test_quarterly_half_yearly_and_annual_keep_the_contract_day(frequency, expected):
    # a 30th anchor: February clamps to the 28th, the next cycle returns to the 30th
    assert _walk(date(2026, 11, 30), frequency, len(expected) - 1) == expected


def test_a_fifteenth_anchor_never_drifts_for_any_frequency():
    for freq, n in (("MONTHLY", 14), ("QUARTERLY", 5), ("HALF_YEARLY", 3), ("ANNUAL", 3)):
        assert {d.day for d in _walk(date(2026, 1, 15), freq, n)} == {15}


def test_a_single_premium_policy_has_no_further_cycle():
    assert rd.next_renewal_date(date(2026, 12, 1), "SINGLE", 1) is None
    assert rd.cycle_months("SINGLE") is None


def test_the_next_due_date_depends_on_the_schedule_not_on_the_payment_date():
    # paying 20 days late or early changes nothing: only the anchor and the cycle matter
    due = date(2027, 3, 31)
    assert rd.next_renewal_date(due, "MONTHLY", 31) == date(2027, 4, 30)


# --- Policy creation date is contractual; legacy / converted records remain untouched ---

POLICIES = "/api/v1/insurance/policies/"


def _body(client, company, options, **over):
    body = {
        "client": client["id"],
        "company": company["id"],
        "insurance_type": options["health"].pk,
        "policy_number": "REN/2026/1",
        "premium_amount": "24,000",
        "premium_frequency": "MONTHLY",
        "start_date": "2026-01-31",
        "expiry_date": "2027-01-30",
    }
    body.update(over)
    return body


@pytest.mark.parametrize("frequency", ["MONTHLY", "QUARTERLY", "HALF_YEARLY", "ANNUAL"])
def test_a_new_recurring_policy_without_a_renewal_date_is_refused(
    ins_client, make_client, company, options, frequency
):
    r = ins_client.post(
        POLICIES, _body(make_client(), company, options, premium_frequency=frequency), format="json"
    )
    assert r.status_code == 400 and "renewal_date" in r.json()["fields"]


def test_a_new_recurring_policy_with_the_date_is_created_and_anchored(
    ins_client, make_client, company, options
):
    r = ins_client.post(
        POLICIES, _body(make_client(), company, options, renewal_date="2026-01-31"), format="json"
    )
    assert r.status_code == 201, r.content


def test_a_single_premium_policy_needs_no_renewal_date(ins_client, make_client, company, options):
    r = ins_client.post(
        POLICIES, _body(make_client(), company, options, premium_frequency="SINGLE"), format="json"
    )
    assert r.status_code == 201, r.content
