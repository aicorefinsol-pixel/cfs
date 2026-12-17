"""Leave Phase 1: policy, leave-year and working-day logic WITHOUT a database.

These tests import only the pure modules (policy.py, snapshots.py) and read the models' metadata
and the migration modules; nothing connects to a database, so they run with `--noconftest`."""

import ast
import importlib
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.leave import perms, policy, snapshots
from apps.leave.models import (
    CalendarSnapshot,
    LeavePolicyVersion,
    LeaveType,
    LeaveYearConfig,
    WorkingDaySnapshot,
)

APP = Path(__file__).resolve().parents[1]


def make_policy(**over):
    base = dict(
        version=1,
        status="DRAFT",
        effective_from=None,
        effective_to=None,
        weekly_off_consumption="",
        public_holiday_consumption="",
        non_working_saturday_consumption="",
        special_working_day_consumption="",
        notice_days=None,
        emergency_window_days=None,
        entitlement_method="",
        annual_credit_days=None,
        monthly_accrual_days=None,
        carry_forward_allowed=None,
        carry_forward_limit_days=None,
        carry_forward_expiry_months=None,
        lapse_rule="",
    )
    base.update(over)
    return SimpleNamespace(**base)


def complete_policy(**over):
    """A fully configured balance-generating policy. The numbers are TEST values only."""
    values = dict(
        effective_from=date(2027, 4, 1),
        weekly_off_consumption="NOT_CHARGED",
        public_holiday_consumption="NOT_CHARGED",
        non_working_saturday_consumption="CHARGED",
        special_working_day_consumption="CHARGED",
        notice_days=3,
        emergency_window_days=2,
        entitlement_method="ANNUAL_UPFRONT",
        annual_credit_days=Decimal("7"),
        carry_forward_allowed=False,
        lapse_rule="LAPSE_UNUSED_AT_YEAR_END",
    )
    values.update(over)
    return make_policy(**values)


# --- nothing is defaulted ---


def test_every_business_value_of_a_new_policy_is_unconfigured():
    fresh = LeavePolicyVersion()
    for name in policy.POLICY_CONFIG_FIELDS:
        assert getattr(fresh, name) in (None, ""), name
    assert fresh.effective_from is None and fresh.effective_to is None
    fresh_year = LeaveYearConfig()
    for name in policy.YEAR_CONFIG_FIELDS:
        assert getattr(fresh_year, name) is None, name
    assert fresh_year.effective_from is None


def test_a_blank_draft_lists_every_required_value_as_missing():
    missing = policy.missing_for_activation(make_policy(), generates_balance=True)
    assert set(missing) == {
        "effective_from",
        "weekly_off_consumption",
        "public_holiday_consumption",
        "non_working_saturday_consumption",
        "special_working_day_consumption",
        "notice_days",
        "emergency_window_days",
        "carry_forward_allowed",
        "entitlement_method",
        "lapse_rule",
    }


def test_a_complete_policy_has_nothing_missing():
    assert policy.missing_for_activation(complete_policy(), generates_balance=True) == {}


@pytest.mark.parametrize(
    "method,field",
    [("ANNUAL_UPFRONT", "annual_credit_days"), ("MONTHLY_ACCRUAL", "monthly_accrual_days")],
)
def test_the_amount_of_the_chosen_method_is_required(method, field):
    row = complete_policy(
        entitlement_method=method, annual_credit_days=None, monthly_accrual_days=None
    )
    assert set(policy.missing_for_activation(row, generates_balance=True)) == {field}


def test_manual_verified_entitlement_needs_no_amount_and_rejects_one():
    row = complete_policy(entitlement_method="MANUAL_VERIFIED", annual_credit_days=None)
    assert policy.missing_for_activation(row, generates_balance=True) == {}
    bad = complete_policy(entitlement_method="MANUAL_VERIFIED")  # annual credit also set
    assert "annual_credit_days" in policy.inconsistencies(bad, generates_balance=True)


def test_carry_forward_allowed_needs_limit_and_expiry_but_not_allowed_refuses_them():
    row = complete_policy(carry_forward_allowed=True)
    assert set(policy.missing_for_activation(row, generates_balance=True)) == {
        "carry_forward_limit_days",
        "carry_forward_expiry_months",
    }
    row.carry_forward_limit_days, row.carry_forward_expiry_months = Decimal("5"), 3
    assert policy.missing_for_activation(row, generates_balance=True) == {}
    off = complete_policy(carry_forward_allowed=False, carry_forward_limit_days=Decimal("5"))
    assert "carry_forward_limit_days" in policy.inconsistencies(off, generates_balance=True)


def test_leave_without_pay_never_gets_a_paid_balance():
    lwp = complete_policy(entitlement_method="", annual_credit_days=None, lapse_rule="")
    assert policy.missing_for_activation(lwp, generates_balance=False) == {}
    for name, value in (
        ("entitlement_method", "ANNUAL_UPFRONT"),
        ("annual_credit_days", Decimal("1")),
        ("monthly_accrual_days", Decimal("1")),
        ("lapse_rule", "NO_LAPSE"),
        ("carry_forward_limit_days", Decimal("1")),
        ("carry_forward_expiry_months", 1),
    ):
        row = complete_policy(entitlement_method="", annual_credit_days=None, lapse_rule="")
        setattr(row, name, value)
        assert name in policy.inconsistencies(row, generates_balance=False), name
    assert "carry_forward_allowed" in policy.inconsistencies(
        complete_policy(
            entitlement_method="",
            annual_credit_days=None,
            lapse_rule="",
            carry_forward_allowed=True,
        ),
        generates_balance=False,
    )


def test_negative_amounts_are_refused():
    row = complete_policy(annual_credit_days=Decimal("-1"))
    assert "annual_credit_days" in policy.inconsistencies(row, generates_balance=True)


# --- digest ---


def test_the_policy_digest_is_stable_and_ignores_the_end_date():
    row = complete_policy()
    first = policy.digest_of(policy.policy_payload(row, "CL"))
    assert first == policy.digest_of(policy.policy_payload(row, "CL"))
    assert len(first) == 64
    row.effective_to = date(2028, 3, 31)  # end-dating an active version must not change it
    assert first == policy.digest_of(policy.policy_payload(row, "CL"))


@pytest.mark.parametrize(
    "change",
    [
        {"notice_days": 4},
        {"weekly_off_consumption": "CHARGED"},
        {"annual_credit_days": Decimal("8")},
        {"effective_from": date(2027, 5, 1)},
        {"version": 2},
    ],
)
def test_any_configured_value_changes_the_digest(change):
    base = policy.digest_of(policy.policy_payload(complete_policy(), "CL"))
    assert policy.digest_of(policy.policy_payload(complete_policy(**change), "CL")) != base


def test_the_digest_depends_on_the_leave_type_and_normalises_decimals():
    row = complete_policy()
    assert policy.digest_of(policy.policy_payload(row, "CL")) != policy.digest_of(
        policy.policy_payload(row, "SL")
    )
    assert policy.digest_of(
        policy.policy_payload(complete_policy(annual_credit_days=Decimal("7.00")), "CL")
    ) == policy.digest_of(
        policy.policy_payload(complete_policy(annual_credit_days=Decimal("7")), "CL")
    )
    assert policy.policy_payload(row, "CL")["schema"] == "cfs.leave.policy/1"


# --- effective-date resolution ---


def version(number, start, end=None, status="ACTIVE"):
    return SimpleNamespace(version=number, status=status, effective_from=start, effective_to=end)


def test_exactly_one_covering_active_version_is_returned():
    rows = [version(1, date(2026, 4, 1), date(2027, 3, 31)), version(2, date(2027, 4, 1))]
    assert policy.resolve(rows, date(2026, 12, 1)).version.version == 1
    assert policy.resolve(rows, date(2027, 4, 1)).version.version == 2  # boundaries inclusive
    assert policy.resolve(rows, date(2027, 3, 31)).version.version == 1


def test_no_fallback_to_an_older_or_newer_version():
    rows = [version(1, date(2026, 4, 1), date(2026, 12, 31)), version(2, date(2027, 4, 1))]
    gap = policy.resolve(rows, date(2027, 2, 1))
    assert gap.state == policy.UNCONFIGURED and gap.version is None
    assert "no fallback" in gap.message
    assert policy.resolve(rows, date(2026, 3, 31)).state == policy.UNCONFIGURED


def test_draft_and_retired_versions_never_resolve():
    rows = [
        version(1, date(2026, 4, 1), status="DRAFT"),
        version(2, date(2026, 4, 1), status="RETIRED"),
    ]
    result = policy.resolve(rows, date(2026, 6, 1))
    assert result.state == policy.UNCONFIGURED and "No active" in result.message


def test_overlapping_active_versions_are_a_conflict_not_a_guess():
    rows = [version(1, date(2026, 4, 1)), version(2, date(2026, 6, 1))]
    result = policy.resolve(rows, date(2026, 7, 1))
    assert result.state == policy.CONFLICT and "v1, v2" in result.message
    assert policy.resolve([], date(2026, 7, 1)).state == policy.UNCONFIGURED


