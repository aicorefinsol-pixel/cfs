"""Field rules of the baseline snapshot (service level; the CHECK constraints and triggers of
migrations 0001 / 0002 repeat what the database can know).

Deliberately NOT decided here (open business / data decisions): any identifier format and the
identifier data source, the SIP frequency choices and any provider status vocabulary. Identifier
values and mandate references keep their ORIGINAL text; their lookup key trims outer whitespace
only (the ASCII set below, the same set the database uses) and keeps the case. A provider key is
the provider text trimmed, upper-cased, with internal whitespace collapsed - the DATABASE computes
the authoritative value (migration 0002) and these functions mirror it for display and tests."""

import re
from datetime import date
from decimal import Decimal

from apps.core.errors import FieldValidationError
from apps.core.timeutils import now_ist
from apps.portfolio_changes.validation import reason  # the Phase 1 trimmed non-empty reason rule

__all__ = [
    "ASCII_WS",
    "IDENTIFIER_KINDS",
    "EVIDENCE_KINDS",
    "LOCK_IN_STATES",
    "reason",
    "identifier_key",
    "reference_key",
    "provider_key",
    "units",
    "money",
    "as_of_date",
]

ASCII_WS = " \t\r\n\f\v"  # the set btrim() is given in the database
_RUNS = re.compile(r"[ \t\r\n\f\v]+")
IDENTIFIER_MAX = 120
REFERENCE_MAX = 120
EVIDENCE_MAX = 300
IDENTIFIER_KINDS = ("FOLIO", "ACCOUNT", "POLICY", "LOAN")
EVIDENCE_KINDS = ("STATEMENT", "CUSTODIAN_RECORD", "OTHER", "NO_HOLDINGS")
LOCK_IN_STATES = ("FREE_CONFIRMED", "LOCKED_UNTIL", "UNKNOWN")


def _fail(field: str, message: str):
    raise FieldValidationError(fields={field: [message]})


def _key(value, field: str, label: str, limit: int) -> str:
    key = (value or "").strip(ASCII_WS)
    if not key:
        _fail(field, f"Give the {label}.")
    if len(key) > limit:
        _fail(field, f"At most {limit} characters.")
    return key


def identifier_key(value) -> str:
    """The lookup key of an identifier value: outer whitespace trimmed, case preserved. No format
    rule is applied (formats are not decided)."""
    return _key(value, "identifier_value", "identifier", IDENTIFIER_MAX)


def reference_key(value) -> str:
    """The lookup key of a SIP mandate reference (same rule as an identifier)."""
    return _key(value, "mandate_reference", "mandate reference", REFERENCE_MAX)


def provider_key(provider) -> str:
    text = _RUNS.sub(" ", (provider or "").strip(ASCII_WS)).upper()
    if not text:
        _fail("provider", "The product has no provider.")
    return text


def _decimal(value, field: str, places: int, digits: int) -> Decimal:
    if isinstance(value, (float, bool)):
        _fail(field, "Use a decimal number, not a float.")
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except Exception:  # noqa: BLE001 - any parse failure is the same user error
        _fail(field, "Enter a number.")
    if not number.is_finite():
        _fail(field, "Enter a finite number.")
    step = Decimal(1).scaleb(-places)
    if number != number.quantize(step):
        _fail(field, f"At most {places} decimal places; the value is never rounded.")
    number = number.quantize(step)
    if len(number.as_tuple().digits) > digits:
        _fail(field, "The number is too large.")
    return number


def units(value, field: str = "units") -> Decimal:
    """Exact units, NUMERIC(20,4), greater than zero."""
    number = _decimal(value, field, 4, 20)
    if number <= 0:
        _fail(field, "Units must be more than zero.")
    return number


def money(value, field: str = "value") -> Decimal:
    """An exact INR value, NUMERIC(18,2), zero or more."""
    number = _decimal(value, field, 2, 18)
    if number < 0:
        _fail(field, "The value cannot be negative.")
    return number


def as_of_date(value, field: str = "source_as_of_date") -> date:
    """The actual valuation date: never in the future (IST day). No maximum age."""
    if not isinstance(value, date):
        _fail(field, "Enter a date.")
    if value > now_ist().date():
        _fail(field, "The source date cannot be in the future.")
    return value
