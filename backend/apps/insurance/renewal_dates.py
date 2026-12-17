"""Renewal Date arithmetic and query helpers (Dec 2026).

The Renewal Date is a separate anchor on a policy term; it never replaces the start or expiry
date. The renewal scheduler, reminders, the 30-45 day forward tracker and the Renewal Sheet run on
the EFFECTIVE renewal date = the recorded renewal date, else (legacy terms without one) the
expiry date, which is exactly what they used before.

Cycles follow the term's premium frequency (the policy's applicable renewal frequency):
ANNUAL 12 months, HALF_YEARLY 6, QUARTERLY 3, MONTHLY 1. SINGLE-premium policies have no further
cycle. Month arithmetic is anchored on a day of month (`renewal_anchor_day`) so a 31 Jan monthly
cycle runs 28/29 Feb, 31 Mar, 30 Apr ... without drifting to the 28th, and a 29 Feb annual cycle
returns on 29 Feb in leap years (28 Feb otherwise).
"""

import calendar
from datetime import date

from django.db.models import F
from django.db.models.functions import Coalesce

CYCLE_MONTHS = {"ANNUAL": 12, "HALF_YEARLY": 6, "QUARTERLY": 3, "MONTHLY": 1}
BASIS_ENTERED = "ENTERED"
BASIS_ROLLED = "ROLLED"
BASIS_BACKFILL = "BACKFILL_EXPIRY"


def month_end(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def anchored(year: int, month: int, anchor_day: int) -> date:
    """The anchor day in the given month, clamped to the month's last day."""
    return date(year, month, min(anchor_day, month_end(year, month)))


def add_months(base: date, months: int, anchor_day: int | None = None) -> date:
    """`base` plus whole months, on the anchor day (default: base's own day) clamped to month
    end."""
    index = base.year * 12 + (base.month - 1) + months
    year, month = divmod(index, 12)
    return anchored(year, month + 1, anchor_day or base.day)


def cycle_months(frequency: str) -> int | None:
    """Months per renewal cycle, or None when the frequency has no further cycle (SINGLE)."""
    return CYCLE_MONTHS.get(frequency)


def next_renewal_date(renewal_date: date, frequency: str, anchor_day: int | None = None):
    """The renewal date of the NEXT term: one cycle after `renewal_date`; None for SINGLE."""
    months = cycle_months(frequency)
    if months is None:
        return None
    return add_months(renewal_date, months, anchor_day or renewal_date.day)


def due_expression(prefix: str = ""):
    """Database expression for the effective renewal date: COALESCE(renewal_date, expiry_date).
    `prefix` is the relation path to the term, e.g. "current_term__"."""
    return Coalesce(F(f"{prefix}renewal_date"), F(f"{prefix}expiry_date"))