@pytest.mark.parametrize(
    "a,b,expected",
    [
        ((date(2026, 1, 1), date(2026, 3, 31)), (date(2026, 3, 31), None), True),
        ((date(2026, 1, 1), date(2026, 3, 30)), (date(2026, 3, 31), None), False),
        ((date(2026, 1, 1), None), (date(2030, 1, 1), None), True),
        ((date(2026, 1, 1), date(2026, 1, 1)), (date(2026, 1, 1), date(2026, 1, 1)), True),
    ],
)
def test_period_overlap_is_inclusive_and_open_ended(a, b, expected):
    assert policy.periods_overlap(*a, *b) is expected


# --- leave year ---


def year(sm, sd, em, ed, **over):
    values = dict(
        version=1,
        effective_from=None,
        year_start_month=sm,
        year_start_day=sd,
        year_end_month=em,
        year_end_day=ed,
    )
    values.update(over)
    return SimpleNamespace(**values)


@pytest.mark.parametrize(
    "config",
    [
        year(4, 1, 3, 31),
        year(1, 1, 12, 31),
        year(7, 1, 6, 30),
        year(10, 15, 10, 14),
        year(3, 1, 2, 28),
        year(3, 1, 2, 29),
    ],
)
def test_a_gap_free_leave_year_is_accepted_whatever_the_months(config):
    assert policy.year_problems(config) == {}


@pytest.mark.parametrize("config", [year(4, 1, 3, 30), year(1, 1, 12, 30), year(4, 1, 4, 1)])
def test_a_year_with_a_gap_or_overlap_is_refused(config):
    assert "year_end_day" in policy.year_problems(config)


def test_the_29th_of_february_cannot_be_a_year_boundary_and_bad_days_are_refused():
    assert "year_start_day" in policy.year_problems(year(2, 29, 2, 28))
    assert "year_start_day" in policy.year_problems(year(4, 31, 4, 30))


def test_a_partial_draft_year_is_not_an_error_but_is_incomplete():
    partial = year(4, None, None, None)
    assert policy.year_problems(partial) == {}
    assert set(policy.missing_year_fields(partial)) == {
        "effective_from",
        "year_start_day",
        "year_end_month",
        "year_end_day",
    }


@pytest.mark.parametrize(
    "config,day,expected",
    [
        (year(4, 1, 3, 31), date(2027, 2, 10), (date(2026, 4, 1), date(2027, 3, 31))),
        (year(4, 1, 3, 31), date(2027, 4, 1), (date(2027, 4, 1), date(2028, 3, 31))),
        (year(1, 1, 12, 31), date(2028, 2, 29), (date(2028, 1, 1), date(2028, 12, 31))),
        (year(7, 1, 6, 30), date(2027, 6, 30), (date(2026, 7, 1), date(2027, 6, 30))),
        (year(3, 1, 2, 28), date(2028, 2, 29), (date(2027, 3, 1), date(2028, 2, 29))),
    ],
)
def test_the_leave_year_containing_a_date_follows_the_configuration(config, day, expected):
    assert policy.year_containing(config, day) == expected


def test_a_configuration_takes_effect_on_a_year_start_of_its_own_pattern():
    config = year(4, 1, 3, 31)
    assert policy.year_start_on(config, date(2027, 4, 1)) is True
    assert policy.year_start_on(config, date(2027, 4, 2)) is False
    assert policy.year_start_on(config, None) is False


def test_the_year_digest_is_stable_and_pattern_specific():
    one = policy.digest_of(policy.year_payload(year(4, 1, 3, 31, effective_from=date(2027, 4, 1))))
    two = policy.digest_of(policy.year_payload(year(1, 1, 12, 31, effective_from=date(2027, 4, 1))))
    assert one != two and len(one) == 64


# --- what a leave costs against a BALANCE (separate from KRA working days) ---


def facts(*exceptions, weekly_off=(6,), saturdays=(1, 3)):
    return snapshots.CalendarFacts(
        code="COMPANY",
        weekly_off=frozenset(weekly_off),
        saturday_working=frozenset(saturdays),
        exceptions=tuple(exceptions),
    )


FRIDAY, SATURDAY_2ND, SUNDAY, MONDAY = (
    date(2026, 11, 6),
    date(2026, 11, 14),
    date(2026, 11, 15),
    date(2026, 11, 16),
)
SATURDAY_1ST = date(2026, 11, 7)


def test_calendar_classes_follow_the_company_rules():
    cal = facts(
        (date(2026, 11, 10), snapshots.HOLIDAY, "Festival"), (SUNDAY, snapshots.SPECIAL, "Special")
    )
    assert cal.classify(FRIDAY) == policy.WORKING_DAY
    assert cal.classify(SATURDAY_1ST) == policy.WORKING_DAY  # 1st Saturday works
    assert cal.classify(SATURDAY_2ND) == policy.NON_WORKING_SATURDAY
    assert cal.classify(date(2026, 11, 22)) == policy.WEEKLY_OFF
    assert cal.classify(date(2026, 11, 10)) == policy.PUBLIC_HOLIDAY
    assert cal.classify(SUNDAY) == policy.SPECIAL_WORKING_DAY  # an exception wins over weekly off


def test_charging_follows_each_leave_types_own_setting():
    cal = facts((date(2026, 11, 10), snapshots.HOLIDAY, "Festival"))
    start, end = date(2026, 11, 13), date(2026, 11, 16)  # Fri, 2nd Sat, Sun, Mon
    cl = complete_policy(
        weekly_off_consumption="CHARGED", non_working_saturday_consumption="CHARGED"
    )
    sl = complete_policy(
        weekly_off_consumption="NOT_CHARGED", non_working_saturday_consumption="NOT_CHARGED"
    )
    cl_rows = {r.day: r for r in policy.chargeable_dates(cl, cal, start, end)}
    sl_rows = {r.day: r for r in policy.chargeable_dates(sl, cal, start, end)}
    assert [cl_rows[d].charged for d in sorted(cl_rows)] == [True, True, True, True]
    assert [sl_rows[d].charged for d in sorted(sl_rows)] == [True, False, False, True]
    holiday = policy.chargeable_dates(
        complete_policy(public_holiday_consumption="CHARGED"),
        cal,
        date(2026, 11, 10),
        date(2026, 11, 10),
    )[0]
    assert holiday.kind == policy.PUBLIC_HOLIDAY and holiday.charged is True


def test_an_unconfigured_class_is_never_defaulted():
    cal = facts()
    blank = complete_policy(weekly_off_consumption="")
    with pytest.raises(policy.PolicyNotConfigured) as caught:
        policy.chargeable_dates(blank, cal, SUNDAY, SUNDAY)
    assert caught.value.field == "weekly_off_consumption"
    # an ordinary working day needs no setting at all
    assert policy.chargeable_dates(make_policy(), cal, FRIDAY, FRIDAY)[0].charged is True


def test_a_period_that_ends_before_it_starts_is_refused():
    with pytest.raises(ValueError):
        policy.chargeable_dates(complete_policy(), facts(), MONDAY, FRIDAY)


def test_balance_charging_and_kra_working_days_are_independent():
    """A Sunday charged against a balance is still not a KRA working date, and a non-charged
    working day is still a KRA working date."""
    cal = facts()
    charges_weekends = complete_policy(weekly_off_consumption="CHARGED")
    charged = {
        r.day: r.charged
        for r in policy.chargeable_dates(
            charges_weekends, cal, date(2026, 11, 13), date(2026, 11, 16)
        )
    }
    working = set(cal.working_dates(date(2026, 11, 13), date(2026, 11, 16)))
    assert charged[SUNDAY] is True and SUNDAY not in working
    free_working_day = complete_policy()
    assert policy.chargeable_dates(free_working_day, cal, MONDAY, MONDAY)[0].charged is True
    assert MONDAY in working


# --- working-day snapshot (the KRA side) ---

NOVEMBER = (date(2026, 11, 1), date(2026, 11, 30))


def test_working_dates_follow_the_company_calendar():
    cal = facts((date(2026, 11, 10), snapshots.HOLIDAY, "Festival"))
    dates = cal.working_dates(*NOVEMBER)
    assert date(2026, 11, 10) not in dates and SUNDAY not in dates
    assert SATURDAY_1ST in dates and date(2026, 11, 21) in dates  # 1st and 3rd Saturdays
    assert SATURDAY_2ND not in dates and date(2026, 11, 28) not in dates
    assert len(dates) == 22  # 21 weekdays + 1st and 3rd Saturdays - 1 holiday


def test_the_exact_counted_dates_exclusions_and_leave_are_kept():
    cal = facts()
    payload = snapshots.working_day_payload(
        cal,
        *NOVEMBER,
        employee_id=7,
        metric_code="RM_R08",
        exclusions={date(2026, 11, 2): "Joined on 3 November"},
        leave_adjustments=[
            {"date": date(2026, 11, 4), "kind": "FULL", "reference": "L-1"},
            {"date": date(2026, 11, 5), "kind": "HALF", "slot": "FIRST_HALF", "reference": "L-2"},
            {"date": date(2026, 11, 5), "kind": "HALF", "slot": "SECOND_HALF", "reference": "L-3"},
            {"date": date(2026, 11, 6), "kind": "HALF", "slot": "SECOND_HALF"},
        ],
    )
    assert payload["excluded_dates"] == [{"date": "2026-11-02", "reason": "Joined on 3 November"}]
    assert "2026-11-02" not in payload["counted_dates"]
    assert len(payload["counted_dates"]) == 23 - 1  # 23 calendar working dates, 1 excluded
    # full day 1 + two halves 1 + one half 0.5 = 2.5 off
    assert payload["eligible_working_days_value"] == Decimal("22") - Decimal("2.5")
    assert [a["slot"] for a in payload["leave_adjustments"] if a["date"] == "2026-11-05"] == [
        "FIRST_HALF",
        "SECOND_HALF",
    ]
    assert payload["metric"] == "RM_R08" and payload["employee"] == 7
    assert payload["schema"] == "cfs.leave.working_days/1"


