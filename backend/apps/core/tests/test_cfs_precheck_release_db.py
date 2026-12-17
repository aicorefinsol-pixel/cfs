"""cfs_precheck on a migrated PostgreSQL test database: the Package 0 / Release A / Release B
required-protection section. Each gap is created inside the test transaction (PostgreSQL DDL is
transactional, so it is rolled back) and the command must report it and exit with CommandError.
These tests need the database and the migrations; the database-free spec tests are in
test_cfs_precheck_release_spec.py."""

import importlib
from datetime import UTC, date, datetime
from decimal import Decimal
from io import StringIO

import pytest
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.management.commands import cfs_precheck
from apps.leave.models import (
    CalendarSnapshot,
    LeaveEscalation,
    LeaveLedgerEntry,
    LeavePolicyVersion,
    LeaveRequest,
    LeaveRequestDay,
    LeaveType,
    LeaveYearConfig,
)
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("required_guards_enabled")]


def run():
    out = StringIO()
    call_command("cfs_precheck", stdout=out)
    return out.getvalue()


def run_expecting_failure():
    out = StringIO()
    with pytest.raises(CommandError, match="NOT READY") as failed:
        call_command("cfs_precheck", stdout=out)
    return out.getvalue(), str(failed.value)


def sql(statement):
    with connection.cursor() as cursor:
        cursor.execute(statement)


def test_a_fully_migrated_database_is_ready_and_nothing_is_written(make_user):
    make_user(roles.ADMIN, email="admin@example.com")
    before = AuditLog.objects.count()
    text = run()  # no CommandError
    for label, name in (
        ("Package 0", "performance.0014_plan_params_digest_columns"),
        ("Package 0", "performance.0015_record_kpi_business_decision_permission"),
        ("Package 0", "performance.0016_plan_config_trigger_guards"),
        ("Release A", "performance.0017_target_override_end_requests"),
        ("Release A", "performance.0018_target_override_end_request_guards"),
        ("Release B", "clients.0008_one_terminal_decision_per_review"),
    ):
        assert f"{label}: {name}: applied" in text, name
    assert "== Required protections (Package 0, Release A, Release B, Leave Phase 1)" in text
    assert "all required migrations are applied" in text and "NOT READY" not in text
    assert "nothing was changed" in text
    assert AuditLog.objects.count() == before


def test_existing_sections_still_print(make_user):
    make_user(roles.ADMIN, email="admin@example.com")
    text = run()
    assert "triggers of applied newer migrations missing: none" in text
    assert "applied but not in this code (hand-made or from another branch): none" in text
    assert "not applied and not one of the new migrations (baseline gap): none" in text
    assert "== Release readiness" in text and "== Users holding forbidden role pairs" in text
    assert "Boss + Admin" not in text  # the combination is never listed as forbidden


def test_a_missing_release_b_index_makes_the_precheck_fail():
    sql("DROP INDEX clients_decision_one_terminal_per_review")
    text, error = run_expecting_failure()
    assert (
        "NOT READY - INDEX: clients.0008_one_terminal_decision_per_review: index "
        "clients_decision_one_terminal_per_review is missing"
    ) in text
    assert "nothing was changed" in text and "1 required" in error


def test_a_terminal_index_that_covers_every_decision_fails_with_the_definition_problem():
    sql("DROP INDEX clients_decision_one_terminal_per_review")
    sql(
        "CREATE UNIQUE INDEX clients_decision_one_terminal_per_review "
        "ON clients_portfolio_review_decision (review_id, action)"
    )
    text, _ = run_expecting_failure()
    assert "clients_decision_one_terminal_per_review has the wrong definition" in text
    assert "key is not (review_id)" in text and "covers every row" in text


def test_a_missing_release_a_trigger_makes_the_precheck_fail():
    sql("DROP TRIGGER performance_target_override_overlap_guard ON performance_target_override")
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - TRIGGER: performance.0018_target_override_end_request_guards: trigger "
        "performance_target_override_overlap_guard on performance_target_override is "
        "missing"
    ) in text


def test_a_missing_release_a_truncate_guard_makes_the_precheck_fail():
    sql(
        "DROP TRIGGER performance_target_override_end_request_no_truncate "
        "ON performance_target_override_end_request"
    )
    text, _ = run_expecting_failure()
    assert "performance_target_override_end_request_no_truncate" in text and "NOT READY" in text


def test_a_missing_package_0_guard_makes_the_precheck_fail():
    sql("DROP TRIGGER performance_kpi_weight_plan_guard ON performance_kpi_weight")
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - TRIGGER: performance.0016_plan_config_trigger_guards: trigger "
        "performance_kpi_weight_plan_guard on performance_kpi_weight is missing"
    ) in text


def test_a_disabled_row_guard_makes_the_precheck_fail():
    sql("ALTER TABLE performance_weight_version DISABLE TRIGGER performance_weight_version_guard")
    text, _ = run_expecting_failure()
    assert "TRIGGER-DISABLED" in text and "performance_weight_version_guard" in text


def test_a_missing_migration_record_is_reported_even_though_the_objects_exist(monkeypatch):
    real = MigrationRecorder.Migration.objects.all
    hidden = {("clients", "0008_one_terminal_decision_per_review")}
    monkeypatch.setattr(
        MigrationRecorder.Migration.objects,
        "all",
        lambda: [m for m in real() if (m.app, m.name) not in hidden],
    )
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - MIGRATION: clients.0008_one_terminal_decision_per_review is not applied"
    ) in text
    assert "Release B: clients.0008_one_terminal_decision_per_review: pending" in text


