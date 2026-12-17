# ruff: noqa: F811  (shared fixtures are imported, then used by name as test arguments)
"""Leave Phase 4 (leave requests) on a migrated PostgreSQL test database: submission and its
validation, approval through the Phase 3 ledger, rejection, withdrawal, revocation, the day-end
sweep, escalation, reminders, the database guards and the API.

Test users receive their permissions directly (test set-up only); nothing under test grants anything
to any role. All numbers are TEST values, not company policy. Dates: 2027-06-14 .. 18 are a normal
Monday-Friday (Sat 12 is a non-working Saturday, Sun 13 the weekly off)."""

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import Group
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from apps.audit.models import AuditLog
from apps.calendars.models import BusinessCalendar, CalendarDay, DayKind
from apps.core.errors import FieldValidationError
from apps.core.timeutils import IST
from apps.leave import perms
from apps.leave import request_services as svc
from apps.leave import requests as rq
from apps.leave.errors import (
    LeaveNotFound,
    LeavePermissionDenied,
    LeaveRequestsDisabled,
    LeaveStateError,
    LedgerInsufficientBalance,
    RequestBalanceChanged,
    RequestBeyondLeavingDate,
    RequestDuplicate,
    RequestNothingToRevoke,
    RequestOverlap,
    RequestReviewerNotEligible,
    RequestSelfReview,
    RequestStale,
)
from apps.leave.models import (
    LeaveEscalation,
    LeaveLedgerEntry,
    LeaveRequest,
    LeaveRequestDay,
    LeaveRequestEvent,
    LeaveType,
)
from apps.leave.tests.test_entitlements_db import (  # noqa: F401 - the shared fixtures
    MANUAL,
    Y2027,
    enter,
    grant,
    staff,
    verified,
    world,
)
from apps.notifications.models import Notification
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db

API = "/api/v1/leave"
NOW = datetime(2027, 6, 1, 12, 0, tzinfo=IST)  # a Tuesday; every leave date below is 13+ days away
MON, TUE, WED, THU, FRI = (date(2027, 6, d) for d in (14, 15, 16, 17, 18))
SAT, SUN = date(2027, 6, 12), date(2027, 6, 13)


def ist(day, hour=12, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)


def full(*days):
    return [{"date": d, "slot": rq.FULL} for d in days]


@pytest.fixture(autouse=True)
def module_on(settings):
    settings.LEAVE_REQUESTS_ENABLED = True


def group(name):
    return Group.objects.get_or_create(name=name)[0]


def person(make_user, email, *codes, groups=()):
    user = grant(make_user(email=email), *codes) if codes else make_user(email=email)
    for name in groups:
        user.groups.add(group(name))
    return type(user).objects.get(pk=user.pk)


@pytest.fixture
def cast(make_user, staff, world):
    c = SimpleNamespace()
    c.emp_user = person(make_user, "rq-emp@example.com", perms.SUBMIT_REQUEST)
    c.emp = EmployeeFactory(
        full_name="Asha Rao", user=c.emp_user, date_of_joining=date(2024, 1, 10)
    )
    c.hr = person(
        make_user, "rq-hr@example.com", perms.REVIEW_REQUEST, perms.SUBMIT_REQUEST, groups=["HR"]
    )
    c.hr2 = person(
        make_user,
        "rq-hr2@example.com",
        perms.REVIEW_REQUEST,
        perms.REVIEW_HR_REQUEST,
        groups=["HR"],
    )
    c.admin = person(
        make_user,
        "rq-admin@example.com",
        perms.REVIEW_HR_REQUEST,
        perms.REVIEW_ADMIN_BOSS_REQUEST,
        perms.REVOKE_REQUEST,
        perms.VIEW_REQUESTS,
        perms.SUBMIT_REQUEST,
        groups=["Admin"],
    )
    c.admin2 = person(
        make_user,
        "rq-admin2@example.com",
        perms.REVIEW_HR_REQUEST,
        perms.REVIEW_ADMIN_BOSS_REQUEST,
        perms.REVOKE_REQUEST,
        groups=["Admin"],
    )
    c.boss = person(
        make_user,
        "rq-boss@example.com",
        perms.REVIEW_ADMIN_BOSS_REQUEST,
        perms.SUBMIT_REQUEST,
        groups=["Boss", "Admin"],
    )
    c.hr_emp_user = person(make_user, "rq-hremp@example.com", perms.SUBMIT_REQUEST, groups=["HR"])
    hr_dept = Department.objects.get(code="HR")
    c.hr_emp = EmployeeFactory(
        full_name="Hema HR",
        user=c.hr_emp_user,
        department=hr_dept,
        date_of_joining=date(2024, 1, 10),
    )
    c.admin_emp = EmployeeFactory(
        full_name="Adi Admin", user=c.admin, date_of_joining=date(2024, 1, 10)
    )
    c.boss_emp = EmployeeFactory(
        full_name="Bo Boss", user=c.boss, date_of_joining=date(2024, 1, 10)
    )
    c.staff = staff
    return c


def fund(cast, emp=None, code="CL", **kw):
    """A verified, credited entitlement (CL 12 days from the policy, EL 9 days when MANUAL)."""
    return verified(cast.staff, emp or cast.emp, code, **kw)


def submit(cast, days, *, user=None, code="CL", key=None, reason="", now=NOW, evidence=""):
    return svc.submit_request(
        actor=user or cast.emp_user,
        leave_type_code=code,
        days=days,
        client_key=key or uuid.uuid4().hex,
        reason=reason,
        evidence=evidence,
        now=now,
    )


def approve(row, actor, **kw):
    kw.setdefault("now", NOW)
    return svc.approve_request(actor=actor, request_id=row.pk, **kw)


def fresh(row):
    return LeaveRequest.objects.get(pk=row.pk)


def ledger(**filters):
    return LeaveLedgerEntry.objects.filter(source_type="LEAVE_REQUEST", **filters)


def balance(emp, code="CL", year=Y2027):
    from apps.leave import ledger_services as ls

    return ls.balance_of(emp.pk, LeaveType.objects.get(code=code).pk, year)


def audit_count(action):
    return AuditLog.objects.filter(action=action).count()


# --- the module switch ---


def test_with_the_switch_off_nothing_can_be_done_and_the_api_does_not_exist(cast, settings):
    fund(cast)
    settings.LEAVE_REQUESTS_ENABLED = False
    with pytest.raises(LeaveRequestsDisabled):
        submit(cast, full(MON))
    client = APIClient()
    client.force_login(cast.emp_user)
    for method, url in (
        ("get", "/requests/access/"),
        ("get", "/requests/"),
        ("post", "/requests/"),
        ("get", "/requests/review/"),
        ("get", "/escalations/"),
        ("put", "/requests/settings/"),
    ):
        assert getattr(client, method)(f"{API}{url}").status_code == 404
    assert LeaveRequest.objects.count() == 0


def test_the_nine_permissions_are_registered_and_held_by_no_group_and_no_user(db):
    from django.contrib.auth.models import Permission

    rows = Permission.objects.filter(
        content_type__app_label="leave", codename__in=[p.split(".", 1)[1] for p in perms.REQUEST]
    )
    assert rows.count() == 9
    for row in rows:
        assert not row.group_set.exists() and not row.user_set.exists()


# --- submission ---


def test_submitting_creates_the_request_its_days_events_and_audit_but_reserves_nothing(cast):
    fund(cast)
    before = balance(cast.emp)
    row = submit(cast, full(MON, TUE), reason="")
    assert row.status == "SUBMITTED" and row.notice_class == "NORMAL" and row.version == 1
    assert row.total_days == Decimal("2.00") and row.charged_days == Decimal("2.00")
    assert row.applicant_category == "REGULAR" and row.first_date == MON and row.last_date == TUE
    days = list(row.days.all())
    assert [d.leave_date for d in days] == [MON, TUE] and {d.status for d in days} == {"REQUESTED"}
    assert all(d.policy_version_id == world_cl(row) and d.policy_digest for d in days)
    assert row.notice_policy_digest and row.notice_settings["notice_days"] == 3
    assert [e.event_type for e in row.events.all()] == ["SUBMITTED"]
    assert audit_count("leave.request_submitted") == 1
    assert ledger().count() == 0 and balance(cast.emp) == before  # nothing reserved (U11)


def world_cl(row):
    from apps.leave.models import LeavePolicyVersion

    return LeavePolicyVersion.objects.get(leave_type__code="CL", status="ACTIVE").pk


def test_the_confirmation_and_reviewer_alerts_are_in_app_and_deduplicated(cast):
    fund(cast)
    row = submit(cast, full(MON), key="k1")
    kinds = list(Notification.objects.filter(leave_request=row).values_list("kind", "recipient"))
    assert ("LEAVE_REQUEST", cast.emp_user.pk) in kinds  # the confirmation
    assert ("LEAVE_REQUEST", cast.hr.pk) in kinds  # the HR reviewer
    count = Notification.objects.filter(leave_request=row).count()
    again = submit(cast, full(MON), key="k1")  # the same submission again
    assert again.pk == row.pk and Notification.objects.filter(leave_request=row).count() == count


def test_the_inbox_marks_only_the_applicants_own_request_so_it_opens_my_leave(cast):
    """The applicant's "was submitted" confirmation and the reviewer's alert share the kind
    LEAVE_REQUEST; leave_request_own tells the app which page to open (My leave vs Leave review).
    Each person still sees only their own notifications."""
    fund(cast)
    row = submit(cast, full(MON), key="own-1")

    def inbox(user):
        client = APIClient()
        client.force_login(user)
        response = client.get("/api/v1/notifications/")
        assert response.status_code == 200, response.content
        return [n for n in response.json()["results"] if n["leave_request"] == row.pk]

    mine = inbox(cast.emp_user)
    assert [(n["kind"], n["leave_request_own"]) for n in mine] == [("LEAVE_REQUEST", True)]
    assert mine[0]["title"] == f"Your leave request {row.pk} was submitted"
    alerts = inbox(cast.hr)
    assert alerts and all(n["kind"] == "LEAVE_REQUEST" for n in alerts)
    assert not any(n["leave_request_own"] for n in alerts)  # someone else's request
    svc.approve_request(actor=cast.hr, request_id=row.pk, now=NOW)
    decided = [n for n in inbox(cast.emp_user) if n["kind"] == "LEAVE_DECISION"]
    assert decided and all(n["leave_request_own"] for n in decided)


