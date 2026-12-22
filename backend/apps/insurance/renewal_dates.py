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


# --- Grace periods (Dec 2026) ----------------------------------------------------------------
# Life renewals are overdue only after 30 days past the renewal date, Health after 15. General,
# Other and every other type are unchanged (overdue from the day after the renewal date). The
# renewal date itself stays the due date everywhere: reminders, the 30-45 day tracker, cohorts and
# the KPI measures keep running on it. Only the "overdue" decision moves.
LIFE_GRACE_DAYS = 30
HEALTH_GRACE_DAYS = 15
_LIFE_CODES = ("LIFE", "LIFE_INS")
_HEALTH_CODES = ("HEALTH", "HEALTH_INS", "MEDICAL")


def grace_days_for(option) -> int:
    """Grace days of an insurance type option (a row, or None): Life 30, Health 15, else 0. The
    type is recognised by its code (LIFE, HEALTH, ...) or a label that starts with "Life" or
    "Health", so a type added by the Admin command is covered too."""
    if option is None:
        return 0
    code = (option.code or "").upper()
    label = (option.label or "").strip().lower()
    if code in _LIFE_CODES or label.startswith("life"):
        return LIFE_GRACE_DAYS
    if code in _HEALTH_CODES or label.startswith("health"):
        return HEALTH_GRACE_DAYS
    return 0


def is_past_grace(due, option, today) -> bool:
    """True when `today` is after due + the type's grace days (the day after the last grace day)."""
    from datetime import timedelta

    return due + timedelta(days=grace_days_for(option)) < today


def past_grace_q(today, due_field: str, type_prefix: str):
    """Q for rows whose `due_field` is past its type's grace. `type_prefix` is the relation path
    to the insurance type option, e.g. "policy__insurance_type" (NULL type counts as no grace)."""
    from datetime import timedelta

    from django.db.models import Q

    life = Q(**{f"{type_prefix}__code__in": _LIFE_CODES}) | Q(
        **{f"{type_prefix}__label__istartswith": "life"}
    )
    health = (
        Q(**{f"{type_prefix}__code__in": _HEALTH_CODES})
        | Q(**{f"{type_prefix}__label__istartswith": "health"})
    ) & ~life
    return (
        (life & Q(**{f"{due_field}__lt": today - timedelta(days=LIFE_GRACE_DAYS)}))
        | (health & Q(**{f"{due_field}__lt": today - timedelta(days=HEALTH_GRACE_DAYS)}))
        | (~life & ~health & Q(**{f"{due_field}__lt": today}))
    )


def in_grace_q(today, due_field: str, type_prefix: str):
    """Q for rows past their renewal date but still inside the type's grace (Life, Health)."""
    from django.db.models import Q

    return Q(**{f"{due_field}__lt": today}) & ~past_grace_q(today, due_field, type_prefix)