def test_a_dropped_column_of_an_applied_migration_is_reported():
    sql("ALTER TABLE performance_target_override DROP COLUMN bound_target_basis CASCADE")
    text, _ = run_expecting_failure()
    assert (
        "performance.0017_target_override_end_requests: column "
        "performance_target_override.bound_target_basis is missing"
    ) in text


# --- enabled status: every required trigger, TRUNCATE guards included ---


def _required_triggers():
    from apps.core.management.commands import cfs_precheck as precheck

    return [
        (trigger, table)
        for group in precheck.REQUIRED_TRIGGERS.values()
        for trigger, (table, _function, _type) in group.items()
    ]


@pytest.mark.parametrize(
    "trigger,table", _required_triggers(), ids=[t for t, _ in _required_triggers()]
)
def test_each_disabled_required_trigger_makes_the_precheck_fail(trigger, table):
    """Row guards and TRUNCATE guards alike: the state comes from pg_trigger.tgenabled."""
    sql(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}")
    text, error = run_expecting_failure()
    assert "NOT READY - TRIGGER-DISABLED: " in text
    assert f"trigger {trigger} on {table} is DISABLED" in text and "ENABLE it" in text
    assert "1 required" in error


def test_the_pytest_session_state_with_disabled_truncate_guards_is_not_ready():
    """backend/conftest.py disables the *_no_truncate guards for the whole session; without the
    enabling fixture's work the precheck must say so (this test undoes the fixture first)."""
    for trigger, table in _required_triggers():
        if trigger.endswith("_no_truncate"):
            sql(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}")
    text, _ = run_expecting_failure()
    assert text.count("NOT READY - TRIGGER-DISABLED") == sum(
        1 for t, _ in _required_triggers() if t.endswith("_no_truncate")
    )


def test_a_required_trigger_that_is_not_the_one_the_migration_created_fails():
    sql("DROP TRIGGER performance_target_override_overlap_guard ON performance_target_override")
    sql(
        "CREATE TRIGGER performance_target_override_overlap_guard "
        "BEFORE INSERT OR UPDATE OR DELETE "
        "ON performance_target_override FOR EACH ROW "
        "EXECUTE FUNCTION performance_target_override_overlap_guard()"
    )
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - TRIGGER-DEFINITION: performance.0018_target_override_end_request_guards"
        in text
    )
    assert "has trigger type 31 instead of 23" in text


def test_a_database_with_every_required_guard_enabled_is_ready():
    text = run()
    assert "NOT READY" not in text and "all required migrations are applied" in text


# --- Leave Management phase 1 ---


def test_the_leave_migrations_are_listed_and_ready_on_a_migrated_database(make_user):
    make_user(roles.ADMIN, email="admin@example.com")
    text = run()
    for name in ("0001_initial", "0002_seed_leave_types", "0003_integrity_guards"):
        assert f"Leave Phase 1: leave.{name}: applied" in text, name
    assert "Leave Phase 1: leave.0004_lwp_carry_forward_guard: applied" in text
    assert "Leave Phase 2: leave.0005_employee_entitlements: applied" in text
    assert "Leave Phase 3: leave.0006_leave_ledger: applied" in text
    assert "NOT READY" not in text
    assert "applied but not in this code (hand-made or from another branch): none" in text
    assert "not applied and not one of the new migrations (baseline gap): none" in text


def test_a_dropped_leave_constraint_makes_the_precheck_fail():
    sql("ALTER TABLE leave_type DROP CONSTRAINT leave_type_lwp_no_balance_chk")
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - CONSTRAINT: leave.0001_initial: constraint "
        "leave_type_lwp_no_balance_chk on leave_type is missing"
    ) in text


def test_a_dropped_leave_snapshot_index_makes_the_precheck_fail():
    sql("DROP INDEX leave_wdsnap_superseded_once")
    text, _ = run_expecting_failure()
    assert "NOT READY - INDEX: leave.0001_initial: index leave_wdsnap_superseded_once" in text


def test_a_non_partial_leave_snapshot_index_is_reported_as_the_wrong_definition():
    sql("DROP INDEX leave_wdsnap_one_original")
    sql(
        "CREATE UNIQUE INDEX leave_wdsnap_one_original ON leave_working_day_snapshot "
        "(employee_id, period_start, period_end, metric_code)"
    )
    text, _ = run_expecting_failure()
    assert "is not restricted to the rows where supersedes_id IS NULL" in text


def test_a_missing_seeded_leave_type_makes_the_precheck_fail():
    sql("DELETE FROM leave_type WHERE code = 'EL'")
    text, _ = run_expecting_failure()
    assert "NOT READY - SEED: leave.0002_seed_leave_types: leave type EL is not seeded" in text


def test_a_missing_leave_permission_row_makes_the_precheck_fail():
    sql(
        "DELETE FROM auth_permission WHERE codename = 'activate_leave_policy' AND content_type_id "
        "IN (SELECT id FROM django_content_type WHERE app_label = 'leave')"
    )
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - PERMISSION: leave.0001_initial: permission leave.activate_leave_policy" in text
    )


# --- Leave Management phase 2 (leave 0005: employee entitlements) ---
# WRITTEN under the Phase 2 implementation authorisation; they need the migrated database.


def test_a_dropped_entitlement_index_makes_the_precheck_fail():
    sql("DROP INDEX leave_ent_successor_once")
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - INDEX: leave.0005_employee_entitlements: index leave_ent_successor_once"
        in text
    )