def test_two_half_days_equal_one_full_day():
    cal = facts()
    halves = snapshots.working_day_payload(
        cal,
        *NOVEMBER,
        leave_adjustments=[
            {"date": date(2026, 11, 4), "kind": "HALF", "slot": "FIRST_HALF"},
            {"date": date(2026, 11, 4), "kind": "HALF", "slot": "SECOND_HALF"},
        ],
    )
    full = snapshots.working_day_payload(
        cal, *NOVEMBER, leave_adjustments=[{"date": date(2026, 11, 4), "kind": "FULL"}]
    )
    assert halves["eligible_working_days_value"] == full["eligible_working_days_value"]


@pytest.mark.parametrize(
    "adjustments,message",
    [
        ([{"date": SUNDAY, "kind": "FULL"}], "not a counted working date"),
        ([{"date": date(2026, 11, 2), "kind": "FULL"}], "not a counted working date"),  # excluded
        (
            [
                {"date": date(2026, 11, 4), "kind": "FULL"},
                {"date": date(2026, 11, 4), "kind": "HALF", "slot": "FIRST_HALF"},
            ],
            "conflicting",
        ),
        (
            [
                {"date": date(2026, 11, 4), "kind": "HALF", "slot": "FIRST_HALF"},
                {"date": date(2026, 11, 4), "kind": "HALF", "slot": "FIRST_HALF"},
            ],
            "conflicting",
        ),
        ([{"date": date(2026, 11, 4), "kind": "HALF"}], "FIRST_HALF or SECOND_HALF"),
        ([{"date": date(2026, 11, 4), "kind": "FULL", "slot": "FIRST_HALF"}], "no half-day slot"),
        ([{"date": date(2026, 11, 4), "kind": "QUARTER"}], "FULL or HALF"),
    ],
)
def test_only_eligible_working_dates_can_be_reduced_and_slots_cannot_clash(adjustments, message):
    with pytest.raises(snapshots.SnapshotError) as caught:
        snapshots.working_day_payload(
            facts(),
            *NOVEMBER,
            leave_adjustments=adjustments,
            exclusions={date(2026, 11, 2): "Not yet joined"},
        )
    assert message in caught.value.message and caught.value.field == "leave_adjustments"


def test_an_exclusion_needs_a_working_date_and_a_reason():
    with pytest.raises(snapshots.SnapshotError):
        snapshots.working_day_payload(facts(), *NOVEMBER, exclusions={SUNDAY: "x"})
    with pytest.raises(snapshots.SnapshotError):
        snapshots.working_day_payload(facts(), *NOVEMBER, exclusions={MONDAY: "  "})


def test_the_snapshot_digest_is_deterministic_and_changes_with_the_calendar_or_leave():
    cal = facts()
    one = snapshots.working_day_payload(cal, *NOVEMBER, employee_id=1)
    assert one["digest"] == snapshots.working_day_payload(cal, *NOVEMBER, employee_id=1)["digest"]
    holiday = facts((date(2026, 11, 10), snapshots.HOLIDAY, "Added later"))
    assert (
        snapshots.working_day_payload(holiday, *NOVEMBER, employee_id=1)["digest"] != one["digest"]
    )  # a later calendar edit is visible, never silently absorbed
    leave = snapshots.working_day_payload(
        cal,
        *NOVEMBER,
        employee_id=1,
        leave_adjustments=[{"date": date(2026, 11, 4), "kind": "FULL"}],
    )
    assert leave["digest"] != one["digest"]
    assert snapshots.working_day_payload(cal, *NOVEMBER, employee_id=2)["digest"] != one["digest"]


def test_the_calendar_payload_lists_the_rules_and_exceptions_of_the_period_only():
    cal = facts(
        (date(2026, 11, 10), snapshots.HOLIDAY, "Festival"),
        (date(2026, 12, 25), snapshots.HOLIDAY, "Outside"),
    )
    payload = snapshots.calendar_payload(cal, *NOVEMBER)
    assert payload["rules"] == {"weekly_off_weekdays": [6], "saturday_working_occurrences": [1, 3]}
    assert payload["exception_days"] == [
        {"date": "2026-11-10", "kind": "HOLIDAY", "name": "Festival"}
    ]
    assert len(payload["digest"]) == 64


@pytest.mark.parametrize(
    "start,end", [(date(2026, 11, 5), date(2026, 11, 4)), (date(2026, 1, 1), date(2027, 3, 1))]
)
def test_a_bad_period_is_refused(start, end):
    with pytest.raises(snapshots.SnapshotError):
        snapshots.working_day_payload(facts(), start, end)


def test_no_kra_threshold_is_applied_in_phase_1():
    """R08 / R11 need at least 10 eligible days (N-4): that belongs to the later KRA integration.
    A snapshot with fewer than 10 eligible days is simply recorded."""
    payload = snapshots.working_day_payload(facts(), date(2026, 11, 2), date(2026, 11, 6))
    assert payload["eligible_working_days_value"] == Decimal("5")


# --- model metadata, permissions, migrations, isolation ---


def test_lwp_is_a_type_that_cannot_generate_a_balance():
    names = {c.name for c in LeaveType._meta.constraints}
    assert "leave_type_lwp_no_balance_chk" in names


def test_permissions_are_registered_by_model_metadata_and_match_perms_py():
    codenames = {code for code, _ in LeavePolicyVersion._meta.permissions}
    assert {f"leave.{c}" for c in codenames} == set(perms.ALL)
    assert len(perms.ALL) == 6


def test_the_active_version_check_requires_every_business_value_and_the_audit_columns():
    names = {c.name for c in LeavePolicyVersion._meta.constraints}
    assert {
        "leave_policy_active_chk",
        "leave_policy_draft_chk",
        "leave_policy_retired_chk",
        "leave_policy_period_valid",
        "leave_policy_type_version_uniq",
        "leave_policy_ended_pair_chk",
    } <= names
    assert {c.name for c in LeaveYearConfig._meta.constraints} >= {
        "leave_year_active_chk",
        "leave_year_period_valid",
        "leave_year_month_day_range_chk",
    }


def test_snapshots_allow_one_original_and_a_straight_line_of_corrections():
    names = {c.name for c in WorkingDaySnapshot._meta.constraints}
    assert {
        "leave_wdsnap_one_original",
        "leave_wdsnap_superseded_once",
        "leave_wdsnap_correction_chk",
    } <= names
    assert "leave_calsnap_unique_facts" in {c.name for c in CalendarSnapshot._meta.constraints}


def test_the_guard_migration_creates_and_reverses_exactly_its_own_objects():
    m = importlib.import_module("apps.leave.migrations.0003_integrity_guards")
    forward = "\n".join(m.FORWARD_STATEMENTS)
    reverse = "\n".join(m.REVERSE_STATEMENTS)
    triggers = {
        "leave_policy_version_guard",
        "leave_policy_overlap_guard",
        "leave_year_config_guard",
        "leave_year_overlap_guard",
        "leave_calendar_snapshot_append_only",
        "leave_working_day_snapshot_guard",
        *[f"{t}_no_truncate" for t in m.TRUNCATE_TABLES],
    }
    for name in triggers:
        assert f"CREATE TRIGGER {name} " in forward, name
        assert f"DROP TRIGGER {name} ON " in reverse, name
    functions = {
        "leave_policy_version_guard",
        "leave_year_config_guard",
        "leave_policy_overlap_guard",
        "leave_year_overlap_guard",
        "leave_append_only",
        "leave_working_day_snapshot_guard",
        "leave_no_truncate",
    }
    for name in functions:
        assert f"CREATE FUNCTION {name}()" in forward, name
        assert f"DROP FUNCTION {name}()" in reverse, name
    assert forward.count("CREATE TRIGGER") == reverse.count("DROP TRIGGER") == 10
    assert "DELETE FROM" not in forward and "UPDATE leave" not in forward  # no data step


def test_the_seed_migration_creates_types_only_and_no_policy_values():
    m = importlib.import_module("apps.leave.migrations.0002_seed_leave_types")
    assert [t[0] for t in m.TYPES] == ["CL", "SL", "EL", "LWP"]
    assert [t[2] for t in m.TYPES] == [True, True, True, False]
    source = (APP / "migrations" / "0002_seed_leave_types.py").read_text()
    assert "LeavePolicyVersion" not in source.split("def unseed")[0]


def test_no_leave_migration_or_module_grants_a_permission():
    for path in list((APP / "migrations").glob("0*.py")) + [APP / "services.py"]:
        text = path.read_text()
        for needle in (
            "auth_group",
            "Group.objects",
            "user_permissions",
            ".permissions.add",
            "permissions.set",
        ):
            assert needle not in text, (path.name, needle)