def test_a_submission_needs_the_submit_permission_and_a_linked_active_employee(cast, make_user):
    fund(cast)
    outsider = person(make_user, "rq-out@example.com")
    with pytest.raises(LeavePermissionDenied):
        submit(cast, full(MON), user=outsider)
    nolink = person(make_user, "rq-nolink@example.com", perms.SUBMIT_REQUEST)
    with pytest.raises(LeavePermissionDenied):
        submit(cast, full(MON), user=nolink)
    assert audit_count("leave.request_refused") >= 1 and LeaveRequest.objects.count() == 0


@pytest.mark.parametrize("bad", [SAT, SUN])
def test_a_non_working_date_is_refused_on_the_backend(cast, bad):
    fund(cast)
    with pytest.raises(FieldValidationError) as caught:
        submit(cast, full(MON, bad))
    assert caught.value.code == "leave_date_not_eligible" and LeaveRequest.objects.count() == 0


def test_a_public_holiday_is_refused_and_a_special_working_day_follows_the_policy(cast):
    fund(cast)
    calendar = BusinessCalendar.objects.get(code="COMPANY")
    CalendarDay.objects.create(
        calendar=calendar, date=TUE, kind=DayKind.HOLIDAY, name="Test holiday"
    )
    CalendarDay.objects.create(
        calendar=calendar, date=SUN, kind=DayKind.SPECIAL_WORKING_DAY, name="Test"
    )
    with pytest.raises(FieldValidationError) as caught:
        submit(cast, full(TUE))
    assert caught.value.code == "leave_date_not_eligible"
    row = submit(cast, full(SUN))  # a special working day is eligible; the test policy CHARGES it
    day = row.days.get()
    assert day.day_kind == "SPECIAL_WORKING_DAY" and day.charge_days == Decimal("1.00")


def test_half_days_cost_half_and_the_two_halves_of_one_date_can_coexist(cast):
    fund(cast)
    first = submit(cast, [{"date": MON, "slot": rq.FIRST_HALF}])
    assert first.total_days == first.charged_days == Decimal("0.50")
    second = submit(cast, [{"date": MON, "slot": rq.SECOND_HALF}])
    assert second.status == "SUBMITTED"
    with pytest.raises(RequestOverlap):
        submit(cast, [{"date": MON, "slot": rq.FIRST_HALF}])
    with pytest.raises(RequestOverlap):
        submit(cast, full(MON))


def test_a_full_day_blocks_either_half_and_a_rejected_request_frees_its_dates(cast):
    fund(cast)
    row = submit(cast, full(MON))
    with pytest.raises(RequestOverlap):
        submit(cast, [{"date": MON, "slot": rq.SECOND_HALF}])
    svc.reject_request(actor=cast.hr, request_id=row.pk, reason="Busy period", now=NOW)
    assert submit(cast, full(MON)).status == "SUBMITTED"


def test_the_same_client_key_returns_the_same_request_and_a_different_one_conflicts(cast):
    fund(cast)
    row = submit(cast, full(MON), key="same")
    assert submit(cast, full(MON), key="same").pk == row.pk
    with pytest.raises(RequestDuplicate):
        submit(cast, full(TUE), key="same")
    assert LeaveRequest.objects.count() == 1


def test_short_notice_needs_a_reason_and_is_flagged_for_the_reviewer(cast):
    fund(cast)
    soon = [{"date": date(2027, 6, 2), "slot": rq.FULL}]  # tomorrow: less than 3 days' notice
    with pytest.raises(FieldValidationError) as caught:
        submit(cast, soon)
    assert caught.value.code == "leave_reason_required"
    row = submit(cast, soon, reason="Family matter")
    assert row.notice_class == "SHORT_NOTICE"
    assert Notification.objects.filter(recipient=cast.hr, title__startswith="Short-notice").exists()


def test_a_retrospective_request_is_allowed_inside_the_window_only(cast):
    fund(cast)
    now = ist(date(2027, 6, 16))
    row = submit(cast, full(MON), reason="Was unwell", now=now)  # 2 days ago; the window is 2
    assert row.notice_class == "RETROSPECTIVE"
    with pytest.raises(FieldValidationError) as caught:
        submit(cast, full(date(2027, 6, 9)), reason="Late", now=now)  # 7 days ago
    assert caught.value.code == "leave_outside_emergency_window"
    with pytest.raises(FieldValidationError):  # one bad past date blocks the whole submission
        submit(cast, full(MON, date(2027, 6, 9), date(2027, 6, 21)), reason="Mixed", now=now)
    assert LeaveRequest.objects.count() == 1


def test_paid_leave_needs_an_actual_ledger_credit(cast):
    with pytest.raises(FieldValidationError) as caught:  # no entitlement at all
        submit(cast, full(MON))
    assert caught.value.code == "leave_no_ledger_credit"
    # a verified MONTHLY entitlement is not a ledger credit either
    verified(cast.staff, cast.emp, "SL")
    with pytest.raises(FieldValidationError) as sick:
        submit(cast, full(MON), code="SL")
    assert sick.value.code == "leave_no_ledger_credit"
    assert LeaveRequest.objects.count() == 0 and ledger().count() == 0


def test_a_request_beyond_the_available_balance_is_refused_without_converting_to_lwp(cast):
    fund(cast)  # CL 12 days
    days = [
        d for d in (date(2027, 6, 14) + timedelta(days=i) for i in range(20)) if d.weekday() < 5
    ]
    with pytest.raises(LedgerInsufficientBalance):
        submit(cast, full(*days[:13]))
    assert (
        LeaveRequest.objects.count() == 0
        and not LeaveRequest.objects.filter(leave_type__code="LWP").exists()
    )


def test_leave_without_pay_needs_no_balance_and_never_touches_the_ledger(cast):
    row = submit(cast, full(MON, TUE), code="LWP")
    assert row.charged_days == Decimal("0.00") and {d.charge_days for d in row.days.all()} == {
        Decimal("0.00")
    }
    approved = approve(row, cast.hr)
    assert approved.status == "APPROVED" and ledger().count() == 0
    assert all(d.reserve_entry_id is None and d.status == "RESERVED" for d in approved.days.all())


def set_leaving(cast, day):
    cast.emp.date_of_leaving = day
    cast.emp.save()


def test_a_new_submission_after_the_leaving_date_is_blocked(cast):
    fund(cast)
    set_leaving(cast, date(2027, 5, 31))  # NOW is 2027-06-01
    with pytest.raises(FieldValidationError) as caught:
        submit(cast, full(MON))
    assert caught.value.code == "leave_submission_after_leaving"
    assert LeaveRequest.objects.count() == 0 and not Notification.objects.exists()


def test_a_submission_on_the_inclusive_leaving_date_is_accepted(cast):
    fund(cast)
    set_leaving(cast, date(2027, 6, 1))  # the same IST day as the submission
    row = submit(cast, full(date(2027, 6, 1)), reason="My last day")
    assert row.status == "SUBMITTED" and row.notice_class == "SHORT_NOTICE"
    assert not row.events.filter(event_type="LEAVING_DATE_FLAGGED").exists()  # not beyond it


def test_a_request_crossing_the_leaving_date_is_accepted_flagged_and_shown_to_reviewers(cast):
    fund(cast)
    set_leaving(cast, TUE)  # still employed on the submission day, leaving on Tuesday
    row = submit(cast, full(MON, TUE, WED))
    assert row.status == "SUBMITTED" and row.total_days == Decimal("3.00")
    flag = row.events.get(event_type="LEAVING_DATE_FLAGGED")
    assert flag.detail == {"date_of_leaving": TUE.isoformat()}
    alert = Notification.objects.get(leave_request=row, recipient=cast.hr, kind="LEAVE_REQUEST")
    assert "WARNING" in alert.body and "last working day" in alert.body
    assert row.pk in [r.pk for r in svc.reviewable_requests(cast.hr)]
    assert ledger().count() == 0  # nothing reserved


def test_approval_of_a_request_crossing_the_leaving_date_is_blocked_entirely(cast):
    fund(cast)
    set_leaving(cast, TUE)
    row = submit(cast, full(MON, TUE, WED))
    before = list(row.events.values_list("event_type", flat=True))
    with pytest.raises(RequestBeyondLeavingDate) as caught:
        approve(row, cast.hr)
    assert caught.value.status_code == 409
    assert fresh(row).status == "SUBMITTED" and fresh(row).version == row.version
    assert set(row.days.values_list("status", flat=True)) == {"REQUESTED"}  # no partial approval
    assert ledger().count() == 0 and balance(cast.emp).reserved == 0
    assert list(row.events.values_list("event_type", flat=True)) == before  # history unchanged
    assert audit_count("leave.request_approved") == 0


def test_the_employee_withdraws_a_crossing_request_and_submits_a_valid_replacement(cast):
    fund(cast)
    set_leaving(cast, TUE)
    crossing = submit(cast, full(MON, TUE, WED))
    with pytest.raises(RequestBeyondLeavingDate):
        approve(crossing, cast.hr)
    svc.withdraw_request(actor=cast.emp_user, request_id=crossing.pk, now=NOW)
    replacement = submit(cast, full(MON, TUE))  # the dates are free again and inside employment
    assert approve(replacement, cast.hr).status == "APPROVED" and ledger().count() == 2
    old = fresh(crossing)
    assert old.status == "WITHDRAWN"
    assert set(old.days.values_list("status", flat=True)) == {"WITHDRAWN"}
    assert list(old.events.values_list("event_type", flat=True)) == [
        "SUBMITTED",
        "LEAVING_DATE_FLAGGED",
        "WITHDRAWN",
    ]  # the whole history is kept


def test_a_cross_year_request_keeps_one_row_and_allocates_each_date_to_its_own_year(cast):
    fund(cast)
    fund(cast, year_start=date(2028, 4, 1))
    days = full(date(2028, 3, 30), date(2028, 3, 31), date(2028, 4, 3), date(2028, 4, 4))
    row = submit(cast, days, now=ist(date(2028, 3, 1)))
    assert row.total_days == Decimal("4.00") and LeaveRequest.objects.count() == 1
    assert {d.year_start for d in row.days.all()} == {date(2027, 4, 1), date(2028, 4, 1)}
    approve(row, cast.hr, now=ist(date(2028, 3, 1)))
    assert balance(cast.emp).reserved == Decimal("2.00")
    assert balance(cast.emp, year=date(2028, 4, 1)).reserved == Decimal("2.00")
    assert {e.year_start for e in ledger()} == {date(2027, 4, 1), date(2028, 4, 1)}


