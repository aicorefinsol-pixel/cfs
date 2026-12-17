"""Shared helpers for the Package 0 tests (versioned metric parameters, digests, decision
recording authority and recorder / activator separation).

Everything here is SYNTHETIC test data. Decision references look like "SYNTHETIC-TEST-..." and the
status given to each call outcome is an arbitrary alternation chosen only to exercise the code:
it is NOT a business mapping and no test data represents an approval by anyone. The users and the
permission assignments exist only inside the throw-away test database.

Not a test module (the name does not start with "test_"), so pytest does not collect it.
"""

from datetime import date, datetime
from types import SimpleNamespace

import pytest
import time_machine
from django.contrib.auth.models import Permission

from apps.accounts import roles
from apps.accounts.models import User
from apps.core.timeutils import IST
from apps.leads.models import CallOutcome
from apps.performance import config_services as svc
from apps.performance.models import BandScheme, KPIWeightVersion, ScoringRule

# 18 Oct 2026 (IST): the seeded RM_KRA v1 draft starts on 1 Dec 2026, so it is in the future.
FROZEN_NOW = datetime(2026, 10, 18, 12, 0, tzinfo=IST)
RETIRE_LAST_DAY = date(2026, 12, 31)

STAMP_KEYS = ("recorded_by_user_id", "recorded_by", "recorded_at")
SYNTHETIC_STAMP = {
    "recorded_by_user_id": 1,
    "recorded_by": "Synthetic Recorder",
    "recorded_at": "2026-10-18T06:30:00+00:00",
}
FORGED_STAMP = {
    "recorded_by_user_id": 999999,
    "recorded_by": "Forged Person",
    "recorded_at": "2000-01-01T00:00:00+00:00",
}


def freeze(moment=FROZEN_NOW):
    return time_machine.travel(moment, tick=False)


def outcome_codes() -> list[str]:
    return [choice.value for choice in CallOutcome]


def final_status(index: int) -> str:
    """Arbitrary alternation for synthetic data only (not a business mapping)."""
    return "COUNTS" if index % 2 == 0 else "NOT_COUNTED"


def synthetic_rules(*, stamped=False, status=None) -> dict:
    """An `outcome_rules` object covering every CallOutcome code with synthetic references.
    status=None alternates final statuses; pass "PENDING_CONFIRMATION" / "UNDECIDED" to override."""
    rules = {}
    for index, code in enumerate(sorted(outcome_codes())):
        entry = {"status": status or final_status(index), "decision_ref": f"SYNTHETIC-TEST-{code}"}
        if stamped:
            entry.update(SYNTHETIC_STAMP)
        rules[code] = entry
    return rules


def r08_params(rules=None, *, version=1) -> dict:
    return {
        "definition_version": version,
        "outcome_rules": synthetic_rules() if rules is None else rules,
    }


def fresh_user(user):
    """Reload a user so Django's per-instance permission cache does not hide a change."""
    return User.objects.get(pk=user.pk)


def with_recording_permission(user):
    """Give a TEST user the dedicated recording permission (test database only)."""
    permission = Permission.objects.get(
        content_type__app_label="performance", codename="record_kpi_business_decision"
    )
    user.user_permissions.add(permission)
    return fresh_user(user)


def stub_actor(pk=7, name="Synthetic Recorder"):
    """A database-free actor for the pure-function tests."""
    return SimpleNamespace(pk=pk, get_full_name=lambda: name)


def stub_line(metric_params, target_value=None):
    return SimpleNamespace(metric_params=metric_params, target_value=target_value)


def metric_component(code="RM_R08"):
    return SimpleNamespace(source_type="METRIC", metric_code=code)


def rm_plan() -> KPIWeightVersion:
    return KPIWeightVersion.objects.get(configuration="RM_KRA", version=1)


def r08_line(plan):
    return plan.weights.get(kpi__code="RM_R08")


def prepare_rm_plan(boss) -> KPIWeightVersion:
    """Make the seeded RM_KRA v1 draft otherwise ready to activate (rule and band scheme active,
    placeholder targets cleared with a synthetic approval reference). Does NOT activate it."""
    svc.activate_scoring_rule(actor=boss, rule=ScoringRule.objects.get(code="RM_BENCHMARK"))
    svc.activate_band_scheme(actor=boss, scheme=BandScheme.objects.get(code="KRA_BANDS"))
    plan = rm_plan()
    for line in plan.weights.filter(target_is_placeholder=True):
        svc.update_plan_line(
            actor=boss,
            line=line,
            target_is_placeholder=False,
            target_note="Synthetic test fixture",
            placeholder_approval_reference=(
                "SYNTHETIC test fixture reference (not a business value)"
            ),
        )
    return rm_plan()


def record_r08(plan, actor, rules=None):
    """Record R08 parameters through the service (the only path that stamps)."""
    return svc.update_plan_line(actor=actor, line=r08_line(plan), metric_params=r08_params(rules))


def stored_rules(plan) -> dict:
    return r08_line(plan).metric_params["outcome_rules"]


# --- fixtures (imported into the database-backed Package 0 test modules) ----------------------


@pytest.fixture(autouse=True)
def frozen_now():
    with freeze():
        yield


@pytest.fixture
def boss(make_user):
    return make_user(roles.ADMIN, roles.BOSS, email="p0-boss@example.com")


@pytest.fixture
def approver(make_user):
    """An Admin: holds approve_kpi_config (activation) but NOT the recording permission."""
    return make_user(roles.ADMIN, email="p0-approver@example.com")


@pytest.fixture
def second_approver(make_user):
    return make_user(roles.ADMIN, email="p0-approver2@example.com")


@pytest.fixture
def hr(make_user):
    return make_user(roles.HR, email="p0-hr@example.com")


@pytest.fixture
def recorder(make_user):
    """No role; only the dedicated recording permission (test database only)."""
    return with_recording_permission(make_user(email="p0-recorder@example.com"))


@pytest.fixture
def dual(make_user):
    """One account holding BOTH activation (Admin role) and the recording permission."""
    return with_recording_permission(make_user(roles.ADMIN, email="p0-dual@example.com"))


@pytest.fixture
def prepared(boss):
    return prepare_rm_plan(boss)