def test_leave_stays_separate_from_the_kra_engine_and_the_legacy_leave_records():
    forbidden = (
        "kra_engine",
        "ApprovedLeave",
        "record_leave",
        "cancel_leave",
        "apps.redemptions",
        "config_services",
        "review_services",
    )
    for path in APP.rglob("*.py"):
        if "tests" in path.parts or "migrations" in path.parts:
            continue
        tree = ast.parse(path.read_text())
        imported = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                imported += [node.module or "", *[a.name for a in node.names]]
            elif isinstance(node, ast.Import):
                imported += [a.name for a in node.names]
        for name in forbidden:
            assert not any(name in i for i in imported), (path.name, name)
        # the words may appear in prose, but never as a code reference
        code_names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        assert not code_names & {"ApprovedLeave", "record_leave", "cancel_leave"}, path.name


# --- maker-checker (no database) ---


def test_the_creator_and_every_recorded_editor_are_makers():
    assert policy.makers_of(5, [5, 7, 9]) == {5, 7, 9}
    assert policy.makers_of(5, None) == {5}
    assert policy.makers_of(None, ["8"]) == {8}
    assert policy.is_maker(5, 5, []) is True
    assert policy.is_maker(9, 5, [5, 7, 9]) is True
    assert policy.is_maker(6, 5, [5, 7, 9]) is False
    assert policy.is_maker(None, 5, [5]) is False  # no actor is never a valid checker either


def test_the_model_records_every_editor_and_the_active_check_forbids_the_creator():
    assert LeavePolicyVersion._meta.get_field("editor_ids").default is list
    active = {c.name: c for c in LeavePolicyVersion._meta.constraints}["leave_policy_active_chk"]
    assert "activated_by" in str(active.condition) and "created_by" in str(active.condition)


def test_the_correction_check_requires_an_author_reason_and_evidence():
    check = {c.name: c for c in WorkingDaySnapshot._meta.constraints}["leave_wdsnap_correction_chk"]
    text = str(check.condition)
    for needle in ("correction_reason", "correction_evidence", "created_by"):
        assert needle in text, needle


def test_only_the_policy_trigger_carries_the_maker_checker_clause_not_the_leave_year():
    m = importlib.import_module("apps.leave.migrations.0003_integrity_guards")
    assert "different user than the one who prepared or edited it" in m.POLICY_GUARD
    assert (
        "editor_ids" in m.POLICY_GUARD and "activated_by_id = NEW.created_by_id" in m.POLICY_GUARD
    )
    assert "different user" not in m.YEAR_GUARD and "editor_ids" not in m.YEAR_GUARD
    # the clause sits inside the DRAFT -> ACTIVE branch, before the row is accepted
    branch = m.POLICY_GUARD.split("IF NEW.status = 'ACTIVE'", 1)[1]
    assert branch.index("editor_ids") < branch.index("RETURN NEW")


def test_the_correction_trigger_requires_the_digest_to_change():
    m = importlib.import_module("apps.leave.migrations.0003_integrity_guards")
    assert "p.digest <> NEW.digest" in m.SNAPSHOT_GUARD
    assert "TG_OP <> 'INSERT'" in m.SNAPSHOT_GUARD  # any update or delete is refused


def test_the_activation_service_applies_the_rule_before_anything_is_written():
    tree = ast.parse((APP / "services.py").read_text())
    names = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    inner = ast.get_source_segment((APP / "services.py").read_text(), names["_activate_policy"])
    assert "policy.is_maker(actor.pk, row.created_by_id, row.editor_ids)" in inner
    assert inner.index("is_maker") < inner.index("row.status = LifecycleStatus.ACTIVE")
    wrapper = ast.get_source_segment((APP / "services.py").read_text(), names["activate_policy"])
    assert "except _MakerChecker" in wrapper and "REFUSED" in wrapper
    assert "MakerCheckerViolation" in wrapper
    update = ast.get_source_segment((APP / "services.py").read_text(), names["update_draft_policy"])
    assert "editor_ids" in update  # every editor is recorded
    create = ast.get_source_segment((APP / "services.py").read_text(), names["create_draft_policy"])
    assert "editor_ids=[actor.pk]" in create


def test_leave_year_activation_is_not_given_the_maker_checker_rule():
    source = (APP / "services.py").read_text()
    tree = ast.parse(source)
    year = ast.get_source_segment(
        source,
        {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}["activate_year"],
    )
    assert "is_maker" not in year and "MakerChecker" not in year


# --- editor history (trigger text, no database) ---


def test_the_policy_trigger_protects_the_editor_history_the_year_trigger_does_not_need_it():
    m = importlib.import_module("apps.leave.migrations.0003_integrity_guards")
    guard = m.POLICY_GUARD
    insert_branch = guard.split("IF TG_OP = 'INSERT' THEN", 1)[1].split("IF TG_OP = 'DELETE'", 1)[0]
    assert "NEW.editor_ids @> to_jsonb(NEW.created_by_id)" in insert_branch
    assert "jsonb_typeof(NEW.editor_ids) IS DISTINCT FROM 'array'" in insert_branch
    after_draft = guard.split("IF OLD.status = 'DRAFT' THEN", 1)[1]
    draft_branch = after_draft.split("IF OLD.status = 'ACTIVE'", 1)[0]
    assert "NEW.editor_ids @> OLD.editor_ids" in draft_branch  # earlier entries stay
    assert "NEW.editor_ids @> to_jsonb(NEW.created_by_id)" in draft_branch  # creator stays
    assert draft_branch.index("editor_ids @> OLD.editor_ids") < draft_branch.index("RETURN NEW")
    assert "editor_ids" not in m.YEAR_GUARD
    assert "only grows" in draft_branch and "creator stays recorded" in draft_branch


def test_the_documented_direct_sql_limitation_is_stated_in_the_migration():
    source = " ".join((APP / "migrations" / "0003_integrity_guards.py").read_text().split())
    assert "has no trustworthy identity of the application user" in source
    assert "A database superuser can also disable triggers" in source


# --- digest integrity (no database) ---


def _stored_working_day_row(**over):
    """A snapshot as it comes back from the database: JSON round-tripped, a Decimal(6, 1)."""
    import json

    cal = facts((date(2026, 11, 10), snapshots.HOLIDAY, "Festival"))
    payload = snapshots.working_day_payload(
        cal,
        *NOVEMBER,
        employee_id=7,
        metric_code="RM_R08",
        exclusions={date(2026, 11, 2): "Joined later"},
        leave_adjustments=[
            {"date": date(2026, 11, 4), "kind": "FULL", "reference": "L-1"},
            {"date": date(2026, 11, 5), "kind": "HALF", "slot": "FIRST_HALF"},
        ],
    )
    calendar = snapshots.calendar_payload(cal, *NOVEMBER)
    calendar_row = SimpleNamespace(
        pk=1,
        calendar_code="COMPANY",
        period_start=NOVEMBER[0],
        period_end=NOVEMBER[1],
        rules=json.loads(json.dumps(calendar["rules"])),
        exception_days=json.loads(json.dumps(calendar["exception_days"])),
        working_dates=json.loads(json.dumps(calendar["working_dates"])),
        digest=calendar["digest"],
    )
    row = SimpleNamespace(
        pk=2,
        employee_id=7,
        metric_code="RM_R08",
        period_start=NOVEMBER[0],
        period_end=NOVEMBER[1],
        calendar_snapshot=calendar_row,
        counted_dates=json.loads(json.dumps(payload["counted_dates"])),
        excluded_dates=json.loads(json.dumps(payload["excluded_dates"])),
        leave_adjustments=json.loads(json.dumps(payload["leave_adjustments"])),
        eligible_working_days=payload["eligible_working_days_value"].quantize(Decimal("0.1")),
        digest=payload["digest"],
    )
    for name, value in over.items():
        setattr(row, name, value)
    return row


def test_a_stored_snapshot_recomputes_to_exactly_the_digest_written_at_creation():
    from apps.leave import services

    row = _stored_working_day_row()
    assert (
        snapshots.calendar_digest_from_stored(row.calendar_snapshot) == row.calendar_snapshot.digest
    )
    assert snapshots.working_day_digest_from_stored(row, row.calendar_snapshot.digest) == row.digest
    assert services.verify_working_day_snapshot(row) == []
    # 22 calendar working dates - 1 excluded = 21 counted; - 1 full day - 0.5 half-day = 19.5
    assert row.eligible_working_days == Decimal("19.5")


@pytest.mark.parametrize(
    "tamper",
    [
        {"counted_dates": ["2026-11-03"]},
        {"excluded_dates": []},
        {"leave_adjustments": []},
        {"metric_code": "RM_R11"},
        {"employee_id": 8},
        {"eligible_working_days": Decimal("18.5")},
        {"digest": "0" * 64},
    ],
)
def test_any_altered_snapshot_column_or_digest_is_detected(tamper):
    from apps.leave import services

    problems_found = services.verify_working_day_snapshot(_stored_working_day_row(**tamper))
    assert problems_found, tamper


def test_an_altered_calendar_snapshot_is_detected_through_its_working_snapshot():
    from apps.leave import services

    row = _stored_working_day_row()
    row.calendar_snapshot.working_dates = row.calendar_snapshot.working_dates[:-1]
    found = services.verify_working_day_snapshot(row)
    assert len(found) == 1 and "calendar snapshot 1" in found[0]


