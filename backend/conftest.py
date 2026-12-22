import pytest
from django.contrib.auth.models import Group
from rest_framework.test import APIClient

from apps.accounts import roles
from apps.accounts.tests.factories import DEFAULT_PASSWORD, UserFactory
from apps.accounts.tests.legacy_boss import grant_legacy_boss_permissions


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def make_user(db):
    def _make(*role_names, **kwargs):
        user = UserFactory(**kwargs)
        if role_names:
            if roles.BOSS in role_names:
                grant_legacy_boss_permissions()
            user.groups.set(Group.objects.filter(name__in=role_names))
        return user

    return _make


@pytest.fixture
def admin_user(make_user):
    return make_user(roles.ADMIN, email="admin@example.com")


@pytest.fixture
def client_for():
    def _client(user):
        client = APIClient()
        client.force_login(user)
        return client

    return _client


@pytest.fixture
def admin_client(client_for, admin_user):
    return client_for(admin_user)


@pytest.fixture
def password():
    return DEFAULT_PASSWORD


# TRUNCATE guards added by the coordinated implementation (append-only / decided-once tables).
# transaction=True tests flush with TRUNCATE, so these are DISABLED for the session exactly like
# the closure-request guard, and re-enabled afterwards. UPDATE/DELETE protection stays active.
NEW_TRUNCATE_GUARDS = [
    ("performance_target_override", "performance_target_override_no_truncate"),  # perf 0013
    # Package 4 (prkra 0001): the quarterly Portfolio Review Completion snapshot / result tables.
    ("prkra_snapshot", "prkra_snapshot_no_truncate"),
    ("prkra_snapshot_client", "prkra_snapshot_client_no_truncate"),
    ("prkra_result", "prkra_result_no_truncate"),
    ("prkra_resolution", "prkra_resolution_no_truncate"),
    # Release A (perf 0018): target-override end requests.
    (
        "performance_target_override_end_request",
        "performance_target_override_end_request_no_truncate",
    ),
    # Daily Progress (performance 0019): the append-only day-close snapshots.
    (
        "performance_daily_progress_record",
        "performance_daily_progress_record_no_truncate",
    ),
    # Leave Management phase 1 (leave 0003): policy, leave year and snapshot tables.
    ("leave_policy_version", "leave_policy_version_no_truncate"),
    ("leave_year_config", "leave_year_config_no_truncate"),
    ("leave_calendar_snapshot", "leave_calendar_snapshot_no_truncate"),
    ("leave_working_day_snapshot", "leave_working_day_snapshot_no_truncate"),
    # Leave Management phase 2 (leave 0005): employee entitlements.
    ("leave_entitlement", "leave_entitlement_no_truncate"),
    # Leave Management phase 3 (leave 0006): the append-only balance ledger.
    ("leave_ledger_entry", "leave_ledger_entry_no_truncate"),
    # Leave Management phase 4 (leave 0007): leave requests and escalations.
    ("leave_request", "leave_request_no_truncate"),
    ("leave_request_day", "leave_request_day_no_truncate"),
    ("leave_request_event", "leave_request_event_no_truncate"),
    ("leave_escalation", "leave_escalation_no_truncate"),
    # Package 0 (perf 0016): KRA plan configuration tables.
    ("performance_weight_version", "performance_weight_version_no_truncate"),
    ("performance_kpi_weight", "performance_kpi_weight_no_truncate"),
    ("performance_kpi_component", "performance_kpi_component_no_truncate"),
    ("performance_deduction_rule", "performance_deduction_rule_no_truncate"),
    # Release B (clients 0006): the portfolio proposal workflow tables.
    ("clients_portfolio_review_revision", "clients_portfolio_review_revision_no_truncate"),
    ("clients_portfolio_proposal_line", "clients_portfolio_proposal_line_no_truncate"),
    ("clients_portfolio_review_decision", "clients_portfolio_review_decision_no_truncate"),
    ("tasks_work_report", "tasks_work_report_no_truncate"),
    ("tasks_completion_review", "tasks_completion_review_no_truncate"),
    ("performance_kpi_actual_entry", "performance_kpi_actual_entry_no_truncate"),
    ("performance_review_note", "performance_review_note_no_truncate"),
    ("clients_conversion", "clients_conversion_no_truncate"),
    ("clients_event", "clients_event_no_truncate"),
    ("clients_portfolio_change", "clients_portfolio_change_no_truncate"),
    ("clients_portfolio_snapshot_value", "clients_portfolio_snapshot_value_no_truncate"),
    ("crm_activity", "crm_activity_no_truncate"),
    ("crm_opportunity_stage_change", "crm_opportunity_stage_change_no_truncate"),
    ("crm_iap_step_change", "crm_iap_step_change_no_truncate"),
    ("crm_iap_session", "crm_iap_session_no_truncate"),
    ("incentives_payment", "incentives_payment_no_truncate"),
    ("crm_iap_session_decision", "crm_iap_session_decision_no_truncate"),  # N5 (27 Oct 2026)
    (
        "crm_opportunity_event",
        "crm_opportunity_event_no_truncate",
    ),  # RM pipeline (Dec 2026, crm 0006)
    ("crm_call_link", "crm_call_link_no_truncate"),  # RM pipeline (Dec 2026, crm 0006)
    ("verification_assignment", "verification_assignment_no_truncate"),  # P2 (27 Oct 2026)
    ("clients_field_presence", "clients_field_presence_no_truncate"),  # R16 (29 Oct 2026)
    # Redemption (2 Nov 2026, redemptions 0002)
    ("redemptions_request", "redemptions_request_no_truncate"),
    ("redemptions_execution", "redemptions_execution_no_truncate"),
    ("redemptions_request_event", "redemptions_request_event_no_truncate"),
    ("redemptions_execution_event", "redemptions_execution_event_no_truncate"),
    # Redemption phase 5, step 1 (3 Nov 2026, redemptions 0004)
    ("redemptions_pu_obligation", "redemptions_pu_obligation_no_truncate"),
    ("redemptions_pu_item", "redemptions_pu_item_no_truncate"),
    ("redemptions_pu_declaration", "redemptions_pu_declaration_no_truncate"),
    ("redemptions_pu_event", "redemptions_pu_event_no_truncate"),
    # Portfolio redesign Phase 1 (Nov 2026, portfolio_changes 0002)
    ("portfolio_changes_product", "portfolio_changes_product_no_truncate"),
    ("portfolio_changes_product_event", "portfolio_changes_product_event_no_truncate"),
    # Portfolio holdings baseline, Phase 2A (Nov 2026, portfolio_holdings 0002)
    ("portfolio_holdings_pilot_client", "portfolio_holdings_pilot_client_no_truncate"),
    ("portfolio_holdings_import_batch", "portfolio_holdings_import_batch_no_truncate"),
    ("portfolio_holdings_snapshot", "portfolio_holdings_snapshot_no_truncate"),
    ("portfolio_holdings_snapshot_line", "portfolio_holdings_snapshot_line_no_truncate"),
    ("portfolio_holdings_snapshot_lot", "portfolio_holdings_snapshot_lot_no_truncate"),
    ("portfolio_holdings_snapshot_mandate", "portfolio_holdings_snapshot_mandate_no_truncate"),
    ("portfolio_holdings_snapshot_evidence", "portfolio_holdings_snapshot_evidence_no_truncate"),
    ("portfolio_holdings_snapshot_event", "portfolio_holdings_snapshot_event_no_truncate"),
    # Portfolio Phase 2A completion batch (Nov 2026, portfolio_holdings 0005)
    ("portfolio_holdings_content_event", "portfolio_holdings_content_event_no_truncate"),
    ("portfolio_holdings_mandate_owner", "portfolio_holdings_mandate_owner_no_truncate"),
    ("portfolio_holdings_legacy_provenance", "portfolio_holdings_legacy_provenance_no_truncate"),
    # Portfolio Package 2 (Nov 2026, portfolio_holdings 0006 / 0007)
    ("portfolio_holdings_position", "portfolio_holdings_position_no_truncate"),
    ("portfolio_holdings_ledger_entry", "portfolio_holdings_ledger_entry_no_truncate"),
    ("portfolio_holdings_posting", "portfolio_holdings_posting_no_truncate"),
    ("portfolio_holdings_sip_mandate", "portfolio_holdings_sip_mandate_no_truncate"),
    ("portfolio_holdings_sip_movement", "portfolio_holdings_sip_movement_no_truncate"),
    # Portfolio Package 3 (Nov 2026, portfolio_changes 0006)
    ("portfolio_changes_line", "portfolio_changes_line_no_truncate"),
    ("portfolio_changes_task", "portfolio_changes_task_no_truncate"),
    ("portfolio_changes_event", "portfolio_changes_event_no_truncate"),
    ("portfolio_changes_exec_review", "portfolio_changes_exec_review_no_truncate"),
    ("portfolio_changes_escalation", "portfolio_changes_escalation_no_truncate"),
    ("portfolio_changes_mandate_task", "portfolio_changes_mandate_task_no_truncate"),
    ("portfolio_changes_cancellation", "portfolio_changes_cancellation_no_truncate"),
    # RM Add Client (clients 0009): the intake record and its database-written proof.
    ("clients_intake", "clients_intake_no_truncate"),
    ("clients_intake_proof", "clients_intake_proof_no_truncate"),
    # CRM deferred-check intake (crm 0006).
    ("crm_transaction_intake", "crm_transaction_intake_no_truncate"),
]


