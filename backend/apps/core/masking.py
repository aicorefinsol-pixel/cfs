"""Masked forms of personal identifiers for audit rows, events, errors and logs.

Full values live only on the business record itself and are shown only to users entitled to
the record. Every history or log copy uses these masks (PAN and mobile: last four characters).
Pure functions, no Django imports.
"""

MASK = "XXXXXX"


def mask_tail(value, keep: int = 4) -> str:
    text = "" if value is None else str(value).strip()
    if not text:
        return ""
    if len(text) <= keep:
        return MASK
    return MASK + text[-keep:]


def mask_mobile(value) -> str:
    digits = "".join(c for c in str(value or "") if c.isdigit())
    return mask_tail(digits) if digits else ""


def mask_pan(value) -> str:
    return mask_tail((value or "").replace(" ", "").upper())


def mask_email(value) -> str:
    text = (value or "").strip()
    if "@" not in text:
        return mask_tail(text) if text else ""
    local, _, domain = text.partition("@")
    return f"{local[:1]}***@{domain}"
