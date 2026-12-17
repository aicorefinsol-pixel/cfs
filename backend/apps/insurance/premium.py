"""Estimated premium: parsed to rupees, with the text exactly as entered kept beside it.

One rule, mirrored exactly in frontend/src/features/insurance/labels.ts (premiumLooksValid):
- optional prefix: the rupee sign, Rs, Rs. or INR (any case), optionally followed by spaces;
- then ASCII digits only, written one of three ways:
    plain     25000            123456.78
    Western   25,000           123,456.78       (groups of exactly 3)
    Indian    1,23,456.78      1,00,00,000      (last group 3, groups before it exactly 2)
- optionally a decimal point and 1 or 2 decimal digits.
Refused rather than guessed: words and short forms ("2.5 lakh", "25k"), signs (+/-), exponents
("1e5"), spaces inside the number ("25 000"), malformed grouping ("123,45", "1,2,3",
"1,234,56"), more than two decimals, non-ASCII digits, and amounts above 999,999,999,999.99.
"""

import re
from decimal import Decimal, InvalidOperation

from apps.core.errors import FieldValidationError

MAX_INPUT = 64
MAX_VALUE = Decimal("999999999999.99")  # fits max_digits=14, decimal_places=2
# Explicit ASCII letter classes (no IGNORECASE: Python would also fold e.g. "\u017f" into "s").
_PREFIX = re.compile(r"^(?:\u20b9|[Rr][Ss]\.?|[Ii][Nn][Rr]) *")
_DECIMALS = r"(?:\.[0-9]{1,2})?"
_PLAIN = re.compile(r"[0-9]+" + _DECIMALS)
_WESTERN = re.compile(r"[0-9]{1,3}(?:,[0-9]{3})+" + _DECIMALS)
_INDIAN = re.compile(r"[0-9]{1,2}(?:,[0-9]{2})*,[0-9]{3}" + _DECIMALS)
MESSAGE = "Enter an amount in rupees, for example 25000 or 25,000.50."


def _error(message=MESSAGE):
    return FieldValidationError(fields={"estimated_premium": [message]})


def parse_premium(raw) -> tuple[Decimal | None, str]:
    """Returns (amount or None, original text). None / blank means "not known yet"."""
    if raw is None:
        return None, ""
    if isinstance(raw, bool):
        raise _error()
    text = str(raw).strip()
    if not text:
        return None, ""
    if len(text) > MAX_INPUT:
        raise _error(f"At most {MAX_INPUT} characters.")
    body = _PREFIX.sub("", text, count=1)
    if not any(p.fullmatch(body) for p in (_PLAIN, _WESTERN, _INDIAN)):
        raise _error()
    body = body.replace(",", "")
    try:
        value = Decimal(body)
    except InvalidOperation:  # pragma: no cover - the pattern above already excludes this
        raise _error() from None
    if value > MAX_VALUE:
        raise _error("This amount is too large.")
    return value.quantize(Decimal("0.01")), text
