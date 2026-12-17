# ruff: noqa: F811  (the shared fixtures are imported, then requested by name)
"""Package 0: the read-only completeness / integrity report.

Tampering is simulated with QuerySet.update. Since migration 0016 the database refuses such an
edit of an ACTIVE or RETIRED plan, so these tests first switch the plan-configuration row guards
OFF inside the test's own rolled-back transaction: the report exists for exactly the case the
guards cannot cover (owner-level access, or data older than 0016). Synthetic data only.
"""

import importlib
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.audit.models import AuditLog
from apps.performance import config_services as svc
from apps.performance import params_integrity
from apps.performance.models import KPIComponent, KPIWeight, KPIWeightVersion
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

M0016 = importlib.import_module("apps.performance.migrations.0016_plan_config_trigger_guards")
ROW_GUARDS = {
    M0016.VERSION: M0016.VERSION_TRIGGER,
    **{table: name for table, name in M0016.CHILD_TRIGGERS.items()},
}


def switch_row_guards_off():
    """Inside the test's rolled-back transaction only (DDL is transactional in PostgreSQL)."""
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        for table, name in ROW_GUARDS.items():
            cursor.execute(f"ALTER TABLE {table} DISABLE TRIGGER {name}")
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")


def row_for(plan) -> dict:
    (row,) = [r for r in params_integrity.report("RM_KRA") if r["version_id"] == plan.pk]
    return row


def text(row) -> str:
    return "\n".join(row["problems"])


@pytest.fixture
def active(prepared, recorder, approver):
    p0.record_r08(prepared, recorder)
    plan = svc.activate_plan_version(actor=approver, version=prepared)
    switch_row_guards_off()  # so the tests below can forge the tampering the report must detect
    return plan


def line_of(plan):
    return p0.r08_line(KPIWeightVersion.objects.get(pk=plan.pk))


# --- valid plans ------------------------------------------------------------------------------


def test_a_valid_active_plan_is_consistent(active):
    row = row_for(active)
    assert (row["status"], row["kind"], row["ok"], row["problems"]) == (
        "ACTIVE",
        "integrity",
        True,
        [],
    )


def test_a_valid_retired_plan_is_consistent(active, approver):
    svc.retire_plan_version(
        actor=approver, version=active, last_day=p0.RETIRE_LAST_DAY, reason="synthetic retirement"
    )
    row = row_for(active)
    assert (row["status"], row["ok"], row["problems"]) == ("RETIRED", True, [])


def test_an_active_plan_without_parameters_is_consistent(prepared, approver):
    svc.activate_plan_version(actor=approver, version=prepared)
    assert row_for(prepared)["ok"] is True


def test_a_draft_without_parameters_has_nothing_missing(prepared):
    row = row_for(prepared)
    assert (row["status"], row["kind"], row["ok"], row["problems"]) == (
        "DRAFT",
        "completeness",
        True,
        [],
    )


def test_the_report_covers_only_kra_plans(active):
    rows = params_integrity.report()
    assert rows and all(r["version_id"] != 0 for r in rows)
    legacy = KPIWeightVersion.objects.get(configuration="OPERATIONS", version=1)
    assert legacy.pk not in {r["version_id"] for r in rows}
    assert {r["configuration"] for r in params_integrity.report("RM_KRA")} == {"RM_KRA"}


# --- completeness of drafts -------------------------------------------------------------------


def test_a_draft_with_unsettled_decisions_reports_what_is_missing(prepared, recorder):
    p0.record_r08(prepared, recorder, p0.synthetic_rules(status="UNDECIDED"))
    row = row_for(prepared)
    assert row["ok"] is False and row["kind"] == "completeness"
    assert text(row).count("still UNDECIDED") == len(p0.outcome_codes())


def test_a_draft_that_carries_a_digest_is_reported(prepared):
    KPIWeightVersion.objects.filter(pk=prepared.pk).update(
        params_digest="a" * 64, params_manifest={"RM_R08": "b" * 64}
    )
    KPIWeight.objects.filter(pk=line_of(prepared).pk).update(params_digest="c" * 64)
    assert "A draft version carries a plan digest" in text(row_for(prepared))
    assert "RM_R08: a draft line carries a line digest" in text(row_for(prepared))


# --- tamper detection on ACTIVE plans ---------------------------------------------------------


def tamper_line(active, **changes):
    KPIWeight.objects.filter(pk=line_of(active).pk).update(**changes)


def test_a_missing_line_digest_is_detected(active):
    tamper_line(active, params_digest="")
    row = row_for(active)
    assert row["ok"] is False and "RM_R08: stored line digest does not match" in text(row)


def test_an_incorrect_line_digest_is_detected(active):
    tamper_line(active, params_digest="0" * 64)
    assert "RM_R08: stored line digest does not match" in text(row_for(active))