def _is_transactional(request) -> bool:
    """The same decision pytest-django makes: does this test end with a flush (TRUNCATE)?"""
    from pytest_django.fixtures import validate_django_db

    marker = request.node.get_closest_marker("django_db")
    transactional, reset_sequences = validate_django_db(marker)[:2] if marker else (False, False)
    names = request.fixturenames
    return bool(
        transactional
        or reset_sequences
        or "transactional_db" in names
        or "live_server" in names
        or "django_db_reset_sequences" in names
    )


@pytest.fixture(autouse=True)
def _truncate_guards_stay_disabled_for_the_flush(request, django_db_blocker):
    """A test that migrates backwards and forwards again (the migration-path tests) recreates the
    TRUNCATE guards of every table it rebuilt, and a recreated trigger is enabled. The session
    fixture below disabled them once, so the next flush would fail ("... rows are append-only")
    and every later transactional test would error at teardown. Before such a test's flush,
    disable again exactly the TRUNCATE guards the session fixture manages; UPDATE and DELETE
    protection is untouched, and the session fixture still restores the guards at the end."""
    if not _is_transactional(request):
        yield
        return
    # Requesting pytest-django's helper first makes its flush finalizer run after this teardown.
    request.getfixturevalue("_django_db_helper")
    yield
    from django.db import connections

    names = [trigger for _table, trigger in NEW_TRUNCATE_GUARDS]
    names.append("leads_closure_request_no_truncate")
    connection = connections["default"]
    # Only ever the disposable test database pytest-django created, never a configured database.
    # During the session Django has already switched NAME to the test database's name: TEST NAME
    # when configured (test_local), else "test_" + the configured name; xdist may add a suffix.
    name = connection.settings_dict["NAME"]
    assert name.startswith(connection.settings_dict.get("TEST", {}).get("NAME") or "test_"), name
    with django_db_blocker.unblock(), connection.cursor() as cursor:
        # tgtype bits: 32 = TRUNCATE; 4 / 8 / 16 = INSERT / DELETE / UPDATE. Only a trigger that
        # fires on TRUNCATE and on nothing else is touched, so no row guard is ever weakened.
        cursor.execute(
            "SELECT tgrelid::regclass::text, tgname FROM pg_trigger "
            "WHERE NOT tgisinternal AND tgenabled <> 'D' AND tgname = ANY(%s) "
            "AND (tgtype & 32) <> 0 AND (tgtype & 28) = 0",
            [[*names, "audit_log_no_truncate"]],
        )
        for table, trigger in cursor.fetchall():
            if trigger == "audit_log_no_truncate":
                # the session fixture drops (not disables) this one and recreates it at the end
                cursor.execute("DROP TRIGGER audit_log_no_truncate ON audit_log;")
            else:
                cursor.execute(f"ALTER TABLE {table} DISABLE TRIGGER {trigger};")