def test_a_non_partial_entitlement_draft_index_is_reported_as_the_wrong_definition():
    sql("DROP INDEX leave_ent_one_draft")
    sql(
        "CREATE UNIQUE INDEX leave_ent_one_draft ON leave_entitlement "
        "(employee_id, leave_type_id, year_start)"
    )
    text, _ = run_expecting_failure()
    assert "leave_ent_one_draft has the wrong definition" in text and "covers every row" in text


def test_a_dropped_entitlement_constraint_makes_the_precheck_fail():
    sql("ALTER TABLE leave_entitlement DROP CONSTRAINT leave_ent_days_chk")
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - CONSTRAINT: leave.0005_employee_entitlements: constraint "
        "leave_ent_days_chk on leave_entitlement is missing"
    ) in text


def test_a_missing_entitlement_permission_row_makes_the_precheck_fail():
    sql(
        "DELETE FROM auth_permission WHERE codename = 'verify_employee_entitlement' AND "
        "content_type_id IN (SELECT id FROM django_content_type WHERE app_label = 'leave')"
    )
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - PERMISSION: leave.0005_employee_entitlements: permission "
        "leave.verify_employee_entitlement" in text
    )


def test_a_missing_entitlement_guard_trigger_makes_the_precheck_fail():
    sql("DROP TRIGGER leave_entitlement_guard ON leave_entitlement")
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - TRIGGER: leave.0005_employee_entitlements: trigger "
        "leave_entitlement_guard on leave_entitlement is missing"
    ) in text


# --- Leave Management phase 3 (leave 0006: the ledger) ---
# WRITTEN under the Phase 3 implementation authorisation; they need the migrated database.


def test_a_dropped_ledger_index_makes_the_precheck_fail():
    sql("DROP INDEX leave_led_one_reversal")
    text, _ = run_expecting_failure()
    assert "NOT READY - INDEX: leave.0006_leave_ledger: index leave_led_one_reversal" in text


def test_a_dropped_ledger_constraint_makes_the_precheck_fail():
    sql("ALTER TABLE leave_ledger_entry DROP CONSTRAINT leave_led_days_chk")
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - CONSTRAINT: leave.0006_leave_ledger: constraint leave_led_days_chk "
        "on leave_ledger_entry is missing"
    ) in text


def test_a_missing_ledger_guard_trigger_makes_the_precheck_fail():
    sql("DROP TRIGGER leave_ledger_guard ON leave_ledger_entry")
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - TRIGGER: leave.0006_leave_ledger: trigger leave_ledger_guard on "
        "leave_ledger_entry is missing"
    ) in text


def test_a_missing_ledger_permission_row_makes_the_precheck_fail():
    sql(
        "DELETE FROM auth_permission WHERE codename = 'view_leave_balance' AND content_type_id "
        "IN (SELECT id FROM django_content_type WHERE app_label = 'leave')"
    )
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - PERMISSION: leave.0006_leave_ledger: permission leave.view_leave_balance"
        in text
    )


# --- Leave Management phase 4 (leave 0007 + notifications 0009: leave requests) ---
# They need the migrated PostgreSQL database; the pure checks are in the spec test file.

AWARE = datetime(2027, 6, 1, 12, 0, tzinfo=UTC)


def test_the_phase_4_migrations_the_flag_and_the_facts_print_on_a_ready_database(make_user):
    make_user(roles.ADMIN, email="admin@example.com")
    before = (LeaveRequest.objects.count(), LeaveEscalation.objects.count())
    text = run()  # no CommandError
    assert "Leave Phase 4: leave.0007_leave_requests: applied" in text
    assert "Leave Phase 4: notifications.0009_leave_requests: applied" in text
    assert "LEAVE_REQUESTS_ENABLED: False" in text  # off by default, printed like the others
    assert "open leave escalations: 0" in text
    assert "OPERATIONAL CONDITION: nobody is designated" in text
    assert "expected none until the separately approved grant" in text
    assert "submit_leave_request=0/0" in text and "configure_leave_reminder_settings=0/0" in text
    assert "NOT READY" not in text and "REQUEST-INTEGRITY" not in text
    assert (LeaveRequest.objects.count(), LeaveEscalation.objects.count()) == before


def test_a_dropped_request_constraint_makes_the_precheck_fail():
    sql("ALTER TABLE leave_request_day DROP CONSTRAINT leave_reqday_taken_chk")
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - CONSTRAINT: leave.0007_leave_requests: constraint "
        "leave_reqday_taken_chk on leave_request_day is missing"
    ) in text


def test_a_dropped_one_open_escalation_index_makes_the_precheck_fail():
    sql("DROP INDEX leave_esc_one_open")
    text, _ = run_expecting_failure()
    assert "NOT READY - INDEX: leave.0007_leave_requests: index leave_esc_one_open" in text


@pytest.mark.parametrize(
    "trigger,table",
    [
        ("leave_request_guard", "leave_request"),
        ("leave_request_day_guard", "leave_request_day"),
        ("leave_request_event_append_only", "leave_request_event"),
        ("leave_escalation_no_truncate", "leave_escalation"),
    ],
)
def test_a_missing_or_disabled_request_trigger_makes_the_precheck_fail(trigger, table):
    sql(f"DROP TRIGGER {trigger} ON {table}")
    text, _ = run_expecting_failure()
    assert (
        f"NOT READY - TRIGGER: leave.0007_leave_requests: trigger {trigger} on {table} is missing"
    ) in text


