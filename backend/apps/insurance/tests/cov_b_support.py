# ruff: noqa: F811  (pytest fixtures are imported from cov_b_support and then requested by name)
"""Shared fixtures and helpers for the test_cov_b_* renewal tests (not a test module).

Re-uses the Client Master / policy fixtures of tests/client_policy (a policy can only be made
through the real API) and adds the scheduler helpers of the renewal-management tests."""

from datetime import date, datetime, time, timedelta

import pytest
import time_machine

from apps.core.timeutils import IST
from apps.insurance import renewal_services as rs
from apps.insurance.models import InsurancePolicy, InsurancePolicyTerm, RenewalCase
from apps.insurance.tests.client_policy.conftest import (  # noqa: F401  (fixtures)
    company,
    converted_prospect,
    frozen_today,
    ins_user,
    make_client,
    make_policy,
    plain_client,
    plain_user,
    share_via_policy,
)
from apps.insurance.tests.client_policy.support import POLICIES, TODAY
from apps.notifications.models import Notification
from apps.org.models import Employee

CASES = "/api/v1/insurance/renewal-cases/"
FOLLOW_UPS = "/api/v1/insurance/renewal-follow-ups/"
DASHBOARD = "/api/v1/insurance/renewals/dashboard/"
KPIS = "/api/v1/insurance/renewals/kpis/"
ASSIGNEES = "/api/v1/insurance/renewals/assignees/"
SUMMARY = "/api/v1/insurance/renewals/summary/"

__all__ = ["POLICIES", "TODAY"]


def at(day: date, hour=9, minute=0):
    return datetime.combine(day, time(hour, minute), tzinfo=IST)


def run(day: date, hour=9, minute=0):
    when = at(day, hour, minute)
    with time_machine.travel(when, tick=False):
        return rs.run_renewal_schedule(when)


@pytest.fixture
def rm(make_member):
    user = make_member("rita@example.com", full_name="Rita Renewals")
    return Employee.objects.get(user=user)


@pytest.fixture
def other(make_member):
    user = make_member("omar@example.com", full_name="Omar Other")
    return Employee.objects.get(user=user)


@pytest.fixture
def manager(ins_user):
    """The acting Insurance Manager (owner of every client these tests create)."""
    return Employee.objects.get(user=ins_user)


@pytest.fixture
def as_user(client_for):
    return lambda employee: client_for(employee.user)


@pytest.fixture
def policy_due(ins_client, make_client, make_policy, frozen_today, rm):
    """A policy expiring `days` after 10 Nov 2026, Rita (rm) responsible by default."""
    clients = {}
    counter = iter(range(1, 1000))

    def _make(days, *, responsible=rm, premium="24,000", name="Kavita Sharma"):
        if name not in clients:
            clients[name] = make_client(name=name, mobile=f"98{len(clients):08d}")
        expiry = TODAY + timedelta(days=days)
        policy = make_policy(
            clients[name],
            # 19 Dec 2026: Health now has a 15-day grace before it is overdue and Life 30; these
            # shared cases test plain overdue mechanics, so they use a General policy.
            insurance_type=general_type().pk,
            policy_number=f"CB-{next(counter)}",
            start_date=(expiry - timedelta(days=364)).isoformat(),
            expiry_date=expiry.isoformat(),
            responsible_employee=responsible.pk if responsible else None,
            premium_amount=premium,
        )
        if responsible is None:
            InsurancePolicy.objects.filter(pk=policy["id"]).update(responsible_employee=None)
        return policy

    return _make


def general_type():
    """The General insurance type (no grace period); created on first use, never duplicated."""
    from apps.insurance.models import InsuranceOption, OptionKind

    row, _ = InsuranceOption.objects.get_or_create(
        kind=OptionKind.INSURANCE_TYPE,
        code="GENERAL",
        defaults={"label": "General", "sort_order": 30},
    )
    return row


def case_of(policy):
    term = InsurancePolicyTerm.objects.get(policy_id=policy["id"], sequence=1)
    return RenewalCase.objects.get(term=term)


def notes(kind, user=None):
    qs = Notification.objects.filter(kind=kind)
    if user is not None:
        qs = qs.filter(recipient=user)
    return qs
