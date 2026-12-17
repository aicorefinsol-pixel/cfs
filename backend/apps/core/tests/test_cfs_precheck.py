"""The read-only pre-check command reports facts and never writes."""

from io import StringIO

import pytest
from django.core.management import call_command

from apps.accounts import roles
from apps.audit.models import AuditLog

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("required_guards_enabled")]


def test_precheck_reports_and_changes_nothing(make_user):
    make_user(roles.ADMIN, email="admin@example.com")
    before = AuditLog.objects.count()
    out = StringIO()
    call_command("cfs_precheck", stdout=out)
    text = out.getvalue()
    assert "accounts.0014_boss_mis_roles_and_grants: applied" in text
    assert "incentives.0003_freeze_values_outside_draft: applied" in text  # round 2
    assert "performance.0009_r08_evidence_label: applied" in text
    assert "accounts with admin@example.com: 1" in text
    assert "existing Boss members: 0" in text
    assert "nothing was changed" in text
    assert AuditLog.objects.count() == before
    # Round 3 additions (read-only)
    assert "org.0005_seed_digital_marketing_department: applied" in text
    assert "recurring.0006_view_own_responsibilities_permission: applied" in text
    for name in (
        "tasks.0016_history_append_only",
        "performance.0010_integrity_guards",
        "clients.0003_review_decision_guard",
    ):
        assert f"{name}: applied" in text
    assert "applied but not in this code (hand-made or from another branch): none" in text
    assert "not applied and not one of the new migrations (baseline gap): none" in text
    assert "Boss members: 0" in text and "MIS Executive members: 0" in text
    # the test session's conftest drops audit_log_no_truncate (flush needs TRUNCATE), so that one
    # is legitimately reported here; on a real database the expected answer is "none"
    missing = next(line for line in text.splitlines() if "baseline triggers missing" in line)
    assert missing.split(": ", 1)[1] in ("none", "audit_log_no_truncate")
    assert "rows in leads_lead:" in text and "server: PostgreSQL" in text
    # N3 (27 Oct 2026): the new constraint migrations and their read-only row pre-check
    assert "crm.0003_rejection_reason_constraint: applied" in text
    assert "crm 0003: rejected transactions without a note: 0" in text
    assert "clients 0004: rejected portfolio reviews without remarks: 0" in text
    # User Management departments (27 Oct 2026): seeded codes present, counts only
    assert "missing department codes: none" in text
    assert "INS: present; employees 0 (active 0)" in text
    assert "active logins without an employee record (no department): 1" in text
    # 0008 and 0014 are applied in the test database, so their pre-checks are skipped
    assert "performance 0008 seed pre-check" not in text


def test_the_seed_and_grant_prechecks_run_while_pending(make_user, monkeypatch):
    """Simulate a database where performance 0008 and accounts 0014 are still pending: the
    collision and grant-drift sections appear and still write nothing."""
    from django.db.migrations.recorder import MigrationRecorder

    from apps.accounts.models import User

    real = MigrationRecorder.Migration.objects.all
    pending = {
        ("performance", "0008_policy_plans_seed"),
        ("accounts", "0014_boss_mis_roles_and_grants"),
    }

    class _Rows(list):
        pass

    def fake_all():
        return _Rows(m for m in real() if (m.app, m.name) not in pending)

    monkeypatch.setattr(MigrationRecorder.Migration.objects, "all", fake_all)
    users = User.objects.count()
    out = StringIO()
    call_command("cfs_precheck", stdout=out)
    text = out.getvalue()
    assert "performance.0008_policy_plans_seed: pending" in text
    # the test database holds the seed, so every seeded code is reported as a collision
    assert "colliding KPI codes: DM_BUSINESS_CONTRIBUTION" in text
    assert "colliding plan versions: DM_KRA v1" in text
    assert "departments missing: none" in text
    assert "(no line above = no grant would be removed by accounts 0014)" in text
    assert User.objects.count() == users and "nothing was changed" in text


