"""Leave Phase 4 rules without a database: slots and overlap, eligibility and cost, notice
classification (every past date on its own), employment dates, applicant category and reviewer
independence, the state tables, keys, reminder timing, and source-shape checks (the module never
touches the legacy ApprovedLeave, never writes a ledger entry itself, never emails)."""

import ast
import inspect
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from apps.core.timeutils import IST
from apps.leave import perms, policy
from apps.leave import requests as rq

D = date
TODAY = D(2027, 6, 10)


def at(hour, minute=0, day=TODAY):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)


# --- slots and overlap ---


def test_slot_amounts_are_full_day_one_and_half_day_a_half():
    assert rq.slot_days(rq.FULL) == Decimal("1.0")
    assert rq.slot_days(rq.FIRST_HALF) == rq.slot_days(rq.SECOND_HALF) == Decimal("0.5")
    with pytest.raises(rq.RequestRuleError):
        rq.slot_days("QUARTER")


@pytest.mark.parametrize(
    "a, b, clash",
    [
        (rq.FULL, rq.FULL, True),
        (rq.FULL, rq.FIRST_HALF, True),
        (rq.SECOND_HALF, rq.FULL, True),
        (rq.FIRST_HALF, rq.FIRST_HALF, True),
        (rq.SECOND_HALF, rq.SECOND_HALF, True),
        (rq.FIRST_HALF, rq.SECOND_HALF, False),
        (rq.SECOND_HALF, rq.FIRST_HALF, False),
    ],
)
def test_overlap_matrix(a, b, clash):
    assert rq.slots_conflict(a, b) is clash


def test_normalise_sorts_and_allows_the_two_halves_of_one_date():
    pairs = rq.normalise_days(
        [
            (D(2027, 6, 12), rq.FULL),
            (D(2027, 6, 11), rq.SECOND_HALF),
            (D(2027, 6, 11), rq.FIRST_HALF),
        ]
    )
    assert pairs == [
        (D(2027, 6, 11), rq.FIRST_HALF),
        (D(2027, 6, 11), rq.SECOND_HALF),
        (D(2027, 6, 12), rq.FULL),
    ]


@pytest.mark.parametrize(
    "items",
    [
        [(D(2027, 6, 11), rq.FULL), (D(2027, 6, 11), rq.FIRST_HALF)],
        [(D(2027, 6, 11), rq.FIRST_HALF), (D(2027, 6, 11), rq.FIRST_HALF)],
        [(D(2027, 6, 11), rq.FULL), (D(2027, 6, 11), rq.FULL)],
    ],
)
def test_overlapping_entries_in_one_request_are_refused(items):
    with pytest.raises(rq.RequestRuleError) as error:
        rq.normalise_days(items)
    assert error.value.code == "leave_days_overlap"


def test_empty_wrong_slot_wrong_type_and_too_long_lists_are_refused():
    for bad in ([], [(D(2027, 6, 11), "HOURLY")], [("2027-06-11", rq.FULL)]):
        with pytest.raises(rq.RequestRuleError):
            rq.normalise_days(bad)
    many = [
        (D(2027, 1, 1) + timedelta(days=i), rq.FULL) for i in range(rq.MAX_DAYS_PER_REQUEST + 1)
    ]
    with pytest.raises(rq.RequestRuleError) as error:
        rq.normalise_days(many)
    assert error.value.code == "leave_too_many_days"


# --- eligibility and cost (U9) ---


@pytest.mark.parametrize(
    "kind", [policy.WEEKLY_OFF, policy.PUBLIC_HOLIDAY, policy.NON_WORKING_SATURDAY]
)
def test_non_working_dates_are_not_eligible_whatever_the_policy_charges(kind):
    with pytest.raises(rq.RequestRuleError) as error:
        rq.check_eligible_kind(TODAY, kind)
    assert error.value.code == "leave_date_not_eligible"


