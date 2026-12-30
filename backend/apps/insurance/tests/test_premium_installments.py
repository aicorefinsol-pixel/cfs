from datetime import date
from decimal import Decimal

import pytest

from apps.insurance.models import InsurancePolicyTerm
from apps.insurance.premium_installments import _expected_rows, _milestone


def _term(frequency, *, start, expiry, amount="12000.00", renewal=None, anchor=None):
    return InsurancePolicyTerm(
        premium_frequency=frequency,
        premium_amount=Decimal(amount),
        start_date=date.fromisoformat(start),
        expiry_date=date.fromisoformat(expiry),
        renewal_date=date.fromisoformat(renewal) if renewal else None,
        renewal_anchor_day=anchor,
    )


@pytest.mark.parametrize(
    ("frequency", "expected_count"),
    [
        (InsurancePolicyTerm.Frequency.ANNUAL, 12),
        (InsurancePolicyTerm.Frequency.HALF_YEARLY, 24),
        (InsurancePolicyTerm.Frequency.QUARTERLY, 48),
        (InsurancePolicyTerm.Frequency.MONTHLY, 144),
    ],
)
def test_twelve_year_term_generates_every_frequency_installment(frequency, expected_count):
    term = _term(
        frequency,
        start="2021-06-01",
        expiry="2033-06-01",
        amount="12000.00",
    )
    rows = _expected_rows(term)

    assert len(rows) == expected_count
    assert rows[0]["due_date"] == date(2021, 6, 1)
    assert rows[-1]["due_date"] < date(2033, 6, 1)


def test_single_premium_generates_one_payment_at_term_start():
    term = _term(
        InsurancePolicyTerm.Frequency.SINGLE,
        start="2021-06-01",
        expiry="2033-06-01",
        amount="24000.00",
    )

    rows = _expected_rows(term)

    assert len(rows) == 1
    assert rows[0]["due_date"] == date(2021, 6, 1)
    assert rows[0]["amount_due"] == Decimal("24000.00")


def test_monthly_anchor_does_not_drift_after_february():
    term = _term(
        InsurancePolicyTerm.Frequency.MONTHLY,
        start="2025-01-31",
        expiry="2025-06-01",
        amount="1200.00",
        anchor=31,
    )

    rows = _expected_rows(term)

    assert [row["due_date"] for row in rows] == [
        date(2025, 1, 31),
        date(2025, 2, 28),
        date(2025, 3, 31),
        date(2025, 4, 30),
        date(2025, 5, 31),
    ]


def test_monthly_installments_reconcile_rounding_to_annual_total():
    term = _term(
        InsurancePolicyTerm.Frequency.MONTHLY,
        start="2026-01-01",
        expiry="2027-01-01",
        amount="100.00",
    )

    rows = _expected_rows(term)

    assert len(rows) == 12
    assert sum((row["amount_due"] for row in rows), Decimal("0.00")) == Decimal("100.00")
    assert rows[-1]["amount_due"] == Decimal("8.37")


def test_renewal_date_does_not_shift_premium_installments():
    without_renewal_date = _term(
        InsurancePolicyTerm.Frequency.ANNUAL,
        start="2021-06-01",
        expiry="2025-06-01",
        amount="10000.00",
    )
    with_renewal_date = _term(
        InsurancePolicyTerm.Frequency.ANNUAL,
        start="2021-06-01",
        expiry="2025-06-01",
        amount="10000.00",
        renewal="2022-06-01",
    )

    first = _expected_rows(without_renewal_date)
    second = _expected_rows(with_renewal_date)

    assert [row["due_date"] for row in first] == [row["due_date"] for row in second]
    assert len(first) == 4
    assert first[0]["due_date"] == date(2021, 6, 1)


@pytest.mark.parametrize(
    ("days", "expected"),
    [(30, 30), (29, 30), (15, 15), (14, 15), (7, 7), (6, 7), (1, 1), (0, 0), (-1, None), (31, None)],
)
def test_installment_reminder_chooses_next_reached_milestone(days, expected):
    assert _milestone(days) == expected