def test_the_hr_classification_uses_department_or_role_and_flags_a_mismatch(cast, make_user):
    fund(cast, cast.hr_emp)
    row = submit(cast, full(MON), user=cast.hr_emp_user)
    assert row.applicant_category == "HR" and row.category_flags == []  # both sources agree
    dept_only = EmployeeFactory(
        full_name="Dee Dept",
        user=person(make_user, "rq-dept@example.com", perms.SUBMIT_REQUEST),
        department=Department.objects.get(code="HR"),
        date_of_joining=date(2024, 1, 10),
    )
    fund(cast, dept_only)
    flagged = submit(cast, full(MON), user=dept_only.user)
    assert flagged.applicant_category == "HR" and flagged.category_flags == ["hr_source_mismatch"]
    assert flagged.events.filter(event_type="CATEGORY_MISMATCH_FLAGGED").exists()


def test_boss_and_admin_precedence_over_hr(cast):
    fund(cast, cast.boss_emp)
    assert submit(cast, full(MON), user=cast.boss).applicant_category == "BOSS"
    fund(cast, cast.admin_emp)
    assert submit(cast, full(MON), user=cast.admin).applicant_category == "ADMIN"


# --- approval through the ledger ---


def test_approval_reserves_every_charged_day_through_the_ledger_and_notifies(cast):
    fund(cast)
    row = submit(cast, full(MON, TUE, WED))
    approved = approve(row, cast.hr, note="Fine")
    assert approved.status == "APPROVED" and approved.decided_by_id == cast.hr.pk
    days = list(approved.days.all())
    assert {d.status for d in days} == {"RESERVED"} and all(d.reserve_entry_id for d in days)
    entries = ledger(entry_type="RESERVE")
    assert entries.count() == 3 and {e.effective_date for e in entries} == {MON, TUE, WED}
    assert {e.idempotency_key for e in entries} == {
        rq.ledger_key(row.pk, d.pk, "reserve") for d in days
    }
    assert balance(cast.emp).reserved == Decimal("3.00") and balance(cast.emp).available == Decimal(
        "9.00"
    )
    assert approved.events.filter(event_type="APPROVED").exists()
    assert audit_count("leave.request_approved") == 1
    assert Notification.objects.filter(recipient=cast.emp_user, kind="LEAVE_DECISION").count() == 1


def test_an_approval_retried_after_success_changes_nothing(cast):
    fund(cast)
    row = submit(cast, full(MON))
    approve(row, cast.hr)
    with pytest.raises(LeaveStateError):
        approve(row, cast.hr)
    assert ledger().count() == 1 and Notification.objects.filter(kind="LEAVE_DECISION").count() == 1


def test_insufficient_balance_at_approval_leaves_the_request_submitted_and_reserves_nothing(cast):
    fund(cast)
    first = submit(
        cast,
        [
            {"date": d, "slot": rq.FULL}
            for d in (
                MON,
                TUE,
                WED,
                THU,
                FRI,
                date(2027, 6, 21),
                date(2027, 6, 22),
                date(2027, 6, 23),
            )
        ],
    )
    second = submit(
        cast,
        full(
            date(2027, 6, 24),
            date(2027, 6, 25),
            date(2027, 6, 28),
            date(2027, 6, 29),
            date(2027, 6, 30),
        ),
    )
    approve(first, cast.hr)  # 8 of 12 days
    with pytest.raises(RequestBalanceChanged) as caught:
        approve(second, cast.hr)  # 5 more would need 13
    assert (
        caught.value.status_code == 409
        and caught.value.code == "leave_request_insufficient_balance"
    )
    assert fresh(second).status == "SUBMITTED" and ledger().count() == 8
    assert set(second.days.values_list("status", flat=True)) == {"REQUESTED"}
    assert balance(cast.emp).reserved == Decimal("8.00") and balance(cast.emp).available >= 0


def test_a_failure_on_a_later_day_rolls_back_every_earlier_reservation(cast, monkeypatch):
    fund(cast)
    row = submit(cast, full(MON, TUE, WED, THU))
    from apps.leave import ledger_services as ls

    real, calls = ls.reserve, []

    def failing(**kwargs):
        calls.append(kwargs["leave_date"])
        if len(calls) == 3:
            raise RuntimeError("the third reservation fails")
        return real(**kwargs)

    monkeypatch.setattr(ls, "reserve", failing)
    with pytest.raises(RuntimeError):
        approve(row, cast.hr)
    assert calls == [MON, TUE, WED]  # two reservations had been posted before the failure
    assert ledger().count() == 0 and balance(cast.emp).reserved == Decimal("0.00")
    assert fresh(row).status == "SUBMITTED" and fresh(row).decided_by_id is None
    assert set(row.days.values_list("status", flat=True)) == {"REQUESTED"}
    assert not row.days.exclude(reserve_entry=None).exists()
    monkeypatch.setattr(ls, "reserve", real)
    assert approve(row, cast.hr).status == "APPROVED" and ledger().count() == 4  # then it works


def test_a_real_shortfall_on_the_last_day_also_rolls_everything_back(cast):
    fund(cast, code="EL", **MANUAL)  # 9 days
    early = submit(
        cast,
        full(MON, TUE, WED, THU, FRI, date(2027, 6, 21), date(2027, 6, 22), date(2027, 6, 23)),
        code="EL",
    )
    # both are pending together (nothing is reserved at submission), so the balance covers each
    late = submit(cast, full(date(2027, 6, 24), date(2027, 6, 25)), code="EL")
    approve(early, cast.hr)  # 8 reserved, 1 left
    with pytest.raises(RequestBalanceChanged):
        approve(late, cast.hr)
    assert ledger().count() == 8 and fresh(late).status == "SUBMITTED"


def test_a_stale_version_is_refused(cast):
    fund(cast)
    row = submit(cast, full(MON))
    with pytest.raises(RequestStale):
        approve(row, cast.hr, version=row.version + 5)
    assert fresh(row).status == "SUBMITTED"


def test_a_pending_request_crossing_the_leaving_date_cannot_be_approved_at_all(cast):
    fund(cast)
    row = submit(cast, full(MON, TUE, WED))
    cast.emp.date_of_leaving = TUE  # edited AFTER the submission
    cast.emp.save()
    with pytest.raises(RequestBeyondLeavingDate):
        approve(row, cast.hr)
    assert fresh(row).status == "SUBMITTED" and ledger().count() == 0  # no partial approval
    rejected = svc.reject_request(
        actor=cast.hr, request_id=row.pk, reason="After your last day", now=NOW
    )
    assert rejected.status == "REJECTED"


# --- who may review (U4, U5, G3) ---


def test_nobody_approves_their_own_request_even_when_authorised(cast):
    fund(cast, cast.hr_emp)
    own = submit(cast, full(MON), user=cast.hr_emp_user)
    cast.hr_emp_user = grant(cast.hr_emp_user, perms.REVIEW_HR_REQUEST, perms.REVIEW_REQUEST)
    with pytest.raises(RequestSelfReview):
        approve(own, cast.hr_emp_user)
    assert audit_count("leave.request_refused") >= 1 and fresh(own).status == "SUBMITTED"


def test_a_regular_employee_is_reviewed_by_hr_and_a_reviewer_without_the_permission_is_refused(
    cast,
):
    fund(cast)
    row = submit(cast, full(MON))
    with pytest.raises(LeavePermissionDenied):
        approve(row, cast.admin)  # holds other review permissions, not review_leave_request
    with pytest.raises(RequestSelfReview):
        approve(row, cast.emp_user)  # the applicant, even if authorised, is never a reviewer
    assert approve(row, cast.hr).status == "APPROVED"


def test_an_hr_employees_request_needs_boss_or_admin_never_another_hr(cast):
    fund(cast, cast.hr_emp)
    row = submit(cast, full(MON), user=cast.hr_emp_user)
    with pytest.raises(RequestReviewerNotEligible):
        approve(row, cast.hr2)  # HR holding review_hr_leave_request: another HR is never eligible
    with pytest.raises(LeavePermissionDenied):
        approve(row, cast.hr)  # HR holding only the regular permission
    assert approve(row, cast.admin).status == "APPROVED"


def test_the_hr_queue_never_lists_an_hr_applicant_and_the_independent_queue_does(cast):
    fund(cast, cast.hr_emp)
    fund(cast)
    mine = submit(cast, full(MON))
    hr_request = submit(cast, full(MON), user=cast.hr_emp_user)
    assert [r.pk for r in svc.reviewable_requests(cast.hr)] == [mine.pk]
    assert [r.pk for r in svc.reviewable_requests(cast.hr2)] == [mine.pk]  # also a regular reviewer
    assert hr_request.pk in [r.pk for r in svc.reviewable_requests(cast.admin)]


def test_an_admin_is_reviewed_by_a_different_authorised_admin_or_boss(cast):
    fund(cast, cast.admin_emp)
    row = submit(cast, full(MON), user=cast.admin)
    with pytest.raises(RequestSelfReview):
        approve(row, cast.admin)
    assert approve(row, cast.admin2).status == "APPROVED"


def test_a_boss_is_reviewed_only_by_a_different_non_boss_admin(cast, make_user):
    fund(cast, cast.boss_emp)
    row = submit(cast, full(MON), user=cast.boss)
    other_boss = person(
        make_user, "rq-boss2@example.com", perms.REVIEW_ADMIN_BOSS_REQUEST, groups=["Boss", "Admin"]
    )
    with pytest.raises(RequestSelfReview):
        approve(row, cast.boss)
    with pytest.raises(RequestReviewerNotEligible):
        approve(row, other_boss)  # another Boss, even holding the permission
    assert approve(row, cast.admin2).status == "APPROVED"


def test_without_an_eligible_reviewer_the_request_stays_pending_and_is_escalated(cast, make_user):
    fund(cast, cast.boss_emp)
    holder = person(
        make_user, "rq-esc@example.com", perms.VIEW_ESCALATIONS, perms.RESOLVE_ESCALATIONS
    )
    # only the Boss himself holds the permission a Boss request needs: nobody else is eligible
    cast.admin.user_permissions.clear()
    cast.admin2.user_permissions.clear()
    row = submit(cast, full(TUE), user=cast.boss)
    assert fresh(row).status == "SUBMITTED" and ledger().count() == 0  # never auto-approved
    escalation = LeaveEscalation.objects.get(request=row)
    assert escalation.status == "OPEN" and row.events.filter(event_type="ESCALATED").exists()
    assert Notification.objects.filter(recipient=holder, kind="LEAVE_ESCALATE").count() == 1
    assert not Notification.objects.filter(recipient=cast.admin, kind="LEAVE_ESCALATE").exists()