@pytest.mark.parametrize("kind", [policy.WORKING_DAY, policy.SPECIAL_WORKING_DAY])
def test_working_and_special_working_dates_are_eligible(kind):
    rq.check_eligible_kind(TODAY, kind)


def test_cost_follows_day_class_and_policy_and_lwp_never_charges():
    half = Decimal("0.5")
    kw = dict(days=half, special_setting=policy.CHARGED)
    assert rq.charged_days(generates_balance=True, kind=policy.WORKING_DAY, **kw) == half
    assert rq.charged_days(generates_balance=True, kind=policy.SPECIAL_WORKING_DAY, **kw) == half
    assert rq.charged_days(
        generates_balance=True,
        kind=policy.SPECIAL_WORKING_DAY,
        days=half,
        special_setting=policy.NOT_CHARGED,
    ) == Decimal("0")
    assert rq.charged_days(generates_balance=False, kind=policy.WORKING_DAY, **kw) == Decimal("0")


def test_an_unset_special_working_day_setting_is_never_defaulted():
    with pytest.raises(rq.RequestRuleError) as error:
        rq.charged_days(
            generates_balance=True, kind=policy.SPECIAL_WORKING_DAY, special_setting="", days=1
        )
    assert error.value.code == "leave_policy_gap"


def test_a_non_working_kind_cannot_be_costed():
    with pytest.raises(rq.RequestRuleError):
        rq.charged_days(
            generates_balance=True, kind=policy.PUBLIC_HOLIDAY, special_setting="", days=1
        )


# --- employment dates and the leaving date (U10, G4) ---


def test_joining_is_a_floor_for_a_requested_date():
    joining = D(2027, 1, 4)
    assert rq.employment_problem([D(2027, 1, 4)], joining) is None
    assert rq.employment_problem([D(2027, 1, 1)], joining)[1] == "leave_before_joining"
    assert rq.employment_problem([D(2030, 1, 1)], None) is None


def test_a_new_submission_is_blocked_only_after_the_inclusive_leaving_date():
    leaving = D(2027, 6, 30)
    assert rq.submission_after_leaving(D(2027, 6, 30), leaving) is False  # the last day itself
    assert rq.submission_after_leaving(D(2027, 7, 1), leaving) is True
    assert rq.submission_after_leaving(D(2030, 1, 1), None) is False


def test_a_requested_date_after_the_leaving_date_is_not_a_submission_error():
    # the dates may cross the leaving date at submission: the request is flagged and never approved
    assert rq.employment_problem([D(2027, 7, 15)], D(2024, 1, 1)) is None


def test_any_date_after_the_leaving_date_blocks_the_whole_request():
    leaving = D(2027, 6, 30)
    assert rq.beyond_leaving_date([D(2027, 6, 29), D(2027, 7, 1)], leaving) is True
    assert rq.beyond_leaving_date([D(2027, 6, 29), D(2027, 6, 30)], leaving) is False
    assert rq.beyond_leaving_date([D(2030, 1, 1)], None) is False


# --- notice classification (G5) ---


def classify(days, notice=3, window=7, today=TODAY):
    return rq.classify_notice(today, days, notice, window)


def test_normal_when_the_earliest_date_has_the_required_notice():
    assert classify([TODAY + timedelta(days=3)]) == rq.NORMAL
    assert classify([TODAY + timedelta(days=20), TODAY + timedelta(days=3)]) == rq.NORMAL


def test_short_notice_when_the_earliest_date_is_nearer_than_the_notice():
    assert classify([TODAY + timedelta(days=2)]) == rq.SHORT_NOTICE
    assert classify([TODAY]) == rq.SHORT_NOTICE  # today is not in the past
    assert classify([TODAY], notice=0) == rq.NORMAL


def test_a_valid_past_date_makes_the_request_retrospective_even_with_future_dates():
    assert classify([TODAY - timedelta(days=2)]) == rq.RETROSPECTIVE
    assert classify([TODAY - timedelta(days=7), TODAY + timedelta(days=10)]) == rq.RETROSPECTIVE


