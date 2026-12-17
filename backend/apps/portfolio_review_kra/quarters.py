"""Calendar quarters in Asia/Kolkata (approved Package 4, B). Every quarter is the half-open
interval [quarter_start 00:00 IST, next_quarter_start 00:00 IST).

Q4 2026 is INFORMATIONAL (reconstructed history, never an official KRA result); Q1 2027 is the first
OFFICIAL quarter (C). Nothing earlier than Q4 2026 is ever reconstructed: history that was never
recorded is not invented."""

from dataclasses import dataclass
from datetime import date, datetime

from apps.core.timeutils import IST, to_ist

FIRST_INFORMATIONAL = date(2026, 10, 1)
FIRST_OFFICIAL = date(2027, 1, 1)


class BadQuarter(ValueError):
    pass


@dataclass(frozen=True)
class Quarter:
    start: date  # the first day (Jan 1, Apr 1, Jul 1 or Oct 1)

    def __post_init__(self):
        if self.start.day != 1 or self.start.month not in (1, 4, 7, 10):
            raise BadQuarter("A quarter starts on 1 January, April, July or October.")

    @property
    def number(self) -> int:
        return (self.start.month - 1) // 3 + 1

    @property
    def label(self) -> str:
        return f"{self.start.year}Q{self.number}"

    @property
    def next_start(self) -> date:
        return (
            date(self.start.year + 1, 1, 1)
            if self.start.month == 10
            else date(self.start.year, self.start.month + 3, 1)
        )

    @property
    def previous(self) -> "Quarter":
        return Quarter(
            date(self.start.year - 1, 10, 1)
            if self.start.month == 1
            else date(self.start.year, self.start.month - 3, 1)
        )

    @property
    def start_at(self) -> datetime:
        """The exact quarter-start instant (inclusive)."""
        return datetime(self.start.year, self.start.month, self.start.day, tzinfo=IST)

    @property
    def end_at(self) -> datetime:
        """The next quarter's start instant (exclusive)."""
        n = self.next_start
        return datetime(n.year, n.month, n.day, tzinfo=IST)

    @property
    def is_official(self) -> bool:
        return self.start >= FIRST_OFFICIAL

    @property
    def reconstructable(self) -> bool:
        """Only quarters from Q4 2026 on are ever built; older history is never invented."""
        return self.start >= FIRST_INFORMATIONAL

    def is_closed(self, now) -> bool:
        return now >= self.end_at

    def has_started(self, now) -> bool:
        return now >= self.start_at


def of(day: date) -> Quarter:
    return Quarter(date(day.year, 3 * ((day.month - 1) // 3) + 1, 1))


def at(moment) -> Quarter:
    """The quarter containing an aware instant, by its IST calendar date."""
    return of(to_ist(moment).date())


def parse(label: str) -> Quarter:
    """'2027Q1' (also '2027-Q1') -> Quarter."""
    text = (label or "").strip().upper().replace("-", "")
    if len(text) != 6 or text[4] != "Q" or not text[:4].isdigit() or text[5] not in "1234":
        raise BadQuarter("Use a quarter such as 2027Q1.")
    return Quarter(date(int(text[:4]), 3 * (int(text[5]) - 1) + 1, 1))