def test_a_changed_target_after_activation_is_detected(active):
    tamper_line(active, target_value=Decimal("21"))
    row = row_for(active)
    assert "RM_R08: stored line digest does not match" in text(row)
    assert "stored manifest does not match" in text(row)
    assert "stored plan digest does not match" in text(row)


def test_changed_parameters_after_activation_are_detected(active):
    params = line_of(active).metric_params
    code = sorted(p0.outcome_codes())[0]
    params["outcome_rules"][code]["status"] = (
        "NOT_COUNTED" if params["outcome_rules"][code]["status"] == "COUNTS" else "COUNTS"
    )
    tamper_line(active, metric_params=params)
    assert "RM_R08: stored line digest does not match" in text(row_for(active))


def test_a_digest_on_a_line_without_parameters_is_detected(active):
    other = active.weights.exclude(kpi__code="RM_R08").first()
    KPIWeight.objects.filter(pk=other.pk).update(params_digest="a" * 64)
    assert f"{other.kpi.code}: stored line digest does not match" in text(row_for(active))


def test_a_manifest_mismatch_alone_is_reported_independently(active):
    KPIWeightVersion.objects.filter(pk=active.pk).update(params_manifest={"RM_R08": "f" * 64})
    row = row_for(active)
    assert row["problems"] == ["The stored manifest does not match the lines."]


def test_a_missing_manifest_is_reported(active):
    KPIWeightVersion.objects.filter(pk=active.pk).update(params_manifest={})
    assert row_for(active)["problems"] == ["The stored manifest does not match the lines."]


def test_a_plan_digest_mismatch_alone_is_reported_independently(active):
    KPIWeightVersion.objects.filter(pk=active.pk).update(params_digest="a" * 64)
    assert row_for(active)["problems"] == ["The stored plan digest does not match the lines."]


def test_a_missing_plan_digest_is_reported(active):
    KPIWeightVersion.objects.filter(pk=active.pk).update(params_digest="")
    assert row_for(active)["problems"] == ["The stored plan digest does not match the lines."]


def test_a_missing_schema_is_reported(active):
    params = line_of(active).metric_params
    tamper_line(active, metric_params={**params, "definition_version": 2})
    assert "No parameter schema for RM_R08" in text(row_for(active))


def test_a_changed_metric_code_is_reported_as_missing_schema_and_digest_mismatch(active):
    KPIComponent.objects.filter(plan_line=line_of(active)).update(metric_code="RM_R01")
    row = row_for(active)
    assert "No parameter schema for RM_R01" in text(row)
    assert "RM_R08: stored line digest does not match" in text(row)


def test_a_removed_metric_component_is_reported_without_raising(active):
    KPIComponent.objects.filter(plan_line=line_of(active)).delete()
    row = row_for(active)
    assert row["ok"] is False
    assert "exactly one system-metric component" in text(row)
    assert "the digest cannot be recomputed" in text(row)


@pytest.mark.parametrize(
    "bad, fragment",
    [
        ({"definition_version": "x", "outcome_rules": {}}, "definition_version"),
        ({"definition_version": True, "outcome_rules": {}}, "definition_version"),
        ({"definition_version": 0, "outcome_rules": {}}, "definition_version"),
        ({"outcome_rules": {}}, "definition_version"),
        ({"definition_version": 1, "outcome_rules": ["a"]}, "outcome_rules must be an object"),
        (
            {"definition_version": 1, "outcome_rules": {"NOT_A_CODE": {"status": "COUNTS"}}},
            "not a call-outcome code",
        ),
        ({"definition_version": 1, "outcome_rules": {"X": 1.5}}, "floats are not allowed"),
        ({"definition_version": 1, "unknown": 1}, "Unknown parameter"),
        (["not", "an", "object"], "metric_params must be an object"),
    ],
)
def test_malformed_stored_parameters_are_reported_and_never_raise(active, bad, fragment):
    tamper_line(active, metric_params=bad)
    row = row_for(active)
    assert row["ok"] is False
    assert fragment in text(row)


# --- the report never writes ------------------------------------------------------------------


def test_the_report_is_strictly_read_only(active):
    tamper_line(active, params_digest="0" * 64)  # give it something to complain about
    versions_before = list(KPIWeightVersion.objects.order_by("pk").values())
    lines_before = list(KPIWeight.objects.order_by("pk").values())
    audit_before = AuditLog.objects.count()
    with CaptureQueriesContext(connection) as captured:
        rows = params_integrity.report()
    assert rows
    statements = [q["sql"].lstrip().split(None, 1)[0].upper() for q in captured.captured_queries]
    assert statements and set(statements) == {"SELECT"}
    assert list(KPIWeightVersion.objects.order_by("pk").values()) == versions_before
    assert list(KPIWeight.objects.order_by("pk").values()) == lines_before
    assert AuditLog.objects.count() == audit_before
