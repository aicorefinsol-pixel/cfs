# ruff: noqa: F811  (the shared fixtures are imported, then requested by name)
"""Package 0: who may record a final business decision, who may activate a plan, and the
recorder / activator separation. Real users, real permissions, real services, real PostgreSQL.

All decision references and statuses are synthetic (see package0_support). Nothing here represents
an approval by any real person; a stamp only records which account saved which reference.
"""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.performance import config_services as svc
from apps.performance import perms
from apps.performance.models import KPI, KPIWeight, KPIWeightVersion
from apps.performance.tests import package0_support as p0
from apps.performance.tests.package0_support import (  # noqa: F401  (fixtures)
    approver,
    boss,
    dual,
    frozen_now,
    hr,
    prepared,
    recorder,
    second_approver,
)

pytestmark = pytest.mark.django_db


def display_name(user) -> str:
    getter = getattr(user, "get_full_name", None)
    return ((getter() if getter else "") or str(user)).strip()


def activation_audit_count(plan) -> int:
    return AuditLog.objects.filter(
        action="performance.config.plan_activated", entity_id=str(plan.pk)
    ).count()


def assert_untouched_draft(plan):
    plan = KPIWeightVersion.objects.get(pk=plan.pk)
    assert plan.status == "DRAFT" and plan.params_digest == "" and plan.params_manifest == {}
    assert plan.activated_by_id is None and plan.activated_at is None
    assert not plan.weights.exclude(params_digest="").exists()
    assert activation_audit_count(plan) == 0


def r08_params_in_db(plan):
    return p0.r08_line(KPIWeightVersion.objects.get(pk=plan.pk)).metric_params


# --- recording a final decision: who may ------------------------------------------------------


def test_a_missing_actor_cannot_record(prepared):
    with pytest.raises(svc.DecisionRecordForbidden):
        p0.record_r08(prepared, None)
    assert r08_params_in_db(prepared) == {}


def test_a_superuser_cannot_record_even_when_holding_the_permission(prepared, make_user):
    superuser = p0.with_recording_permission(
        make_user(is_superuser=True, email="p0-super@example.com")
    )
    assert superuser.has_perm(perms.RECORD_KPI_BUSINESS_DECISION)  # Django would let them through
    with pytest.raises(svc.DecisionRecordForbidden):
        p0.record_r08(prepared, superuser)
    assert r08_params_in_db(prepared) == {}


def test_an_inactive_account_cannot_record(prepared, make_user):
    inactive = p0.with_recording_permission(
        make_user(is_active=False, email="p0-inactive@example.com")
    )
    with pytest.raises(svc.DecisionRecordForbidden):
        p0.record_r08(prepared, inactive)
    assert r08_params_in_db(prepared) == {}


@pytest.mark.parametrize("who", ["hr", "boss", "approver"])
def test_configuration_or_approval_permission_alone_cannot_record(prepared, request, who):
    actor = request.getfixturevalue(who)
    assert not actor.has_perm(perms.RECORD_KPI_BUSINESS_DECISION)
    with pytest.raises(svc.DecisionRecordForbidden) as excinfo:
        p0.record_r08(prepared, actor)
    assert excinfo.value.status_code == 403
    assert excinfo.value.code == "kpi_decision_record_forbidden"
    assert r08_params_in_db(prepared) == {}


def test_the_dedicated_permission_holder_records_and_the_server_stamps(prepared, recorder):
    p0.record_r08(prepared, recorder)
    rules = p0.stored_rules(prepared)
    assert set(rules) == set(p0.outcome_codes())
    for code, entry in rules.items():
        assert entry["recorded_by_user_id"] == recorder.pk
        assert entry["recorded_by"] == display_name(recorder)
        assert datetime.fromisoformat(entry["recorded_at"]) == p0.FROZEN_NOW
        assert entry["decision_ref"] == f"SYNTHETIC-TEST-{code}"


def test_the_recorder_does_not_get_activation_authority_from_the_recording_permission(
    prepared, recorder
):
    assert not recorder.has_perm(perms.APPROVE_KPI_CONFIG)
    assert perms.RECORD_KPI_BUSINESS_DECISION != perms.APPROVE_KPI_CONFIG


# --- stamps cannot be supplied by the caller --------------------------------------------------


def test_stamp_fields_sent_by_the_caller_are_replaced_by_the_server(prepared, recorder):
    rules = p0.synthetic_rules()
    for entry in rules.values():
        entry.update(p0.FORGED_STAMP)
    p0.record_r08(prepared, recorder, rules)
    for entry in p0.stored_rules(prepared).values():
        assert entry["recorded_by_user_id"] == recorder.pk
        assert entry["recorded_by"] != "Forged Person"
        assert datetime.fromisoformat(entry["recorded_at"]) == p0.FROZEN_NOW


