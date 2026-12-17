"""Phone normalisation for duplicate detection (approved plan section 9). Pure, no dependency.

Rules (rule-based, India first, NRIs keep their full international digits):
  1. Only digits, spaces and ( ) - . are allowed, plus one leading '+'. Anything else is refused.
  2. Take the digits. A leading international prefix '00' (without '+') is dropped.
  3. A 12-digit number starting with 91 is an Indian number with its country code: drop the 91.
  4. An 11-digit number starting with 0 is an Indian number with the trunk zero: drop the 0.
  5. The key must have 7 to 15 digits (E.164 allows at most 15).
So '+91 98765 43210', '0098765 43210'-style prefixes, '09876543210' and '9876543210' all give
'9876543210', while '+1 650 555 0100' gives '16505550100'. A bare 10-digit number is read as
Indian; a foreign number written without its country code cannot be told apart (documented).
"""

import re

_ALLOWED = re.compile(r"^\+?[0-9 ()\-.]+$")
MIN_DIGITS, MAX_DIGITS = 7, 15


class PhoneError(ValueError):
    """The text cannot be read as a phone number."""


def normalize_phone(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        raise PhoneError("Enter a phone number.")
    if not _ALLOWED.match(text):
        raise PhoneError("Use digits only (spaces, brackets, dashes and a leading + are allowed).")
    digits = re.sub(r"\D", "", text)
    plus = text.startswith("+")
    if not plus and digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif not plus and len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if not (MIN_DIGITS <= len(digits) <= MAX_DIGITS):
        raise PhoneError(f"A phone number has {MIN_DIGITS} to {MAX_DIGITS} digits.")
    return digits
