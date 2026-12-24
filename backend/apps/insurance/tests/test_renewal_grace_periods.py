# ruff: noqa: E501, F811
"""19 Dec 2026: renewal grace periods. The renewal date stays the due date; Life is overdue only
after 30 days past it, Health after 15, General/Other as before (the day after). Boundaries are
tested on both sides, on IST calendar days."""

from datetime import timedelta

import pytest

from apps.insurance import renewal_dates
from apps.insurance.models import InsuranceOption, InsurancePolicy, OptionKind, RenewalCase

from .cov_b_support import (  # noqa: F401, F811  (fixtures + helpers)
    CASES,
    TODAY,
    as_user,
    case_of,
    company,
    frozen_today,
    ins_user,
    make_client,
    make_policy,
    manager,
    plain_client,
    plain_user,
    policy_due,
    rm,
    run,
)

pytestmark = pytest.mark.django_db


def _typed(policy_due, option, days=10, **policy_kwargs):
    """A policy whose renewal date is TODAY + days, with the given insurance type."""
    policy = policy_due(days, **policy_kwargs)
    InsurancePolicy.objects.filter(pk=policy["id"]).update(insurance_type=option)
    return policy


def _flagged(policy, day):
    run(day)
    return case_of(policy).overdue_at is not None


@pytest.fixture
def life(options):
    return InsuranceOption.objects.get(kind=OptionKind.INSURANCE_TYPE, code="LIFE")


def _due_day(policy):
    return case_of(policy).due_date


# --- Life: 30 days ---------------------------------------------------------------------------
def test_life_renewal_date_is_the_due_date(policy_due, life):
    policy = _typed(policy_due, life)
    run(TODAY)
    assert _due_day(policy) == TODAY + timedelta(days=10)


def test_life_is_not_overdue_during_the_30_day_grace(policy_due, life):
    policy = _typed(policy_due, life)
    due = TODAY + timedelta(days=10)
    run(TODAY)
    assert _flagged(policy, due + timedelta(days=1)) is False
    assert _flagged(policy, due + timedelta(days=30)) is False  # last grace day


def test_life_is_overdue_the_day_after_the_grace_expires(policy_due, life):
    policy = _typed(policy_due, life)
    due = TODAY + timedelta(days=10)
    run(TODAY)
    assert _flagged(policy, due + timedelta(days=30)) is False
    assert _flagged(policy, due + timedelta(days=31)) is True


# --- Health: 15 days -------------------------------------------------------------------------
def test_health_renewal_date_is_the_due_date(policy_due, options):
    policy = _typed(policy_due, options["health"])
    run(TODAY)
    assert _due_day(policy) == TODAY + timedelta(days=10)


def test_health_is_not_overdue_during_the_15_day_grace(policy_due, options):
    policy = _typed(policy_due, options["health"])
    due = TODAY + timedelta(days=10)
    run(TODAY)
    assert _flagged(policy, due + timedelta(days=1)) is False
    assert _flagged(policy, due + timedelta(days=15)) is False


def test_health_is_overdue_the_day_after_the_grace_expires(policy_due, options):
    policy = _typed(policy_due, options["health"])
    due = TODAY + timedelta(days=10)
    run(TODAY)
    assert _flagged(policy, due + timedelta(days=15)) is False
    assert _flagged(policy, due + timedelta(days=16)) is True


# --- General and Other: unchanged ------------------------------------------------------------
def test_general_keeps_the_existing_overdue_rule(policy_due):
    general = InsuranceOption.objects.create(
        kind=OptionKind.INSURANCE_TYPE, code="GENERAL", label="General", sort_order=30
    )
    policy = _typed(policy_due, general)
    due = TODAY + timedelta(days=10)
    run(TODAY)
    assert _flagged(policy, due) is False  # due today is not overdue
    assert _flagged(policy, due + timedelta(days=1)) is True


def test_other_keeps_the_existing_overdue_rule(policy_due, options):
    policy = _typed(policy_due, options["other_type"])
    due = TODAY + timedelta(days=10)
    run(TODAY)
    assert _flagged(policy, due) is False
    assert _flagged(policy, due + timedelta(days=1)) is True


# --- helper, reports and the Work type -------------------------------------------------------
def test_grace_days_by_type(options, life):
    assert renewal_dates.grace_days_for(life) == 30
    assert renewal_dates.grace_days_for(options["health"]) == 15
    assert renewal_dates.grace_days_for(options["other_type"]) == 0
    assert renewal_dates.grace_days_for(None) == 0


def test_case_api_overdue_flag_follows_the_type_grace_period(policy_due, life, options):
    from apps.insurance.api.renewal_serializers import RenewalCaseSerializer

    life_policy = _typed(policy_due, life)
    health_policy = _typed(policy_due, options["health"], name="Health customer")
    run(TODAY)
    life_case = case_of(life_policy)
    health_case = case_of(health_policy)
    life_due = life_case.due_date
    health_due = health_case.due_date

    # The API's live badge follows the same inclusive last-grace-day rule as the scheduler.
    assert (
        RenewalCaseSerializer(life_case, context={"today": life_due + timedelta(days=30)}).data[
            "is_overdue"
        ]
        is False
    )
    assert (
        RenewalCaseSerializer(life_case, context={"today": life_due + timedelta(days=31)}).data[
            "is_overdue"
        ]
        is True
    )
    assert (
        RenewalCaseSerializer(health_case, context={"today": health_due + timedelta(days=15)}).data[
            "is_overdue"
        ]
        is False
    )
    assert (
        RenewalCaseSerializer(health_case, context={"today": health_due + timedelta(days=16)}).data[
            "is_overdue"
        ]
        is True
    )


def test_reports_status_overdue_filter_follows_the_grace(policy_due, life, rm, as_user):
    policy = _typed(policy_due, life)
    due = TODAY + timedelta(days=10)
    run(TODAY)
    case = case_of(policy)
    from apps.insurance.renewal_reports import filter_cases

    inside = filter_cases(
        RenewalCase.objects.all(), {"status": "overdue"}, rm.user, due + timedelta(days=30)
    )
    after = filter_cases(
        RenewalCase.objects.all(), {"status": "overdue"}, rm.user, due + timedelta(days=31)
    )
    assert case.pk not in [c.pk for c in inside]
    assert case.pk in [c.pk for c in after]


def test_the_migration_deactivates_work_and_keeps_its_records(options):
    import importlib

    work = InsuranceOption.objects.create(
        kind=OptionKind.INSURANCE_TYPE, code="WORK", label="Work", sort_order=50
    )
    mod = importlib.import_module(
        "apps.insurance.migrations.0019_insurance_type_set_health_general_life_other"
    )
    from django.apps import apps

    mod.apply(apps, None)
    work.refresh_from_db()
    assert work.is_active is False  # not deleted: it stays for historical records
    from apps.insurance.selectors import active_options

    assert "WORK" not in [o.code for o in active_options(OptionKind.INSURANCE_TYPE)]