def test_resolving_an_escalation_never_approves_and_it_reopens_while_nobody_can_review(
    cast, make_user
):
    fund(cast, cast.boss_emp)
    cast.admin.user_permissions.clear()
    cast.admin2.user_permissions.clear()
    holder = person(
        make_user, "rq-esc2@example.com", perms.VIEW_ESCALATIONS, perms.RESOLVE_ESCALATIONS
    )
    row = submit(cast, full(MON), user=cast.boss)
    escalation = LeaveEscalation.objects.get(request=row)
    with pytest.raises(FieldValidationError):
        svc.resolve_escalation(actor=holder, escalation_id=escalation.pk, note="")
    with pytest.raises(LeavePermissionDenied):
        svc.resolve_escalation(actor=cast.hr, escalation_id=escalation.pk, note="x")
    svc.resolve_escalation(
        actor=holder, escalation_id=escalation.pk, note="Asked the owner to name a reviewer"
    )
    assert fresh(row).status == "SUBMITTED" and ledger().count() == 0  # no approval, no authority
    assert svc.sweep_escalations(NOW)["opened"] == 1  # still nobody: it becomes visible again
    assert LeaveEscalation.objects.filter(request=row, status="OPEN").count() == 1
    with pytest.raises(LeavePermissionDenied):
        approve(row, holder)  # resolving gave no review authority


def test_an_escalation_closes_itself_when_a_reviewer_becomes_available(cast, make_user):
    fund(cast, cast.boss_emp)
    cast.admin.user_permissions.clear()
    cast.admin2.user_permissions.clear()
    row = submit(cast, full(MON), user=cast.boss)
    assert LeaveEscalation.objects.get(request=row).status == "OPEN"
    reviewer = person(
        make_user, "rq-late@example.com", perms.REVIEW_ADMIN_BOSS_REQUEST, groups=["Admin"]
    )
    summary = svc.sweep_escalations(NOW)
    assert summary["closed"] == 1 and summary["alerted"] == 1
    assert LeaveEscalation.objects.get(request=row).resolution == "AUTO_REVIEWER_AVAILABLE"
    assert Notification.objects.filter(recipient=reviewer, leave_request=row).exists()


def test_escalations_are_visible_to_nobody_without_the_view_permission(cast, make_user):
    fund(cast, cast.boss_emp)
    cast.admin.user_permissions.clear()
    cast.admin2.user_permissions.clear()
    row = submit(cast, full(MON), user=cast.boss)
    assert LeaveEscalation.objects.filter(request=row).count() == 1
    assert Notification.objects.filter(kind="LEAVE_ESCALATE").count() == 0  # no designated holder
    client = APIClient()
    client.force_login(cast.hr)
    assert client.get(f"{API}/escalations/").status_code == 403


# --- rejection and withdrawal ---


def test_rejection_needs_a_reason_keeps_the_record_and_tells_the_employee(cast):
    fund(cast)
    row = submit(cast, full(MON))
    with pytest.raises(FieldValidationError):
        svc.reject_request(actor=cast.hr, request_id=row.pk, reason="  ", now=NOW)
    done = svc.reject_request(
        actor=cast.hr, request_id=row.pk, reason="Team cover", now=NOW, note="internal"
    )
    assert done.status == "REJECTED" and done.decision_reason == "Team cover"
    assert set(done.days.values_list("status", flat=True)) == {"REJECTED"} and ledger().count() == 0
    assert done.events.filter(event_type="REJECTED", reason="Team cover").exists()
    assert (
        "Team cover"
        in Notification.objects.get(recipient=cast.emp_user, kind="LEAVE_DECISION").body
    )


def test_only_an_eligible_reviewer_may_reject(cast):
    fund(cast)
    row = submit(cast, full(MON))
    with pytest.raises(LeavePermissionDenied):
        svc.reject_request(actor=cast.admin, request_id=row.pk, reason="No", now=NOW)
    assert fresh(row).status == "SUBMITTED"


def test_an_employee_withdraws_only_their_own_submitted_request(cast, make_user):
    fund(cast)
    row = submit(cast, full(MON))
    stranger = person(make_user, "rq-str@example.com", perms.SUBMIT_REQUEST)
    with pytest.raises(LeaveNotFound):
        svc.withdraw_request(actor=stranger, request_id=row.pk, now=NOW)
    done = svc.withdraw_request(actor=cast.emp_user, request_id=row.pk, now=NOW)
    assert done.status == "WITHDRAWN" and done.withdrawn_at and ledger().count() == 0
    assert set(done.days.values_list("status", flat=True)) == {"WITHDRAWN"}
    other = submit(cast, full(TUE))
    approve(other, cast.hr)
    with pytest.raises(LeaveStateError):  # an approved request is not withdrawn through this route
        svc.withdraw_request(actor=cast.emp_user, request_id=other.pk, now=NOW)


# --- retrospective approvals and the day-end sweep ---


def test_a_retrospective_approval_reserves_and_consumes_the_past_days_in_one_transaction(cast):
    fund(cast)
    late = ist(date(2027, 6, 16))  # MON and TUE are in the past, WED is today
    row = submit(cast, full(MON, TUE), reason="Unwell", now=late)
    done = approve(row, cast.hr, now=late)
    assert done.status == "COMPLETED"
    assert set(done.days.values_list("status", flat=True)) == {"TAKEN"}
    assert ledger(entry_type="RESERVE").count() == 2 and ledger(entry_type="CONSUME").count() == 2
    b = balance(cast.emp)
    assert (b.reserved, b.consumed, b.available) == (Decimal(0), Decimal(2), Decimal(10))


def test_a_mixed_request_takes_past_days_and_keeps_future_days_reserved(cast):
    fund(cast)
    late = ist(date(2027, 6, 15), 18)
    row = submit(cast, full(date(2027, 6, 14), date(2027, 6, 21)), reason="Short", now=late)
    done = approve(row, cast.hr, now=late)
    assert done.status == "APPROVED"
    assert sorted(done.days.values_list("status", flat=True)) == ["RESERVED", "TAKEN"]
    b = balance(cast.emp)
    assert (b.reserved, b.consumed) == (Decimal(1), Decimal(1))


def test_the_day_end_sweep_consumes_each_ended_day_exactly_once(cast):
    fund(cast)
    row = submit(cast, full(MON, TUE, WED))
    approve(row, cast.hr)
    assert svc.consume_ended_days(ist(MON, 23, 59)) == {"requests": 0, "days": 0, "error": 0}
    first = svc.consume_ended_days(ist(TUE, 0, 30))  # Monday has ended in IST
    assert first == {"requests": 1, "days": 1, "error": 0}
    again = svc.consume_ended_days(ist(TUE, 0, 45))
    assert again["days"] == 0 and ledger(entry_type="CONSUME").count() == 1
    catch_up = svc.consume_ended_days(ist(date(2027, 6, 20)))  # a sweep that ran late
    assert catch_up["days"] == 2 and ledger(entry_type="CONSUME").count() == 3
    done = fresh(row)
    assert done.status == "COMPLETED" and set(done.days.values_list("status", flat=True)) == {
        "TAKEN"
    }
    b = balance(cast.emp)
    assert (b.reserved, b.consumed, b.available) == (Decimal(0), Decimal(3), Decimal(9))
    assert done.events.filter(event_type="DAY_TAKEN").count() == 3
    assert done.events.filter(event_type="COMPLETED").count() == 1


def test_consumption_uses_the_leave_date_bucket_not_the_date_the_sweep_runs(cast):
    fund(cast)
    fund(cast, year_start=date(2028, 4, 1))
    row = submit(cast, full(date(2028, 3, 31), date(2028, 4, 3)), now=ist(date(2028, 3, 1)))
    approve(row, cast.hr, now=ist(date(2028, 3, 1)))
    svc.consume_ended_days(ist(date(2028, 4, 10)))
    assert balance(cast.emp).consumed == Decimal(1)
    assert balance(cast.emp, year=date(2028, 4, 1)).consumed == Decimal(1)


def test_a_failing_request_does_not_block_the_sweep_and_is_retried(cast, monkeypatch):
    fund(cast)
    fund(cast, code="EL", **MANUAL)
    a = submit(cast, full(MON))
    b = submit(cast, full(TUE), code="EL")
    approve(a, cast.hr)
    approve(b, cast.hr)
    from apps.leave import ledger_services as ls

    real = ls.consume

    def flaky(**kwargs):
        if kwargs["source_id"] == a.pk:
            raise RuntimeError("temporary failure")
        return real(**kwargs)

    monkeypatch.setattr(ls, "consume", flaky)
    summary = svc.consume_ended_days(ist(date(2027, 6, 20)))
    assert summary["error"] == 1 and summary["days"] == 1
    assert fresh(b).status == "COMPLETED" and fresh(a).status == "APPROVED"
    monkeypatch.setattr(ls, "consume", real)
    assert (
        svc.consume_ended_days(ist(date(2027, 6, 20)))["days"] == 1
        and fresh(a).status == "COMPLETED"
    )


def system_user():
    from django.contrib.auth import get_user_model

    return get_user_model().objects.get(email=svc.SYSTEM_ACTOR_EMAIL)


def test_the_day_end_consumption_is_authored_by_the_system_identity_not_the_approver(cast):
    fund(cast)
    row = submit(cast, full(MON, TUE))
    approve(row, cast.hr)
    svc.consume_ended_days(ist(date(2027, 6, 20)))
    system = system_user()
    consumed = ledger(entry_type="CONSUME")
    assert consumed.count() == 2
    assert {e.created_by_id for e in consumed} == {system.pk}  # the system's posting
    assert cast.hr.pk not in {e.created_by_id for e in consumed}  # never the approving person
    assert {e.created_by_id for e in ledger(entry_type="RESERVE")} == {cast.hr.pk}  # the approval
    assert fresh(row).decided_by_id == cast.hr.pk  # the decision stays the human's
    authors = set(
        AuditLog.objects.filter(action="leave.ledger_consume").values_list("actor_user", flat=True)
    )
    assert authors == {system.pk}
    taken = fresh(row).events.filter(event_type="DAY_TAKEN")
    assert taken.count() == 2 and all(e.actor_id is None for e in taken)
    assert all(e.detail["automatic"] is True for e in taken)


def test_the_system_identity_is_inactive_and_confers_no_authority(cast):
    system = system_user()
    assert system.is_active is False and not system.has_usable_password()
    assert not any(svc.holds(system, p) for p in perms.REQUEST)
    assert not system.groups.exists() and not system.user_permissions.exists()


def test_the_system_identity_email_matches_the_one_the_scheduler_uses():
    from apps.recurring.generator import SCHEDULER_EMAIL

    assert svc.SYSTEM_ACTOR_EMAIL == SCHEDULER_EMAIL


