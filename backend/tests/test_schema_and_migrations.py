import pytest
from django.core.management import call_command


@pytest.mark.django_db
def test_s1_openapi_schema_validates_without_warnings(tmp_path):
    call_command("spectacular", "--validate", "--fail-on-warn", "--file", str(tmp_path / "s.yml"))
    text = (tmp_path / "s.yml").read_text()
    for path in ("/api/v1/auth/login/", "/api/v1/users/", "/api/v1/audit-log/"):
        assert path in text


@pytest.mark.django_db
def test_m1_no_missing_migrations():
    call_command("makemigrations", "--check", "--dry-run", verbosity=0)


# --- Package 0, Release A and Release B: migration inventory and schema objects ---

EXPECTED_NEW_MIGRATIONS = {
    "performance": [
        "0014_plan_params_digest_columns",
        "0015_record_kpi_business_decision_permission",
        "0016_plan_config_trigger_guards",
        "0017_target_override_end_requests",
        "0018_target_override_end_request_guards",
    ],
    "clients": ["0008_one_terminal_decision_per_review"],
}
# Migrations added after that release train (not part of the precheck inventory above).
LATER_MIGRATIONS = {
    "performance": [
        "0019_daily_progress",  # Daily Progress (Nov 2026)
        "0020_hr_permission_descriptions",  # Role governance (HR permission wording)
        "0020_weight_three_decimals",  # exact 0.125 weights (HR master scorecard, Dec 2026)
        # CFS ONE: Insurance child targets (Dec 2026)
        "0021_component_targets_and_component_triggers",
        "0022_repair_daily_progress_schema",  # RM lifecycle (Dec 2026)
        "0023_merge_hr_and_weight_branches",
        "0024_alter_kpiweightversion_options",
        "0025_restore_hr_permission_labels",  # restores the 0020 wording that 0024 reverted
    ],
    "clients": [
        "0009_client_intake",
        "0010_alter_client_options",  # RM Add Client
        "0011_portfolio_review_summary",  # RM Portfolio Review Summary (Dec 2026)
    ],
}


def _disk_migrations():
    from django.db.migrations.loader import MigrationLoader

    loader = MigrationLoader(None, load=False)
    loader.load_disk()
    return loader.disk_migrations


def test_m2_the_package_0_release_a_and_release_b_migrations_are_the_expected_ones():
    """The complete inventory from performance 0014 and clients 0008 on: exactly these, in this
    order. A newer migration that nobody registered in cfs_precheck fails here."""
    disk = _disk_migrations()
    first = {"performance": "0014", "clients": "0008"}
    for app, names in EXPECTED_NEW_MIGRATIONS.items():
        found = sorted(n for a, n in disk if a == app and n[:4] >= first[app])
        assert found == names + LATER_MIGRATIONS.get(app, []), (app, found)


def test_m3_the_new_migrations_chain_onto_each_other_and_are_registered_in_the_precheck():
    from apps.core.management.commands import cfs_precheck

    disk = _disk_migrations()
    chain = [("performance", n) for n in EXPECTED_NEW_MIGRATIONS["performance"]]
    assert ("performance", "0013_target_override_guard_hardening") in disk[chain[0]].dependencies
    for before, after in zip(chain, chain[1:], strict=False):
        assert before in disk[after].dependencies, (before, after)
    assert ("clients", "0007_admin_only_portfolio_review") in disk[
        ("clients", EXPECTED_NEW_MIGRATIONS["clients"][0])
    ].dependencies
    for app, names in EXPECTED_NEW_MIGRATIONS.items():
        for name in names:
            assert (app, name) in cfs_precheck.NEW_MIGRATIONS
            assert (app, name) in cfs_precheck.REQUIRED_MIGRATIONS