def test_eligible_days_that_disagree_with_the_counted_dates_are_reported_even_if_digest_fits():
    from apps.leave import services

    row = _stored_working_day_row()
    row.eligible_working_days = Decimal("21.0")
    row.digest = snapshots.working_day_digest_from_stored(row, row.calendar_snapshot.digest)
    found = services.verify_working_day_snapshot(row)
    assert found == [
        "working-day snapshot 2: the eligible days do not equal the counted dates "
        "minus the recorded leave"
    ]


def test_a_correction_verifies_the_snapshot_it_replaces_before_writing_anything():
    source = (APP / "services.py").read_text()
    tree = ast.parse(source)
    func = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}[
        "correct_working_day_snapshot"
    ]
    body = ast.get_source_segment(source, func)
    assert "verify_working_day_snapshot(previous)" in body and "SnapshotIntegrityError" in body
    assert body.index("verify_working_day_snapshot(previous)") < body.index(
        "WorkingDaySnapshot.objects.create"
    )


def test_the_database_does_not_pretend_to_recompute_the_digest():
    """PostgreSQL cannot reproduce Python's canonical JSON byte for byte (key order, separators,
    unicode escaping, Decimal text), so no trigger or CHECK claims to verify the digest; the
    application verifies it and says so."""
    m = importlib.import_module("apps.leave.migrations.0003_integrity_guards")
    forward = "\n".join(m.FORWARD_STATEMENTS)
    assert "sha256" not in forward.lower() and "digest(" not in forward.lower()
    assert "calendar_digest_from_stored" in (APP / "snapshots.py").read_text()


# --- leave without pay: carry-forward is Not Applicable, stored as false (no database) ---


def _row(code="LWP", balance=False, **over):
    from apps.leave.models import LeavePolicyVersion, LeaveType

    row = LeavePolicyVersion(
        leave_type=LeaveType(code=code, name=code, generates_balance=balance), version=1
    )
    for name, value in over.items():
        setattr(row, name, value)
    return row


def _apply(row, values):
    from apps.leave import services

    services._apply_policy_values(
        row, values=values, effective_from=None, effective_to=None, note=None, set_period=True
    )
    return row


@pytest.mark.parametrize(
    "values",
    [{}, {"notice_days": 3}, {"carry_forward_allowed": None}, {"carry_forward_allowed": False}],
)
def test_a_leave_without_pay_draft_always_stores_carry_forward_false(values):
    row = _apply(_row(), values)
    assert row.carry_forward_allowed is False


def test_a_later_edit_of_a_leave_without_pay_draft_keeps_it_false():
    row = _apply(_row(), {})
    assert _apply(row, {"emergency_window_days": 2}).carry_forward_allowed is False
    assert _apply(row, {"carry_forward_allowed": None}).carry_forward_allowed is False


def test_a_request_to_carry_forward_leave_without_pay_is_refused():
    from apps.core.errors import FieldValidationError

    with pytest.raises(FieldValidationError) as refused:
        _apply(_row(), {"carry_forward_allowed": True})
    assert "carry_forward_allowed" in refused.value.fields


def test_leave_without_pay_still_refuses_entitlement_and_limits():
    from apps.core.errors import FieldValidationError

    for values in (
        {"entitlement_method": "ANNUAL_UPFRONT"},
        {"annual_credit_days": "1"},
        {"carry_forward_limit_days": "1"},
        {"lapse_rule": "NO_LAPSE"},
    ):
        with pytest.raises(FieldValidationError):
            _apply(_row(), values)


def test_other_leave_types_keep_a_configurable_carry_forward():
    from apps.core.errors import FieldValidationError

    for code in ("CL", "SL", "EL"):
        assert _apply(_row(code, True), {}).carry_forward_allowed is None  # nothing is defaulted
        assert (
            _apply(_row(code, True), {"carry_forward_allowed": None}).carry_forward_allowed is None
        )
        assert (
            _apply(_row(code, True), {"carry_forward_allowed": True}).carry_forward_allowed is True
        )
        assert (
            _apply(_row(code, True), {"carry_forward_allowed": False}).carry_forward_allowed
            is False
        )
    with pytest.raises(FieldValidationError):  # the existing rule: off means no limit
        _apply(_row("CL", True), {"carry_forward_allowed": False, "carry_forward_limit_days": "5"})


def test_a_complete_leave_without_pay_policy_is_ready_without_any_carry_forward_input():
    row = _apply(
        _row(),
        {
            "weekly_off_consumption": "NOT_CHARGED",
            "public_holiday_consumption": "NOT_CHARGED",
            "non_working_saturday_consumption": "CHARGED",
            "special_working_day_consumption": "CHARGED",
            "notice_days": 3,
            "emergency_window_days": 2,
        },
    )
    row.effective_from = date(2027, 4, 1)
    assert policy.missing_for_activation(row, generates_balance=False) == {}
    assert row.entitlement_method == "" and row.annual_credit_days is None


def test_only_a_leave_without_pay_draft_stored_before_the_fix_is_asked_to_be_saved_once():
    stale = _row(
        effective_from=date(2027, 4, 1),
        weekly_off_consumption="NOT_CHARGED",
        public_holiday_consumption="NOT_CHARGED",
        non_working_saturday_consumption="CHARGED",
        special_working_day_consumption="CHARGED",
        notice_days=3,
        emergency_window_days=2,
    )
    stale.carry_forward_allowed = None
    found = policy.missing_for_activation(stale, generates_balance=False)
    assert (
        list(found) == ["carry_forward_allowed"]
        and "Save the draft once" in found["carry_forward_allowed"]
    )
    balance_type = policy.missing_for_activation(_row("CL", True), generates_balance=True)
    assert balance_type["carry_forward_allowed"] == "Say whether carry-forward is allowed."


def test_the_leave_without_pay_digest_covers_the_false_value_and_is_stable():
    row = _apply(_row(), {"notice_days": 3})
    row.effective_from = date(2027, 4, 1)
    payload = policy.policy_payload(row, "LWP")
    assert payload["carry_forward_allowed"] is False
    assert policy.digest_of(payload) == policy.digest_of(policy.policy_payload(row, "LWP"))
    other = _apply(_row(), {"notice_days": 3})
    other.effective_from = date(2027, 4, 1)
    assert policy.digest_of(policy.policy_payload(other, "LWP")) == policy.digest_of(payload)


def test_the_maker_checker_and_activation_order_are_unchanged_by_the_normalisation():
    source = (APP / "services.py").read_text()
    tree = ast.parse(source)
    funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    inner = ast.get_source_segment(source, funcs["_activate_policy"])
    assert (
        inner.index("is_maker")
        < inner.index("missing_for_activation")
        < inner.index("row.status = LifecycleStatus.ACTIVE")
    )
    apply_fn = ast.get_source_segment(source, funcs["_apply_policy_values"])
    assert apply_fn.index("policy.inconsistencies") < apply_fn.index(
        "row.carry_forward_allowed = False"
    )
    assert "_apply_policy_values" in ast.get_source_segment(source, funcs["create_draft_policy"])
    assert "_apply_policy_values" in ast.get_source_segment(source, funcs["update_draft_policy"])


# --- migration 0004: the LWP carry-forward database guard, validated statically ---


def _m3():
    return importlib.import_module("apps.leave.migrations.0003_integrity_guards")


def _m4():
    return importlib.import_module("apps.leave.migrations.0004_lwp_carry_forward_guard")


def test_0004_is_one_reversible_runsql_on_top_of_0003():
    m = _m4()
    assert m.Migration.dependencies == [("leave", "0003_integrity_guards")]
    (operation,) = m.Migration.operations
    assert operation.__class__.__name__ == "RunSQL"
    assert list(operation.sql) == m.FORWARD_STATEMENTS and len(m.FORWARD_STATEMENTS) == 1
    assert list(operation.reverse_sql) == m.REVERSE_STATEMENTS and len(m.REVERSE_STATEMENTS) == 1


def test_the_reverse_restores_the_exact_0003_function_text():
    assert _m4().REVERSE_STATEMENTS[0] == _m3().POLICY_GUARD.replace(
        "CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1
    )


def test_the_forward_is_the_0003_function_plus_exactly_three_lwp_blocks():
    m = _m4()
    forward = m.FORWARD_STATEMENTS[0]
    for _anchor, block in m.ANCHORS:
        assert forward.count(block) == 1
        forward = forward.replace(block, "")
    assert forward == m.REVERSE_STATEMENTS[0]  # nothing else differs
    assert m.FORWARD_STATEMENTS[0].count("NOT lt.generates_balance") == 3
    assert m.FORWARD_STATEMENTS[0].count("IS DISTINCT FROM FALSE") == 3