NEWER_MIGRATIONS = (
    "verification.0001_initial",
    "accounts.0016_mis_department_bound_verification",
    "accounts.0017_admin_verification_rules",
    "accounts.0018_admin_kyc_by_operations_only",
    "accounts.0019_portfolio_recommend_authority",
    "accounts.0020_admin_only_portfolio_review",
    "org.0006_employee_date_of_leaving",
    "leads.0006_lead_call_correction",
    "clients.0005_client_field_presence",
    "clients.0006_portfolio_review_workflow",
    "clients.0007_admin_only_portfolio_review",
    "crm.0005_rm_schedule",
    "performance.0011_target_override_and_acknowledgements",
    "performance.0012_target_override_approval",
    "performance.0013_target_override_guard_hardening",
    "verification.0002_redemption_category",
    "redemptions.0001_initial",
    "redemptions.0002_integrity_triggers",
    "redemptions.0003_execution_integrity",
    "redemptions.0004_portfolio_update_obligation",
    "notifications.0007_portfolio_update_kind",
    "notifications.0008_redemption_kind",
    # Portfolio redesign phase 1 (Nov 2026)
    "portfolio_changes.0001_initial",
    "portfolio_changes.0002_integrity_triggers",
    "verification.0003_portfolio_category",
    "accounts.0021_manage_products_permission",
    # Portfolio holdings baseline, Phase 2A (Nov 2026)
    "portfolio_holdings.0001_initial",
    "portfolio_holdings.0002_integrity_triggers",
    "accounts.0022_portfolio_holdings_permissions",
    # Portfolio Phase 1 + 2A completion batch (Nov 2026)
    "portfolio_changes.0003_product_admin_only_guard",
    "portfolio_changes.0004_product_category_active_guard",
    "portfolio_holdings.0003_baseline_without_pilot_requirement",
    "portfolio_holdings.0004_snapshot_digest_versioning",
    "portfolio_holdings.0005_authorship_independence_mandate_ownership",
    # Portfolio Package 2 (Nov 2026)
    "portfolio_holdings.0006_positions_ledger",
    "portfolio_holdings.0007_sip_mandate_master",
    "portfolio_holdings.0008_verified_zero_and_atomic_posting",
    # Portfolio Package 3 (Nov 2026)
    "portfolio_holdings.0009_execution_ledger_entries",
    "portfolio_changes.0005_product_change_models",
    "portfolio_changes.0006_product_change_guards",
    "portfolio_holdings.0010_loan_sanctioned_value_kind",
    "portfolio_changes.0007_sip_and_sanction_posting",
    "portfolio_changes.0008_redemption_and_sip_stop_actions",
    "portfolio_changes.0009_rebaseline_safeguard",
    "portfolio_changes.0010_cancellation_retry_and_positive_amounts",
    "portfolio_changes.0011_task_escalation_no_eligible_executor",
    "portfolio_review_kra.0001_quarterly_review_completion",
    "portfolio_review_kra.0002_result_percentage_integrity",
    "portfolio_review_kra.0003_evidence_resolution",
)


