"""Package 0: migrations 0014 / 0015 as applied, and permission registration.

Checks the real test database (columns, permission rows, grants) and the migration state, so a
later accidental change to either migration or to a role grant is caught.
"""

import pytest
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.db.migrations.loader import MigrationLoader

from apps.accounts import roles
from apps.accounts.models import User
from apps.performance import perms
from apps.performance.models import KPIWeightVersion

pytestmark = pytest.mark.django_db

NEW = "record_kpi_business_decision"
NEW_LABEL = "Record a final KPI business decision on a plan line (named approver account only)"
EXISTING_EIGHT = {
    "configure_kpis": "Prepare KPI plan drafts, plan defaults and employee overrides",
    "approve_kpi_config": "Activate and retire KPI configuration",
    "manage_performance": "Calculate, adjust and review monthly performance",
    "finalize_performance": "Finalize monthly performance",
    "reopen_performance": "Reopen finalized monthly performance",
    "configure_hr_kpis": "Configure and activate the HR department's KPI plans (HR)",
    "review_hr_performance": "Review and finalize HR employees' months (HR)",
    "enter_kpi_actuals": "Enter evidence-backed KPI actuals (MIS / Operations)",
}
M0014 = ("performance", "0014_plan_params_digest_columns")
M0015 = ("performance", "0015_record_kpi_business_decision_permission")
M0013 = ("performance", "0013_target_override_guard_hardening")


def version_permissions() -> dict:
    return dict(
        Permission.objects.filter(
            content_type__app_label="performance", content_type__model="kpiweightversion"
        ).values_list("codename", "name")
    )


# --- permission registration ------------------------------------------------------------------


def test_the_nine_permissions_are_registered_with_their_exact_labels():
    assert version_permissions() == {**EXISTING_EIGHT, NEW: NEW_LABEL}


def test_the_model_meta_and_the_database_agree():
    assert dict(KPIWeightVersion._meta.permissions) == version_permissions()


def test_the_code_constant_resolves_to_the_registered_permission():
    assert perms.RECORD_KPI_BUSINESS_DECISION == f"performance.{NEW}"
    assert (
        Permission.objects.get(content_type__app_label="performance", codename=NEW).name
        == NEW_LABEL
    )


def test_activation_and_recording_are_different_permissions():
    assert perms.RECORD_KPI_BUSINESS_DECISION != perms.APPROVE_KPI_CONFIG
    assert perms.APPROVE_KPI_CONFIG == "performance.approve_kpi_config"


def test_no_group_or_user_holds_the_new_permission():
    assert not Group.objects.filter(permissions__codename=NEW).exists()
    assert not User.objects.filter(user_permissions__codename=NEW).exists()


def test_no_role_definition_grants_the_new_permission():
    code = perms.RECORD_KPI_BUSINESS_DECISION
    assert not [name for name, codes in roles.ROLE_PERMISSIONS.items() if code in codes]


def test_existing_role_grants_of_the_other_performance_permissions_are_unchanged():
    admin = set(Group.objects.get(name=roles.ADMIN).permissions.values_list("codename", flat=True))
    assert "approve_kpi_config" in admin and NEW not in admin
    hr = set(Group.objects.get(name=roles.HR).permissions.values_list("codename", flat=True))
    assert "configure_kpis" in hr and NEW not in hr
    boss = set(Group.objects.get(name=roles.BOSS).permissions.values_list("codename", flat=True))
    assert NEW not in boss


# --- migrations 0014 / 0015 -------------------------------------------------------------------


def test_the_migrations_form_a_simple_chain_after_0013():
    loader = MigrationLoader(connection)
    assert loader.disk_migrations[M0014].dependencies == [M0013]
    assert loader.disk_migrations[M0015].dependencies == [M0014]
    leaves = [key for key in loader.graph.leaf_nodes() if key[0] == "performance"]
    assert len(leaves) == 1  # one linear chain: no branch, no merge needed


def test_0014_adds_exactly_the_four_columns_and_0015_only_changes_options():
    loader = MigrationLoader(connection)
    ops_0014 = loader.disk_migrations[M0014].operations
    assert sorted((op.model_name, op.name) for op in ops_0014) == [
        ("kpiweight", "metric_params"),
        ("kpiweight", "params_digest"),
        ("kpiweightversion", "params_digest"),
        ("kpiweightversion", "params_manifest"),
    ]
    assert {type(op).__name__ for op in ops_0014} == {"AddField"}
    ops_0015 = loader.disk_migrations[M0015].operations
    assert [type(op).__name__ for op in ops_0015] == ["AlterModelOptions"]
    assert ops_0015[0].name == "kpiweightversion"


def test_the_migration_state_matches_the_model_options():
    # performance 0020 only re-words two descriptions (Boss -> HR) after 0015; state follows
    # the model
    state = MigrationLoader(connection).project_state(
        ("performance", "0020_hr_permission_descriptions")
    )
    options = state.models["performance", "kpiweightversion"].options
    assert options["default_permissions"] == ()
    assert options["ordering"] == ["configuration", "version"]
    assert [tuple(p) for p in options["permissions"]] == list(KPIWeightVersion._meta.permissions)
    assert [p[0] for p in options["permissions"]] == [*EXISTING_EIGHT, NEW]


def test_the_state_before_0015_still_has_only_the_eight_permissions():
    state = MigrationLoader(connection).project_state(M0014)
    options = state.models["performance", "kpiweightversion"].options
    assert [p[0] for p in options["permissions"]] == list(EXISTING_EIGHT)


COLUMNS = {
    ("performance_weight_version", "params_digest"): ("character varying", 64),
    ("performance_weight_version", "params_manifest"): ("jsonb", None),
    ("performance_kpi_weight", "metric_params"): ("jsonb", None),
    ("performance_kpi_weight", "params_digest"): ("character varying", 64),
}


def test_the_four_columns_exist_as_not_null_without_a_database_default():
    with connection.cursor() as cursor:
        cursor.execute(
            "select table_name, column_name, data_type, character_maximum_length, is_nullable, "
            "column_default from information_schema.columns where table_schema = 'public' and "
            "table_name in ('performance_weight_version', 'performance_kpi_weight') and "
            "column_name in ('params_digest', 'params_manifest', 'metric_params')"
        )
        rows = {(t, c): (d, n, nullable, default) for t, c, d, n, nullable, default in cursor}
    assert set(rows) == set(COLUMNS)
    for key, (data_type, length) in COLUMNS.items():
        found = rows[key]
        assert (found[0], found[1]) == (data_type, length), key
        assert found[2] == "NO" and found[3] is None, key


def test_existing_seeded_rows_received_the_empty_defaults():
    assert KPIWeightVersion.objects.exists()
    for version in KPIWeightVersion.objects.all():
        assert version.params_digest == "" and version.params_manifest == {}
        assert not version.weights.exclude(params_digest="").exists()
        assert not version.weights.exclude(metric_params={}).exists()