def test_a_disabled_request_guard_makes_the_precheck_fail():
    sql("ALTER TABLE leave_request DISABLE TRIGGER leave_request_guard")
    text, _ = run_expecting_failure()
    assert "TRIGGER-DISABLED" in text and "leave_request_guard" in text


def test_a_missing_request_permission_row_makes_the_precheck_fail():
    sql(
        "DELETE FROM auth_permission WHERE codename = 'resolve_leave_escalations' AND "
        "content_type_id IN (SELECT id FROM django_content_type WHERE app_label = 'leave')"
    )
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - PERMISSION: leave.0007_leave_requests: permission "
        "leave.resolve_leave_escalations is missing"
    ) in text


def test_a_dropped_notification_link_column_makes_the_precheck_fail():
    sql("ALTER TABLE notification DROP COLUMN leave_request_id CASCADE")
    text, _ = run_expecting_failure()
    assert (
        "notifications.0009_leave_requests: column notification.leave_request_id is missing"
    ) in text


# --- real rows: the integrity checks, the escalation authority and the facts ---


class Built:
    pass


@pytest.fixture
def built(make_user):
    """A user, an employee, a DRAFT policy, a calendar snapshot and the leave type: just enough to
    create request rows through the ORM. The request guards stay ON unless a test turns them off."""
    b = Built()
    b.user = make_user(email="pre-submit@example.com")
    b.employee = EmployeeFactory(
        full_name="Pre Check", user=b.user, date_of_joining=date(2019, 1, 1)
    )
    b.cl = LeaveType.objects.get(code="CL")
    b.policy = LeavePolicyVersion.objects.create(
        leave_type=b.cl, version=1, created_by=b.user, editor_ids=[b.user.pk]
    )
    b.snapshot = CalendarSnapshot.objects.create(
        calendar_code="COMPANY",
        period_start=date(2020, 1, 1),
        period_end=date(2099, 12, 31),
        rules={},
        exception_days=[],
        working_dates=[],
        digest="d" * 64,
    )
    return b


def make_request(b, *, status="SUBMITTED", decided=False, key="k1"):
    return LeaveRequest.objects.create(
        employee=b.employee,
        leave_type=b.cl,
        status=status,
        client_key=key,
        first_date=date(2020, 1, 6),
        last_date=date(2020, 1, 6),
        total_days=Decimal("1"),
        charged_days=Decimal("0"),
        notice_class="NORMAL",
        applicant_category="REGULAR",
        notice_policy_version=b.policy,
        notice_policy_digest="d" * 64,
        submitted_by=b.user,
        submitted_at=AWARE,
        decided_by=make_decider() if decided else None,
        decided_at=AWARE if decided else None,
    )


def make_decider():
    from django.contrib.auth import get_user_model

    return get_user_model().objects.get_or_create(email="pre-decider@example.com")[0]


def bucket(day):
    """The April-March leave year that contains the day (TEST value)."""
    start = date(day.year if day.month >= 4 else day.year - 1, 4, 1)
    return start, date(start.year + 1, 3, 31)


def make_day(b, request, *, status="REQUESTED", leave_date=date(2020, 1, 6), charge="0", **extra):
    year_start, year_end = bucket(leave_date)
    return LeaveRequestDay.objects.create(
        request=request,
        employee=b.employee,
        leave_date=leave_date,
        slot="FULL",
        days=Decimal("1"),
        day_kind="WORKING_DAY",
        charge_days=Decimal(charge),
        year_start=year_start,
        year_end=year_end,
        policy_version=b.policy,
        policy_digest="d" * 64,
        calendar_snapshot=b.snapshot,
        status=status,
        **extra,
    )


def switch_off_guards():
    sql("ALTER TABLE leave_request DISABLE TRIGGER leave_request_guard")
    sql("ALTER TABLE leave_request_day DISABLE TRIGGER leave_request_day_guard")


def test_a_clean_request_with_no_gap_keeps_the_database_ready(built):
    request = make_request(built)
    make_day(built, request)
    text = run()
    assert "NOT READY" not in text and "REQUEST-INTEGRITY" not in text


def test_a_charged_approved_day_without_its_reservation_is_reported(built):
    switch_off_guards()
    sql("ALTER TABLE leave_request_day DROP CONSTRAINT leave_reqday_reserved_chk")
    request = make_request(built, status="APPROVED", decided=True, key="a")
    make_day(built, request, status="RESERVED", charge="1")
    text, _ = run_expecting_failure()
    assert "NOT READY - REQUEST-INTEGRITY" in text
    assert "a charged approved day has no ledger reservation: 1 row(s)" in text


def test_a_taken_charged_day_without_its_consumption_is_reported(built):
    switch_off_guards()
    sql("ALTER TABLE leave_request_day DROP CONSTRAINT leave_reqday_taken_chk")
    request = make_request(built, status="COMPLETED", decided=True, key="b")
    make_day(built, request, status="TAKEN", charge="1", taken_at=AWARE)
    text, _ = run_expecting_failure()
    assert "a taken charged day has no ledger consumption: 1 row(s)" in text


