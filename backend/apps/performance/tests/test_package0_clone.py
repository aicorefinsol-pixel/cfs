# ruff: noqa: F811  (the shared fixtures are imported, then requested by name)
"""Package 0: cloning a plan version. Parameter values are copied; digests and recording stamps
are not; every settled decision returns to pending and must be recorded again before the clone
can be activated. Synthetic data only (see package0_support).
"""

from datetime import date

import pytest

from apps.performance import config_services as svc
from apps.performance.models import KPIWeightVersion
from apps.performance.tests import package0_support as p0
from apps.performance.tests.package0_support import (  # noqa: F401  (fixtures)
    approver,
    boss,
    frozen_now,
    hr,
    prepared,
    recorder,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def source(prepared, recorder, approver):
    p0.record_r08(prepared, recorder)
    return svc.activate_plan_version(actor=approver, version=prepared)


def clone_of(plan, hr):
    return svc.clone_plan_version(actor=hr, version=plan)


def r08_rules(plan) -> dict:
    return p0.r08_line(KPIWeightVersion.objects.get(pk=plan.pk)).metric_params["outcome_rules"]


def outcome_problems(plan) -> list[str]:
    return [
        p
        for p in svc.plan_readiness(KPIWeightVersion.objects.get(pk=plan.pk))
        if "outcome_rules" in p
    ]


def test_a_clone_is_a_draft_with_no_digests_or_manifest(source, hr):
    clone = clone_of(source, hr)
    clone = KPIWeightVersion.objects.get(pk=clone.pk)
    assert (clone.version, clone.status) == (source.version + 1, "DRAFT")
    assert clone.params_digest == "" and clone.params_manifest == {}
    assert not clone.weights.exclude(params_digest="").exists()
    assert clone.activated_by_id is None and clone.activated_at is None


def test_parameter_values_are_copied_to_the_clone(source, hr):
    clone = clone_of(source, hr)
    original = p0.r08_line(KPIWeightVersion.objects.get(pk=source.pk)).metric_params
    copied = p0.r08_line(KPIWeightVersion.objects.get(pk=clone.pk)).metric_params
    assert copied["definition_version"] == original["definition_version"] == 1
    assert set(copied["outcome_rules"]) == set(original["outcome_rules"]) == set(p0.outcome_codes())
    for code, entry in copied["outcome_rules"].items():
        assert entry["decision_ref"] == original["outcome_rules"][code]["decision_ref"]


def test_recording_stamps_are_not_carried_and_decisions_return_to_pending(source, hr):
    clone = clone_of(source, hr)
    original = r08_rules(source)
    for code, entry in r08_rules(clone).items():
        assert entry["status"] == "PENDING_CONFIRMATION"
        assert entry["previous_status"] == original[code]["status"]
        assert not set(p0.STAMP_KEYS) & set(entry)


def test_the_source_version_is_left_exactly_as_it_was(source, hr):
    before = KPIWeightVersion.objects.get(pk=source.pk)
    rules_before = r08_rules(source)
    clone_of(source, hr)
    after = KPIWeightVersion.objects.get(pk=source.pk)
    assert (after.status, after.params_digest, after.params_manifest) == (
        before.status,
        before.params_digest,
        before.params_manifest,
    )
    assert r08_rules(source) == rules_before
    assert all(set(p0.STAMP_KEYS) <= set(entry) for entry in rules_before.values())


def test_the_clone_cannot_be_activated_until_every_decision_is_recorded_again(source, hr):
    clone = clone_of(source, hr)
    problems = outcome_problems(clone)
    assert len(problems) == len(p0.outcome_codes())
    assert all("still PENDING_CONFIRMATION" in p for p in problems)


def test_recording_again_clears_the_outcome_problems_and_a_different_account_can_activate(
    source, hr, recorder, approver
):
    clone = clone_of(source, hr)
    p0.record_r08(clone, recorder)  # a fresh, stamped recording on the clone
    assert outcome_problems(clone) == []
    stamped = r08_rules(clone)
    assert all(entry["recorded_by_user_id"] == recorder.pk for entry in stamped.values())
    # make room for it: retire the source and start the clone afterwards
    svc.retire_plan_version(
        actor=approver, version=source, last_day=p0.RETIRE_LAST_DAY, reason="synthetic changeover"
    )
    svc.update_plan_version(
        actor=hr, version=KPIWeightVersion.objects.get(pk=clone.pk), effective_from=date(2027, 1, 1)
    )
    activated = svc.activate_plan_version(
        actor=approver, version=KPIWeightVersion.objects.get(pk=clone.pk)
    )
    assert activated.status == "ACTIVE"
    # identical content gives an identical digest (digests use KPI codes, not row ids; the clock
    # is frozen, so the re-recorded stamps match the original ones too)
    assert activated.params_digest == KPIWeightVersion.objects.get(pk=source.pk).params_digest
    assert activated.params_manifest == KPIWeightVersion.objects.get(pk=source.pk).params_manifest


def test_cloning_a_plan_without_parameters_stays_parameter_free(prepared, approver, hr):
    active = svc.activate_plan_version(actor=approver, version=prepared)
    clone = KPIWeightVersion.objects.get(pk=clone_of(active, hr).pk)
    assert clone.params_digest == "" and clone.params_manifest == {}
    assert not clone.weights.exclude(metric_params={}).exists()
    assert not clone.weights.exclude(params_digest="").exists()