def test_every_past_date_is_checked_on_its_own_and_one_bad_date_blocks_all():
    with pytest.raises(rq.RequestRuleError) as error:
        classify([TODAY - timedelta(days=2), TODAY - timedelta(days=8), TODAY])
    assert error.value.code == "leave_outside_emergency_window"
    assert (TODAY - timedelta(days=8)).isoformat() in error.value.message
    assert classify([TODAY - timedelta(days=7)]) == rq.RETROSPECTIVE  # the window edge is inside


def test_a_zero_day_window_allows_no_past_date_and_missing_settings_are_not_defaulted():
    with pytest.raises(rq.RequestRuleError):
        classify([TODAY - timedelta(days=1)], window=0)
    for notice, window in ((None, 7), (3, None)):
        with pytest.raises(rq.RequestRuleError) as error:
            rq.classify_notice(TODAY, [TODAY], notice, window)
        assert error.value.code == "leave_policy_gap"


def test_a_reason_is_needed_for_short_notice_and_retrospective_only():
    assert rq.reason_needed(rq.SHORT_NOTICE) and rq.reason_needed(rq.RETROSPECTIVE)
    assert not rq.reason_needed(rq.NORMAL)


# --- applicant category and reviewer independence (U4, U5, G3, G8) ---


def cat(**kw):
    base = dict(is_boss=False, is_admin=False, hr_group=False, hr_department=False)
    return rq.category_of(**{**base, **kw})


def test_category_precedence_is_boss_admin_hr_regular():
    assert cat() == (rq.REGULAR, [])
    assert cat(is_boss=True, is_admin=True, hr_group=True)[0] == rq.BOSS
    assert cat(is_admin=True, hr_group=True)[0] == rq.ADMIN
    assert cat(hr_group=True)[0] == rq.HR and cat(hr_department=True)[0] == rq.HR


def test_hr_is_the_department_or_the_role_and_a_disagreement_is_flagged():
    assert cat(hr_group=True, hr_department=True) == (rq.HR, [])
    assert cat(hr_group=True) == (rq.HR, ["hr_source_mismatch"])
    assert cat(hr_department=True) == (rq.HR, ["hr_source_mismatch"])
    assert cat(is_admin=True, hr_department=True) == (rq.ADMIN, ["admin_in_hr_department"])


def problem(applicant, reviewer, *, applicant_id=1, reviewer_id=2, perm=True, active=True):
    return rq.reviewer_problem(
        applicant_category=applicant,
        applicant_user_id=applicant_id,
        reviewer_user_id=reviewer_id,
        reviewer_category=reviewer,
        holds_permission=perm,
        reviewer_active=active,
    )


def test_nobody_reviews_their_own_request_even_with_the_permission():
    for category in rq.CATEGORIES:
        assert problem(category, category, reviewer_id=1) == "self"


def test_a_reviewer_needs_the_explicit_permission_and_to_be_active():
    assert problem(rq.REGULAR, rq.REGULAR, perm=False) == "no_permission"
    assert problem(rq.REGULAR, rq.HR, active=False) == "inactive"
    assert problem(rq.REGULAR, rq.HR) is None


def test_an_hr_applicant_is_reviewed_by_boss_or_admin_never_by_hr():
    assert problem(rq.HR, rq.HR) == "wrong_category"  # another HR employee, whatever the seniority
    assert problem(rq.HR, rq.REGULAR) == "wrong_category"
    assert problem(rq.HR, rq.ADMIN) is None and problem(rq.HR, rq.BOSS) is None


def test_an_admin_applicant_is_reviewed_by_a_different_boss_or_admin():
    assert problem(rq.ADMIN, rq.ADMIN) is None and problem(rq.ADMIN, rq.BOSS) is None
    assert problem(rq.ADMIN, rq.HR) == "wrong_category"


def test_a_boss_applicant_is_reviewed_only_by_a_different_non_boss_admin():
    assert problem(rq.BOSS, rq.ADMIN) is None
    assert problem(rq.BOSS, rq.BOSS) == "wrong_category"  # another Boss never reviews a Boss
    assert problem(rq.BOSS, rq.HR) == "wrong_category"


