"""Spreadsheet-safe values for every CSV / XLSX export (security fix G-1 / G-2).

User-controlled text that starts with a formula prefix is written with a leading apostrophe so
Excel, LibreOffice and Google Sheets treat it as text, never as a formula (CSV / formula
injection, OWASP). Control characters that openpyxl refuses (and that break CSV readers) are
removed. Only TEXT is changed: numbers, decimals, dates and None pass through untouched, so a
genuine negative number stays a number.
"""

import re

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")
# openpyxl's ILLEGAL_CHARACTERS_RE: C0 controls except tab, line feed and carriage return.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def safe_text(value: str) -> str:
    """The text as it should appear in an exported cell."""
    value = _CONTROL.sub("", value)
    if value[:1] in FORMULA_PREFIXES and value:
        return "'" + value
    return value


def safe_cell(value):
    """safe_text() for strings; any other value unchanged."""
    if isinstance(value, str):
        return safe_text(value)
    return value