def test_precheck_knows_the_migrations_added_since_the_18_oct_release(make_user, settings):
    """2 Nov 2026 refresh: the newer migrations are listed with their batch, the new apps are in
    the history comparison, the newer guards exist, and the release-readiness facts are printed."""
    settings.ACTION_CENTER_ENABLED = False
    settings.REDEMPTIONS_ENABLED = False
    make_user(roles.ADMIN, email="admin@example.com")
    out = StringIO()
    call_command("cfs_precheck", stdout=out)
    text = out.getvalue()
    for name in NEWER_MIGRATIONS:
        assert f"{name}: applied" in text, name
    assert "P2: verification.0001_initial: applied" in text
    assert "Release B: clients.0007_admin_only_portfolio_review: applied" in text
    # verification and action_center are compared with the code like every other project app
    assert "applied but not in this code (hand-made or from another branch): none" in text
    assert "not applied and not one of the new migrations (baseline gap): none" in text
    assert "triggers of applied newer migrations missing: none" in text
    assert "== Release readiness" in text
    assert "ACTION_CENTER_ENABLED: False" in text
    assert "REDEMPTIONS_ENABLED: False" in text
    assert "KYC_GATE_STAGES: ['TRANSACTION_SUBMIT', 'TRANSACTION_VERIFY']" in text
    assert "IAP_R12_COUNTING: EXCLUDE_REJECTED" in text
    assert "verification rules: SIP=DEPARTMENT, LUMPSUM=DEPARTMENT, NONE=DEPARTMENT" in text
    assert "eligible verifiers now: SIP=0" in text  # an empty test database has no employees
    assert "rows in crm_business_transaction:" in text
    assert "performance 0013 data check" not in text  # 0013 is applied here
    assert "nothing was changed" in text


def _precheck_text(make_user):
    make_user(roles.ADMIN, email="admin@example.com")
    out = StringIO()
    call_command("cfs_precheck", stdout=out)
    return out.getvalue()


def test_the_precheck_reports_both_portfolio_flags_off_and_no_warning(make_user, settings):
    settings.PORTFOLIO_BASELINE_ENABLED = False
    settings.PORTFOLIO_CHANGES_ENABLED = False
    text = _precheck_text(make_user)
    assert "PORTFOLIO_BASELINE_ENABLED: False" in text
    assert "PORTFOLIO_CHANGES_ENABLED: False" in text
    assert "PORTFOLIO switching enabled (both flags): False" in text
    assert "unsupported Portfolio configuration" not in text


def test_the_precheck_warns_when_changes_is_on_without_the_baseline(make_user, settings):
    settings.PORTFOLIO_BASELINE_ENABLED = False
    settings.PORTFOLIO_CHANGES_ENABLED = True
    text = _precheck_text(make_user)
    assert "PORTFOLIO_CHANGES_ENABLED: True" in text
    assert "PORTFOLIO switching enabled (both flags): False" in text
    assert "WARNING - unsupported Portfolio configuration" in text
    assert "nothing was changed" in text


def test_the_precheck_reports_switching_enabled_only_with_both_flags(make_user, settings):
    settings.PORTFOLIO_BASELINE_ENABLED = True
    settings.PORTFOLIO_CHANGES_ENABLED = True
    text = _precheck_text(make_user)
    assert "PORTFOLIO switching enabled (both flags): True" in text
    assert "unsupported Portfolio configuration" not in text


def test_the_precheck_never_lists_or_counts_the_portfolio_verifiers(make_user):
    text = _precheck_text(make_user)
    # the category's mode is configuration and may be listed ...
    assert "PORTFOLIO=DEPARTMENT" in next(
        line for line in text.splitlines() if "verification rules:" in line
    )
    # ... but its staff are neither counted nor listed (audited separately, with authorization)
    eligible = next(line for line in text.splitlines() if "eligible verifiers now:" in line)
    assert "PORTFOLIO" not in eligible
    assert "REDEMPTION=" in eligible  # the existing categories keep their counts


def test_the_performance_0013_data_check_runs_while_that_migration_is_pending(monkeypatch):
    from django.db.migrations.recorder import MigrationRecorder

    real = MigrationRecorder.Migration.objects.all
    pending = {("performance", "0013_target_override_guard_hardening")}
    monkeypatch.setattr(
        MigrationRecorder.Migration.objects,
        "all",
        lambda: list(m for m in real() if (m.app, m.name) not in pending),
    )
    out = StringIO()
    call_command("cfs_precheck", stdout=out)
    text = out.getvalue()
    assert "performance.0013_target_override_guard_hardening: pending" in text
    assert (
        "performance 0013 data check (must be empty before migrating): "
        "no override breaks the governance rules"
    ) in text
    assert "nothing was changed" in text