def test_a_consumption_made_at_approval_is_the_reviewers_own_action(cast):
    fund(cast)
    late = ist(date(2027, 6, 16))
    row = submit(cast, full(MON), reason="Unwell", now=late)
    approve(row, cast.hr, now=late)
    assert {e.created_by_id for e in ledger(entry_type="CONSUME")} == {cast.hr.pk}
    event = fresh(row).events.get(event_type="DAY_TAKEN")
    assert event.actor_id == cast.hr.pk and event.detail["automatic"] is False


def test_without_the_system_identity_the_sweep_fails_visibly_and_blames_nobody(cast):
    from django.contrib.auth import get_user_model

    fund(cast)
    row = submit(cast, full(MON))
    approve(row, cast.hr)
    get_user_model().objects.filter(email=svc.SYSTEM_ACTOR_EMAIL).update(email="renamed@x.test")
    summary = svc.consume_ended_days(ist(date(2027, 6, 20)))
    assert summary["error"] == 1 and summary["days"] == 0
    assert ledger(entry_type="CONSUME").count() == 0  # nothing was posted under a person's name
    assert fresh(row).days.get().status == "RESERVED"


def test_zero_charge_days_become_taken_without_any_ledger_entry(cast):
    row = submit(cast, full(MON), code="LWP")
    approve(row, cast.hr)
    svc.consume_ended_days(ist(date(2027, 6, 20)))
    day = fresh(row).days.get()
    assert day.status == "TAKEN" and day.consume_entry_id is None and ledger().count() == 0


def test_the_sweep_does_nothing_while_the_module_is_off(cast, settings):
    fund(cast)
    approve(submit(cast, full(MON)), cast.hr)
    settings.LEAVE_REQUESTS_ENABLED = False
    assert svc.consume_ended_days(ist(date(2027, 6, 20))) == {"disabled": True}
    assert ledger(entry_type="CONSUME").count() == 0


# --- revocation (U7, U8) ---


def revoke(row, actor, **kw):
    kw.setdefault("reason", "Business need")
    kw.setdefault("evidence", "REF-1")
    kw.setdefault("now", NOW)
    return svc.revoke_days(actor=actor, request_id=row.pk, **kw)


def test_revoking_approved_untaken_leave_releases_each_reservation(cast):
    fund(cast)
    row = submit(cast, full(MON, TUE))
    approve(row, cast.hr)
    done = revoke(row, cast.admin)
    assert done.status == "REVOKED"
    days = list(done.days.all())
    assert {d.status for d in days} == {"RELEASED"} and all(d.release_entry_id for d in days)
    for d in days:  # each release refers to its own original reservation
        assert (
            d.release_entry.reference_entry_id == d.reserve_entry_id
            and d.release_reason == "Business need"
        )
    b = balance(cast.emp)
    assert (b.reserved, b.available) == (Decimal(0), Decimal(12))
    assert audit_count("leave.request_revoked") == 1


def test_revocation_needs_a_reason_evidence_the_permission_and_someone_else(cast):
    fund(cast, cast.admin_emp)
    fund(cast)
    row = submit(cast, full(MON))
    approve(row, cast.hr)
    with pytest.raises(FieldValidationError):
        revoke(row, cast.admin, reason="")
    with pytest.raises(FieldValidationError):
        revoke(row, cast.admin, evidence="")
    with pytest.raises(LeavePermissionDenied):
        revoke(row, cast.hr)
    own = submit(cast, full(TUE), user=cast.admin)
    approve(own, cast.admin2)
    with pytest.raises(RequestSelfReview):
        revoke(own, cast.admin)
    assert fresh(row).status == "APPROVED"


def test_partial_revocation_after_some_days_were_taken(cast):
    fund(cast)
    row = submit(cast, full(MON, TUE, WED, THU, FRI))
    approve(row, cast.hr)
    svc.consume_ended_days(ist(WED, 0, 30))  # Monday and Tuesday have been taken
    assert fresh(row).status == "APPROVED"
    done = revoke(row, cast.admin, now=ist(WED, 9))  # Wed-Fri still untaken
    assert done.status == "PARTIALLY_REVOKED"
    by_date = {d.leave_date: d.status for d in done.days.all()}
    assert by_date == {
        MON: "TAKEN",
        TUE: "TAKEN",
        WED: "RELEASED",
        THU: "RELEASED",
        FRI: "RELEASED",
    }
    assert ledger(entry_type="RELEASE").count() == 3 and ledger(entry_type="CONSUME").count() == 2
    b = balance(cast.emp)
    assert (b.reserved, b.consumed, b.available) == (Decimal(0), Decimal(2), Decimal(10))
    with pytest.raises(RequestNothingToRevoke):
        revoke(row, cast.admin, now=ist(WED, 10))  # nothing untaken is left
    taken = done.days.get(leave_date=MON)
    with pytest.raises(FieldValidationError):
        revoke(row, cast.admin, day_ids=[taken.pk], now=ist(WED, 10))
    assert ledger(entry_type="CONSUME").count() == 2  # consumed history untouched


def test_individual_days_can_be_revoked_and_the_rest_stay_approved_for_the_sweep(cast):
    fund(cast)
    row = submit(cast, full(MON, TUE, WED))
    approve(row, cast.hr)
    tue = row.days.get(leave_date=TUE)
    done = revoke(row, cast.admin, day_ids=[tue.pk])
    assert done.status == "PARTIALLY_REVOKED"
    svc.consume_ended_days(ist(date(2027, 6, 20)))  # the remaining reserved days are still taken
    assert fresh(row).status == "PARTIALLY_REVOKED"
    assert sorted(fresh(row).days.values_list("status", flat=True)) == [
        "RELEASED",
        "TAKEN",
        "TAKEN",
    ]


def test_a_day_whose_ist_day_has_ended_cannot_be_revoked_even_if_the_sweep_has_not_run(cast):
    fund(cast)
    row = submit(cast, full(MON))
    approve(row, cast.hr)
    assert revoke(row, cast.admin, now=ist(MON, 23, 30)).status == "REVOKED"  # still the leave day
    other = submit(cast, full(TUE))
    approve(other, cast.hr)
    with pytest.raises(RequestNothingToRevoke):
        revoke(other, cast.admin, now=ist(date(2027, 6, 16), 0, 5))


def test_a_revoked_request_cannot_be_revoked_again_and_a_rejected_one_cannot_be_revoked(cast):
    fund(cast)
    row = submit(cast, full(MON))
    approve(row, cast.hr)
    revoke(row, cast.admin)
    with pytest.raises(LeaveStateError):
        revoke(row, cast.admin)
    rejected = submit(cast, full(TUE))
    svc.reject_request(actor=cast.hr, request_id=rejected.pk, reason="No", now=NOW)
    with pytest.raises(LeaveStateError):
        revoke(rejected, cast.admin)


# --- reminders and the reminder calendar (U14, G7) ---


def test_one_reminder_per_pending_request_recipient_and_ist_day_from_ten(cast):
    fund(cast)
    row = submit(cast, full(MON))
    monday = date(2027, 6, 7)
    assert svc.send_reminders(ist(monday, 9, 59))["due"] is False
    first = svc.send_reminders(ist(monday, 10, 0))
    assert first["due"] is True and first["pending"] == 1 and first["sent"] == 2
    reminders = Notification.objects.filter(leave_request=row, kind="LEAVE_REMINDER")
    assert reminders.count() == 2
    recipients = set(reminders.values_list("recipient_id", flat=True))
    assert recipients == {cast.hr.pk, cast.hr2.pk}  # both HR reviewers
    assert (
        svc.send_reminders(ist(monday, 15, 0))["sent"] == 0
    )  # a retry or later run writes nothing
    assert reminders.count() == 2
    assert row.events.filter(event_type="REMINDER_SENT").count() == 1
    assert svc.send_reminders(ist(date(2027, 6, 8), 10, 0))["sent"] == 2  # the next IST day
    assert reminders.count() == 4


def test_reminders_stop_after_a_decision_or_a_withdrawal(cast):
    fund(cast)
    approved = submit(cast, full(MON))
    withdrawn = submit(cast, full(TUE))
    approve(approved, cast.hr)
    svc.withdraw_request(actor=cast.emp_user, request_id=withdrawn.pk, now=NOW)
    assert svc.send_reminders(ist(date(2027, 6, 7), 11))["pending"] == 0
    assert not Notification.objects.filter(kind="LEAVE_REMINDER").exists()


def test_the_default_reminds_every_calendar_day_and_working_days_mode_skips_a_sunday(
    cast, make_user
):
    fund(cast)
    submit(cast, full(MON))
    configurer = person(make_user, "rq-conf@example.com", perms.CONFIGURE_REMINDERS)
    assert svc.reminder_mode() == "ALL_DAYS"
    assert svc.send_reminders(ist(SUN, 10, 0))["sent"] == 2  # the default includes weekends
    row = svc.set_reminder_mode(actor=configurer, mode="WORKING_DAYS")  # no restart needed
    assert row.reminder_mode == "WORKING_DAYS" and audit_count("leave.reminder_mode_changed") == 1
    skipped = svc.send_reminders(ist(date(2027, 6, 20), 10, 0))  # another Sunday
    assert skipped["due"] is False
    assert svc.send_reminders(ist(date(2027, 6, 21), 10, 0))["sent"] == 2  # a working Monday
    assert svc.send_reminders(ist(date(2027, 6, 22), 10, 0))["due"] is True


def test_only_the_configuration_permission_changes_the_reminder_calendar(cast):
    with pytest.raises(LeavePermissionDenied):
        svc.set_reminder_mode(actor=cast.admin, mode="WORKING_DAYS")
    assert svc.reminder_mode() == "ALL_DAYS"


def test_a_request_with_no_reviewer_reminds_the_designated_escalation_holders(cast, make_user):
    fund(cast, cast.boss_emp)
    cast.admin.user_permissions.clear()
    cast.admin2.user_permissions.clear()
    holder = person(make_user, "rq-esc3@example.com", perms.VIEW_ESCALATIONS)
    row = submit(cast, full(MON), user=cast.boss)
    svc.send_reminders(ist(date(2027, 6, 7), 10))
    assert (
        Notification.objects.filter(
            leave_request=row, kind="LEAVE_REMINDER", recipient=holder
        ).count()
        == 1
    )


# --- the database guards ---


