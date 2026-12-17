"""Small input validators shared by the redemption services (same rules as the CRM money fields)."""

from datetime import date
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from apps.core.errors import FieldValidationError

MAX_AMOUNT = Decimal("9999999999999999.99")
REASON_MIN = 5  # the house minimum for a reason (verification rules, IAP decisions)


def amount(value, field: str) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise FieldValidationError(fields={field: ["Enter an amount in rupees."]}) from None
    if (
        not parsed.is_finite()
        or parsed <= 0
        or parsed > MAX_AMOUNT
        or parsed != parsed.quantize(Decimal("0.01"))
    ):
        raise FieldValidationError(
            fields={field: ["Enter a positive amount with at most 2 decimals."]}
        )
    return parsed.quantize(Decimal("0.01"))  # always two decimals, so audit values are stable


def text(value, field: str, max_len: int, *, required: bool = False, label: str = "This field"):
    value = "" if value is None else str(value).strip()
    if required and not value:
        raise FieldValidationError(fields={field: [f"{label} is required."]})
    if len(value) > max_len:
        raise FieldValidationError(fields={field: [f"At most {max_len} characters."]})
    return value


def reason(value, field: str = "reason", label: str = "The reason") -> str:
    value = text(value, field, 2000, required=True, label=label)
    if len(value) < REASON_MIN:
        raise FieldValidationError(
            fields={field: [f"{label} must have at least {REASON_MIN} characters."]}
        )
    return value


def not_future(value, field: str, label: str) -> date:
    if not isinstance(value, date) or hasattr(value, "hour"):
        raise FieldValidationError(fields={field: [f"{label} must be a date."]})
    if value > timezone.localdate():
        raise FieldValidationError(fields={field: [f"{label} cannot be in the future."]})
    return value