def test_a_leave_request_ledger_entry_that_no_approved_day_refers_to_is_reported(built):
    sql("ALTER TABLE leave_ledger_entry DISABLE TRIGGER leave_ledger_guard")
    config = LeaveYearConfig.objects.create(version=1, created_by=built.user)
    LeaveLedgerEntry.objects.create(
        employee=built.employee,
        leave_type=built.cl,
        leave_year=config,
        year_start=date(2020, 4, 1),
        year_end=date(2021, 3, 31),
        entry_type="RESERVE",
        days=Decimal("1"),
        effective_date=date(2020, 5, 4),
        source_type="LEAVE_REQUEST",
        source_id=999,
        idempotency_key="pre:orphan",
        entry_digest="d" * 64,
        created_by=built.user,
    )
    text, _ = run_expecting_failure()
    assert (
        "a leave-request ledger entry is referenced by no day of an approved request: 1 row(s)"
    ) in text


def test_a_reserved_day_whose_ist_day_has_ended_is_reported(built):
    switch_off_guards()
    request = make_request(built, status="APPROVED", decided=True, key="c")
    make_day(built, request, status="RESERVED", leave_date=date(2020, 1, 6))
    text, _ = run_expecting_failure()
    assert "a reserved day has ended (IST) and was not consumed: 1 row(s)" in text


def test_a_day_taken_before_its_ist_day_has_ended_is_reported(built):
    switch_off_guards()
    request = make_request(built, status="COMPLETED", decided=True, key="d")
    make_day(built, request, status="TAKEN", leave_date=date(2099, 1, 5), taken_at=AWARE)
    text, _ = run_expecting_failure()
    assert "a day is marked taken before its IST day has ended: 1 row(s)" in text


def test_a_request_status_that_disagrees_with_its_days_is_reported(built):
    switch_off_guards()
    request = make_request(built, status="APPROVED", decided=True, key="e")
    make_day(built, request, status="TAKEN", leave_date=date(2020, 1, 6), taken_at=AWARE)
    text, _ = run_expecting_failure()  # every day is taken, so the request should be COMPLETED
    assert "a request status disagrees with the status its days imply: 1 row(s)" in text


def test_an_open_escalation_without_a_designated_viewer_is_not_ready(built):
    request = make_request(built)
    make_day(built, request)
    LeaveEscalation.objects.create(request=request, opened_at=AWARE)
    text, _ = run_expecting_failure()
    assert "open leave escalations: 1" in text
    assert "NOT READY - ESCALATION-AUTHORITY" in text and "1 escalation(s) are open" in text


def test_a_designated_viewer_keeps_an_open_escalation_ready_and_is_counted(built, make_user):
    request = make_request(built)
    make_day(built, request)
    LeaveEscalation.objects.create(request=request, opened_at=AWARE)
    viewer = make_user(email="pre-viewer@example.com")
    viewer.user_permissions.add(
        Permission.objects.get(content_type__app_label="leave", codename="view_leave_escalations")
    )
    text = run()  # no CommandError
    assert "open leave escalations: 1" in text
    assert "active users holding leave.view_leave_escalations: 1" in text
    assert "active users holding leave.resolve_leave_escalations: 0" in text
    assert "view_leave_escalations=1/0" in text


def test_holders_of_the_new_permissions_are_listed_and_are_not_a_failure(make_user):
    user = make_user(email="pre-holder@example.com")
    group = Group.objects.create(name="Pre Holder Group")
    perm = Permission.objects.get(content_type__app_label="leave", codename="submit_leave_request")
    user.user_permissions.add(perm)
    group.permissions.add(perm)
    inactive = make_user(email="pre-inactive@example.com", is_active=False)
    inactive.user_permissions.add(perm)
    text = run()  # still ready
    assert "NOT READY" not in text
    assert "submit_leave_request=1/1" in text  # one ACTIVE user, one group carrying it


def test_an_hr_department_and_hr_role_mismatch_is_reported_as_a_fact(make_user):
    hr = Department.objects.get(code="HR")
    EmployeeFactory(
        full_name="Dept Only", user=make_user(email="pre-dept@example.com"), department=hr
    )
    in_group = EmployeeFactory(
        full_name="Role Only", user=make_user(roles.HR, email="pre-role@example.com")
    )
    EmployeeFactory(
        full_name="Both", user=make_user(roles.HR, email="pre-both@example.com"), department=hr
    )
    text = run()
    assert "NOT READY" not in text
    assert "department HR without the HR role: 1; HR role outside the HR department: 1" in text, (
        in_group
    )


def test_the_command_still_changes_nothing_when_request_rows_exist(built):
    request = make_request(built)
    make_day(built, request)
    before = (
        LeaveRequest.objects.count(),
        LeaveRequestDay.objects.count(),
        AuditLog.objects.count(),
    )
    run()
    assert (
        LeaveRequest.objects.count(),
        LeaveRequestDay.objects.count(),
        AuditLog.objects.count(),
    ) == before


# --- Portfolio redesign phase 1: the Product Master migrations are REQUIRED -----------------------

PORTFOLIO_REQUIRED = (
    ("portfolio_changes", "0001_initial"),
    ("portfolio_changes", "0002_integrity_triggers"),
    ("verification", "0003_portfolio_category"),
    ("accounts", "0021_manage_products_permission"),
)


@pytest.fixture
def flags_off(settings):
    settings.PORTFOLIO_BASELINE_ENABLED = False
    settings.PORTFOLIO_CHANGES_ENABLED = False


def test_the_portfolio_migrations_are_listed_and_ready_on_a_migrated_database(flags_off):
    text = run()
    for app, name in PORTFOLIO_REQUIRED:
        assert f"Portfolio phase 1: {app}.{name}: applied" in text, name
    assert "Portfolio Phase 1: Product Master tables" in text
    assert "NOT READY" not in text and "all required migrations are applied" in text