@pytest.fixture(autouse=True)
def _clear_cache_between_tests():
    """Login throttling (G-4) counts attempts in the cache; each test starts with a clean count."""
    from django.core.cache import cache

    cache.clear()
    yield


@pytest.fixture(scope="session", autouse=True)
def allow_audit_log_truncate_during_tests(
    django_db_setup,
    django_db_blocker,
):
    """
    Temporarily disables only the PostgreSQL TRUNCATE trigger on
    audit_log during the pytest session.

    This is required because transaction=True tests use Django's
    database flush during teardown.

    UPDATE and DELETE protection remains active.
    The TRUNCATE trigger is recreated after the test session.
    """
    existing_guards = []
    from django.db import connections

    with django_db_blocker.unblock():
        connection = connections["default"]

        with connection.cursor() as cursor:
            cursor.execute(
                """
                DROP TRIGGER IF EXISTS audit_log_no_truncate
                ON audit_log;
                """
            )
            # Same reason for the closure-request TRUNCATE guard. It is only DISABLED (not dropped)
            # so that test_closure_truncate.py can re-enable it inside a rolled-back transaction.
            cursor.execute(
                "ALTER TABLE leads_closure_request "
                "DISABLE TRIGGER leads_closure_request_no_truncate;"
            )
            for table, trigger in NEW_TRUNCATE_GUARDS:
                cursor.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM pg_trigger
                        WHERE tgrelid = to_regclass(%s)
                          AND tgname = %s
                          AND NOT tgisinternal
                    );
                    """,
                    [table, trigger],
                )
                if cursor.fetchone()[0]:
                    cursor.execute(f"ALTER TABLE {table} DISABLE TRIGGER {trigger};")
                    existing_guards.append((table, trigger))

    yield

    with django_db_blocker.unblock():
        connection = connections["default"]

        with connection.cursor() as cursor:
            cursor.execute(
                """
                CREATE TRIGGER audit_log_no_truncate
                BEFORE TRUNCATE ON audit_log
                FOR EACH STATEMENT
                EXECUTE FUNCTION audit_log_block_modification();
                """
            )
            cursor.execute(
                "ALTER TABLE leads_closure_request "
                "ENABLE TRIGGER leads_closure_request_no_truncate;"
            )

            # Restore every trigger that was disabled during test setup.
            for table, trigger in existing_guards:
                cursor.execute(f"ALTER TABLE {table} ENABLE TRIGGER {trigger};")


# Modules that test the Organization Name rule itself keep the strict behaviour.
_ORG_RULE_MODULES = ("test_organization_and_rm_filter", "test_org_name_all_routes_dec21")


@pytest.fixture(autouse=True)
def _default_organization_name_for_service_calls(request, monkeypatch):
    """Dec 2026: leads.services.create_lead refuses a lead without an Organization Name. Older
    tests build leads through the service only to test other rules (KPI, SLA, closures), so a call
    that does not mention the field gets a stand-in here. Production code is not affected, and the
    modules that test the rule itself are left strict."""
    if request.module.__name__.endswith(_ORG_RULE_MODULES):
        yield
        return
    from apps.leads import services

    real = services.create_lead

    def create_lead(*, actor, data, override_reason=None):
        if not (data.get("organization_name") or "").strip():
            data = {**data, "organization_name": "Test Organization"}
        return real(actor=actor, data=data, override_reason=override_reason)

    monkeypatch.setattr(services, "create_lead", create_lead)
    yield
