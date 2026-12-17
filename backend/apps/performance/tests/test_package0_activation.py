# ruff: noqa: F811  (the shared fixtures are imported, then requested by name)
"""Package 0: activation writes consistent digests atomically, the digest fields stay outside
LIFECYCLE_FIELDS, ACTIVE / RETIRED rows stay immutable, and plans without parameters are unchanged.

Synthetic data only (see package0_support).
"""

import pytest

from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.performance import config_services as svc
from apps.performance import metric_params as mp
from apps.performance.models import (
    LIFECYCLE_FIELDS,
    ConfigurationLocked,
    KPIWeight,
    KPIWeightVersion,
)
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

DIGEST_FIELDS = {"params_digest", "params_manifest"}


def reload(plan):
    return KPIWeightVersion.objects.get(pk=plan.pk)


def audit_rows(plan):
    return AuditLog.objects.filter(
        action="performance.config.plan_activated", entity_id=str(plan.pk)
    )


@pytest.fixture
def active_with_params(prepared, recorder, approver):
    p0.record_r08(prepared, recorder)
    return svc.activate_plan_version(actor=approver, version=prepared)


@pytest.fixture
def active_without_params(prepared, approver):
    return svc.activate_plan_version(actor=approver, version=prepared)


# --- digests written by activation ------------------------------------------------------------


def test_activation_writes_line_manifest_and_plan_digests_that_agree(active_with_params):
    plan = reload(active_with_params)
    line = p0.r08_line(plan)
    expected_line = mp.line_digest(
        metric_code="RM_R08",
        metric_params=line.metric_params,
        target_value=line.target_value,
        target_basis=line.target_basis,
    )
    assert line.params_digest == expected_line
    assert plan.params_manifest == {"RM_R08": expected_line}
    assert plan.params_digest == mp.plan_digest({"RM_R08": expected_line})
    assert len(plan.params_digest) == 64 and len(line.params_digest) == 64


def test_only_lines_with_parameters_get_a_digest(active_with_params):
    plan = reload(active_with_params)
    others = plan.weights.exclude(kpi__code="RM_R08")
    assert others.exists()
    assert not others.exclude(params_digest="").exists()
    assert not others.exclude(metric_params={}).exists()


def test_the_activation_audit_row_carries_the_digest_and_manifest(active_with_params):
    plan = reload(active_with_params)
    (row,) = audit_rows(plan)
    assert row.new_value["params_digest"] == plan.params_digest
    assert row.new_value["params_manifest"] == plan.params_manifest
    assert row.new_value["status"] == "ACTIVE" and row.old_value == {"status": "DRAFT"}


def test_a_plan_without_parameters_activates_with_empty_digests(active_without_params):
    plan = reload(active_without_params)
    assert plan.status == "ACTIVE"
    assert plan.params_digest == "" and plan.params_manifest == {}
    assert not plan.weights.exclude(params_digest="").exists()
    assert not plan.weights.exclude(metric_params={}).exists()
    (row,) = audit_rows(plan)
    assert "params_digest" not in row.new_value  # the audit payload is unchanged for such plans


def test_digests_are_empty_on_a_draft_that_was_never_activated(prepared):
    assert prepared.params_digest == "" and prepared.params_manifest == {}
    assert not prepared.weights.exclude(params_digest="").exists()


def test_legacy_versions_are_untouched():
    legacy = KPIWeightVersion.objects.get(configuration="OPERATIONS", version=1)
    assert (legacy.calculation_model, legacy.status) == ("LEGACY_WEIGHTED", "ACTIVE")
    assert legacy.params_digest == "" and legacy.params_manifest == {}
    assert not legacy.weights.exclude(params_digest="").exists()
    assert not legacy.weights.exclude(metric_params={}).exists()


# --- everything is validated before anything is written ---------------------------------------


def assert_no_partial_activation(plan):
    plan = reload(plan)
    assert plan.status == "DRAFT"
    assert plan.params_digest == "" and plan.params_manifest == {}
    assert plan.activated_by_id is None and plan.activated_at is None
    assert not plan.weights.exclude(params_digest="").exists()
    assert not audit_rows(plan).exists()


def test_unsettled_decisions_block_activation_and_write_nothing(prepared, recorder, approver):
    p0.record_r08(prepared, recorder, p0.synthetic_rules(status="PENDING_CONFIRMATION"))
    with pytest.raises(FieldValidationError) as excinfo:
        svc.activate_plan_version(actor=approver, version=prepared)
    problems = "\n".join(excinfo.value.fields["activation"])
    assert "still PENDING_CONFIRMATION" in problems
    assert_no_partial_activation(prepared)


def test_a_malformed_stored_parameter_blocks_activation_with_a_clear_problem(prepared, approver):
    KPIWeight.objects.filter(pk=p0.r08_line(prepared).pk).update(
        metric_params={"definition_version": 1, "outcome_rules": ["not", "an", "object"]}
    )
    with pytest.raises(FieldValidationError) as excinfo:
        svc.activate_plan_version(actor=approver, version=prepared)
    assert "outcome_rules must be an object" in "\n".join(excinfo.value.fields["activation"])
    assert_no_partial_activation(prepared)