# --- Redemption package 9: notifications 0008 is a registered release migration ------------

BASELINE_GAP = "not applied and not one of the new migrations (baseline gap): "
UNKNOWN = "applied but not in this code (hand-made or from another branch): "


def _history(monkeypatch, *, hide=(), add=()):
    """Run the pre-check against a recorded migration history with `hide` removed (pending) and
    `add` appended (applied but unknown to the code)."""
    from django.db.migrations.recorder import MigrationRecorder

    real = MigrationRecorder.Migration.objects.all

    def fake_all():
        rows = [m for m in real() if (m.app, m.name) not in set(hide)]
        rows.extend(MigrationRecorder.Migration(app=app, name=name) for app, name in add)
        return rows

    monkeypatch.setattr(MigrationRecorder.Migration.objects, "all", fake_all)
    out = StringIO()
    call_command("cfs_precheck", stdout=out)
    return out.getvalue()


def _line(text, prefix):
    return next(line for line in text.splitlines() if prefix in line)


def test_migration_0008_is_a_registered_release_migration():
    from apps.core.management.commands import cfs_precheck as command

    key = ("notifications", "0008_redemption_kind")
    assert key in command.NEW_MIGRATIONS
    assert command.ROUND_OF[key] == "Redemption phase 5"
    older = ("notifications", "0007_portfolio_update_kind")
    assert command.NEW_MIGRATIONS.index(older) < command.NEW_MIGRATIONS.index(key)  # release order
    redemption = [k for k in command.NEW_MIGRATIONS if k[0] in ("redemptions",)]
    assert all(command.ROUND_OF[k].startswith("Redemption") for k in redemption)


def test_an_applied_0008_is_listed_with_its_label(make_user):
    make_user(roles.ADMIN, email="admin@example.com")
    out = StringIO()
    call_command("cfs_precheck", stdout=out)
    assert "Redemption phase 5: notifications.0008_redemption_kind: applied" in out.getvalue()


def test_a_pending_0008_is_expected_and_not_a_baseline_gap(monkeypatch):
    text = _history(monkeypatch, hide=[("notifications", "0008_redemption_kind")])
    assert "Redemption phase 5: notifications.0008_redemption_kind: pending" in text
    assert _line(text, BASELINE_GAP).endswith(": none")  # a pending release migration is no gap
    assert _line(text, UNKNOWN).endswith(": none")


def test_a_pending_migration_that_is_not_registered_is_still_a_baseline_gap(monkeypatch):
    """The gap detection is as strict as before: an older migration that is not applied (and is
    not one of the registered release migrations) is reported."""
    text = _history(
        monkeypatch,
        hide=[("notifications", "0001_initial"), ("notifications", "0008_redemption_kind")],
    )
    gap = _line(text, BASELINE_GAP)
    assert "notifications.0001_initial" in gap
    assert "0008_redemption_kind" not in gap  # only the unregistered one is a gap


def test_an_applied_migration_unknown_to_the_code_is_still_reported(monkeypatch):
    text = _history(monkeypatch, add=[("notifications", "0099_handmade")])
    assert "notifications.0099_handmade" in _line(text, UNKNOWN)
    assert _line(text, BASELINE_GAP).endswith(": none")


def test_the_trigger_registration_checks_still_detect_a_missing_guard(monkeypatch):
    """With every migration applied, a dropped redemption guard is reported as missing; with all
    guards present the line says none (the existing check, unchanged)."""
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("DROP TRIGGER redemptions_request_guard ON redemptions_request")
    out = StringIO()
    call_command("cfs_precheck", stdout=out)
    line = _line(out.getvalue(), "triggers of applied newer migrations missing: ")
    assert "redemptions_request_guard" in line and not line.endswith(": none")