def test_the_database_refuses_an_overlapping_day_even_when_the_service_is_bypassed(cast):
    fund(cast)
    row = submit(cast, full(MON))
    other = submit(cast, full(TUE))
    day = row.days.get()
    with pytest.raises(IntegrityError, match="leave_request_day_overlap"), transaction.atomic():
        LeaveRequestDay.objects.create(
            request=other,
            employee=cast.emp,
            leave_date=MON,
            slot="FIRST_HALF",
            days=Decimal("0.5"),
            day_kind="WORKING_DAY",
            charge_days=Decimal("0.5"),
            year_start=day.year_start,
            year_end=day.year_end,
            policy_version=day.policy_version,
            policy_digest=day.policy_digest,
            calendar_snapshot=day.calendar_snapshot,
            status="REQUESTED",
        )


def test_facts_events_and_decisions_are_immutable_in_the_database(cast):
    fund(cast)
    row = submit(cast, full(MON))
    approve(row, cast.hr)
    row = fresh(row)
    day = row.days.get()
    for change in (
        lambda: LeaveRequest.objects.filter(pk=row.pk).update(total_days=Decimal("9")),
        lambda: LeaveRequest.objects.filter(pk=row.pk).update(reason="changed"),
        lambda: LeaveRequest.objects.filter(pk=row.pk).update(decided_by=cast.admin),
        lambda: LeaveRequestDay.objects.filter(pk=day.pk).update(policy_digest="x" * 64),
        lambda: LeaveRequestDay.objects.filter(pk=day.pk).update(leave_date=TUE),
        lambda: LeaveRequestDay.objects.filter(pk=day.pk).update(reserve_entry=None),
        lambda: LeaveRequestEvent.objects.filter(request=row).update(reason="rewritten"),
        lambda: LeaveRequestEvent.objects.filter(request=row).delete(),
        lambda: LeaveRequest.objects.filter(pk=row.pk).delete(),
        lambda: LeaveRequestDay.objects.filter(pk=day.pk).delete(),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            change()


def test_the_guard_and_truncate_triggers_exist_on_every_new_table(cast):
    """The test session switches the TRUNCATE guards off for its own cleanup (conftest), so the
    refusal itself is checked on the disposable database; here the triggers must exist."""
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT c.relname, t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "WHERE NOT t.tgisinternal AND (c.relname LIKE 'leave_re%' "
            "OR c.relname = 'leave_escalation')"
        )
        found = {(table, name) for table, name in cursor.fetchall()}
    for table in ("leave_request", "leave_request_day", "leave_request_event", "leave_escalation"):
        assert (table, f"{table}_no_truncate") in found
    assert ("leave_request", "leave_request_guard") in found
    assert ("leave_request_day", "leave_request_day_guard") in found
    assert ("leave_request_event", "leave_request_event_append_only") in found


def test_the_database_refuses_illegal_status_moves_and_a_self_decision(cast):
    fund(cast)
    row = submit(cast, full(MON))
    for status in ("COMPLETED", "REVOKED", "PARTIALLY_REVOKED"):
        with pytest.raises(IntegrityError), transaction.atomic():
            LeaveRequest.objects.filter(pk=row.pk).update(
                status=status, decided_by=cast.hr, decided_at=NOW
            )
    with pytest.raises(IntegrityError, match="nobody decides their own"), transaction.atomic():
        LeaveRequest.objects.filter(pk=row.pk).update(
            status="REJECTED", decided_by=cast.emp_user, decided_at=NOW, decision_reason="x"
        )
    with (
        pytest.raises(IntegrityError),
        transaction.atomic(),
    ):  # approved with its days still requested
        LeaveRequest.objects.filter(pk=row.pk).update(
            status="APPROVED", decided_by=cast.hr, decided_at=NOW
        )
    assert fresh(row).status == "SUBMITTED"


def test_the_database_refuses_a_reserved_day_that_points_at_the_wrong_ledger_entry(cast):
    fund(cast)
    row = submit(cast, full(MON, TUE))
    approve(row, cast.hr)
    days = list(row.days.order_by("leave_date"))
    other = submit(cast, full(WED))
    day = other.days.get()
    with pytest.raises(IntegrityError, match="matches its request"), transaction.atomic():
        LeaveRequestDay.objects.filter(pk=day.pk).update(
            status="RESERVED", reserve_entry=days[0].reserve_entry
        )
    with (
        pytest.raises(IntegrityError),
        transaction.atomic(),
    ):  # a reserved day needs its reservation
        LeaveRequestDay.objects.filter(pk=day.pk).update(status="RESERVED")


def test_leave_without_pay_can_never_charge_the_paid_balance_in_the_database(cast):
    row = submit(cast, full(MON), code="LWP")
    day = row.days.get()
    other = submit(cast, full(TUE), code="LWP")
    with pytest.raises(IntegrityError), transaction.atomic():
        LeaveRequestDay.objects.create(
            request=other,
            employee=cast.emp,
            leave_date=WED,
            slot="FULL",
            days=Decimal("1"),
            day_kind="WORKING_DAY",
            charge_days=Decimal("1"),
            year_start=day.year_start,
            year_end=day.year_end,
            policy_version=day.policy_version,
            policy_digest="d" * 64,
            calendar_snapshot=day.calendar_snapshot,
            status="REQUESTED",
        )


def test_the_database_refuses_a_day_before_the_joining_date(cast):
    fund(cast)
    row = submit(cast, full(MON))
    day = row.days.get()
    cast.emp.date_of_joining = WED
    cast.emp.save()
    with pytest.raises(IntegrityError, match="before the joining date"), transaction.atomic():
        LeaveRequestDay.objects.create(
            request=row,
            employee=cast.emp,
            leave_date=TUE,
            slot="FULL",
            days=Decimal("1"),
            day_kind="WORKING_DAY",
            charge_days=Decimal("1"),
            year_start=day.year_start,
            year_end=day.year_end,
            policy_version=day.policy_version,
            policy_digest="d" * 64,
            calendar_snapshot=day.calendar_snapshot,
            status="REQUESTED",
        )


def test_the_database_refuses_a_request_submitted_after_the_leaving_date(cast):
    fund(cast)
    row = submit(cast, full(MON))
    set_leaving(cast, date(2027, 5, 31))
    fields = {
        f.name: getattr(row, f.name)
        for f in LeaveRequest._meta.concrete_fields
        if f.name not in ("id", "created_at", "updated_at")
    }
    fields["client_key"] = "another-key"
    with pytest.raises(IntegrityError, match="after the last working day"), transaction.atomic():
        LeaveRequest.objects.create(**fields)


def test_the_database_refuses_to_approve_a_request_with_a_date_after_the_leaving_date(cast):
    row = submit(cast, full(MON, TUE, WED), code="LWP")  # no ledger entries needed
    set_leaving(cast, TUE)
    LeaveRequestDay.objects.filter(request=row).update(status="RESERVED")
    with pytest.raises(IntegrityError, match="after the last working day"), transaction.atomic():
        LeaveRequest.objects.filter(pk=row.pk).update(
            status="APPROVED", decided_by=cast.hr, decided_at=NOW
        )
    assert fresh(row).status == "SUBMITTED"


# --- the API ---


@pytest.fixture
def clock(monkeypatch):
    """The API cannot be handed a moment, so the service clock stands at NOW (a fixed test day)."""
    monkeypatch.setattr(svc, "timezone", SimpleNamespace(now=lambda: NOW))


def client_for(user):
    client = APIClient()
    client.force_login(user)
    return client


def body(days, **extra):
    return {"leave_type": "CL", "days": days, "client_key": uuid.uuid4().hex, **extra}


def test_the_api_submit_list_detail_and_withdraw_flow(clock, cast):
    fund(cast)
    client = client_for(cast.emp_user)
    created = client.post(
        f"{API}/requests/", body([{"date": "2027-06-14", "slot": "FULL"}]), format="json"
    )
    assert created.status_code == 201, created.json()
    assert created.json()["status"] == "SUBMITTED"
    rid = created.json()["id"]
    assert [r["id"] for r in client.get(f"{API}/requests/").json()] == [rid]
    assert (
        client.get(f"{API}/requests/mine/{rid}/").json()["days_detail"][0]["leave_date"]
        == "2027-06-14"
    )
    done = client.post(f"{API}/requests/{rid}/withdraw/", {}, format="json")
    assert done.status_code == 200 and done.json()["status"] == "WITHDRAWN"


def test_the_api_returns_stable_codes_for_overlap_balance_and_duplicates(clock, cast):
    fund(cast)
    client = client_for(cast.emp_user)
    key = uuid.uuid4().hex
    ok = client.post(
        f"{API}/requests/",
        body([{"date": "2027-06-14", "slot": "FULL"}], client_key=key),
        format="json",
    )
    assert ok.status_code == 201
    clash = client.post(
        f"{API}/requests/", body([{"date": "2027-06-14", "slot": "FIRST_HALF"}]), format="json"
    )
    assert clash.status_code == 409 and clash.json()["code"] == "leave_request_overlap"
    dup = client.post(
        f"{API}/requests/",
        body([{"date": "2027-06-15", "slot": "FULL"}], client_key=key),
        format="json",
    )
    assert dup.status_code == 409 and dup.json()["code"] == "leave_request_duplicate"
    weekend = client.post(
        f"{API}/requests/", body([{"date": "2027-06-13", "slot": "FULL"}]), format="json"
    )
    assert weekend.status_code == 400 and weekend.json()["code"] == "leave_date_not_eligible"


def test_an_employee_never_sees_another_employees_request_or_internal_fields(cast, make_user):
    fund(cast)
    row = submit(cast, full(MON), evidence="Doctor note")
    approve(row, cast.hr, note="INTERNAL-NOTE")
    other = person(make_user, "rq-other@example.com", perms.SUBMIT_REQUEST)
    EmployeeFactory(full_name="Other", user=other, date_of_joining=date(2024, 1, 10))
    assert client_for(other).get(f"{API}/requests/mine/{row.pk}/").status_code == 404
    assert client_for(other).get(f"{API}/requests/").json() == []
    assert client_for(other).get(f"{API}/requests/{row.pk}/").status_code == 404
    mine = client_for(cast.emp_user).get(f"{API}/requests/mine/{row.pk}/").json()
    text = str(mine)
    assert "INTERNAL-NOTE" not in text and "reviewer_note" not in mine
    assert (
        "release_evidence" not in text
        and "policy_digest" not in text
        and "category_flags" not in mine
    )
    assert mine["evidence"] == "Doctor note"  # the employee's own evidence is theirs