def test_an_unknown_schema_version_blocks_activation(prepared, approver):
    KPIWeight.objects.filter(pk=p0.r08_line(prepared).pk).update(
        metric_params={"definition_version": 2, "outcome_rules": {}}
    )
    with pytest.raises(FieldValidationError) as excinfo:
        svc.activate_plan_version(actor=approver, version=prepared)
    assert "No parameter schema for RM_R08" in "\n".join(excinfo.value.fields["activation"])
    assert_no_partial_activation(prepared)


def test_a_failure_after_the_digest_writes_rolls_everything_back(
    prepared, recorder, approver, monkeypatch
):
    p0.record_r08(prepared, recorder)
    original = svc._audit

    def failing_audit(action, *args, **kwargs):
        if action == "plan_activated":
            raise RuntimeError("synthetic failure after the digests were written")
        return original(action, *args, **kwargs)

    monkeypatch.setattr(svc, "_audit", failing_audit)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        svc.activate_plan_version(actor=approver, version=prepared)
    assert_no_partial_activation(prepared)


def test_a_plan_that_is_not_a_draft_cannot_be_activated_again(active_with_params, approver):
    before = reload(active_with_params)
    with pytest.raises(svc.ConfigConflict):
        svc.activate_plan_version(actor=approver, version=active_with_params)
    after = reload(active_with_params)
    assert (after.params_digest, after.params_manifest, after.activated_at) == (
        before.params_digest,
        before.params_manifest,
        before.activated_at,
    )


# --- immutability and LIFECYCLE_FIELDS --------------------------------------------------------


def test_digest_fields_are_not_lifecycle_fields():
    assert not (DIGEST_FIELDS | {"metric_params"}) & LIFECYCLE_FIELDS
    assert LIFECYCLE_FIELDS == {
        "status",
        "effective_to",
        "activated_by",
        "activated_at",
        "retired_by",
        "retired_at",
        "retire_reason",
    }


@pytest.mark.parametrize(
    "fields",
    [
        None,
        ["params_digest"],
        ["params_manifest"],
        ["status", "params_digest"],
        ["params_digest", "params_manifest"],
    ],
)
def test_an_active_version_refuses_any_save_that_writes_digest_fields(active_with_params, fields):
    plan = reload(active_with_params)
    before = (plan.params_digest, plan.params_manifest)
    plan.params_digest = "f" * 64
    plan.params_manifest = {"RM_R08": "f" * 64}
    with pytest.raises(ConfigurationLocked):
        if fields:
            plan.save(update_fields=fields)
        else:
            plan.save()
    assert (reload(plan).params_digest, reload(plan).params_manifest) == before


@pytest.mark.parametrize(
    "fields", [None, ["params_digest"], ["metric_params"], ["params_digest", "metric_params"]]
)
def test_a_line_of_an_active_version_refuses_parameter_and_digest_writes(
    active_with_params, fields
):
    line = p0.r08_line(reload(active_with_params))
    before = (line.metric_params, line.params_digest)
    line.metric_params = {"definition_version": 1, "outcome_rules": {}}
    line.params_digest = "f" * 64
    with pytest.raises(ConfigurationLocked):
        if fields:
            line.save(update_fields=fields)
        else:
            line.save()
    stored = p0.r08_line(reload(active_with_params))
    assert (stored.metric_params, stored.params_digest) == before


def test_a_retired_version_keeps_its_digests_and_stays_immutable(active_with_params, approver):
    svc.retire_plan_version(
        actor=approver,
        version=active_with_params,
        last_day=p0.RETIRE_LAST_DAY,
        reason="synthetic retirement",
    )
    plan = reload(active_with_params)
    assert plan.status == "RETIRED" and plan.params_digest != ""
    expected = (plan.params_digest, plan.params_manifest)
    plan.params_digest = "0" * 64
    with pytest.raises(ConfigurationLocked):
        plan.save(update_fields=["params_digest"])
    line = p0.r08_line(plan)
    line.params_digest = "0" * 64
    with pytest.raises(ConfigurationLocked):
        line.save(update_fields=["params_digest"])
    assert (reload(plan).params_digest, reload(plan).params_manifest) == expected


def test_services_refuse_to_edit_parameters_of_an_active_plan(active_with_params, recorder):
    with pytest.raises(ConfigurationLocked):
        p0.record_r08(reload(active_with_params), recorder, p0.synthetic_rules())


def test_a_draft_stays_writable_at_model_level_because_activation_relies_on_it(prepared):
    # Activation writes the digests while the row is still DRAFT. At model level a DRAFT is
    # freely editable; narrowing that is the job of the later database-trigger migration.
    prepared.params_digest = "a" * 64
    prepared.save(update_fields=["params_digest"])
    assert reload(prepared).params_digest == "a" * 64