def test_the_lwp_blocks_guard_insert_draft_edit_and_activation_only():
    forward = _m4().FORWARD_STATEMENTS[0]
    needle = "NOT lt.generates_balance"
    after_insert = forward.split("IF TG_OP = 'INSERT' THEN", 1)[1]
    insert_branch = after_insert.split("IF TG_OP = 'DELETE'", 1)[0]
    after_delete = forward.split("IF TG_OP = 'DELETE'", 1)[1]
    after_draft = after_delete.split("IF OLD.status = 'DRAFT' THEN", 1)[1]
    draft = after_draft.split("IF OLD.status = 'ACTIVE'", 1)[0]
    edit_branch = draft.split("IF NEW.status = 'ACTIVE'", 1)[0]
    activation_branch = draft.split("IF NEW.status = 'ACTIVE'", 1)[1]
    active_and_retired = after_delete.split("IF OLD.status = 'ACTIVE' THEN", 1)[1]
    assert insert_branch.count(needle) == 1 and edit_branch.count(needle) == 1
    assert activation_branch.count(needle) == 1
    assert active_and_retired.count(needle) == 0  # ACTIVE / RETIRED rows are untouched
    delete_branch = after_delete.split("IF OLD.status", 1)[0]
    assert delete_branch.count(needle) == 0
    # each block comes AFTER the protection it must not pre-empt and BEFORE the row is accepted
    assert (
        insert_branch.index("creator recorded as an editor")
        < insert_branch.index(needle)
        < insert_branch.index("RETURN NEW")
    )
    assert (
        edit_branch.index("editor history of a leave policy version only grows")
        < edit_branch.index(needle)
        < edit_branch.index("RETURN NEW")
    )
    assert (
        activation_branch.index("different user than the one who prepared or edited it")
        < activation_branch.index(needle)
        < activation_branch.index("RETURN NEW")
    )


def test_every_previous_protection_is_still_in_the_forward_function():
    forward = _m4().FORWARD_STATEMENTS[0]
    for protection in (
        "leave policy version is created as a DRAFT",  # created as DRAFT
        "a leave policy version is created with its creator recorded as an editor",
        "only a DRAFT leave policy version can be deleted",
        "the identity of a leave policy version never changes",
        "the editor history of a leave policy version only grows; the creator stays recorded",
        "NEW.editor_ids @> OLD.editor_ids",
        "NEW.activated_by_id = NEW.created_by_id",  # maker-checker
        "COALESCE(NEW.editor_ids, '[]'::jsonb) @> to_jsonb(NEW.activated_by_id)",
        "'status' - 'activated_by_id' - 'activated_at' - 'activation_reason' - "
        "'params_digest' - 'updated_at'",  # activation columns
        "a DRAFT leave policy version is edited, or activated with only the activation",
        "OLD.effective_to IS NULL AND OLD.ended_at IS NULL",  # end-date once
        "'effective_to' - 'ended_by_id' - 'ended_at' - 'updated_at'",
        "'status' - 'retired_by_id' - 'retired_at' - 'retirement_reason' - 'updated_at'",
        "an ACTIVE leave policy version is only end-dated once or retired",
        "a RETIRED leave policy version never changes",
    ):
        assert protection in forward, protection


def test_the_migration_adds_no_trigger_constraint_or_data_step_and_hardcodes_no_id():
    import re

    source = (APP / "migrations" / "0004_lwp_carry_forward_guard.py").read_text()
    forward = _m4().FORWARD_STATEMENTS[0]
    for text in (forward, _m4().REVERSE_STATEMENTS[0]):
        for forbidden in (
            "CREATE TRIGGER",
            "DROP TRIGGER",
            "ALTER TABLE",
            "INSERT INTO",
            "UPDATE leave",
            "DELETE FROM",
        ):
            assert forbidden not in text, forbidden
        assert "CREATE OR REPLACE FUNCTION leave_policy_version_guard()" in text
    assert "'LWP'" not in forward and not re.search(r"leave_type_id\s*=\s*\d", forward)
    assert not re.search(r"\blt\.id\s*=\s*\d", forward)
    assert "generates_balance" in forward and "leave_type lt" in forward
    for needle in ("auth_group", "Group.objects", "user_permissions", ".permissions.add"):
        assert needle not in source


def test_the_forward_and_reverse_sql_are_structurally_balanced():
    import re

    for text in (_m4().FORWARD_STATEMENTS[0], _m4().REVERSE_STATEMENTS[0]):
        opens = len(re.findall(r"(?<!END )\bIF\b", text))
        assert opens == text.count("END IF;"), (opens, text.count("END IF;"))
        assert text.count("$$") == 2 and text.count("BEGIN\n") == 1 and text.count("END $$;") == 1
        assert text.count("(") == text.count(")")
        assert text.count("'") % 2 == 0
        assert text.count("CREATE OR REPLACE FUNCTION") == 1 and "CREATE FUNCTION" not in text


def test_the_new_function_only_adds_lines_to_the_old_one():
    import difflib

    m = _m4()
    old, new = m.REVERSE_STATEMENTS[0].splitlines(), m.FORWARD_STATEMENTS[0].splitlines()
    removed = [d for d in difflib.ndiff(old, new) if d.startswith("- ")]
    added = [d for d in difflib.ndiff(old, new) if d.startswith("+ ")]
    assert removed == [] and len(added) == 3 * 5  # three five-line blocks, nothing deleted


# --- correcting a snapshot never silently drops data (no database) ---


def _corrected(previous=None, **supplied):
    """What correct_working_day_snapshot recalculates from, without the database: the same
    correction_inputs + working_day_payload pair the service runs after verifying the original."""
    previous = previous or _stored_working_day_row()
    cal = facts((date(2026, 11, 10), snapshots.HOLIDAY, "Festival"))
    exclusions, adjustments, categories = snapshots.correction_inputs(previous, **supplied)
    payload = snapshots.working_day_payload(
        cal,
        *NOVEMBER,
        employee_id=previous.employee_id,
        metric_code=previous.metric_code,
        exclusions=exclusions,
        leave_adjustments=adjustments,
    )
    return payload, categories


def _kinds(payload):
    return (
        [row["date"] for row in payload["excluded_dates"]],
        [row["date"] for row in payload["leave_adjustments"] if row["kind"] == "FULL"],
        [row["date"] for row in payload["leave_adjustments"] if row["kind"] == "HALF"],
    )


ORIGINAL = (["2026-11-02"], ["2026-11-04"], ["2026-11-05"])  # excluded, full day, half day


def test_the_default_for_every_category_is_the_keep_marker_not_none():
    import inspect

    from apps.leave import services

    parameters = inspect.signature(services.correct_working_day_snapshot).parameters
    for name in ("exclusions", "full_day_leave", "half_day_leave", "leave_adjustments"):
        assert parameters[name].default is snapshots.KEEP, name
    assert snapshots.KEEP is not None and snapshots.KEEP != [] and snapshots.KEEP != {}


def test_nothing_supplied_keeps_all_three_categories_and_changes_nothing():
    previous = _stored_working_day_row()
    payload, categories = _corrected(previous)
    assert _kinds(payload) == ORIGINAL
    assert categories == {
        "exclusions": "preserved",
        "full_day_leave": "preserved",
        "half_day_leave": "preserved",
    }
    assert payload["digest"] == previous.digest  # which is why the service refuses a no-op


def test_omitted_exclusions_are_preserved_when_only_leave_is_supplied():
    payload, categories = _corrected(full_day_leave=[{"date": date(2026, 11, 6)}])
    excluded, full, half = _kinds(payload)
    assert excluded == ORIGINAL[0] and half == ORIGINAL[2] and full == ["2026-11-06"]
    assert categories["exclusions"] == "preserved"


def test_omitted_full_day_leave_is_preserved():
    payload, categories = _corrected(exclusions={date(2026, 11, 3): "Moved"})
    excluded, full, half = _kinds(payload)
    assert excluded == ["2026-11-03"] and full == ORIGINAL[1] and half == ORIGINAL[2]
    assert categories["full_day_leave"] == "preserved"


def test_omitted_half_day_leave_is_preserved():
    payload, categories = _corrected(full_day_leave=[])
    assert _kinds(payload)[2] == ORIGINAL[2] and categories["half_day_leave"] == "preserved"


def test_an_explicit_empty_exclusions_clears_only_the_exclusions():
    payload, categories = _corrected(exclusions={})
    assert _kinds(payload) == ([], ORIGINAL[1], ORIGINAL[2])
    assert categories["exclusions"] == "cleared"
    assert _kinds(_corrected(exclusions=[])[0])[0] == []  # an empty list means the same


def test_an_explicit_empty_full_day_leave_clears_only_the_full_day_leave():
    payload, categories = _corrected(full_day_leave=[])
    assert _kinds(payload) == (ORIGINAL[0], [], ORIGINAL[2])
    assert categories["full_day_leave"] == "cleared"


def test_an_explicit_empty_half_day_leave_clears_only_the_half_day_leave():
    payload, categories = _corrected(half_day_leave=[])
    assert _kinds(payload) == (ORIGINAL[0], ORIGINAL[1], [])
    assert categories["half_day_leave"] == "cleared"


def test_replacing_one_category_preserves_the_other_two():
    payload, _ = _corrected(exclusions={date(2026, 11, 3): "Replaced"})
    assert _kinds(payload) == (["2026-11-03"], ORIGINAL[1], ORIGINAL[2])
    payload, _ = _corrected(full_day_leave=[{"date": date(2026, 11, 9), "reference": "L-9"}])
    assert _kinds(payload) == (ORIGINAL[0], ["2026-11-09"], ORIGINAL[2])
    payload, _ = _corrected(half_day_leave=[{"date": date(2026, 11, 9), "slot": "SECOND_HALF"}])
    assert _kinds(payload) == (ORIGINAL[0], ORIGINAL[1], ["2026-11-09"])


def test_the_combined_form_replaces_both_leave_kinds_and_keeps_the_exclusions():
    payload, categories = _corrected(leave_adjustments=[])
    assert _kinds(payload) == (ORIGINAL[0], [], [])
    assert categories == {
        "exclusions": "preserved",
        "full_day_leave": "cleared",
        "half_day_leave": "cleared",
    }