def test_the_employee_sees_the_rejection_and_revocation_reasons_but_not_the_evidence(cast):
    fund(cast)
    rejected = submit(cast, full(MON))
    svc.reject_request(
        actor=cast.hr, request_id=rejected.pk, reason="Cover needed", now=NOW, note="INTERNAL"
    )
    revoked = submit(cast, full(TUE))
    approve(revoked, cast.hr, note="INTERNAL-APPROVE")
    revoke(revoked, cast.admin, reason="Client deadline", evidence="SECRET-REF-9")
    client = client_for(cast.emp_user)
    first = client.get(f"{API}/requests/mine/{rejected.pk}/").json()
    second = client.get(f"{API}/requests/mine/{revoked.pk}/").json()
    assert first["decision_reason"] == "Cover needed" and "INTERNAL" not in str(first)
    assert "Client deadline" in str(second) and "SECRET-REF-9" not in str(second)
    assert "INTERNAL-APPROVE" not in str(second)


def test_reviewers_see_the_full_record_and_the_queue_only_lists_what_they_may_decide(cast):
    fund(cast)
    row = submit(cast, full(MON))
    queue = client_for(cast.hr).get(f"{API}/requests/review/").json()
    assert [r["id"] for r in queue] == [row.pk] and queue[0]["can_decide"] is True
    assert client_for(cast.admin).get(f"{API}/requests/review/").json() == []
    assert client_for(cast.emp_user).get(f"{API}/requests/review/").status_code == 403
    detail = client_for(cast.hr).get(f"{API}/requests/{row.pk}/").json()
    assert (
        detail["evidence"] == ""
        and "reviewer_note" in detail
        and detail["days_detail"][0]["policy_digest"]
    )
    assert (
        client_for(cast.admin).get(f"{API}/requests/{row.pk}/").status_code == 200
    )  # holds view_leave_requests
    assert len(client_for(cast.admin).get(f"{API}/requests/all/").json()) == 1
    assert client_for(cast.hr).get(f"{API}/requests/all/").status_code == 403


def test_the_api_approve_reject_revoke_and_escalation_flow(clock, cast, make_user):
    fund(cast)
    row = submit(cast, full(MON, TUE))
    hr = client_for(cast.hr)
    forbidden = client_for(cast.admin).post(f"{API}/requests/{row.pk}/approve/", {}, format="json")
    assert forbidden.status_code == 403
    stale = hr.post(f"{API}/requests/{row.pk}/approve/", {"version": 9}, format="json")
    assert stale.status_code == 409 and stale.json()["code"] == "leave_request_stale"
    ok = hr.post(f"{API}/requests/{row.pk}/approve/", {"version": row.version}, format="json")
    assert ok.status_code == 200 and ok.json()["status"] == "APPROVED"
    bad = client_for(cast.admin).post(
        f"{API}/requests/{row.pk}/revoke/", {"reason": "x"}, format="json"
    )
    assert bad.status_code == 400
    done = client_for(cast.admin).post(
        f"{API}/requests/{row.pk}/revoke/", {"reason": "Need", "evidence": "R-1"}, format="json"
    )
    assert done.status_code == 200 and done.json()["status"] == "REVOKED"
    again = submit(cast, full(WED))
    rej = hr.post(f"{API}/requests/{again.pk}/reject/", {"reason": ""}, format="json")
    assert rej.status_code == 400
    assert (
        hr.post(f"{API}/requests/{again.pk}/reject/", {"reason": "No"}, format="json").status_code
        == 200
    )


def test_the_access_endpoint_reports_what_the_user_holds_and_nothing_more(cast):
    access = client_for(cast.hr).get(f"{API}/requests/access/").json()
    assert (
        access["enabled"] is True and access["can_review"] is True and access["can_submit"] is True
    )
    assert access["can_view_all"] is False and access["can_configure_reminders"] is False
    assert access["reminder_mode"] is None
    plain = client_for(cast.emp_user).get(f"{API}/requests/access/").json()
    assert plain["can_review"] is False and plain["can_revoke"] is False


def test_the_api_flags_blocks_and_replaces_a_request_crossing_the_leaving_date(clock, cast):
    fund(cast)
    set_leaving(cast, TUE)
    employee = client_for(cast.emp_user)
    created = employee.post(
        f"{API}/requests/",
        body([{"date": d, "slot": "FULL"} for d in ("2027-06-14", "2027-06-15", "2027-06-16")]),
        format="json",
    )
    assert created.status_code == 201, created.json()
    rid = created.json()["id"]
    assert "beyond_leaving_date" not in created.json()  # an internal flag, not the employee's
    queue = client_for(cast.hr).get(f"{API}/requests/review/").json()
    assert [r["id"] for r in queue] == [rid]
    assert queue[0]["beyond_leaving_date"] is True and queue[0]["can_decide"] is True
    everyone = client_for(cast.admin).get(f"{API}/requests/all/").json()
    assert everyone[0]["id"] == rid and everyone[0]["beyond_leaving_date"] is True
    detail = client_for(cast.hr).get(f"{API}/requests/{rid}/").json()
    assert detail["beyond_leaving_date"] is True
    assert any(e["event_type"] == "LEAVING_DATE_FLAGGED" for e in detail["events"])
    blocked = client_for(cast.hr).post(f"{API}/requests/{rid}/approve/", {}, format="json")
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "leave_request_after_leaving_date"
    assert ledger().count() == 0 and LeaveRequest.objects.get(pk=rid).status == "SUBMITTED"
    assert employee.post(f"{API}/requests/{rid}/withdraw/", {}, format="json").status_code == 200
    again = employee.post(
        f"{API}/requests/",
        body([{"date": d, "slot": "FULL"} for d in ("2027-06-14", "2027-06-15")]),
        format="json",
    )
    assert again.status_code == 201
    url = f"{API}/requests/{again.json()['id']}/approve/"
    ok = client_for(cast.hr).post(url, {}, format="json")
    assert ok.status_code == 200 and ok.json()["status"] == "APPROVED"


def test_the_api_blocks_a_new_submission_after_the_leaving_date(clock, cast):
    fund(cast)
    set_leaving(cast, date(2027, 5, 31))
    refused = client_for(cast.emp_user).post(
        f"{API}/requests/", body([{"date": "2027-06-14", "slot": "FULL"}]), format="json"
    )
    assert refused.status_code == 400
    assert refused.json()["code"] == "leave_submission_after_leaving"
    assert LeaveRequest.objects.count() == 0


# --- revocation: the approved Admin rule and the designated revoker (view + revoke) ---


def test_an_admin_cannot_revoke_their_own_approved_leave_but_a_different_admin_can(cast):
    fund(cast, cast.admin_emp)
    own = submit(cast, full(MON, TUE), user=cast.admin)  # an Admin applicant
    approve(own, cast.admin2)  # reviewed by a different authorised Admin
    with pytest.raises(RequestSelfReview) as caught:
        revoke(own, cast.admin)  # holds revoke_leave_request, but it is their own leave
    assert caught.value.status_code == 403
    assert fresh(own).status == "APPROVED" and ledger(entry_type="RELEASE").count() == 0
    assert set(own.days.values_list("status", flat=True)) == {"RESERVED"}  # nothing changed
    assert audit_count("leave.request_refused") >= 1
    done = revoke(own, cast.admin2)  # a different authorised Admin
    assert done.status == "REVOKED" and ledger(entry_type="RELEASE").count() == 2


def test_the_api_enforces_the_same_admin_self_revocation_rule(clock, cast):
    fund(cast, cast.admin_emp)
    own = submit(cast, full(MON), user=cast.admin)
    approve(own, cast.admin2)
    url = f"{API}/requests/{own.pk}/revoke/"
    payload = {"reason": "Change of plan", "evidence": "REF-1"}
    refused = client_for(cast.admin).post(url, payload, format="json")
    assert refused.status_code == 403 and refused.json()["code"] == "leave_request_self_review"
    assert fresh(own).status == "APPROVED" and ledger(entry_type="RELEASE").count() == 0
    allowed = client_for(cast.admin2).post(url, payload, format="json")
    assert allowed.status_code == 200 and allowed.json()["status"] == "REVOKED"


def test_a_consumed_day_is_not_revocable_through_the_api(clock, cast):
    fund(cast)
    row = submit(cast, full(MON, TUE, WED))
    approve(row, cast.hr)
    svc.consume_ended_days(ist(WED, 0, 30))  # Monday and Tuesday are taken
    taken = row.days.get(leave_date=MON)
    url = f"{API}/requests/{row.pk}/revoke/"
    body = {"reason": "Need", "evidence": "R-1", "days": [taken.pk]}
    refused = client_for(cast.admin).post(url, body, format="json")
    assert refused.status_code == 400 and refused.json()["code"] == "leave_day_not_revocable"
    assert ledger(entry_type="CONSUME").count() == 2 and ledger(entry_type="RELEASE").count() == 0


def designated_revoker(make_user):
    """Exactly the combination to grant later: view_leave_requests + revoke_leave_request. Held by
    a throw-away test user in the test database only; no real user or group is touched."""
    return person(make_user, "rq-revoker@example.com", perms.VIEW_REQUESTS, perms.REVOKE_REQUEST)


def test_the_designated_revoker_sees_the_requests_and_can_only_revoke(clock, cast, make_user):
    revoker = designated_revoker(make_user)
    fund(cast)
    approved = submit(cast, full(MON, TUE))
    approve(approved, cast.hr)
    pending = submit(cast, full(WED))
    client = client_for(revoker)
    access = client.get(f"{API}/requests/access/").json()
    assert access["can_view_all"] is True and access["can_revoke"] is True
    for other in (
        "can_submit",
        "can_review",
        "can_view_escalations",
        "can_resolve_escalations",
        "can_configure_reminders",
    ):
        assert access[other] is False  # nothing else is granted by this combination
    listed = {r["id"]: r for r in client.get(f"{API}/requests/all/").json()}
    assert {approved.pk, pending.pk} <= set(listed)
    assert listed[approved.pk]["can_decide"] is False and listed[pending.pk]["can_decide"] is False
    detail = client.get(f"{API}/requests/{approved.pk}/").json()
    assert detail["status"] == "APPROVED" and len(detail["days_detail"]) == 2
    # every other operation is refused
    assert (
        client.post(f"{API}/requests/{pending.pk}/approve/", {}, format="json").status_code == 403
    )
    rejected = client.post(f"{API}/requests/{pending.pk}/reject/", {"reason": "x"}, format="json")
    assert rejected.status_code == 403
    assert client.get(f"{API}/requests/review/").status_code == 403
    assert client.get(f"{API}/escalations/").status_code == 403
    assert client.get(f"{API}/requests/settings/").status_code == 403
    assert (
        client.put(
            f"{API}/requests/settings/", {"reminder_mode": "WORKING_DAYS"}, format="json"
        ).status_code
        == 403
    )
    assert (
        client.post(f"{API}/requests/{pending.pk}/withdraw/", {}, format="json").status_code == 404
    )
    submitted = client.post(
        f"{API}/requests/", body([{"date": "2027-06-21", "slot": "FULL"}]), format="json"
    )
    assert submitted.status_code == 403
    assert fresh(pending).status == "SUBMITTED" and svc.reminder_mode() == "ALL_DAYS"
    # the one authorised operation, with its mandatory reason and evidence
    url = f"{API}/requests/{approved.pk}/revoke/"
    assert client.post(url, {"reason": "Need"}, format="json").status_code == 400
    done = client.post(url, {"reason": "Need", "evidence": "R-2"}, format="json")
    assert done.status_code == 200 and done.json()["status"] == "REVOKED"
    assert ledger(entry_type="RELEASE").count() == 2