def test_the_stricter_category_wins():
    assert rq.stricter(rq.REGULAR, rq.HR) == rq.HR
    assert rq.stricter(rq.BOSS, rq.REGULAR) == rq.BOSS
    assert rq.stricter(rq.ADMIN, rq.ADMIN) == rq.ADMIN


def test_each_category_has_its_own_review_permission_and_all_are_registered_codenames():
    assert rq.REVIEW_PERMISSION[rq.REGULAR] == "review_leave_request"
    assert rq.REVIEW_PERMISSION[rq.HR] == "review_hr_leave_request"
    assert rq.REVIEW_PERMISSION[rq.ADMIN] == rq.REVIEW_PERMISSION[rq.BOSS]
    codes = {p.split(".", 1)[1] for p in perms.REQUEST}
    assert set(rq.REVIEW_PERMISSION.values()) <= codes


def test_exactly_the_nine_approved_permissions_are_declared():
    assert set(perms.REQUEST) == {
        "leave.submit_leave_request",
        "leave.review_leave_request",
        "leave.review_hr_leave_request",
        "leave.review_admin_boss_leave_request",
        "leave.view_leave_requests",
        "leave.revoke_leave_request",
        "leave.view_leave_escalations",
        "leave.resolve_leave_escalations",
        "leave.configure_leave_reminder_settings",
    }
    assert len(perms.REQUEST) == 9


# --- states ---


def test_request_transitions_only_follow_the_approved_graph():
    ok = rq.request_transition_allowed
    assert ok(rq.SUBMITTED, rq.APPROVED) and ok(rq.SUBMITTED, rq.REJECTED)
    assert ok(rq.SUBMITTED, rq.WITHDRAWN) and ok(rq.DRAFT, rq.SUBMITTED)
    assert ok(rq.APPROVED, rq.PARTIALLY_REVOKED) and ok(rq.APPROVED, rq.REVOKED)
    assert ok(rq.APPROVED, rq.COMPLETED) and ok(rq.PARTIALLY_REVOKED, rq.COMPLETED)
    for final in (rq.REJECTED, rq.WITHDRAWN, rq.REVOKED, rq.COMPLETED):
        assert all(not ok(final, other) for other in rq.REQUEST_STATUSES)
    assert not ok(rq.SUBMITTED, rq.REVOKED) and not ok(rq.REJECTED, rq.APPROVED)
    assert not ok(rq.APPROVED, rq.SUBMITTED)


def test_day_transitions_never_reopen_a_taken_or_released_day():
    ok = rq.day_transition_allowed
    assert (
        ok(rq.REQUESTED, rq.RESERVED) and ok(rq.RESERVED, rq.TAKEN) and ok(rq.RESERVED, rq.RELEASED)
    )
    assert not ok(rq.TAKEN, rq.RELEASED) and not ok(rq.TAKEN, rq.RESERVED)
    assert not ok(rq.RELEASED, rq.RESERVED) and not ok(rq.REQUESTED, rq.TAKEN)


@pytest.mark.parametrize(
    "days, expected",
    [
        ([rq.RESERVED, rq.RESERVED], rq.APPROVED),
        ([rq.TAKEN, rq.RESERVED], rq.APPROVED),
        ([rq.TAKEN, rq.TAKEN], rq.COMPLETED),
        ([rq.RELEASED, rq.RELEASED], rq.REVOKED),
        ([rq.TAKEN, rq.RELEASED], rq.PARTIALLY_REVOKED),
        ([rq.TAKEN, rq.RELEASED, rq.RESERVED], rq.PARTIALLY_REVOKED),
        ([rq.RELEASED, rq.RESERVED], rq.PARTIALLY_REVOKED),
    ],
)
def test_the_request_status_follows_its_days(days, expected):
    assert rq.derive_status(days) == expected