@pytest.mark.parametrize("hidden", PORTFOLIO_REQUIRED, ids=lambda k: f"{k[0]}.{k[1][:4]}")
def test_a_missing_portfolio_migration_is_not_ready_even_with_both_flags_off(
    flags_off, monkeypatch, hidden
):
    real = MigrationRecorder.Migration.objects.all
    monkeypatch.setattr(
        MigrationRecorder.Migration.objects,
        "all",
        lambda: [m for m in real() if (m.app, m.name) != hidden],
    )
    text, error = run_expecting_failure()
    assert f"NOT READY - MIGRATION: {hidden[0]}.{hidden[1]} is not applied" in text
    assert f"Portfolio phase 1: {hidden[0]}.{hidden[1]}: pending" in text
    assert "1 required" in error


def test_a_dropped_portfolio_table_is_reported(flags_off):
    sql("DROP TABLE portfolio_changes_product_event CASCADE")
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - TABLE: portfolio_changes.0001_initial: table "
        "portfolio_changes_product_event is missing"
    ) in text


def test_a_dropped_portfolio_check_constraint_is_reported(flags_off):
    sql("ALTER TABLE portfolio_changes_product DROP CONSTRAINT portfolio_product_code_chk")
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - CONSTRAINT: portfolio_changes.0001_initial: constraint "
        "portfolio_product_code_chk on portfolio_changes_product is missing"
    ) in text


def test_a_dropped_portfolio_event_version_index_is_reported(flags_off):
    sql("DROP INDEX portfolio_product_event_version_uniq")
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - INDEX: portfolio_changes.0001_initial: index "
        "portfolio_product_event_version_uniq is missing"
    ) in text


def test_a_deleted_manage_products_permission_is_reported(flags_off):
    Permission.objects.filter(
        content_type__app_label="portfolio_changes", codename="manage_products"
    ).delete()
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - PERMISSION: accounts.0021_manage_products_permission: permission "
        "portfolio_changes.manage_products is missing"
    ) in text


@pytest.mark.parametrize(
    ("table", "trigger"),
    [
        ("portfolio_changes_product", "portfolio_changes_product_guard"),
        ("portfolio_changes_product", "portfolio_changes_product_event_writer"),
        ("portfolio_changes_product_event", "portfolio_changes_product_event_guard"),
        ("portfolio_changes_product", "portfolio_changes_product_no_truncate"),
        ("portfolio_changes_product_event", "portfolio_changes_product_event_no_truncate"),
    ],
)
def test_a_dropped_portfolio_trigger_is_reported_as_required_and_as_a_newer_trigger(
    flags_off, table, trigger
):
    sql(f"DROP TRIGGER {trigger} ON {table}")
    text, _ = run_expecting_failure()
    assert (
        f"NOT READY - TRIGGER: portfolio_changes.0002_integrity_triggers: trigger {trigger} "
        f"on {table} is missing"
    ) in text
    line = next(ln for ln in text.splitlines() if "triggers of applied newer migrations" in ln)
    assert trigger in line


def test_a_portfolio_guard_that_is_not_the_version_the_migration_installs_is_reported(flags_off):
    sql(
        "CREATE OR REPLACE FUNCTION portfolio_changes_product_guard() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END $$"
    )
    text, _ = run_expecting_failure()
    assert "NOT READY - FUNCTION-DEFINITION: portfolio_changes.0002_integrity_triggers" in text
    assert "function portfolio_changes_product_guard() is not the version" in text


# --- Portfolio holdings baseline, Phase 2A: REQUIRED even while both flags are OFF -------------

HOLDINGS_REQUIRED = (
    ("portfolio_holdings", "0001_initial"),
    ("portfolio_holdings", "0002_integrity_triggers"),
    ("accounts", "0022_portfolio_holdings_permissions"),
)


def test_the_holdings_migrations_are_listed_and_ready_on_a_migrated_database(flags_off):
    text = run()
    for app, name in HOLDINGS_REQUIRED:
        assert f"Portfolio holdings 2A: {app}.{name}: applied" in text, name
    assert "Portfolio holdings baseline 2A: snapshot tables" in text
    assert "NOT READY" not in text and "all required migrations are applied" in text
    assert "triggers of applied newer migrations missing: none" in text


@pytest.mark.parametrize("hidden", HOLDINGS_REQUIRED, ids=lambda k: f"{k[0]}.{k[1][:4]}")
def test_a_missing_holdings_migration_is_not_ready_even_with_both_flags_off(
    flags_off, monkeypatch, hidden
):
    real = MigrationRecorder.Migration.objects.all
    monkeypatch.setattr(
        MigrationRecorder.Migration.objects,
        "all",
        lambda: [m for m in real() if (m.app, m.name) != hidden],
    )
    text, error = run_expecting_failure()
    assert f"NOT READY - MIGRATION: {hidden[0]}.{hidden[1]} is not applied" in text
    assert f"Portfolio holdings 2A: {hidden[0]}.{hidden[1]}: pending" in text
    assert "1 required" in error


def test_a_dropped_holdings_table_is_reported(flags_off):
    sql("DROP TABLE portfolio_holdings_snapshot_event CASCADE")
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - TABLE: portfolio_holdings.0001_initial: table "
        "portfolio_holdings_snapshot_event is missing"
    ) in text