@pytest.mark.django_db
def test_s2_release_a_and_b_tables_pass_the_schema_audit_and_the_index_exists():
    from django.db import connection

    from apps.clients.models import PortfolioReviewDecision
    from apps.core.schema_check import audit
    from apps.performance.models import EmployeeTargetOverride, TargetOverrideEndRequest

    models = [TargetOverrideEndRequest, EmployeeTargetOverride, PortfolioReviewDecision]
    assert [r.problems for r in audit(models, connection) if not r.ok] == []
    assert connection.introspection.table_names() and {
        "performance_target_override_end_request",
        "clients_portfolio_review_decision",
    } <= set(connection.introspection.table_names())
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT indexdef FROM pg_indexes WHERE indexname = %s",
            ["clients_decision_one_terminal_per_review"],
        )
        (definition,) = cursor.fetchone()
    assert "UNIQUE" in definition and "(review_id)" in definition
    assert "'APPROVE'" in definition and "'REJECT'" in definition and "RETURN" not in definition


def test_m4_the_leave_migrations_are_the_expected_chain_and_registered_in_the_precheck():
    from apps.core.management.commands import cfs_precheck

    disk = _disk_migrations()
    names = [
        "0001_initial",
        "0002_seed_leave_types",
        "0003_integrity_guards",
        "0004_lwp_carry_forward_guard",
        "0005_employee_entitlements",
        "0006_leave_ledger",
        "0007_leave_requests",
    ]
    assert sorted(n for a, n in disk if a == "leave") == names
    chain = [("leave", n) for n in names]
    for before, after in zip(chain, chain[1:], strict=False):
        assert before in disk[after].dependencies, (before, after)
    # all seven: the LWP guard (0004), entitlements (0005), ledger (0006), requests (0007)
    for key in chain:
        assert key in cfs_precheck.NEW_MIGRATIONS and key in cfs_precheck.REQUIRED_MIGRATIONS
    # the notification link of leave 0007 comes right after it and is required too
    link = ("notifications", "0009_leave_requests")
    assert ("leave", "0007_leave_requests") in disk[link].dependencies
    assert link in cfs_precheck.NEW_MIGRATIONS and link in cfs_precheck.REQUIRED_MIGRATIONS


def test_m5_the_portfolio_phase_1_migrations_are_exactly_these_and_chain_correctly():
    """Portfolio redesign phase 1 (Nov 2026): exactly four migrations - the two of the new app, the
    PORTFOLIO verification category and the manage_products grant - and nothing else of the
    notification app (its kinds wait for the first emitter)."""
    from apps.core.management.commands import cfs_precheck

    disk = _disk_migrations()
    # The app now has four migrations: 0003 (D-16, Product Master Admin-only database guard) and
    # 0004
    # (D-09, an active category on INSERT) are forward migrations after the first two. Both are in
    # the frozen graph and registered in cfs_precheck (REQUIRED, labelled "Portfolio phase 1").
    assert sorted(n for a, n in disk if a == "portfolio_changes") == [
        "0001_initial",
        "0002_integrity_triggers",
        "0003_product_admin_only_guard",
        "0004_product_category_active_guard",
        "0005_product_change_models",  # Package 3
        "0006_product_change_guards",
        "0007_sip_and_sanction_posting",
        "0008_redemption_and_sip_stop_actions",
        "0009_rebaseline_safeguard",
        "0010_cancellation_retry_and_positive_amounts",
        "0011_task_escalation_no_eligible_executor",
    ]
    third = ("portfolio_changes", "0003_product_admin_only_guard")
    fourth = ("portfolio_changes", "0004_product_category_active_guard")
    assert ("portfolio_changes", "0002_integrity_triggers") in disk[third].dependencies
    assert third in disk[fourth].dependencies
    for key in (third, fourth):
        assert key in cfs_precheck.NEW_MIGRATIONS and key in cfs_precheck.REQUIRED_MIGRATIONS
        assert cfs_precheck.ROUND_OF[key] == "Portfolio phase 1"
    assert sorted(n for a, n in disk if a == "verification")[-1] == "0003_portfolio_category"
    assert "0021_manage_products_permission" in sorted(n for a, n in disk if a == "accounts")
    notifications = sorted(n for a, n in disk if a == "notifications")
    assert notifications[-1] == "0013_restore_insurance_work_kinds"
    first, second = (
        ("portfolio_changes", "0001_initial"),
        (
            "portfolio_changes",
            "0002_integrity_triggers",
        ),
    )
    category = ("verification", "0003_portfolio_category")
    grant = ("accounts", "0021_manage_products_permission")
    assert first in disk[second].dependencies
    assert ("verification", "0002_redemption_category") in disk[category].dependencies
    assert ("accounts", "0020_admin_only_portfolio_review") in disk[grant].dependencies
    assert first in disk[grant].dependencies  # the permission row needs the model's content type
    # ProductCategory is created by crm 0001 and never altered afterwards: 0001 is enough
    assert ("crm", "0001_initial") in disk[first].dependencies
    for key in (first, second, category, grant):
        assert key in cfs_precheck.NEW_MIGRATIONS
        assert key in cfs_precheck.REQUIRED_MIGRATIONS  # NOT READY without it, flags OFF or not
        assert cfs_precheck.ROUND_OF[key] == "Portfolio phase 1"
    assert "portfolio_changes" in cfs_precheck.PROJECT_APPS


