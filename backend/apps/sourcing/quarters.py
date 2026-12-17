"""Calendar quarters (Jan / Apr / Jul / Oct), as used by the quarterly KRA work."""

from datetime import date


def quarter_start(day: date) -> date:
    return date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)


def quarter_end(start: date) -> date:
    """Last day of the quarter that starts on `start`."""
    month = start.month + 3
    nxt = date(start.year + (month > 12), month - 12 if month > 12 else month, 1)
    return date.fromordinal(nxt.toordinal() - 1)


def label(start: date) -> str:
    return f"Q{(start.month - 1) // 3 + 1} {start.year}"
