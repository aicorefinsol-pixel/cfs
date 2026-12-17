"""Pure rules: identifier and reference keys, provider key, exact decimals, dates, the reason."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from apps.core.errors import FieldValidationError
from apps.core.timeutils import now_ist
from apps.portfolio_holdings import validation
from apps.portfolio_holdings.fields import ExactDecimalField

pytestmark = pytest.mark.django_db  # the exact-decimal field asks the connection for its adapter


def test_the_identifier_keeps_its_original_text_and_the_key_trims_outer_whitespace_only():
    value = "  Ab-12 / x \t"
    assert validation.identifier_key(value) == "Ab-12 / x"  # case and inner text untouched
    assert validation.identifier_key("ab-12") != validation.identifier_key("AB-12")  # case kept
    assert validation.identifier_key(" a  b ") == "a  b"  # inner whitespace is NOT collapsed


@pytest.mark.parametrize("value", ["", "   ", "\t\n", None])
def test_a_blank_identifier_is_refused(value):
    with pytest.raises(FieldValidationError):
        validation.identifier_key(value)


def test_no_format_is_guessed_for_an_identifier():
    for value in ("12345", "ABC/99", "x", "INF209K01YZ1", "folio no. 7 (joint)"):
        assert validation.identifier_key(value) == value


def test_the_identifier_has_only_a_technical_length_limit():
    assert validation.identifier_key("X" * 120) == "X" * 120
    with pytest.raises(FieldValidationError):
        validation.identifier_key("X" * 121)


def test_the_reference_key_follows_the_same_rule():
    assert validation.reference_key("  um-0099 ") == "um-0099"
    with pytest.raises(FieldValidationError):
        validation.reference_key("  ")


def test_the_provider_key_trims_upper_cases_and_collapses_whitespace():
    assert validation.provider_key("  Example   Asset \t Mgmt ") == "EXAMPLE ASSET MGMT"
    assert validation.provider_key("example asset mgmt") == validation.provider_key(
        "EXAMPLE ASSET  MGMT"
    )
    with pytest.raises(FieldValidationError):
        validation.provider_key("   ")


def test_units_are_exact_to_four_places_and_never_rounded():
    assert validation.units("10.5") == Decimal("10.5000")
    assert validation.units(Decimal("0.0001")) == Decimal("0.0001")
    assert validation.units("10.50000") == Decimal("10.5000")  # trailing zeros are exact
    for bad in ("10.00001", "0", "-1", "abc", "1" * 17 + ".0000", "NaN", "Infinity"):
        with pytest.raises(FieldValidationError):
            validation.units(bad)


def test_values_are_exact_to_two_places_and_never_rounded():
    assert validation.money("1500") == Decimal("1500.00")
    assert validation.money(0) == Decimal("0.00")
    for bad in ("1.005", "-0.01", "x", "1" * 17 + ".00"):
        with pytest.raises(FieldValidationError):
            validation.money(bad)


def test_a_float_is_never_accepted_as_money_or_units():
    for function in (validation.units, validation.money):
        with pytest.raises(FieldValidationError):
            function(10.5)
        with pytest.raises(FieldValidationError):
            function(True)


def test_the_source_date_may_be_today_or_long_ago_but_never_in_the_future():
    today = now_ist().date()
    assert validation.as_of_date(today) == today
    assert validation.as_of_date(today - timedelta(days=5000))  # no maximum age
    with pytest.raises(FieldValidationError):
        validation.as_of_date(today + timedelta(days=1))
    with pytest.raises(FieldValidationError):
        validation.as_of_date("2026-01-01")


def test_the_reason_is_the_phase_1_trimmed_non_empty_rule():
    assert validation.reason("  because  ") == "because"
    for bad in ("", "   ", None):
        with pytest.raises(FieldValidationError):
            validation.reason(bad)
    from apps.portfolio_changes import validation as phase_1

    assert validation.reason is phase_1.reason  # reused, not re-implemented


# --- the exact decimal column ---------------------------------------------------------------------


def _save_value(places, digits, value):
    field = ExactDecimalField(max_digits=digits, decimal_places=places)
    from django.db import connection

    return field.get_db_prep_save(value, connection)


def test_the_model_field_refuses_excess_precision_instead_of_rounding():
    assert _save_value(4, 20, Decimal("1.2300")) == Decimal("1.2300")
    assert _save_value(2, 18, "10") == Decimal("10.00")
    with pytest.raises(ValidationError) as caught:
        _save_value(4, 20, Decimal("1.23456"))
    assert caught.value.code == "excess_precision"
    with pytest.raises(ValidationError):
        _save_value(2, 18, "0.001")


def test_the_model_field_refuses_floats_overflow_and_non_numbers():
    for value in (1.5, True):
        with pytest.raises(ValidationError) as caught:
            _save_value(2, 18, value)
        assert caught.value.code == "not_decimal"
    with pytest.raises(ValidationError) as caught:
        _save_value(2, 5, Decimal("12345.00"))
    assert caught.value.code == "too_large"
    with pytest.raises(ValidationError):
        _save_value(2, 18, "twelve")
    with pytest.raises(ValidationError):
        _save_value(2, 18, Decimal("NaN"))
    assert _save_value(2, 18, None) is None