def test_an_unauthorised_actor_cannot_smuggle_a_stamp_onto_a_pending_entry(prepared, hr):
    rules = p0.synthetic_rules(status="PENDING_CONFIRMATION")
    for entry in rules.values():
        entry.update(p0.FORGED_STAMP)
    p0.record_r08(prepared, hr, rules)  # pending entries are not a recording: allowed, but stripped
    for entry in p0.stored_rules(prepared).values():
        assert not set(p0.STAMP_KEYS) & set(entry)
        assert entry["status"] == "PENDING_CONFIRMATION"


def test_an_unauthorised_actor_cannot_change_a_recorded_decision(prepared, recorder, hr):
    p0.record_r08(prepared, recorder)
    before = r08_params_in_db(prepared)
    code = sorted(p0.outcome_codes())[0]
    changed = p0.synthetic_rules()
    changed[code]["status"] = (
        "NOT_COUNTED" if before["outcome_rules"][code]["status"] == "COUNTS" else "COUNTS"
    )
    with pytest.raises(svc.DecisionRecordForbidden):
        p0.record_r08(prepared, hr, changed)
    assert r08_params_in_db(prepared) == before


def test_ordinary_edits_and_resaving_unchanged_decisions_keep_the_stamps(prepared, recorder, hr):
    p0.record_r08(prepared, recorder)
    before = r08_params_in_db(prepared)
    line = p0.r08_line(prepared)
    svc.update_plan_line(actor=hr, line=line, display_name="Synthetic renamed line")
    assert r08_params_in_db(prepared) == before
    # re-sending exactly what is stored (stamps included) is not a new recording
    svc.update_plan_line(actor=hr, line=line, metric_params=before)
    assert r08_params_in_db(prepared) == before


def test_a_changed_decision_is_restamped_with_the_new_time(prepared, recorder):
    p0.record_r08(prepared, recorder)
    code = sorted(p0.outcome_codes())[0]
    rules = p0.synthetic_rules()
    rules[code]["decision_ref"] = "SYNTHETIC-TEST-REVISED"
    later = p0.FROZEN_NOW + timedelta(days=1)
    with p0.freeze(later):
        p0.record_r08(prepared, recorder, rules)
    stored = p0.stored_rules(prepared)
    assert datetime.fromisoformat(stored[code]["recorded_at"]) == later
    other = sorted(p0.outcome_codes())[1]
    assert datetime.fromisoformat(stored[other]["recorded_at"]) == p0.FROZEN_NOW


def test_line_creation_enforces_the_same_recording_rule(prepared, recorder, hr):
    kpi = KPI.objects.get(code="ACCURACY")  # not a line of the RM plan
    params = p0.r08_params(
        {
            sorted(p0.outcome_codes())[0]: {
                "status": "COUNTS",
                "decision_ref": "SYNTHETIC-TEST-CREATE",
            }
        }
    )
    with pytest.raises(svc.DecisionRecordForbidden):
        svc.create_plan_line(
            actor=hr, version=prepared, kpi=kpi, weight=Decimal("0.10"), metric_params=params
        )
    assert not KPIWeight.objects.filter(weight_version=prepared, kpi=kpi).exists()
    with pytest.raises(svc.DecisionRecordForbidden):
        svc.create_plan_line(
            actor=None, version=prepared, kpi=kpi, weight=Decimal("0.10"), metric_params=params
        )
    line = svc.create_plan_line(
        actor=recorder, version=prepared, kpi=kpi, weight=Decimal("0.10"), metric_params=params
    )
    entry = next(iter(line.metric_params["outcome_rules"].values()))
    assert entry["recorded_by_user_id"] == recorder.pk


def test_a_superuser_can_still_make_ordinary_line_edits(prepared, make_user):
    superuser = make_user(is_superuser=True, email="p0-super2@example.com")
    line = svc.update_plan_line(
        actor=superuser, line=p0.r08_line(prepared), display_name="Synthetic superuser edit"
    )
    assert line.display_name == "Synthetic superuser edit"


# --- activation authority ---------------------------------------------------------------------


def _stamp_if(prepared, recorder, stamped):
    if stamped:
        p0.record_r08(prepared, recorder)


