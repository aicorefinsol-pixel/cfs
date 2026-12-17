# ruff: noqa: F401, F811  (shared fixtures are imported here, then re-imported by the test modules)
"""Shared set-up of the Daily Progress tests: an RM with the activated RM_KRA plan, the Leave
module (policy, entitlement, reviewer) and the month June 2027 on the company calendar.

June 2027: Tuesday 1 June. Sundays off; the 1st and 3rd Saturdays (5 and 19 June) are working, the
2nd and 4th (12 and 26 June) are not -> 22 weekdays + 2 Saturdays = 24 company working days.
The RM_KRA v1 plan is activated exactly as in test_rm_plan_end_to_end.py (its default applies
from 1 Dec 2026 on): R01 = 200000 per month (INR), R08 = 20 per working day (COUNT)."""

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
import time_machine

from apps.clients import conversion
from apps.core.timeutils import IST
from apps.crm import services as crm
from apps.leads import services as leads
from apps.leave import perms as leave_perms
from apps.leave import request_services as leave_svc
from apps.leave import requests as rq
from apps.leave.tests.test_entitlements_db import (  # noqa: F401 - the shared Leave fixtures
    grant,
    staff,
    world,
)
from apps.leave.tests.test_requests_db import (  # noqa: F401 - the shared Leave fixtures
    FRI,
    MON,
    NOW,
    THU,
    TUE,
    WED,
    approve,
    cast,
    full,
    fund,
    module_on,
    submit,
)
from apps.org.models import Employee
from apps.org.tests.factories import EmployeeFactory
from apps.performance.tests.test_rm_plan_end_to_end import (  # noqa: F401
    _activate_rm_plan,
    _activate_rm_plan_with_placeholder,
    people,
)
from apps.verification.tests.support import complete_kyc

D = Decimal
YEAR, MONTH = 2027, 6
SAT_WORKING = date(2027, 6, 5)  # 1st Saturday: a working day
SUN = date(2027, 6, 6)
SAT_OFF = date(2027, 6, 12)  # 2nd Saturday: not a working day
HOLIDAY = date(2027, 6, 22)  # a Tuesday: added as a company holiday by the tests that need it
FULL_LEAVE = date(2027, 6, 14)  # Mon  - approved full day (tests)
HALF_LEAVE = date(2027, 6, 15)  # Tue  - approved first half (tests)
PENDING = date(2027, 6, 16)  # Wed  - submitted, not decided
REJECTED = date(2027, 6, 17)  # Thu  - rejected
AFTER_MONTH = datetime(2027, 6, 30, 20, 0, tzinfo=IST)  # "now" for a finished month


def ist(*parts):
    return datetime(*parts, tzinfo=IST)


def at(*parts):
    return time_machine.travel(ist(*parts), tick=False)


def _build_env(people, cast, activate):
    """The RM (joined 1 Jan 2026, plan active, CL entitlement funded) and the Leave cast."""
    activate(people)
    rm = people["rm"]
    Employee.objects.filter(pk=rm.pk).update(date_of_joining=date(2026, 1, 1))
    rm.refresh_from_db()
    user = grant(rm.user, leave_perms.SUBMIT_REQUEST)
    fund(cast, emp=rm)
    return SimpleNamespace(people=people, rm=rm, rm_user=user, cast=cast)


@pytest.fixture
def rm_env(people, cast):
    return _build_env(people, cast, _activate_rm_plan)


@pytest.fixture
def rm_env_r01_placeholder(people, cast):
    """The same, but the plan's R01 line is still a placeholder (no usable target)."""
    return _build_env(people, cast, lambda p: _activate_rm_plan_with_placeholder(p, "RM_R01"))


def request_leave(env, days, *, decide="approve", key=None):
    """Submit a leave request as the RM and approve / reject it (or leave it pending)."""
    row = submit(env.cast, days, user=env.rm_user, key=key)
    if decide == "approve":
        return approve(row, env.cast.hr)
    if decide == "reject":
        return leave_svc.reject_request(
            actor=env.cast.hr, request_id=row.pk, reason="Not possible", now=NOW
        )
    return row


def half(day, slot=rq.FIRST_HALF):
    return [{"date": day, "slot": slot}]


def make_client(env, phone="9000000001"):
    """A converted client of the RM with KYC complete (the gate of a booking)."""
    people, rm = env.people, env.rm
    with at(2027, 6, 1, 10, 0):
        lead = leads.create_lead(
            actor=people["dm"], data={"name": "C", "phone": phone, "source": "REFERRAL"}
        )
        lead = leads.assign_lead(
            actor=people["dm"], lead_id=lead.pk, rm_id=rm.pk, version=lead.version
        )
        client = conversion.convert(
            actor=rm.user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": "C", "mobile": phone},
        )
    with at(2027, 6, 1, 11, 0):
        complete_kyc(client)
    return client


def verified_sip(env, client, day, amount, ref):
    """A SIP booking of `day` that MIS has VERIFIED: the record the monthly KRA counts for R01."""
    with at(day.year, day.month, day.day, 12, 0):
        txn = crm.submit_transaction(
            actor=env.rm.user,
            client_id=client.pk,
            product_category="SIP",
            transaction_date=day,
            amount=str(amount),
            frequency="MONTHLY",
            external_ref=ref,
        )
        crm.decide_transaction(
            actor=env.people["mis"],
            txn_id=txn.pk,
            version=1,
            decision="VERIFIED",
            evidence_ref="RTA",
        )
    return txn


def kpi(view, code):
    return next(k for k in view["kpis"] if k["kpi_code"] == code)


def new_rm(env, email, name, joined=date(2026, 1, 1)):
    """A second RM with the same plan (a department + role default) and no leave."""
    from django.contrib.auth.models import Group

    from apps.accounts import roles
    from apps.accounts.tests.factories import UserFactory

    user = UserFactory(email=email)
    user.groups.set(Group.objects.filter(name=roles.RELATIONSHIP_MANAGER))
    return EmployeeFactory(
        user=user, email=email, full_name=name, department=env.rm.department, date_of_joining=joined
    )