def test_the_eligible_days_follow_the_preserved_and_the_replaced_data():
    original = _corrected()[0]["eligible_working_days_value"]
    assert original == Decimal("19.5")  # 22 - 1 excluded - 1 full - 0.5 half
    assert _corrected(exclusions={})[0]["eligible_working_days_value"] == Decimal("20.5")
    assert _corrected(full_day_leave=[])[0]["eligible_working_days_value"] == Decimal("20.5")
    assert _corrected(half_day_leave=[])[0]["eligible_working_days_value"] == Decimal("20.0")
    assert _corrected(exclusions={date(2026, 11, 3): "Moved"})[0][
        "eligible_working_days_value"
    ] == Decimal("19.5")  # one exclusion replaced by one
    assert _corrected(exclusions={}, full_day_leave=[], half_day_leave=[])[0][
        "eligible_working_days_value"
    ] == Decimal("22")


def test_a_changed_category_changes_the_digest_and_an_unchanged_one_does_not():
    previous = _stored_working_day_row()
    assert _corrected(previous)[0]["digest"] == previous.digest
    assert _corrected(previous, exclusions={})[0]["digest"] != previous.digest


def test_none_is_refused_instead_of_being_treated_as_omitted_or_empty():
    for name in ("exclusions", "full_day_leave", "half_day_leave", "leave_adjustments"):
        with pytest.raises(snapshots.SnapshotError) as caught:
            snapshots.correction_inputs(_stored_working_day_row(), **{name: None})
        assert caught.value.field == name and "None is not accepted" in caught.value.message


def test_the_combined_and_the_per_kind_arguments_cannot_be_mixed():
    with pytest.raises(snapshots.SnapshotError) as caught:
        snapshots.correction_inputs(
            _stored_working_day_row(), leave_adjustments=[], half_day_leave=[]
        )
    assert caught.value.field == "leave_adjustments"


def test_a_leave_item_of_the_wrong_kind_is_refused():
    with pytest.raises(snapshots.SnapshotError) as caught:
        snapshots.correction_inputs(
            _stored_working_day_row(), full_day_leave=[{"date": date(2026, 11, 6), "kind": "HALF"}]
        )
    assert caught.value.field == "full_day_leave"


def test_a_preserved_item_the_new_calendar_no_longer_counts_is_an_error_not_a_silent_drop():
    previous = _stored_working_day_row()
    cal = facts(
        (date(2026, 11, 10), snapshots.HOLIDAY, "Festival"),
        (date(2026, 11, 4), snapshots.HOLIDAY, "New holiday"),
    )  # the preserved full day
    exclusions, adjustments, _ = snapshots.correction_inputs(previous, exclusions={})
    with pytest.raises(snapshots.SnapshotError):
        snapshots.working_day_payload(
            cal,
            *NOVEMBER,
            employee_id=7,
            metric_code="RM_R08",
            exclusions=exclusions,
            leave_adjustments=adjustments,
        )


def test_the_original_row_is_not_modified_by_computing_a_correction():
    previous = _stored_working_day_row()
    before = (
        list(previous.excluded_dates),
        list(previous.leave_adjustments),
        previous.digest,
        previous.eligible_working_days,
    )
    _corrected(previous, exclusions={}, full_day_leave=[], half_day_leave=[])
    assert (
        previous.excluded_dates,
        previous.leave_adjustments,
        previous.digest,
        previous.eligible_working_days,
    ) == before


def test_the_service_resolves_the_categories_after_verifying_and_before_creating():
    source = (APP / "services.py").read_text()
    func = {n.name: n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef)}[
        "correct_working_day_snapshot"
    ]
    body = ast.get_source_segment(source, func)
    order = [
        body.index(text)
        for text in (
            "verify_working_day_snapshot(previous)",
            "snapshots.correction_inputs(",
            "snapshots.working_day_payload(",
            "WorkingDaySnapshot.objects.create",
        )
    ]
    assert order == sorted(order)
    assert '"categories": categories' in body and "previous.digest" in body


# --- concurrency hardening: the shape of the fix, checked without a database ---


def _service_source(name):
    source = (APP / "services.py").read_text()
    func = {n.name: n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef)}[name]
    return func, ast.get_source_segment(source, func)


def _is_atomic_with(node):
    return isinstance(node, ast.With) and "transaction.atomic()" in ast.unparse(node.items[0])


@pytest.mark.parametrize(
    "name", ["create_draft_year", "activate_year", "create_working_day_snapshot"]
)
def test_the_integrity_error_is_handled_outside_the_failed_transaction(name):
    """A translated IntegrityError must be caught around the atomic block, never inside it (inside,
    the transaction is already broken and any further query would fail)."""
    func, _ = _service_source(name)
    tries = [
        n
        for n in ast.walk(func)
        if isinstance(n, ast.Try)
        and any(isinstance(h.type, ast.Name) and h.type.id == "IntegrityError" for h in n.handlers)
    ]
    assert len(tries) == 1
    assert any(_is_atomic_with(n) for n in tries[0].body)
    inside = [
        n
        for n in ast.walk(
            ast.Module(
                body=[s for w in tries[0].body if _is_atomic_with(w) for s in w.body],
                type_ignores=[],
            )
        )
        if isinstance(n, ast.ExceptHandler)
        and isinstance(n.type, ast.Name)
        and n.type.id == "IntegrityError"
    ]
    assert inside == []


def test_only_the_named_constraints_are_translated_and_everything_else_is_reraised():
    for name, marker in (
        ("create_draft_year", "YEAR_VERSION_CONSTRAINT"),
        ("activate_year", "YEAR_OVERLAP_TEXT"),
        ("create_working_day_snapshot", "ORIGINAL_SNAPSHOT_CONSTRAINT"),
    ):
        func, body = _service_source(name)
        handler = next(
            n
            for n in ast.walk(func)
            if isinstance(n, ast.ExceptHandler)
            and isinstance(n.type, ast.Name)
            and n.type.id == "IntegrityError"
        )
        text = ast.unparse(handler)
        assert marker in text and text.rstrip().endswith("raise"), (name, text)


def test_the_lock_is_taken_before_the_value_it_protects_is_read():
    _, body = _service_source("create_draft_year")
    assert body.index("_advisory_lock(YEAR_VERSION_LOCK)") < body.index('order_by("-version")')
    assert "select_for_update" not in body  # the newest-row lock did not close the race
    _, body = _service_source("create_working_day_snapshot")
    assert body.index("_advisory_lock(") < body.index("supersedes__isnull=True,")
    _, body = _service_source("activate_year")
    first = body.index("_refuse_overlapping_year(row, lock_rows=True)")
    lock = body.index("_advisory_lock(YEAR_LOCK)")
    second = body.index("_refuse_overlapping_year(row, lock_rows=False)")
    assert first < lock < second < body.index("row.save()")


def test_the_year_lock_key_is_the_one_the_database_guard_uses():
    from apps.leave import services

    migration = importlib.import_module("apps.leave.migrations.0003_integrity_guards")
    assert f"hashtextextended('{services.YEAR_LOCK}', 0)" in migration.YEAR_OVERLAP
    assert services.YEAR_OVERLAP_TEXT in migration.YEAR_OVERLAP
    assert services.ORIGINAL_SNAPSHOT_CONSTRAINT == "leave_wdsnap_one_original"


def test_the_violated_constraint_is_read_from_the_driver_and_defaults_to_nothing():
    from django.db import IntegrityError

    from apps.leave import services

    class Driver(Exception):
        def __init__(self, name):
            super().__init__("driver")
            self.diag = SimpleNamespace(constraint_name=name)

    error = IntegrityError("duplicate")
    error.__cause__ = Driver("leave_wdsnap_one_original")
    assert services._violated_constraint(error) == "leave_wdsnap_one_original"
    assert services._violated_constraint(IntegrityError("no driver detail")) == ""
    nameless = IntegrityError("x")
    nameless.__cause__ = Driver(None)
    assert services._violated_constraint(nameless) == ""


def test_the_advisory_lock_does_nothing_off_postgresql(monkeypatch):
    from apps.leave import services

    # off PostgreSQL this must be a no-op, not an SQL error. The suite also runs on PostgreSQL (CI),
    # so the connection is replaced by one that reports another vendor and refuses any SQL.
    def no_sql():
        raise AssertionError("the advisory lock must not issue SQL off PostgreSQL")

    for vendor in ("sqlite", "mysql", "oracle"):
        fake = SimpleNamespace(vendor=vendor, cursor=no_sql)
        monkeypatch.setattr(services, "connection", fake)
        assert services._advisory_lock("anything") is None


def test_the_new_conflict_is_a_409_with_a_stable_code():
    from apps.leave import errors

    error = errors.LeaveYearVersionConflict()
    assert error.status_code == 409 and error.code == "leave_year_version_conflict"
    assert issubclass(errors.LeaveYearVersionConflict, errors.ConflictError)
    assert error.message


# --- closeout: permission consistency and PATCH (no database) ---


def test_the_correction_permission_is_not_a_configuration_read_permission():
    assert perms.CORRECT_WORKING_DAYS in perms.ALL
    assert perms.CORRECT_WORKING_DAYS not in perms.READERS
    assert set(perms.READERS) == set(perms.ALL) - {perms.CORRECT_WORKING_DAYS}