def test_a_user_holding_only_revoke_cannot_list_requests_but_can_open_one_by_id(
    clock, cast, make_user
):
    """The documented limitation: revoke alone gives no list, so the operational grant is
    view_leave_requests + revoke_leave_request."""
    only = person(make_user, "rq-revokeonly@example.com", perms.REVOKE_REQUEST)
    fund(cast)
    row = submit(cast, full(MON))
    approve(row, cast.hr)
    client = client_for(only)
    assert client.get(f"{API}/requests/all/").status_code == 403
    assert client.get(f"{API}/requests/review/").status_code == 403
    assert client.get(f"{API}/requests/{row.pk}/").status_code == 200  # only if the id is known
    done = client.post(
        f"{API}/requests/{row.pk}/revoke/", {"reason": "Need", "evidence": "R-3"}, format="json"
    )
    assert done.status_code == 200


def test_employees_and_unauthorised_users_stay_isolated_from_the_revocation_surface(
    clock, cast, make_user
):
    fund(cast)
    row = submit(cast, full(MON))
    approve(row, cast.hr)
    stranger = person(make_user, "rq-stranger@example.com")
    url = f"{API}/requests/{row.pk}/revoke/"
    body_ = {"reason": "Need", "evidence": "R-4"}
    for user in (cast.emp_user, stranger, cast.hr):  # the applicant, nobody, a reviewer
        client = client_for(user)
        assert client.post(url, body_, format="json").status_code == 403
        assert client.get(f"{API}/requests/all/").status_code == 403
    assert client_for(stranger).get(f"{API}/requests/{row.pk}/").status_code == 404
    assert client_for(stranger).get(f"{API}/requests/mine/{row.pk}/").status_code == 404
    assert client_for(cast.emp_user).get(f"{API}/requests/{row.pk}/").status_code == 404
    assert fresh(row).status == "APPROVED" and ledger(entry_type="RELEASE").count() == 0


# --- the remaining request rules, guards and API paths ---


def test_submission_refuses_an_anonymous_caller_an_unknown_type_a_long_span_and_a_pre_joining_day(
    cast,
):
    from django.contrib.auth.models import AnonymousUser

    fund(cast)
    with pytest.raises(LeavePermissionDenied):
        svc.submit_request(
            actor=AnonymousUser(), leave_type_code="CL", days=full(MON), client_key="k1", now=NOW
        )
    with pytest.raises(FieldValidationError) as unknown:
        submit(cast, full(MON), code="XX")
    assert "leave_type" in unknown.value.fields
    with pytest.raises(FieldValidationError) as span:
        submit(cast, full(MON, MON + timedelta(days=400)))  # 401 calendar days
    assert span.value.code == "leave_span"
    cast.emp.date_of_joining = date(2027, 6, 15)  # MON (14 June) is before the joining date
    cast.emp.save()
    with pytest.raises(FieldValidationError) as early:
        submit(cast, full(MON))
    assert "days" in early.value.fields
    assert LeaveRequest.objects.count() == 0 and not Notification.objects.exists()


def test_a_missing_company_calendar_refuses_a_submission_and_pauses_working_day_reminders(
    cast, make_user, monkeypatch
):
    fund(cast)
    pending = submit(cast, full(MON))
    holder = person(make_user, "rq-cal@example.com", perms.CONFIGURE_REMINDERS)
    svc.set_reminder_mode(actor=holder, mode="WORKING_DAYS")

    def no_calendar(*args, **kwargs):
        raise BusinessCalendar.DoesNotExist("no COMPANY calendar")

    monkeypatch.setattr(svc.base, "load_calendar_facts", no_calendar)
    with pytest.raises(FieldValidationError) as refused:
        submit(cast, full(TUE))
    assert refused.value.code == "leave_calendar_missing"
    assert list(LeaveRequest.objects.values_list("pk", flat=True)) == [pending.pk]
    reminded = Notification.objects.filter(kind="LEAVE_REMINDER").count()
    result = svc.send_reminders(datetime(2027, 6, 2, 10, 30, tzinfo=IST))
    assert result == {"due": False, "calendar_missing": True}  # never guesses a working day
    assert Notification.objects.filter(kind="LEAVE_REMINDER").count() == reminded


def test_the_reminder_calendar_api_needs_its_permission_and_accepts_only_known_modes(
    cast, make_user
):
    holder = person(make_user, "rq-cfg@example.com", perms.CONFIGURE_REMINDERS)
    url = f"{API}/requests/settings/"
    hr = client_for(cast.hr)
    assert hr.get(url).status_code == 403
    assert hr.put(url, {"reminder_mode": "WORKING_DAYS"}, format="json").status_code == 403
    api = client_for(holder)
    assert api.get(url).json() == {"reminder_mode": "ALL_DAYS"}  # the default
    changed = api.put(url, {"reminder_mode": "WORKING_DAYS"}, format="json")
    assert changed.status_code == 200 and changed.json() == {"reminder_mode": "WORKING_DAYS"}
    assert api.put(url, {"reminder_mode": "WEEKENDS"}, format="json").status_code == 400
    with pytest.raises(FieldValidationError) as refused:
        svc.set_reminder_mode(actor=holder, mode="WEEKENDS")
    assert "reminder_mode" in refused.value.fields
    assert api.get(url).json() == {"reminder_mode": "WORKING_DAYS"}  # the refusals changed nothing


def test_with_the_switch_off_the_reminder_and_escalation_jobs_do_nothing(cast, settings):
    fund(cast, cast.boss_emp)
    cast.admin.user_permissions.clear()
    cast.admin2.user_permissions.clear()
    submit(cast, full(MON), user=cast.boss)  # pending, with nobody eligible to review it
    before = (LeaveEscalation.objects.count(), Notification.objects.count())
    settings.LEAVE_REQUESTS_ENABLED = False
    assert svc.sweep_escalations(NOW) == {"disabled": True}
    assert svc.send_reminders(datetime(2027, 6, 2, 10, 30, tzinfo=IST)) == {"disabled": True}
    assert (LeaveEscalation.objects.count(), Notification.objects.count()) == before


def test_the_escalation_api_hides_the_applicants_own_and_resolves_once_with_a_note(
    clock, cast, make_user
):
    fund(cast, cast.boss_emp)
    cast.admin.user_permissions.clear()
    cast.admin2.user_permissions.clear()
    holder = person(
        make_user, "rq-esc-api@example.com", perms.VIEW_ESCALATIONS, perms.RESOLVE_ESCALATIONS
    )
    row = submit(cast, full(MON), user=cast.boss)
    escalation = LeaveEscalation.objects.get(request=row)
    api = client_for(holder)
    listed = api.get(f"{API}/escalations/")
    assert listed.status_code == 200 and [e["id"] for e in listed.json()] == [escalation.pk]
    assert api.get(f"{API}/escalations/", {"status": "RESOLVED"}).json() == []
    # the applicant never sees or resolves an escalation of their own request, even when authorised
    boss = client_for(grant(cast.boss, perms.VIEW_ESCALATIONS, perms.RESOLVE_ESCALATIONS))
    assert boss.get(f"{API}/escalations/").json() == []
    resolve = f"{API}/escalations/{escalation.pk}/resolve/"
    own = boss.post(resolve, {"note": "Mine"}, format="json")
    assert own.status_code == 403 and own.json()["code"] == "leave_request_self_review"
    done = api.post(resolve, {"note": "Asked the owner to name a reviewer"}, format="json")
    assert done.status_code == 200 and done.json()["status"] == "RESOLVED"
    assert done.json()["request_status"] == "SUBMITTED"  # resolving never decides the request
    again = api.post(resolve, {"note": "Again"}, format="json")
    assert again.status_code == 409 and again.json()["code"] == "leave_state"
    missing = api.post(f"{API}/escalations/999999/resolve/", {"note": "x"}, format="json")
    assert missing.status_code == 404
    assert fresh(row).status == "SUBMITTED" and ledger().count() == 0


def test_the_read_only_list_filters_by_employee_and_status_and_a_non_reviewer_has_no_queue(cast):
    fund(cast)
    fund(cast, cast.hr_emp)
    mine = submit(cast, full(MON))
    theirs = submit(cast, full(TUE), user=cast.hr_emp_user)
    viewer = client_for(cast.admin)  # holds view_leave_requests

    def ids(**query):
        response = viewer.get(f"{API}/requests/all/", query)
        assert response.status_code == 200, response.content
        return sorted(r["id"] for r in response.json())

    assert ids() == sorted([mine.pk, theirs.pk])
    assert ids(employee=cast.emp.pk) == [mine.pk]
    assert ids(status="APPROVED") == []
    bad = viewer.get(f"{API}/requests/all/", {"employee": "E-001"})
    assert bad.status_code == 400 and "employee" in bad.json()["fields"]
    assert client_for(cast.hr).get(f"{API}/requests/all/").status_code == 403
    assert svc.reviewable_requests(cast.emp_user) == []  # no review permission, no queue


def test_decisions_and_revocations_refuse_the_wrong_state_and_days_of_another_request(cast):
    fund(cast)
    approved = approve(submit(cast, full(MON, TUE)), cast.hr)
    pending = submit(cast, full(WED))
    entries = ledger().count()
    with pytest.raises(LeaveStateError):
        svc.reject_request(
            actor=cast.hr, request_id=approved.pk, reason="Too late", version=None, now=NOW
        )
    with pytest.raises(LeaveStateError):
        revoke(pending, cast.admin)  # only approved leave can be revoked
    foreign = pending.days.first().pk
    with pytest.raises(FieldValidationError) as chosen:
        revoke(fresh(approved), cast.admin, day_ids=[foreign])
    assert "days" in chosen.value.fields
    assert fresh(approved).status == "APPROVED" and fresh(pending).status == "SUBMITTED"
    assert ledger().count() == entries  # nothing was released or reserved by the refusals