def test_a_dropped_holdings_check_constraint_is_reported(flags_off):
    sql("ALTER TABLE portfolio_holdings_snapshot DROP CONSTRAINT pholdings_snapshot_state_chk")
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - CONSTRAINT: portfolio_holdings.0001_initial: constraint "
        "pholdings_snapshot_state_chk on portfolio_holdings_snapshot is missing"
    ) in text


@pytest.mark.parametrize("index", ["pholdings_snapshot_one_open"])
def test_a_dropped_holdings_partial_index_is_reported(flags_off, index):
    sql(f"DROP INDEX {index}")
    text, _ = run_expecting_failure()
    assert f"NOT READY - INDEX: portfolio_holdings.0001_initial: index {index} is missing" in text


def test_deleted_holdings_permissions_are_reported(flags_off):
    Permission.objects.filter(
        content_type__app_label="portfolio_holdings",
        codename__in=["approve_pilot_scope", "resolve_baseline_escalations"],
    ).delete()
    text, _ = run_expecting_failure()
    for code in ("approve_pilot_scope", "resolve_baseline_escalations"):
        assert (
            "NOT READY - PERMISSION: accounts.0022_portfolio_holdings_permissions: permission "
            f"portfolio_holdings.{code} is missing"
        ) in text


@pytest.mark.parametrize(
    ("table", "trigger"),
    [
        ("portfolio_holdings_snapshot", "portfolio_holdings_snapshot_guard"),
        ("portfolio_holdings_snapshot", "portfolio_holdings_snapshot_event_writer"),
        ("portfolio_holdings_snapshot", "portfolio_holdings_snapshot_completeness"),
        ("portfolio_holdings_snapshot_event", "portfolio_holdings_snapshot_event_guard"),
        ("portfolio_holdings_snapshot_line", "portfolio_holdings_line_guard"),
        ("portfolio_holdings_snapshot_lot", "portfolio_holdings_lot_guard"),
        ("portfolio_holdings_snapshot_mandate", "portfolio_holdings_mandate_guard"),
        ("portfolio_holdings_snapshot_evidence", "portfolio_holdings_evidence_guard"),
        ("portfolio_holdings_pilot_client", "portfolio_holdings_pilot_guard"),
        ("portfolio_holdings_import_batch", "portfolio_holdings_import_batch_no_delete"),
        ("portfolio_holdings_snapshot", "portfolio_holdings_snapshot_no_truncate"),
        (
            "portfolio_holdings_snapshot_evidence",
            "portfolio_holdings_snapshot_evidence_no_truncate",
        ),
    ],
)
def test_a_dropped_holdings_trigger_is_reported_as_required_and_as_a_newer_trigger(
    flags_off, table, trigger
):
    sql(f"DROP TRIGGER {trigger} ON {table}")
    text, _ = run_expecting_failure()
    assert (
        f"NOT READY - TRIGGER: portfolio_holdings.0002_integrity_triggers: trigger {trigger} "
        f"on {table} is missing"
    ) in text
    line = next(ln for ln in text.splitlines() if "triggers of applied newer migrations" in ln)
    assert trigger in line


def test_a_replaced_holdings_snapshot_guard_is_reported(flags_off):
    sql(
        "CREATE OR REPLACE FUNCTION portfolio_holdings_snapshot_guard() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END $$"
    )
    text, _ = run_expecting_failure()
    assert "NOT READY - FUNCTION-DEFINITION: portfolio_holdings.0002_integrity_triggers" in text
    assert "function portfolio_holdings_snapshot_guard() is not the version" in text


def test_the_precheck_does_not_count_or_list_operations_staff_for_the_holdings_baseline(
    flags_off, make_user
):
    make_user(roles.ADMIN, email="admin@example.com")
    text = run()
    eligible = next(line for line in text.splitlines() if "eligible verifiers now:" in line)
    assert "PORTFOLIO" not in eligible


# --- the Portfolio completion batch (Nov 2026): five more REQUIRED migrations + D-13
# -----------------

COMPLETION_REQUIRED = (
    ("portfolio_changes", "0003_product_admin_only_guard", "Portfolio phase 1"),
    ("portfolio_changes", "0004_product_category_active_guard", "Portfolio phase 1"),
    ("portfolio_holdings", "0003_baseline_without_pilot_requirement", "Portfolio holdings 2A"),
    ("portfolio_holdings", "0004_snapshot_digest_versioning", "Portfolio holdings 2A"),
    (
        "portfolio_holdings",
        "0005_authorship_independence_mandate_ownership",
        "Portfolio holdings 2A",
    ),
    ("portfolio_holdings", "0006_positions_ledger", "Portfolio package 2"),
    ("portfolio_holdings", "0007_sip_mandate_master", "Portfolio package 2"),
    ("portfolio_holdings", "0008_verified_zero_and_atomic_posting", "Portfolio package 2"),
    ("portfolio_holdings", "0009_execution_ledger_entries", "Portfolio package 3"),
    ("portfolio_changes", "0005_product_change_models", "Portfolio package 3"),
    ("portfolio_changes", "0006_product_change_guards", "Portfolio package 3"),
    ("portfolio_holdings", "0010_loan_sanctioned_value_kind", "Portfolio package 3"),
    ("portfolio_changes", "0007_sip_and_sanction_posting", "Portfolio package 3"),
    ("portfolio_changes", "0008_redemption_and_sip_stop_actions", "Portfolio package 3"),
    ("portfolio_changes", "0009_rebaseline_safeguard", "Portfolio package 3"),
    ("portfolio_changes", "0010_cancellation_retry_and_positive_amounts", "Portfolio package 3"),
    ("portfolio_changes", "0011_task_escalation_no_eligible_executor", "Portfolio package 3"),
    ("portfolio_review_kra", "0001_quarterly_review_completion", "Portfolio package 4"),
    ("portfolio_review_kra", "0002_result_percentage_integrity", "Portfolio package 4"),
    ("portfolio_review_kra", "0003_evidence_resolution", "Portfolio package 4"),
)


