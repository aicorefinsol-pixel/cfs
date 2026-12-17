"""Premium parsing rule. The SAME lists are in
frontend/src/features/insurance/InsuranceProspects.test.tsx, so the screen and the server agree."""

from decimal import Decimal

import pytest

from apps.core.errors import FieldValidationError
from apps.insurance.premium import parse_premium

VALID = {
    "25000": "25000.00",
    "0": "0.00",
    "25000.5": "25000.50",
    "25,000": "25000.00",
    "123,456.78": "123456.78",
    "1,234,567": "1234567.00",
    "1,23,456.78": "123456.78",
    "12,34,567": "1234567.00",
    "1,00,00,000": "10000000.00",
    "12,345": "12345.00",
    "Rs. 40,000": "40000.00",
    "Rs40000": "40000.00",
    "rs 40,000": "40000.00",
    "INR 500": "500.00",
    "₹ 9,999.9": "9999.90",
    "₹1,25,000": "125000.00",
    "  25,000  ": "25000.00",
    "999,999,999,999.99": "999999999999.99",
}
INVALID = [
    "2.5 lakh",
    "25k",
    "-100",
    "+100",
    "1e5",
    "1E5",
    "12.345",
    "123,45",
    "1,2,3",
    "1,234,56",
    "1,0000",
    ",100",
    "100,",
    "1,,000",
    "25 000",
    "25.",
    ".5",
    "Rs",
    "₹",
    "abc",
    "1,23,45,6789",
    "12,3456",
    "1000000000000",
    "Rs..100",
    "USD 100",
    "25,000 INR",
    "1_000",
    "NaN",
    "Infinity",
    "100\n0",
    "٢٥٠٠٠",  # Arabic-Indic digits: not ASCII
    "２５０００",  # full-width digits
    "x" * 65,
]


@pytest.mark.parametrize(("raw", "amount"), sorted(VALID.items()))
def test_valid_amounts_are_normalised_and_the_text_kept(raw, amount):
    value, text = parse_premium(raw)
    assert value == Decimal(amount)
    assert text == raw.strip()


@pytest.mark.parametrize("raw", INVALID)
def test_malformed_amounts_are_refused(raw):
    with pytest.raises(FieldValidationError) as exc:
        parse_premium(raw)
    assert "estimated_premium" in exc.value.fields


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_blank_means_unknown(raw):
    assert parse_premium(raw) == (None, "")


def test_numbers_and_non_text_values():
    assert parse_premium(12000) == (Decimal("12000.00"), "12000")
    assert parse_premium(Decimal("10.5")) == (Decimal("10.50"), "10.5")
    assert parse_premium(1e5)[0] == Decimal("100000.00")  # JSON number 1e5 arrives as 100000.0
    for bad in (True, False, -5, 0.123):
        with pytest.raises(FieldValidationError):
            parse_premium(bad)
