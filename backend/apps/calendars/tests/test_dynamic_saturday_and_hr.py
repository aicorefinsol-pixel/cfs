"""Dec 2026: dynamic Saturday rule, HR-owned calendar, update endpoint, month view, audit."""

from datetime import date, timedelta

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.calendars import services
from apps.calendars.models import BusinessCalendar, CalendarDay

pytestmark = pytest.mark.django_db
URL = "/api/v1/calendars/company/"


def _saturdays(year, month):
    d, out = date(year, month, 1), []
    while d.month == month:
        if d.weekday() == 5:
            out.append(d)
        d += timedelta(days=1)
    return out


# 4-Saturday months: 1st and 3rd work. 5-Saturday months: 1st, 2nd and 4th work.
FOUR = [(2026, 11), (2027, 6), (2027, 2)]
FIVE = [(2026, 10), (2027, 5), (2027, 1)]


@pytest.mark.parametrize(("year", "month"), FOUR)
def test_four_saturday_month_first_and_third_work(year, month):
    sats = _saturdays(year, month)
    assert len(sats) == 4
    assert [services.is_working_day(d) for d in sats] == [True, False, True, False]


@pytest.mark.parametrize(("year", "month"), FIVE)
def test_five_saturday_month_first_second_and_fourth_work(year, month):
    sats = _saturdays(year, month)
    assert len(sats) == 5
    assert [services.is_working_day(d) for d in sats] == [True, True, False, True, False]


def test_every_sunday_is_off_and_weekdays_work_across_a_year():
    d = date(2026, 1, 1)
    while d < date(2027, 1, 1):
        if d.weekday() == 6:
            assert not services.is_working_day(d), d
        elif d.weekday() < 5:
            assert services.is_working_day(d), d
        d += timedelta(days=1)


def test_holiday_and_special_working_day_override_the_pattern():
    cal = BusinessCalendar.objects.get(code="COMPANY")
    CalendarDay.objects.create(
        calendar=cal, date=date(2026, 10, 10), kind="HOLIDAY", name="Holiday on a working Saturday"
    )
    CalendarDay.objects.create(
        calendar=cal, date=date(2026, 10, 17), kind="SPECIAL_WORKING_DAY", name="Special Saturday"
    )
    CalendarDay.objects.create(
        calendar=cal, date=date(2026, 10, 18), kind="SPECIAL_WORKING_DAY", name="Special Sunday"
    )
    CalendarDay.objects.create(
        calendar=cal, date=date(2026, 10, 7), kind="HOLIDAY", name="Midweek holiday"
    )
    assert [services.is_working_day(date(2026, 10, d)) for d in (10, 17, 18, 7)] == [
        False,
        True,
        True,
        False,
    ]


def test_the_legacy_saturday_list_is_ignored():
    BusinessCalendar.objects.filter(code="COMPANY").update(
        saturday_working_occurrences=[1, 2, 3, 4, 5]
    )
    assert (
        services.is_working_day(date(2026, 10, 17)) is False
    )  # 3rd Saturday of a 5-Saturday month


def test_month_view_counts_and_statuses():
    cal = BusinessCalendar.objects.get(code="COMPANY")
    CalendarDay.objects.create(
        calendar=cal, date=date(2026, 11, 11), kind="HOLIDAY", name="Mid-month"
    )
    v = services.month_view(2026, 11, today=date(2026, 11, 1))
    by = {d["date"]: d for d in v["days"]}
    assert v["saturdays_in_month"] == 4 and len(v["days"]) == 30
    assert (
        by[date(2026, 11, 7)]["status"] == "WORKING"
        and by[date(2026, 11, 14)]["status"] == "WEEKLY_OFF"
    )
    assert (
        by[date(2026, 11, 11)]["status"] == "HOLIDAY"
        and by[date(2026, 11, 8)]["status"] == "WEEKLY_OFF"
    )
    assert v["counts"]["holidays"] == 1
    assert v["counts"]["working"] + v["counts"]["weekly_off"] + v["counts"]["holidays"] == 30
    assert [u["name"] for u in v["upcoming"]] == ["Mid-month"]


def test_month_endpoint_is_readable_by_everyone_and_validates(client_for, make_user):
    client = client_for(make_user(roles.EMPLOYEE))
    assert client.get(f"{URL}month/", {"year": 2026, "month": 10}).status_code == 200
    assert client.get(f"{URL}month/", {"year": 2026, "month": 13}).status_code == 400
    assert client.get(f"{URL}month/", {"year": "x", "month": 1}).status_code == 400


def test_hr_edits_a_day_with_old_and_new_values_audited(client_for, make_user):
    hr = client_for(make_user(roles.HR))
    created = hr.post(
        f"{URL}days/", {"date": "2026-10-05", "kind": "HOLIDAY", "name": "Festival"}
    ).json()
    r = hr.patch(
        f"{URL}days/{created['id']}/", {"name": "Festival of lights", "date": "2026-10-06"}
    )
    assert (
        r.status_code == 200
        and r.json()["name"] == "Festival of lights"
        and r.json()["date"] == "2026-10-06"
    )
    row = AuditLog.objects.get(action="calendar.day_updated")
    assert row.old_value["name"] == "Festival" and row.new_value["name"] == "Festival of lights"
    assert (
        hr.post(
            f"{URL}days/", {"date": "2026-10-06", "kind": "HOLIDAY", "name": "Again"}
        ).status_code
        == 409
    )
    other = hr.post(
        f"{URL}days/", {"date": "2026-10-08", "kind": "HOLIDAY", "name": "Other"}
    ).json()
    clash = hr.patch(f"{URL}days/{other['id']}/", {"date": "2026-10-06"})
    assert clash.status_code == 409 and "Festival of lights" in clash.json()["message"]


@pytest.mark.parametrize("role", [roles.ADMIN, roles.BOSS])
def test_admin_and_boss_read_but_cannot_change(client_for, make_user, role):
    client = client_for(make_user(role))
    assert client.get(URL).status_code == 200
    assert (
        client.post(
            f"{URL}days/", {"date": "2026-10-05", "kind": "HOLIDAY", "name": "x"}
        ).status_code
        == 403
    )
    entry = CalendarDay.objects.create(
        calendar=BusinessCalendar.objects.get(code="COMPANY"),
        date=date(2026, 10, 6),
        kind="HOLIDAY",
        name="x",
    )
    assert client.patch(f"{URL}days/{entry.pk}/", {"name": "y"}).status_code == 403
    assert client.delete(f"{URL}days/{entry.pk}/").status_code == 403
    assert CalendarDay.objects.get(pk=entry.pk).name == "x"


def test_a_finalized_month_cannot_be_changed_through_the_api(client_for, make_user):
    from apps.org.tests.factories import EmployeeFactory
    from apps.performance.models import MonthlyPerformance

    MonthlyPerformance.objects.create(
        employee=EmployeeFactory(),
        year=2026,
        month=9,
        period_start=date(2026, 9, 1),
        period_end=date(2026, 9, 30),
        status="FINALIZED",
    )
    hr = client_for(make_user(roles.HR))
    r = hr.post(f"{URL}days/", {"date": "2026-09-14", "kind": "HOLIDAY", "name": "Late"})
    assert r.status_code == 409 and r.json()["code"] == "calendar_period_finalized"
    assert not CalendarDay.objects.exists()