def test_the_frontend_navigation_lists_exactly_the_backend_readers():
    root = APP.parents[2] / "frontend" / "src"
    nav = (root / "app" / "navigation.ts").read_text()
    types = (root / "api" / "types.ts").read_text()
    listed = nav.split("LEAVE_CONFIG_PERMS = [")[1].split("]")[0]
    names = [
        word.strip().removeprefix("PERM.")
        for word in listed.replace("\n", " ").split(",")
        if word.strip()
    ]
    codes = set()
    for name in names:
        line = next(line for line in types.splitlines() if line.strip().startswith(f"{name}:"))
        codes.add(line.split('"')[1])
    assert codes == set(perms.READERS)
    assert perms.CORRECT_WORKING_DAYS not in types  # no UI for the correction permission


def test_a_policy_patch_that_names_the_leave_type_is_refused_before_anything_is_changed():
    source = (APP / "api" / "views.py").read_text()
    body = source.split("def patch(self, request, pk):")[1].split("def delete")[0]
    assert '"leave_type" in request.data' in body
    assert body.index('"leave_type" in request.data') < body.index("services.update_draft_policy")


# --- leave-year end dates: the last day of a leave year of the configuration's own pattern ---

APRIL_MARCH = year(4, 1, 3, 31)
JANUARY_DECEMBER = year(1, 1, 12, 31)
MARCH_FEBRUARY = year(3, 1, 2, 28)
OCTOBER_SEPTEMBER = year(10, 15, 10, 14)


@pytest.mark.parametrize(
    "config,last_day",
    [
        (APRIL_MARCH, date(2027, 3, 31)),
        (APRIL_MARCH, date(2028, 3, 31)),
        (JANUARY_DECEMBER, date(2026, 12, 31)),
        (year(7, 1, 6, 30), date(2027, 6, 30)),
        (OCTOBER_SEPTEMBER, date(2027, 10, 14)),
        (MARCH_FEBRUARY, date(2027, 2, 28)),  # a common year ends on 28 February ...
        (MARCH_FEBRUARY, date(2028, 2, 29)),  # ... and a leap year on 29 February
    ],
)
def test_the_last_day_of_a_leave_year_of_its_own_pattern_is_accepted(config, last_day):
    assert policy.year_end_problem(config, last_day) is None
    assert (
        policy.year_problems(
            year(
                config.year_start_month,
                config.year_start_day,
                config.year_end_month,
                config.year_end_day,
                effective_to=last_day,
            )
        )
        == {}
    )


@pytest.mark.parametrize(
    "config,mid_year",
    [
        (APRIL_MARCH, date(2026, 12, 15)),
        (APRIL_MARCH, date(2027, 3, 30)),  # one day short
        (APRIL_MARCH, date(2027, 4, 1)),  # the first day of the next year
        (JANUARY_DECEMBER, date(2026, 7, 15)),
        (JANUARY_DECEMBER, date(2026, 12, 30)),
        (OCTOBER_SEPTEMBER, date(2027, 10, 15)),
        (MARCH_FEBRUARY, date(2028, 2, 28)),  # not the end of a leap year: 29 February is
        (MARCH_FEBRUARY, date(2027, 2, 27)),
    ],
)
def test_a_mid_year_date_is_refused_and_names_the_day_that_would_be_valid(config, mid_year):
    message = policy.year_end_problem(config, mid_year)
    assert message and "last day of a leave year of its own pattern" in message
    assert policy.year_containing(config, mid_year)[1].isoformat() in message
    assert "separate approved process" in message
    problems = policy.year_problems(
        year(
            config.year_start_month,
            config.year_start_day,
            config.year_end_month,
            config.year_end_day,
            effective_to=mid_year,
        )
    )
    assert list(problems) == ["effective_to"]  # a field-level problem, nothing adjusted


def test_the_rule_follows_the_configured_pattern_not_a_fixed_year():
    same_date = date(2026, 12, 31)
    assert policy.year_end_problem(JANUARY_DECEMBER, same_date) is None
    assert policy.year_end_problem(APRIL_MARCH, same_date) is not None  # 31 Dec is mid-year here
    assert policy.year_end_problem(APRIL_MARCH, date(2027, 3, 31)) is None
    assert policy.year_end_problem(JANUARY_DECEMBER, date(2027, 3, 31)) is not None


def test_nothing_is_judged_without_an_end_date_or_a_usable_start_day():
    assert policy.year_end_problem(APRIL_MARCH, None) is None
    assert policy.year_end_problem(year(4, None, None, None), date(2026, 12, 15)) is None
    assert policy.year_end_problem(year(None, None, None, None), date(2026, 12, 15)) is None
    # an impossible start (29 February) is reported by the existing pattern check, not here
    assert policy.year_end_problem(year(2, 29, 2, 28), date(2026, 12, 15)) is None
    assert "year_start_day" in policy.year_problems(
        year(2, 29, 2, 28, effective_to=date(2026, 12, 15))
    )


def _new_year_row():
    from apps.leave.models import LeaveYearConfig

    return LeaveYearConfig(version=1)  # not saved: the validation is pure


def _fill(row, **over):
    from apps.leave import services

    args = dict(
        values={
            "year_start_month": 4,
            "year_start_day": 1,
            "year_end_month": 3,
            "year_end_day": 31,
        },
        effective_from=date(2027, 4, 1),
        effective_to=None,
        note=None,
    )
    args.update(over)
    services._apply_year_values(row, **args)
    return row


def test_a_draft_is_checked_when_it_is_created_or_updated():
    from apps.core.errors import FieldValidationError

    row = _fill(_new_year_row(), effective_to=date(2028, 3, 31))
    assert row.effective_to == date(2028, 3, 31)
    with pytest.raises(FieldValidationError) as caught:
        _fill(_new_year_row(), effective_to=date(2027, 12, 15))
    assert list(caught.value.fields) == ["effective_to"]
    # an update that changes the PATTERN is checked against the new pattern as well
    with pytest.raises(FieldValidationError) as caught:
        _fill(
            row,
            values={
                "year_start_month": 1,
                "year_start_day": 1,
                "year_end_month": 12,
                "year_end_day": 31,
            },
            effective_from=date(2027, 1, 1),
            effective_to=row.effective_to,
        )  # 31 March 2028 is mid-year for January-December
    assert "effective_to" in caught.value.fields


def test_the_existing_ordering_checks_still_come_first():
    from apps.core.errors import FieldValidationError

    with pytest.raises(FieldValidationError) as caught:  # before the start: the old message
        _fill(_new_year_row(), effective_to=date(2027, 3, 31))
    assert caught.value.fields == {"effective_to": ["Must be on or after the start."]}
    with pytest.raises(FieldValidationError) as caught:
        _fill(_new_year_row(), effective_from=None, effective_to=date(2028, 3, 31))
    assert "effective_from" in caught.value.fields


def test_end_dating_an_active_year_and_activating_use_the_same_rule():
    source = (APP / "services.py").read_text()
    functions = {n.name: n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef)}
    end_year = ast.get_source_segment(source, functions["end_date_year"])
    assert end_year.index("policy.year_end_problem(row, day)") < end_year.index("row.save()")
    assert "FieldValidationError" in end_year
    assert "year_problems(row)" in ast.get_source_segment(source, functions["_apply_year_values"])
    assert "year_problems(row)" in ast.get_source_segment(source, functions["activate_year"])


def test_leave_policy_end_dating_does_not_use_the_year_boundary_rule():
    source = (APP / "services.py").read_text()
    functions = {n.name: n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef)}
    for name in (
        "end_date_policy",
        "_apply_policy_values",
        "create_draft_policy",
        "update_draft_policy",
        "activate_policy",
    ):
        body = ast.get_source_segment(source, functions[name])
        assert "year_end_problem" not in body and "year_problems" not in body, name
    # and a policy version still resolves on a mid-year end date, with no fallback afterwards
    row = SimpleNamespace(
        status="ACTIVE", effective_from=date(2027, 4, 1), effective_to=date(2027, 12, 15), version=1
    )
    assert policy.resolve([row], date(2027, 12, 15)).configured
    assert policy.resolve([row], date(2027, 12, 16)).state == policy.UNCONFIGURED


def test_loaded_calendar_facts_follow_the_dynamic_saturday_rule_like_the_company_calendar(db):
    """Dec 2026: the Leave module and the Company Calendar must agree on every day (no second
    Saturday rule). October 2026 has five Saturdays; June 2027 has four."""
    from datetime import date, timedelta

    from apps.calendars import services as calendar_services
    from apps.leave.services import load_calendar_facts

    facts = load_calendar_facts()
    day = date(2026, 10, 1)
    while day <= date(2026, 11, 30):
        assert facts.is_working_day(day) == calendar_services.is_working_day(day), day
        day += timedelta(days=1)
    assert [
        d.day
        for d in facts.working_dates(date(2026, 10, 1), date(2026, 10, 31))
        if d.weekday() == 5
    ] == [3, 10, 24]
    assert [
        d.day for d in facts.working_dates(date(2027, 6, 1), date(2027, 6, 30)) if d.weekday() == 5
    ] == [5, 19]
    assert facts.dynamic_saturday and calendar_services.saturday_is_working(date(2026, 10, 10))