def test_a_request_with_no_approved_day_has_no_derived_status():
    with pytest.raises(rq.RequestRuleError):
        rq.derive_status([rq.REQUESTED])


def test_only_a_reserved_day_whose_ist_day_has_not_ended_is_revocable():
    leave = D(2027, 6, 10)
    assert rq.revocable(rq.RESERVED, leave, at(23, 59, leave))
    assert not rq.revocable(rq.RESERVED, leave, at(0, 1, D(2027, 6, 11)))
    assert not rq.revocable(rq.TAKEN, leave + timedelta(days=5), at(9))
    assert not rq.revocable(rq.RELEASED, leave + timedelta(days=5), at(9))


def test_a_day_ends_at_midnight_ist_not_utc():
    leave = D(2027, 6, 10)
    assert not rq.day_ended(leave, at(23, 59, leave))
    assert rq.day_ended(leave, at(0, 0, D(2027, 6, 11)))
    # 18:31 UTC on the 10th is already 00:01 IST on the 11th

    assert rq.day_ended(leave, datetime(2027, 6, 10, 18, 31, tzinfo=UTC))
    assert not rq.day_ended(leave, datetime(2027, 6, 10, 18, 29, tzinfo=UTC))


# --- keys and reminders ---


def test_ledger_keys_are_stable_per_day_and_action():
    assert rq.ledger_key(7, 9, "reserve") == "leave_request:7:reserve:day9"
    assert rq.ledger_key(7, 9, "consume") == "leave_request:7:consume:day9"
    assert len({rq.ledger_key(7, 9, a) for a in ("reserve", "consume", "release")}) == 3
    assert rq.ledger_key(7, 9, "reserve") != rq.ledger_key(7, 10, "reserve")
    assert len(rq.ledger_key(10**9, 10**9, "reserve")) < 120


def test_reminder_key_is_per_request_day_and_recipient():
    key = rq.reminder_key(7, D(2027, 6, 10), 3)
    assert key == "leave-reminder:7:2027-06-10:3"
    assert key != rq.reminder_key(7, D(2027, 6, 11), 3) != rq.reminder_key(7, D(2027, 6, 10), 4)
    assert len(rq.reminder_key(10**12, D(2027, 6, 10), 10**12)) < 120


@pytest.mark.parametrize(
    "hour, minute, mode, working, due",
    [
        (9, 59, rq.ALL_DAYS, True, False),
        (10, 0, rq.ALL_DAYS, True, True),
        (10, 0, rq.ALL_DAYS, False, True),  # default: every calendar day, weekends included
        (15, 30, rq.ALL_DAYS, False, True),
        (10, 0, rq.WORKING_DAYS, True, True),
        (10, 0, rq.WORKING_DAYS, False, False),
        (10, 0, "SOMETIMES", True, False),
    ],
)
def test_reminder_timing_and_calendar(hour, minute, mode, working, due):
    assert rq.reminder_due(at(hour, minute), mode, working) is due


def test_reminder_time_is_ten_ist():

    assert rq.reminder_due(datetime(2027, 6, 10, 4, 30, tzinfo=UTC), rq.ALL_DAYS, True)
    assert not rq.reminder_due(datetime(2027, 6, 10, 4, 29, tzinfo=UTC), rq.ALL_DAYS, True)


# --- source shape ---

LEAVE = Path(inspect.getfile(rq)).parent
SERVICES = (LEAVE / "request_services.py").read_text(encoding="utf-8")
PURE = (LEAVE / "requests.py").read_text(encoding="utf-8")


def imported_modules(source):
    tree = ast.parse(source)
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add(("." * node.level) + (node.module or ""))
            found |= {a.name for a in node.names}
    return found


def test_the_pure_module_imports_no_django_models_or_database():
    names = imported_modules(PURE)
    assert not any("models" in n or "django.db" in n for n in names)


