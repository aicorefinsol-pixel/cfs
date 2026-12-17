"""Model fields shared inside the performance app."""

from decimal import Decimal

from django.db import models

_TWO_PLACES = Decimal("0.01")

WEIGHT = {"max_digits": 6, "decimal_places": 3}  # a KRA line's maximum points (exact to 0.001)


def display_weight(value: Decimal) -> Decimal:
    """A weight with two decimals whenever that is exact (3.00, 0.50), else three (0.125).

    Existing data and screens keep their two-decimal form; only a weight that truly needs the
    third decimal shows it. Nothing is ever rounded."""
    if value is None:
        return value
    number = Decimal(value)
    quantized = number.quantize(_TWO_PLACES)
    return quantized if quantized == number else number.quantize(Decimal("0.001"))


class WeightField(models.DecimalField):
    """DecimalField(max_digits=6, decimal_places=3) that reads back in its shortest exact
    two-or-three-decimal form (see display_weight), so a stored 3.000 is read as 3.00 exactly
    as it was before the column was widened (migration 0020)."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("max_digits", WEIGHT["max_digits"])
        kwargs.setdefault("decimal_places", WEIGHT["decimal_places"])
        super().__init__(*args, **kwargs)

    def from_db_value(self, value, expression, connection):
        if value is None:
            return value
        return display_weight(Decimal(value))