@pytest.mark.parametrize("stamped", [False, True], ids=["no-stamps", "with-stamps"])
@pytest.mark.parametrize("kind", ["none", "inactive-admin", "hr", "recorder-only"])
def test_unauthorised_or_missing_actors_cannot_activate(
    prepared, recorder, hr, make_user, kind, stamped
):
    _stamp_if(prepared, recorder, stamped)
    actor = {
        "none": None,
        "inactive-admin": make_user(roles.ADMIN, is_active=False, email="p0-off@example.com"),
        "hr": hr,
        "recorder-only": recorder,
    }[kind]
    with pytest.raises(svc.ActivationAuthorityForbidden) as excinfo:
        svc.activate_plan_version(actor=actor, version=prepared)
    assert excinfo.value.status_code == 403 and excinfo.value.code == "kpi_activation_forbidden"
    assert_untouched_draft(prepared)


def test_an_approver_activates_a_plan_without_any_stamped_decision(prepared, approver):
    plan = svc.activate_plan_version(actor=approver, version=prepared)
    assert plan.status == "ACTIVE" and plan.activated_by_id == approver.pk


def test_an_active_superuser_keeps_the_existing_ability_to_activate(prepared, make_user):
    superuser = make_user(is_superuser=True, email="p0-super3@example.com")
    assert svc.activate_plan_version(actor=superuser, version=prepared).status == "ACTIVE"


# --- recorder / activator separation ----------------------------------------------------------


def test_the_recorder_account_cannot_activate_the_plan_it_recorded(prepared, dual):
    p0.record_r08(prepared, dual)
    with pytest.raises(svc.ActivationSeparationForbidden) as excinfo:
        svc.activate_plan_version(actor=dual, version=prepared)
    assert excinfo.value.status_code == 403
    assert excinfo.value.code == "kpi_activation_separation_forbidden"
    assert_untouched_draft(prepared)


def test_a_different_authorised_account_completes_the_workflow(prepared, recorder, approver):
    p0.record_r08(prepared, recorder)
    plan = svc.activate_plan_version(actor=approver, version=prepared)
    assert plan.status == "ACTIVE" and plan.activated_by_id == approver.pk
    assert len(plan.params_digest) == 64 and set(plan.params_manifest) == {"RM_R08"}
    assert activation_audit_count(plan) == 1


def test_a_second_approver_can_also_activate(prepared, dual, second_approver):
    p0.record_r08(prepared, dual)
    assert svc.activate_plan_version(actor=second_approver, version=prepared).status == "ACTIVE"


def test_one_stamped_entry_by_the_activator_is_enough_to_block(
    prepared, recorder, dual, second_approver
):
    p0.record_r08(prepared, recorder)  # everything recorded by the recorder ...
    code = sorted(p0.outcome_codes())[0]
    rules = p0.synthetic_rules()
    rules[code]["decision_ref"] = "SYNTHETIC-TEST-REVISED-BY-DUAL"
    p0.record_r08(prepared, dual, rules)  # ... except one entry, re-recorded by the dual account
    with pytest.raises(svc.ActivationSeparationForbidden):
        svc.activate_plan_version(actor=dual, version=prepared)
    assert_untouched_draft(prepared)
    assert svc.activate_plan_version(actor=second_approver, version=prepared).status == "ACTIVE"


def test_stamps_on_any_line_of_the_plan_are_considered(prepared, recorder, dual):
    p0.record_r08(prepared, recorder)
    svc.create_plan_line(
        actor=dual,
        version=prepared,
        kpi=KPI.objects.get(code="ACCURACY"),
        weight=Decimal("0.10"),
        metric_params=p0.r08_params(
            {
                sorted(p0.outcome_codes())[0]: {
                    "status": "COUNTS",
                    "decision_ref": "SYNTHETIC-TEST-OTHER-LINE",
                }
            }
        ),
    )
    with pytest.raises(svc.ActivationSeparationForbidden):
        svc.activate_plan_version(actor=dual, version=prepared)
    assert not KPIWeightVersion.objects.get(pk=prepared.pk).status == "ACTIVE"


def test_a_plan_with_stamps_cannot_be_activated_without_an_actor(prepared, recorder):
    p0.record_r08(prepared, recorder)
    with pytest.raises(svc.ActivationAuthorityForbidden):
        svc.activate_plan_version(actor=None, version=prepared)
    assert_untouched_draft(prepared)
    # and the separation helper itself refuses an unknown activator when stamps exist
    with pytest.raises(svc.ActivationSeparationForbidden):
        svc._require_activator_not_recorder(None, prepared)


def test_separation_does_not_affect_a_plan_without_stamps(prepared, dual):
    # the dual account recorded nothing on this plan, so its Admin role may activate it
    assert svc._require_activator_not_recorder(dual, prepared) is None
    assert svc.activate_plan_version(actor=dual, version=prepared).status == "ACTIVE"
