"""Field rules of the Product Master (service level; the CHECK constraints of migration 0001 repeat
the format rules in the database).

Deliberately NOT decided here (open business / data decisions): the list of product types, the
values of plan and option, any identifier format, and a minimum reason length. product_type, plan
and option are validated only as short upper-case codes; a reason only has to be non-blank."""

import re

from apps.core.errors import FieldValidationError

CODE_RE = re.compile(r"^[A-Z0-9_]{3,30}$")  # the shape of crm.ProductCategory codes (max 30)
SHORT_CODE_RE = re.compile(r"^[A-Z0-9_]{1,30}$")
TYPE_RE = re.compile(r"^[A-Z0-9_]{2,30}$")
NAME_MAX = 200
PROVIDER_MAX = 200
DISCLOSURE_MAX = 4000
REASON_MAX = 1000


def _fail(field: str, message: str):
    raise FieldValidationError(fields={field: [message]})


def code(value) -> str:
    value = (value or "").strip()
    if not CODE_RE.match(value):
        _fail("code", "Use capital letters, digits and underscores (3 to 30 characters).")
    return value


def product_type(value) -> str:
    value = (value or "").strip()
    if not TYPE_RE.match(value):
        _fail("product_type", "Use capital letters, digits and underscores (2 to 30 characters).")
    return value


def optional_short_code(value, field: str) -> str:
    value = (value or "").strip()
    if value and not SHORT_CODE_RE.match(value):
        _fail(field, "Use capital letters, digits and underscores (up to 30 characters).")
    return value


def text(value, field: str, limit: int, label: str) -> str:
    value = (value or "").strip()
    if not value:
        _fail(field, f"Give the {label}.")
    if len(value) > limit:
        _fail(field, f"At most {limit} characters.")
    return value


def disclosure(value) -> str:
    value = (value or "").strip()
    if len(value) > DISCLOSURE_MAX:
        _fail("exit_load_disclosure", f"At most {DISCLOSURE_MAX} characters.")
    return value


def reason(value) -> str:
    value = (value or "").strip()
    if not value:
        _fail("reason", "Give the reason for this change.")
    if len(value) > REASON_MAX:
        _fail("reason", f"At most {REASON_MAX} characters.")
    return value
