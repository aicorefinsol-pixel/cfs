"""Execution references: one precise, ASCII-only rule shared by the API and the database.

Order of operations (identical everywhere): reject anything that is not text; reject any character
outside the allowlist BEFORE normalising (a tab, a newline, a non-breaking space or a letter of
another script is an error, never silently converted); trim the ends; collapse runs of spaces to
one; reject an empty result; reject a result longer than REFERENCE_MAX_LENGTH; the duplicate-
detection key is the lower-case form. The database repeats the same rule as CHECK constraints, so
a row that bypasses this module is still refused."""

import re

from .constants import REFERENCE_ALLOWED, REFERENCE_MAX_LENGTH

_ALLOWED = re.compile(r"[ " + REFERENCE_ALLOWED + r"]*")  # used with fullmatch (no $ newline trap)
_BAD = re.compile(r"[^ " + REFERENCE_ALLOWED + r"]")


class InvalidReference(ValueError):
    """Carries a message that is safe to show to the user."""


def clean_reference(raw) -> str:
    if not isinstance(raw, str):
        raise InvalidReference("Enter the execution reference as text.")
    if not _ALLOWED.fullmatch(raw):
        bad = sorted(set(_BAD.findall(raw)))[:5]
        shown = ", ".join(repr(c) for c in bad)
        raise InvalidReference(
            "The reference may contain only letters A-Z, digits and . / _ : # - (single spaces "
            f"between words). Not allowed: {shown}."
        )
    cleaned = re.sub(r" {2,}", " ", raw.strip(" "))
    if not cleaned:
        raise InvalidReference("The execution reference is required.")
    if len(cleaned) > REFERENCE_MAX_LENGTH:
        raise InvalidReference(f"The reference may have at most {REFERENCE_MAX_LENGTH} characters.")
    return cleaned


def reference_key(cleaned: str) -> str:
    """The global duplicate-detection key: case-insensitive (the value must already be cleaned)."""
    return cleaned.lower()