def test_requests_never_touch_the_legacy_leave_workflow_or_kra():
    for source in (
        PURE,
        SERVICES,
        (LEAVE / "api" / "request_views.py").read_text(encoding="utf-8"),
    ):
        assert "ApprovedLeave" not in source
        assert "record_leave" not in source and "cancel_leave" not in source
        assert "performance.review_services" not in source
    performance = [n for n in imported_modules(SERVICES) if "performance" in n]
    assert performance == ["apps.performance.perms"]  # only the HR department code constant


def test_the_services_never_write_a_ledger_entry_or_a_balance_themselves():
    assert "LeaveLedgerEntry" not in SERVICES
    assert "ledger_services" in SERVICES
    for call in ("lsvc.reserve(", "lsvc.consume(", "lsvc.release("):
        assert call in SERVICES
    assert not re.search(r"\bLeaveLedgerEntry\.objects\.(create|bulk_create|update)", SERVICES)


def test_there_is_no_email_or_external_delivery_in_phase_four():
    for word in ("send_mail", "EmailMessage", "smtplib", "email_status"):
        assert word not in SERVICES
        assert word not in PURE


def test_the_module_switch_fails_closed():
    from django.test import override_settings

    from apps.leave import request_services as svc

    with override_settings(LEAVE_REQUESTS_ENABLED=True):
        assert svc.enabled() is True
    for value in (False, None, "true", "1", 1, "yes"):
        with override_settings(LEAVE_REQUESTS_ENABLED=value):
            assert svc.enabled() is False


def test_the_default_setting_is_off():
    from django.conf import settings

    assert settings.LEAVE_REQUESTS_ENABLED is False


# --- the migrations (structure, no database) ---


def _migration(name):
    import importlib

    return importlib.import_module(name)


def test_leave_0007_is_additive_depends_on_0006_and_refuses_a_reverse_with_data():
    m = _migration("apps.leave.migrations.0007_leave_requests")
    assert ("leave", "0006_leave_ledger") in m.Migration.dependencies
    names = [type(op).__name__ for op in m.Migration.operations]
    assert names.count("CreateModel") == 5 and "RunSQL" in names
    assert not any(n in names for n in ("DeleteModel", "RemoveField", "AlterField", "RenameField"))
    last = m.Migration.operations[-1]
    assert last.reverse_code is m.refuse_reverse_while_requests_exist  # runs FIRST on a reverse
    created = {op.name for op in m.Migration.operations if type(op).__name__ == "CreateModel"}
    assert created == {
        "LeaveRequest",
        "LeaveRequestDay",
        "LeaveRequestEvent",
        "LeaveEscalation",
        "LeaveRequestSettings",
    }


def test_leave_0007_guard_sql_covers_the_documented_protections():
    m = _migration("apps.leave.migrations.0007_leave_requests")
    sql = " ".join(m.REQUEST_FORWARD)
    for fragment in (
        "nobody decides their own leave request",
        "leave_request_day_overlap",
        "leave without pay never charges the paid balance",
        "the submitted facts of a leave request are never changed",
        "the facts of a requested day are never changed",
        "a ledger reference of a day is never replaced",
        "no leave request is submitted after the last working day",
        "a request with a date after the last working day is not approved",
        "a leave date is not before the joining date",
        "leave_append_only()",
        "leave_no_truncate()",
    ):
        assert fragment in sql
    assert len(m.REQUEST_FORWARD) == 9 and len(m.REQUEST_REVERSE) == 9


def test_notifications_0009_links_a_leave_request_and_refuses_a_reverse_with_links():
    m = _migration("apps.notifications.migrations.0009_leave_requests")
    assert ("leave", "0007_leave_requests") in m.Migration.dependencies
    assert ("notifications", "0008_redemption_kind") in m.Migration.dependencies
    assert m.Migration.operations[-1].reverse_code is m.refuse_reverse_while_linked
    kinds = [c for c, _ in _migration("apps.notifications.models").NotificationKind.choices]
    assert all(len(k) <= 16 for k in kinds)
    assert {"LEAVE_REQUEST", "LEAVE_DECISION", "LEAVE_REMINDER", "LEAVE_ESCALATE"} <= set(kinds)