def test_m6_the_portfolio_holdings_phase_2a_migrations_are_exactly_these_and_chain_correctly():
    """Portfolio holdings baseline, Phase 2A (Nov 2026): exactly three migrations - the two of the
    new app (tables, then the integrity triggers) and the accounts grant of the two Admin
    permissions - and nothing else: no holdings, ledger, SIP, escalation or notification
    migration yet."""
    from apps.core.management.commands import cfs_precheck

    disk = _disk_migrations()
    assert sorted(n for a, n in disk if a == "portfolio_holdings") == [
        "0001_initial",
        "0002_integrity_triggers",
        "0003_baseline_without_pilot_requirement",
        "0004_snapshot_digest_versioning",
        "0005_authorship_independence_mandate_ownership",
        "0006_positions_ledger",
        "0007_sip_mandate_master",
        "0008_verified_zero_and_atomic_posting",
        "0009_execution_ledger_entries",
        "0010_loan_sanctioned_value_kind",
    ]
    chain = [
        "0001_initial",
        "0002_integrity_triggers",
        "0003_baseline_without_pilot_requirement",
        "0004_snapshot_digest_versioning",
        "0005_authorship_independence_mandate_ownership",
        "0006_positions_ledger",
        "0007_sip_mandate_master",
        "0008_verified_zero_and_atomic_posting",
        "0009_execution_ledger_entries",
        "0010_loan_sanctioned_value_kind",
    ]
    for before, after in zip(chain, chain[1:], strict=False):  # one linear chain, no branches
        assert ("portfolio_holdings", before) in disk[("portfolio_holdings", after)].dependencies
    for name in chain[2:]:
        key = ("portfolio_holdings", name)
        assert key in cfs_precheck.NEW_MIGRATIONS and key in cfs_precheck.REQUIRED_MIGRATIONS
        assert cfs_precheck.ROUND_OF[key] == (
            "Portfolio holdings 2A"
            if name < "0006"
            else "Portfolio package 2"
            if name < "0009"
            else "Portfolio package 3"
        )
    assert sorted(n for a, n in disk if a == "accounts")[-1] == "0032_merge_20261215_0851"
    notifications = sorted(n for a, n in disk if a == "notifications")
    assert notifications[-1] == "0013_restore_insurance_work_kinds"
    first = ("portfolio_holdings", "0001_initial")
    second = ("portfolio_holdings", "0002_integrity_triggers")
    grant = ("accounts", "0022_portfolio_holdings_permissions")
    assert ("clients", "0008_one_terminal_decision_per_review") in disk[first].dependencies
    assert ("portfolio_changes", "0002_integrity_triggers") in disk[first].dependencies
    assert first in disk[second].dependencies
    assert ("org", "0006_employee_date_of_leaving") in disk[second].dependencies
    assert ("accounts", "0021_manage_products_permission") in disk[grant].dependencies
    assert first in disk[grant].dependencies  # the permission rows need the model's content type
    for key in (first, second, grant):
        assert key in cfs_precheck.NEW_MIGRATIONS
        assert key in cfs_precheck.REQUIRED_MIGRATIONS  # NOT READY without it, flags OFF or not
        assert cfs_precheck.ROUND_OF[key] == "Portfolio holdings 2A"
    assert "portfolio_holdings" in cfs_precheck.PROJECT_APPS