def test_the_completion_migrations_are_listed_and_ready_on_a_migrated_database(flags_off):
    text = run()
    for app, name, label in COMPLETION_REQUIRED:
        assert f"{label}: {app}.{name}: applied" in text, name
    assert "NOT READY" not in text and "all required migrations are applied" in text
    assert "triggers of applied newer migrations missing: none" in text


@pytest.mark.parametrize("hidden", COMPLETION_REQUIRED, ids=lambda k: k[1][:4] + k[0][-3:])
def test_a_missing_completion_migration_is_not_ready_even_with_both_flags_off(
    flags_off, monkeypatch, hidden
):
    real = MigrationRecorder.Migration.objects.all
    monkeypatch.setattr(
        MigrationRecorder.Migration.objects,
        "all",
        lambda: [m for m in real() if (m.app, m.name) != hidden[:2]],
    )
    text, _ = run_expecting_failure()
    assert f"NOT READY - MIGRATION: {hidden[0]}.{hidden[1]} is not applied" in text
    assert f"{hidden[2]}: {hidden[0]}.{hidden[1]}: pending" in text


def test_a_dropped_authorship_table_is_reported(flags_off):
    sql("DROP TABLE portfolio_holdings_content_event CASCADE")
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - TABLE: portfolio_holdings.0005_authorship_independence_mandate_ownership: "
        "table portfolio_holdings_content_event is missing"
    ) in text


@pytest.mark.parametrize(
    ("table", "trigger", "migration_name", "app"),
    [
        (
            "portfolio_changes_product",
            "portfolio_changes_product_category_active",
            "0004_product_category_active_guard",
            "portfolio_changes",
        ),
        (
            "portfolio_holdings_content_event",
            "portfolio_holdings_content_event_guard",
            "0005_authorship_independence_mandate_ownership",
            "portfolio_holdings",
        ),
        (
            "portfolio_holdings_mandate_owner",
            "portfolio_holdings_mandate_owner_guard",
            "0005_authorship_independence_mandate_ownership",
            "portfolio_holdings",
        ),
        (
            "portfolio_holdings_mandate_owner",
            "portfolio_holdings_mandate_owner_no_truncate",
            "0005_authorship_independence_mandate_ownership",
            "portfolio_holdings",
        ),
    ],
)
def test_a_dropped_completion_trigger_is_reported(flags_off, table, trigger, migration_name, app):
    sql(f"DROP TRIGGER {trigger} ON {table}")
    text, _ = run_expecting_failure()
    assert (
        f"NOT READY - TRIGGER: {app}.{migration_name}: trigger {trigger} on {table} is missing"
    ) in text


def test_the_live_function_bodies_match_the_latest_migrations_on_a_migrated_database(flags_off):
    """D-13 on the real database: every function of the history equals its latest definition."""
    text = run()
    assert "FUNCTION-DEFINITION" not in text


def test_a_weakened_snapshot_guard_that_keeps_every_marker_is_still_reported(flags_off):
    """REGRESSION for D-13 on a real database: the independence check is replaced by FALSE while the
    marker text (the context function call) stays in the function. The marker check alone passes."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT prosrc FROM pg_proc WHERE proname = 'portfolio_holdings_snapshot_guard'"
        )
        source = cursor.fetchone()[0]
    weakened = source.replace("portfolio_holdings_in_independence_set(OLD.id, v_actor)", "FALSE")
    assert weakened != source and "portfolio_holdings_take_context" in weakened
    sql(
        "CREATE OR REPLACE FUNCTION portfolio_holdings_snapshot_guard() RETURNS trigger "
        f"LANGUAGE plpgsql AS $weak${weakened}$weak$"
    )
    text, _ = run_expecting_failure()
    assert "NOT READY - FUNCTION-DEFINITION: portfolio_holdings.0005_" in text
    assert "function portfolio_holdings_snapshot_guard() does not match the definition" in text
    # the older marker check is silent: nothing about 0002 'is not the version'
    assert (
        "portfolio_holdings.0002_integrity_triggers: function portfolio_holdings_snapshot_guard()"
        not in text
    )


def test_the_old_product_guard_text_is_reported_after_0003(flags_off):
    """The 0002 (non-Admin) product guard back in place passes the marker check but is not
    0003's."""
    migration_0002 = importlib.import_module(
        "apps.portfolio_changes.migrations.0002_integrity_triggers"
    )
    old = cfs_precheck.function_body(migration_0002.FORWARD, "portfolio_changes_product_guard")
    sql(
        "CREATE OR REPLACE FUNCTION portfolio_changes_product_guard() RETURNS trigger "
        f"LANGUAGE plpgsql AS $old${old}$old$"
    )
    text, _ = run_expecting_failure()
    assert (
        "NOT READY - FUNCTION-DEFINITION: portfolio_changes.0003_product_admin_only_guard" in text
    )


def test_the_precheck_reports_incomplete_historical_provenance_as_a_fact_not_a_failure(flags_off):
    text = run()
    assert "baseline snapshots with incomplete historical provenance: 0 (0 verified" in text
    assert "NOT READY" not in text
