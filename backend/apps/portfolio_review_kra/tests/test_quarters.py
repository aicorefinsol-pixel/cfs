"""Calendar quarters in Asia/Kolkata (Package 4, B and C)."""

from datetime import UTC, date, datetime, timedelta

import pytest

from apps.core.timeutils import IST
from apps.portfolio_review_kra import quarters
from apps.portfolio_review_kra.quarters import BadQuarter, Quarter


@pytest.mark.parametrize(
    ("day", "label"),
    [
        (date(2027, 1, 1), "2027Q1"),
        (date(2027, 3, 31), "2027Q1"),
        (date(2027, 4, 1), "2027Q2"),
        (date(2027, 6, 30), "2027Q2"),
        (date(2027, 7, 1), "2027Q3"),
        (date(2027, 9, 30), "2027Q3"),
        (date(2027, 10, 1), "2027Q4"),
        (date(2027, 12, 31), "2027Q4"),
    ],
)
def test_calendar_quarters(day, label):
    assert quarters.of(day).label == label


def test_the_window_is_half_open_in_ist():
    q1 = Quarter(date(2027, 1, 1))
    assert q1.start_at == datetime(2027, 1, 1, tzinfo=IST)
    assert q1.end_at == datetime(2027, 4, 1, tzinfo=IST)
    assert quarters.at(q1.end_at - timedelta(microseconds=1)) == q1
    assert quarters.at(q1.end_at) == Quarter(date(2027, 4, 1))
    assert quarters.at(q1.start_at - timedelta(microseconds=1)) == Quarter(date(2026, 10, 1))


def test_the_quarter_is_decided_by_the_ist_date_not_utc():
    # 2026-12-31 19:00 UTC is already 2027-01-01 00:30 IST: it belongs to Q1 2027
    utc = datetime(2026, 12, 31, 19, 0, tzinfo=UTC)
    assert quarters.at(utc).label == "2027Q1"


def test_previous_and_next_cross_the_year():
    q1 = Quarter(date(2027, 1, 1))
    assert q1.previous == Quarter(date(2026, 10, 1))
    assert Quarter(date(2026, 10, 1)).next_start == date(2027, 1, 1)


def test_only_q1_2027_onward_is_official_and_nothing_older_than_q4_2026_is_built():
    assert not Quarter(date(2026, 10, 1)).is_official
    assert Quarter(date(2027, 1, 1)).is_official
    assert Quarter(date(2026, 10, 1)).reconstructable
    assert not Quarter(date(2026, 7, 1)).reconstructable


@pytest.mark.parametrize("bad", ["", "2027", "2027Q5", "27Q1", "Q1", "2027-Q0", "abcdQ1"])
def test_parse_refuses_malformed_labels(bad):
    with pytest.raises(BadQuarter):
        quarters.parse(bad)


def test_parse_accepts_both_spellings():
    assert quarters.parse("2027Q3") == quarters.parse("2027-q3") == Quarter(date(2027, 7, 1))


def test_a_quarter_must_start_on_a_quarter_first_day():
    with pytest.raises(BadQuarter):
        Quarter(date(2027, 2, 1))
    with pytest.raises(BadQuarter):
        Quarter(date(2027, 1, 2))
