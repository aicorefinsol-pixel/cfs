"""An exact decimal column. Django's DecimalField (and PostgreSQL's NUMERIC(p, s)) silently ROUND a
value that has more fractional digits than the column keeps; a baseline must never do that. This
field refuses instead: no float, no value that is not exactly representable, no overflow. Trailing
zeros are fine (1.2300 is exactly 1.23). It guards the ORM path; a raw SQL statement is typed by
the column and PostgreSQL itself rounds it (a limit of the column type, not of this field)."""

from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import models


class ExactDecimalField(models.DecimalField):
    def _exact(self, value) -> Decimal:
        if isinstance(value, float) or isinstance(value, bool):
            raise ValidationError("Use a decimal number, not a float.", code="not_decimal")
        try:
            number = value if isinstance(value, Decimal) else Decimal(str(value).strip())
        except (InvalidOperation, ValueError):
            raise ValidationError("Enter a number.", code="not_decimal") from None
        if not number.is_finite():
            raise ValidationError("Enter a finite number.", code="not_decimal")
        step = Decimal(1).scaleb(-self.decimal_places)
        if number != number.quantize(step):
            raise ValidationError(
                f"At most {self.decimal_places} decimal places (the value is never rounded).",
                code="excess_precision",
            )
        number = number.quantize(step)
        if len(number.as_tuple().digits) > self.max_digits:
            raise ValidationError("The number is too large.", code="too_large")
        return number

    def get_db_prep_save(self, value, connection):
        if value is None:
            return None
        return super().get_db_prep_save(self._exact(value), connection)

    def to_python(self, value):
        if value is None or isinstance(value, Decimal):
            return value
        return self._exact(value)


class UncappedExactDecimalField(ExactDecimalField):
    """For LEDGER and MOVEMENT columns (Package 2). The column is plain NUMERIC (no precision, no
    scale): PostgreSQL then stores exactly what it is given and can never round a raw SQL literal
    that has too many decimals. A CHECK constraint (value = round(value, scale)) refuses such a
    value
    instead, so neither the ORM nor raw SQL can slip a rounded amount into the ledger. Same ORM
    behaviour as ExactDecimalField."""

    def db_type(self, connection):
        return "numeric"
