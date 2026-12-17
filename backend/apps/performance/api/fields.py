"""Serializer fields shared by the performance API."""

from decimal import Decimal

from rest_framework import serializers

from ..fields import WEIGHT, display_weight


class WeightField(serializers.DecimalField):
    """A KRA line weight: accepts up to three decimals (0.125) and writes the shortest exact form,
    two decimals wherever that is exact ("3.00", "0.50") and three only when needed ("0.125")."""

    def __init__(self, **kwargs):
        kwargs.setdefault("max_digits", WEIGHT["max_digits"])
        kwargs.setdefault("decimal_places", WEIGHT["decimal_places"])
        super().__init__(**kwargs)

    def to_representation(self, value):
        if value is None:
            return None
        number = display_weight(Decimal(str(value)))
        return format(number, "f")
