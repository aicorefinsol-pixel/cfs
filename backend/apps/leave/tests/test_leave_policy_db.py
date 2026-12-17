"""Leave Phase 1 on a migrated PostgreSQL test database: services, the database guards, the API and
the snapshot foundation. WRITTEN, NOT EXECUTED in the implementation step (they need the leave
migrations applied); the database-free logic is in test_policy_pure.py.

Test users receive their permissions directly (test set-up only); the code under test and its
migrations grant nothing to any role. All numbers below are TEST values, not company policy."""

from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth.models import Permission
from django.db import IntegrityError, connection, transaction

from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.leave import perms, policy, services
from apps.leave.errors import (
    IncompleteConfiguration,
    LeaveNotFound,
    LeavePermissionDenied,
    LeaveStateError,
    MakerCheckerViolation,
    PeriodOverlap,
    SnapshotExists,
)
from apps.leave.models import (
    CalendarSnapshot,
    LeavePolicyVersion,
    LeaveType,
    LeaveYearConfig,
    WorkingDaySnapshot,
)
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db

COMPLETE = {  # TEST values only
    "weekly_off_consumption": "NOT_CHARGED",
    "public_holiday_consumption": "NOT_CHARGED",
    "non_working_saturday_consumption": "CHARGED",
    "special_working_day_consumption": "CHARGED",
    "notice_days": 3,
    "emergency_window_days": 2,
    "entitlement_method": "ANNUAL_UPFRONT",
    "annual_credit_days": "7",
    "carry_forward_allowed": False,
    "lapse_rule": "LAPSE_UNUSED_AT_YEAR_END",
}
API = "/api/v1/leave"


def grant(user, *codes):
    for code in codes:
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label="leave", codename=code.split(".", 1)[1])
        )
    # drop the cached permission sets
    return type(user).objects.get(pk=user.pk)


@pytest.fixture
def admin(make_user):
    """The preparer. `admin.checker` is a second, equally authorised user: under the maker-checker
    rule a policy is activated by someone other than the person who prepared or edited it."""
    user = grant(make_user(email="leave-admin@example.com"), *perms.ALL)
    user.checker = grant(make_user(email="leave-checker@example.com"), *perms.ALL)
    return user


@pytest.fixture
def reader(make_user):
    return grant(make_user(email="leave-reader@example.com"), perms.VIEW_CONFIGURATION)


@pytest.fixture
def nobody(make_user):
    return make_user(email="leave-nobody@example.com")


def complete_draft(admin, code="CL", start=date(2027, 4, 1), **over):
    values = {**COMPLETE, **over}
    return services.create_draft_policy(
        actor=admin, leave_type_code=code, values=values, effective_from=start
    )


def active_policy(admin, code="CL", start=date(2027, 4, 1), **over):
    row = complete_draft(admin, code, start, **over)
    return services.activate_policy(
        actor=admin.checker, policy_id=row.pk, reason="Approved by owners"
    )


def sql(statement, params=None):
    with connection.cursor() as cursor:
        cursor.execute(statement, params or [])


# --- reference data ---


def test_the_four_leave_types_exist_and_lwp_has_no_balance():
    types = {t.code: t for t in LeaveType.objects.all()}
    assert set(types) >= {"CL", "SL", "EL", "LWP"}
    assert types["LWP"].generates_balance is False
    assert all(types[c].generates_balance for c in ("CL", "SL", "EL"))
    with pytest.raises(IntegrityError), transaction.atomic():
        LeaveType.objects.filter(code="LWP").update(generates_balance=True)


def test_no_policy_exists_until_one_is_created():
    assert not LeavePolicyVersion.objects.exists()
    assert not LeaveYearConfig.objects.exists()
    assert services.resolve_policy("CL", date(2027, 5, 1)).state == policy.UNCONFIGURED
    assert services.resolve_year(date(2027, 5, 1)).state == policy.UNCONFIGURED


def test_the_permissions_are_registered_and_granted_to_no_role():
    from django.contrib.auth.models import Group

    registered = set(
        Permission.objects.filter(content_type__app_label="leave").values_list(
            "codename", flat=True
        )
    )
    assert {c.split(".", 1)[1] for c in perms.ALL} <= registered
    assert not Group.objects.filter(permissions__content_type__app_label="leave").exists()


# --- draft policies ---


def test_a_draft_may_be_incomplete_and_versions_count_per_type(admin):
    first = services.create_draft_policy(actor=admin, leave_type_code="CL")
    second = services.create_draft_policy(
        actor=admin, leave_type_code="CL", values={"notice_days": 2}
    )
    other = services.create_draft_policy(actor=admin, leave_type_code="SL")
    assert (first.version, second.version, other.version) == (1, 2, 1)
    assert first.status == "DRAFT" and first.notice_days is None and first.effective_from is None
    assert second.notice_days == 2
    assert AuditLog.objects.filter(action="leave.policy_created").count() == 3


def test_editing_a_draft_changes_only_the_keys_sent_and_is_audited(admin):
    row = services.create_draft_policy(
        actor=admin, leave_type_code="CL", values={"notice_days": 2, "emergency_window_days": 1}
    )
    row = services.update_draft_policy(
        actor=admin, policy_id=row.pk, values={"notice_days": 5}, note="  note  "
    )
    assert row.notice_days == 5 and row.emergency_window_days == 1 and row.note == "note"
    log = AuditLog.objects.filter(action="leave.policy_updated").get()
    assert log.old_value["notice_days"] == 2 and log.new_value["notice_days"] == 5


@pytest.mark.parametrize(
    "values,field",
    [
        ({"weekly_off_consumption": "SOMETIMES"}, "weekly_off_consumption"),
        ({"notice_days": -1}, "notice_days"),
        ({"annual_credit_days": "abc"}, "annual_credit_days"),
        ({"carry_forward_allowed": "yes"}, "carry_forward_allowed"),
        ({"unknown_setting": 1}, "unknown_setting"),
    ],
)
def test_bad_values_are_refused_with_the_field(admin, values, field):
    with pytest.raises(FieldValidationError) as refused:
        services.create_draft_policy(actor=admin, leave_type_code="CL", values=values)
    assert field in refused.value.fields
    assert not LeavePolicyVersion.objects.exists()


def test_a_period_that_ends_before_it_starts_is_refused(admin):
    with pytest.raises(FieldValidationError):
        services.create_draft_policy(
            actor=admin,
            leave_type_code="CL",
            effective_from=date(2027, 4, 1),
            effective_to=date(2027, 3, 1),
        )


def test_leave_without_pay_refuses_any_entitlement(admin):
    with pytest.raises(FieldValidationError) as refused:
        services.create_draft_policy(
            actor=admin, leave_type_code="LWP", values={"entitlement_method": "ANNUAL_UPFRONT"}
        )
    assert "entitlement_method" in refused.value.fields


def test_a_draft_can_be_discarded_only_with_a_reason(admin):
    row = services.create_draft_policy(actor=admin, leave_type_code="CL")
    with pytest.raises(FieldValidationError):
        services.delete_draft_policy(actor=admin, policy_id=row.pk, reason=" ")
    services.delete_draft_policy(actor=admin, policy_id=row.pk, reason="Wrong type")
    assert not LeavePolicyVersion.objects.filter(pk=row.pk).exists()
    assert AuditLog.objects.filter(action="leave.policy_draft_discarded").exists()


# --- authorization ---


def test_every_write_needs_its_own_permission_and_a_refusal_is_audited(nobody, reader, admin):
    row = services.create_draft_policy(actor=admin, leave_type_code="CL")
    for actor in (nobody, reader):
        with pytest.raises(LeavePermissionDenied):
            services.create_draft_policy(actor=actor, leave_type_code="CL")
        with pytest.raises(LeavePermissionDenied):
            services.update_draft_policy(actor=actor, policy_id=row.pk, values={})
        with pytest.raises(LeavePermissionDenied):
            services.activate_policy(actor=actor, policy_id=row.pk, reason="x")
        with pytest.raises(LeavePermissionDenied):
            services.create_draft_year(actor=actor)
        with pytest.raises(LeavePermissionDenied):
            services.correct_working_day_snapshot(
                actor=actor, snapshot_id=1, reason="x", evidence="y"
            )
    assert AuditLog.objects.filter(action="leave.configuration_refused").count() >= 10


def test_configure_and_activate_are_separate_permissions(make_user, admin):
    preparer = grant(make_user(email="prep@example.com"), perms.CONFIGURE_POLICY)
    row = complete_draft(preparer)  # may prepare ...
    with pytest.raises(LeavePermissionDenied):  # ... but not activate
        services.activate_policy(actor=preparer, policy_id=row.pk, reason="x")
    activator = grant(make_user(email="act@example.com"), perms.ACTIVATE_POLICY)
    with pytest.raises(LeavePermissionDenied):  # and an activator cannot prepare
        services.create_draft_policy(actor=activator, leave_type_code="CL")
    services.activate_policy(actor=activator, policy_id=row.pk, reason="Approved")


# --- activation ---


def test_activation_is_refused_while_anything_is_unconfigured(admin):
    row = services.create_draft_policy(actor=admin, leave_type_code="CL", values={"notice_days": 2})
    with pytest.raises(IncompleteConfiguration) as refused:
        services.activate_policy(actor=admin.checker, policy_id=row.pk, reason="Go")
    assert "effective_from" in refused.value.fields and "entitlement_method" in refused.value.fields
    assert "notice_days" not in refused.value.fields
    row.refresh_from_db()
    assert row.status == "DRAFT" and row.params_digest == ""


def test_activation_needs_a_reason_and_records_who_when_and_the_digest(admin):
    row = complete_draft(admin)
    with pytest.raises(FieldValidationError):
        services.activate_policy(actor=admin.checker, policy_id=row.pk, reason="")
    row = services.activate_policy(
        actor=admin.checker, policy_id=row.pk, reason="Approved by owners"
    )
    assert row.status == "ACTIVE" and row.activated_by == admin.checker and row.activated_at
    assert row.created_by == admin  # the maker and the checker are different people
    assert row.activation_reason == "Approved by owners"
    assert row.params_digest == policy.digest_of(policy.policy_payload(row, "CL"))
    log = AuditLog.objects.filter(action="leave.policy_activated").get()
    assert log.new_value["params_digest"] == row.params_digest
    assert log.new_value["reason"] == "Approved by owners"


def test_an_active_version_cannot_be_edited_discarded_or_activated_again(admin):
    row = active_policy(admin)
    with pytest.raises(LeaveStateError):
        services.update_draft_policy(actor=admin, policy_id=row.pk, values={"notice_days": 9})
    with pytest.raises(LeaveStateError):
        services.delete_draft_policy(actor=admin, policy_id=row.pk, reason="x")
    with pytest.raises(LeaveStateError):
        services.activate_policy(actor=admin.checker, policy_id=row.pk, reason="again")


def test_overlapping_active_versions_of_one_type_are_refused_but_other_types_are_free(admin):
    active_policy(admin, "CL", date(2027, 4, 1))
    second = complete_draft(admin, "CL", date(2027, 9, 1))
    with pytest.raises(PeriodOverlap):
        services.activate_policy(actor=admin.checker, policy_id=second.pk, reason="x")
    active_policy(admin, "SL", date(2027, 4, 1))  # another type: fine


def test_end_dating_once_lets_the_next_version_take_over_with_no_fallback(admin):
    first = active_policy(admin, "CL", date(2027, 4, 1))
    first = services.end_date_policy(
        actor=admin, policy_id=first.pk, effective_to=date(2028, 3, 31), reason="Superseded"
    )
    assert first.status == "ACTIVE" and first.effective_to == date(2028, 3, 31)
    assert first.ended_by == admin and first.ended_at
    with pytest.raises(LeaveStateError):  # only once
        services.end_date_policy(
            actor=admin, policy_id=first.pk, effective_to=date(2028, 2, 1), reason="again"
        )
    second = complete_draft(admin, "CL", date(2028, 5, 1), notice_days=7)
    second = services.activate_policy(actor=admin.checker, policy_id=second.pk, reason="Next year")
    assert services.resolve_policy("CL", date(2027, 6, 1)).version.pk == first.pk
    assert services.resolve_policy("CL", date(2028, 6, 1)).version.pk == second.pk
    gap = services.resolve_policy("CL", date(2028, 4, 15))  # between the two: no fallback
    assert gap.state == policy.UNCONFIGURED and gap.version is None
    assert services.resolve_policy("CL", date(2027, 3, 31)).state == policy.UNCONFIGURED
    assert services.resolve_policy("SL", date(2027, 6, 1)).state == policy.UNCONFIGURED


def test_retirement_needs_a_reason_and_removes_the_version_from_resolution(admin):
    row = active_policy(admin)
    with pytest.raises(FieldValidationError):
        services.retire_policy(actor=admin, policy_id=row.pk, reason="")
    row = services.retire_policy(actor=admin, policy_id=row.pk, reason="Withdrawn")
    assert row.status == "RETIRED" and row.retired_by == admin and row.retirement_reason
    assert services.resolve_policy("CL", date(2027, 6, 1)).state == policy.UNCONFIGURED
    with pytest.raises(LeaveStateError):
        services.retire_policy(actor=admin, policy_id=row.pk, reason="again")


def test_the_audit_history_lists_every_transition_newest_first(admin):
    row = active_policy(admin)
    services.end_date_policy(
        actor=admin, policy_id=row.pk, effective_to=date(2028, 3, 31), reason="Ends"
    )
    actions = [e.action for e in services.audit_history(services.POLICY_ENTITY, row.pk)]
    assert actions == ["leave.policy_end_dated", "leave.policy_activated", "leave.policy_created"]


# --- database guards: no bypass through the ORM or SQL ---


def test_the_database_refuses_to_change_or_delete_an_active_version(admin):
    row = active_policy(admin)
    for statement in (
        "UPDATE leave_policy_version SET notice_days = 99 WHERE id = %s",
        "UPDATE leave_policy_version SET status = 'DRAFT' WHERE id = %s",
        "DELETE FROM leave_policy_version WHERE id = %s",
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            sql(statement, [row.pk])
    row.refresh_from_db()
    assert row.notice_days == 3 and row.status == "ACTIVE"


def test_the_database_allows_one_end_date_and_one_retirement_only(admin):
    row = active_policy(admin)
    sql(
        "UPDATE leave_policy_version SET effective_to = '2028-03-31', ended_by_id = %s, "
        "ended_at = now() WHERE id = %s",
        [admin.pk, row.pk],
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        sql("UPDATE leave_policy_version SET effective_to = '2028-02-01' WHERE id = %s", [row.pk])
    sql(
        "UPDATE leave_policy_version SET status = 'RETIRED', retired_by_id = %s, "
        "retired_at = now(), retirement_reason = 'x' WHERE id = %s",
        [admin.pk, row.pk],
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        sql("UPDATE leave_policy_version SET note = 'edit' WHERE id = %s", [row.pk])


def test_the_database_refuses_an_overlapping_activation_by_sql(admin):
    active_policy(admin, "CL", date(2027, 4, 1))
    other = complete_draft(admin, "CL", date(2027, 9, 1))
    with pytest.raises(IntegrityError), transaction.atomic():
        sql(
            "UPDATE leave_policy_version SET status = 'ACTIVE', activated_by_id = %s, "
            "activated_at = now(), activation_reason = 'sql', params_digest = 'x' WHERE id = %s",
            [admin.checker.pk, other.pk],
        )


def test_the_database_refuses_an_active_row_with_unconfigured_values(admin):
    row = services.create_draft_policy(
        actor=admin, leave_type_code="CL", effective_from=date(2027, 4, 1)
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        sql(
            "UPDATE leave_policy_version SET status = 'ACTIVE', activated_by_id = %s, "
            "activated_at = now(), activation_reason = 'sql', params_digest = 'x' WHERE id = %s",
            [admin.checker.pk, row.pk],
        )


def test_a_row_cannot_be_inserted_active_and_the_identity_of_a_draft_is_fixed(admin):
    row = services.create_draft_policy(actor=admin, leave_type_code="CL")
    with pytest.raises(IntegrityError), transaction.atomic():
        sql("UPDATE leave_policy_version SET version = 9 WHERE id = %s", [row.pk])
    with pytest.raises(IntegrityError), transaction.atomic():
        LeavePolicyVersion.objects.create(
            leave_type=row.leave_type, version=50, status="ACTIVE", created_by=admin
        )


def test_the_tables_cannot_be_truncated(admin):
    from django.db import connection as conn

    for table in (
        "leave_policy_version",
        "leave_year_config",
        "leave_calendar_snapshot",
        "leave_working_day_snapshot",
    ):
        with conn.cursor() as cursor:
            cursor.execute(f"ALTER TABLE {table} ENABLE TRIGGER {table}_no_truncate")
        with pytest.raises(IntegrityError), transaction.atomic():
            sql(f"TRUNCATE {table} CASCADE")


# --- the leave year ---


def year_values(**over):
    return {
        "year_start_month": 4,
        "year_start_day": 1,
        "year_end_month": 3,
        "year_end_day": 31,
        **over,
    }


def test_a_leave_year_draft_may_be_partial_and_is_not_hardcoded(admin):
    row = services.create_draft_year(actor=admin, values={"year_start_month": 7})
    assert row.version == 1 and row.year_start_day is None and row.effective_from is None
    row = services.update_draft_year(
        actor=admin,
        year_id=row.pk,
        values=year_values(
            year_start_month=1, year_start_day=1, year_end_month=12, year_end_day=31
        ),
    )
    assert (row.year_start_month, row.year_end_month) == (1, 12)  # any pattern is accepted


def test_an_inconsistent_leave_year_is_refused(admin):
    with pytest.raises(FieldValidationError) as refused:
        services.create_draft_year(actor=admin, values=year_values(year_end_day=30))
    assert "year_end_day" in refused.value.fields


def test_activating_a_leave_year_needs_complete_values_and_a_year_start_date(admin):
    row = services.create_draft_year(actor=admin, values={"year_start_month": 4})
    with pytest.raises(IncompleteConfiguration):
        services.activate_year(actor=admin, year_id=row.pk, reason="x")
    row = services.update_draft_year(
        actor=admin, year_id=row.pk, values=year_values(), effective_from=date(2027, 5, 1)
    )
    with pytest.raises(IncompleteConfiguration) as refused:
        services.activate_year(actor=admin, year_id=row.pk, reason="x")
    assert "effective_from" in refused.value.fields  # 1 May is not a year start of 1 April
    services.update_draft_year(actor=admin, year_id=row.pk, effective_from=date(2027, 4, 1))
    row = services.activate_year(actor=admin, year_id=row.pk, reason="Set by the company")
    assert row.status == "ACTIVE" and row.params_digest and row.activation_reason


def test_leave_year_resolution_follows_the_configuration_with_no_fallback(admin):
    row = services.create_draft_year(
        actor=admin, values=year_values(), effective_from=date(2027, 4, 1)
    )
    services.activate_year(actor=admin, year_id=row.pk, reason="Set")
    found = services.resolve_year(date(2028, 2, 10))
    assert found.configured and found.version.pk == row.pk
    assert "2027-04-01 to 2028-03-31" in found.message
    assert services.resolve_year(date(2027, 3, 31)).state == policy.UNCONFIGURED


def test_two_active_leave_year_configurations_never_overlap(admin):
    first = services.create_draft_year(
        actor=admin, values=year_values(), effective_from=date(2027, 4, 1)
    )
    services.activate_year(actor=admin, year_id=first.pk, reason="Set")
    second = services.create_draft_year(
        actor=admin,
        values=year_values(
            year_start_month=1, year_start_day=1, year_end_month=12, year_end_day=31
        ),
        effective_from=date(2028, 1, 1),
    )
    with pytest.raises(PeriodOverlap):
        services.activate_year(actor=admin, year_id=second.pk, reason="x")
    # A configuration now ends only at its own year boundary (31 March for April-March): the
    # first version ends on 31 March 2028, and the calendar-year version starts after it.
    services.end_date_year(
        actor=admin,
        year_id=first.pk,
        effective_to=date(2028, 3, 31),
        reason="Moving to calendar year",
    )
    with pytest.raises(PeriodOverlap):  # 1 January 2028 still falls inside the first version
        services.activate_year(actor=admin, year_id=second.pk, reason="x")
    services.update_draft_year(actor=admin, year_id=second.pk, effective_from=date(2029, 1, 1))
    services.activate_year(actor=admin, year_id=second.pk, reason="New pattern")
    assert services.resolve_year(date(2029, 6, 1)).version.pk == second.pk


def test_an_active_leave_year_is_immutable_in_the_database(admin):
    row = services.create_draft_year(
        actor=admin, values=year_values(), effective_from=date(2027, 4, 1)
    )
    services.activate_year(actor=admin, year_id=row.pk, reason="Set")
    with pytest.raises(IntegrityError), transaction.atomic():
        sql("UPDATE leave_year_config SET year_start_month = 1 WHERE id = %s", [row.pk])
    with pytest.raises(IntegrityError), transaction.atomic():
        sql("DELETE FROM leave_year_config WHERE id = %s", [row.pk])


# --- calendar and working-day snapshots ---


@pytest.fixture
def employee():
    return EmployeeFactory(full_name="Snapshot Employee")


def test_the_loaded_facts_agree_with_the_company_calendar_service():
    from apps.calendars.services import is_working_day

    facts = services.load_calendar_facts()
    day = date(2026, 11, 1)
    for offset in range(60):
        current = date.fromordinal(day.toordinal() + offset)
        assert facts.is_working_day(current) == is_working_day(current), current


def test_a_snapshot_keeps_the_exact_dates_and_survives_a_later_calendar_edit(employee, admin):
    from apps.calendars.models import BusinessCalendar, CalendarDay

    row = services.create_working_day_snapshot(
        employee=employee,
        period_start=date(2026, 11, 1),
        period_end=date(2026, 11, 30),
        metric_code="RM_R08",
        exclusions={date(2026, 11, 2): "Joined on 3 November"},
        leave_adjustments=[{"date": date(2026, 11, 4), "kind": "FULL", "reference": "L-1"}],
        actor=admin,
    )
    counted = list(row.counted_dates)
    assert "2026-11-02" not in counted and "2026-11-04" in counted
    assert row.eligible_working_days == Decimal(len(counted) - 1)
    assert row.excluded_dates == [{"date": "2026-11-02", "reason": "Joined on 3 November"}]
    CalendarDay.objects.create(
        calendar=BusinessCalendar.objects.get(code="COMPANY"),
        date=date(2026, 11, 10),
        kind="HOLIDAY",
        name="Added later",
    )
    row.refresh_from_db()
    assert list(row.counted_dates) == counted  # the stored snapshot did not move
    assert row.calendar_snapshot.digest


def test_a_second_original_for_the_same_employee_period_and_metric_is_refused(employee):
    kwargs = dict(
        employee=employee,
        period_start=date(2026, 11, 1),
        period_end=date(2026, 11, 30),
        metric_code="",
    )
    services.create_working_day_snapshot(**kwargs)
    with pytest.raises(SnapshotExists):
        services.create_working_day_snapshot(**kwargs)
    services.create_working_day_snapshot(**{**kwargs, "metric_code": "RM_R11"})  # another metric


def test_a_snapshot_cannot_be_updated_or_deleted(employee):
    row = services.create_working_day_snapshot(
        employee=employee, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30)
    )
    for statement in (
        "UPDATE leave_working_day_snapshot SET metric_code = 'x' WHERE id = %s",
        "DELETE FROM leave_working_day_snapshot WHERE id = %s",
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            sql(statement, [row.pk])
    with pytest.raises(IntegrityError), transaction.atomic():
        sql(
            "UPDATE leave_calendar_snapshot SET digest = 'x' WHERE id = %s",
            [row.calendar_snapshot_id],
        )
    assert CalendarSnapshot.objects.count() == 1


def test_a_correction_is_a_new_audited_snapshot_that_supersedes_the_old_one(employee, admin):
    from apps.calendars.models import BusinessCalendar, CalendarDay

    original = services.create_working_day_snapshot(
        employee=employee,
        period_start=date(2026, 11, 1),
        period_end=date(2026, 11, 30),
        actor=admin,
    )
    CalendarDay.objects.create(
        calendar=BusinessCalendar.objects.get(code="COMPANY"),
        date=date(2026, 11, 10),
        kind="HOLIDAY",
        name="Declared late",
    )
    with pytest.raises(FieldValidationError):
        services.correct_working_day_snapshot(
            actor=admin, snapshot_id=original.pk, reason="", evidence="Circular 12"
        )
    with pytest.raises(FieldValidationError):
        services.correct_working_day_snapshot(
            actor=admin, snapshot_id=original.pk, reason="Holiday declared late", evidence=""
        )
    fixed = services.correct_working_day_snapshot(
        actor=admin, snapshot_id=original.pk, reason="Holiday declared late", evidence="Circular 12"
    )
    assert fixed.supersedes == original and fixed.digest != original.digest
    assert "2026-11-10" in original.counted_dates and "2026-11-10" not in fixed.counted_dates
    assert fixed.correction_reason and fixed.correction_evidence == "Circular 12"
    assert WorkingDaySnapshot.objects.count() == 2
    assert (
        services.current_working_day_snapshot(employee, date(2026, 11, 1), date(2026, 11, 30))
        == fixed
    )
    log = AuditLog.objects.filter(action="leave.working_days_snapshot_corrected").get()
    assert log.old_value["digest"] == original.digest and log.new_value["digest"] == fixed.digest
    with pytest.raises(LeaveStateError):  # the old one cannot be corrected again
        services.correct_working_day_snapshot(
            actor=admin, snapshot_id=original.pk, reason="Again", evidence="Y"
        )


def test_the_database_refuses_a_correction_of_another_employees_snapshot(employee, admin):
    other = EmployeeFactory(full_name="Other Employee")
    mine = services.create_working_day_snapshot(
        employee=employee, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30)
    )
    theirs = services.create_working_day_snapshot(
        employee=other, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30)
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        WorkingDaySnapshot.objects.create(
            employee=employee,
            period_start=mine.period_start,
            period_end=mine.period_end,
            metric_code="",
            calendar_snapshot=mine.calendar_snapshot,
            counted_dates=[],
            excluded_dates=[],
            leave_adjustments=[],
            eligible_working_days=0,
            digest="x",
            supersedes=theirs,
            correction_reason="r",
            correction_evidence="e",
        )


def test_a_snapshot_never_touches_the_legacy_approved_leave_records(employee):
    from apps.performance.models import ApprovedLeave

    before = ApprovedLeave.objects.count()
    services.create_working_day_snapshot(
        employee=employee, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30)
    )
    assert ApprovedLeave.objects.count() == before


# --- API ---


def test_the_api_needs_a_login_and_a_leave_permission(api_client, client_for, nobody, reader):
    assert api_client.get(f"{API}/policies/").status_code in (401, 403)
    assert client_for(nobody).get(f"{API}/policies/").status_code == 403
    assert client_for(nobody).get(f"{API}/types/").status_code == 403
    assert client_for(reader).get(f"{API}/policies/").status_code == 200
    assert client_for(reader).get(f"{API}/types/").status_code == 200
    refused = client_for(reader).post(f"{API}/policies/", {"leave_type": "CL"}, format="json")
    assert refused.status_code == 403


def test_the_api_policy_flow_draft_unconfigured_activation_refused_then_active(client_for, admin):
    c = client_for(admin)
    created = c.post(f"{API}/policies/", {"leave_type": "CL", "notice_days": 3}, format="json")
    assert created.status_code == 201, created.content
    body = created.json()
    assert body["status"] == "DRAFT" and body["version"] == 1 and body["leave_type_code"] == "CL"
    assert body["weekly_off_consumption"] == "" and body["annual_credit_days"] is None
    assert "entitlement_method" in body["missing_for_activation"]
    ck = client_for(admin.checker)  # the checker, not the person who prepared the draft
    refused = ck.post(f"{API}/policies/{body['id']}/activate/", {"reason": "Go"}, format="json")
    assert refused.status_code == 400
    assert refused.json()["code"] == "leave_configuration_incomplete"
    assert "effective_from" in refused.json()["fields"]
    patched = c.patch(
        f"{API}/policies/{body['id']}/",
        {
            **{k: v for k, v in COMPLETE.items() if k != "notice_days"},
            "effective_from": "2027-04-01",
        },
        format="json",
    )
    assert patched.status_code == 200, patched.content
    assert patched.json()["missing_for_activation"] == {}
    ok = ck.post(f"{API}/policies/{body['id']}/activate/", {"reason": "Approved"}, format="json")
    assert ok.status_code == 200 and ok.json()["status"] == "ACTIVE"
    assert ok.json()["params_digest"] and ok.json()["activated_by_name"]
    edit = c.patch(f"{API}/policies/{body['id']}/", {"notice_days": 9}, format="json")
    assert edit.status_code == 409
    listing = c.get(f"{API}/policies/?leave_type=CL&status=ACTIVE").json()
    assert [r["id"] for r in listing] == [body["id"]]


def test_the_api_resolve_preview_states_unconfigured_plainly(client_for, admin):
    c = client_for(admin)
    none = c.get(f"{API}/policies/resolve/?leave_type=CL&date=2027-06-01").json()
    assert none["state"] == "UNCONFIGURED" and none["version"] is None and none["message"]
    row = active_policy(admin, "CL", date(2027, 4, 1))
    found = c.get(f"{API}/policies/resolve/?leave_type=CL&date=2027-06-01").json()
    assert found["state"] == "CONFIGURED" and found["version"]["id"] == row.pk
    assert c.get(f"{API}/policies/resolve/?date=2027-06-01").status_code == 400
    assert c.get(f"{API}/policies/resolve/?leave_type=CL&date=junk").status_code == 400


def test_the_api_history_end_date_retire_and_discard(client_for, admin):
    c = client_for(admin)
    row = active_policy(admin, "CL", date(2027, 4, 1))
    end = c.post(
        f"{API}/policies/{row.pk}/end-date/",
        {"effective_to": "2028-03-31", "reason": "Superseded"},
        format="json",
    )
    assert end.status_code == 200 and end.json()["effective_to"] == "2028-03-31"
    history = c.get(f"{API}/policies/{row.pk}/history/").json()
    assert [h["action"] for h in history][:2] == [
        "leave.policy_end_dated",
        "leave.policy_activated",
    ]
    assert (
        c.post(f"{API}/policies/{row.pk}/retire/", {"reason": ""}, format="json").status_code == 400
    )
    assert (
        c.post(
            f"{API}/policies/{row.pk}/retire/", {"reason": "Withdrawn"}, format="json"
        ).status_code
        == 200
    )
    draft = services.create_draft_policy(actor=admin, leave_type_code="SL")
    assert (
        c.delete(f"{API}/policies/{draft.pk}/", {"reason": "Not needed"}, format="json").status_code
        == 204
    )
    assert c.get(f"{API}/policies/{draft.pk}/").status_code == 404


def test_the_api_leave_year_flow(client_for, admin, reader):
    c = client_for(admin)
    created = c.post(f"{API}/years/", {"year_start_month": 4}, format="json")
    assert created.status_code == 201
    year_id = created.json()["id"]
    assert "year_start_day" in created.json()["missing_for_activation"]
    bad = c.patch(
        f"{API}/years/{year_id}/",
        {"year_start_day": 1, "year_end_month": 3, "year_end_day": 30},
        format="json",
    )
    assert bad.status_code == 400 and "year_end_day" in bad.json()["fields"]
    # the rejected request saved nothing: only the value from the create is stored
    stored = c.get(f"{API}/years/{year_id}/").json()
    assert stored["year_start_month"] == 4 and stored["year_start_day"] is None
    assert stored["year_end_month"] is None and stored["year_end_day"] is None
    assert "year_start_day" in stored["missing_for_activation"]
    ok = c.patch(
        f"{API}/years/{year_id}/",
        {
            "year_start_day": 1,
            "year_end_month": 3,
            "year_end_day": 31,
            "effective_from": "2027-04-01",
        },
        format="json",
    )
    assert ok.status_code == 200 and ok.json()["missing_for_activation"] == {}
    active = c.post(f"{API}/years/{year_id}/activate/", {"reason": "Set"}, format="json")
    assert active.status_code == 200 and active.json()["status"] == "ACTIVE"
    resolved = c.get(f"{API}/years/resolve/?date=2028-01-15").json()
    assert resolved["state"] == "CONFIGURED" and resolved["version"]["id"] == year_id
    assert client_for(reader).get(f"{API}/years/").status_code == 200
    assert client_for(reader).post(f"{API}/years/", {}, format="json").status_code == 403
    # created, the ONE accepted edit, activated - the rejected edit left no audit row
    history = c.get(f"{API}/years/{year_id}/history/").json()
    assert [h["action"] for h in history] == [
        "leave.year_activated",
        "leave.year_updated",
        "leave.year_created",
    ]


# --- maker-checker: the preparer or editor of a policy never activates it ---


def maker_checker_denials():
    return AuditLog.objects.filter(
        action="leave.configuration_refused", new_value__reason="maker_checker"
    )


def test_the_creator_cannot_activate_their_own_policy_and_nothing_changes(admin):
    row = complete_draft(admin)
    with pytest.raises(MakerCheckerViolation) as refused:
        services.activate_policy(actor=admin, policy_id=row.pk, reason="Self approval")
    assert refused.value.status_code == 403 and refused.value.code == "leave_maker_checker"
    row.refresh_from_db()
    assert row.status == "DRAFT" and row.params_digest == "" and row.activated_by is None
    assert row.activated_at is None and row.activation_reason == ""
    assert not AuditLog.objects.filter(action="leave.policy_activated").exists()
    denial = maker_checker_denials().get()  # the refusal itself is on the audit trail
    assert denial.actor_user == admin and denial.entity_id == str(row.pk)
    # the draft is still usable: a different user activates it afterwards
    done = services.activate_policy(actor=admin.checker, policy_id=row.pk, reason="Checked")
    assert done.status == "ACTIVE" and done.activated_by == admin.checker


def test_an_incomplete_draft_is_also_refused_as_maker_checker_first(admin):
    row = services.create_draft_policy(actor=admin, leave_type_code="CL")
    with pytest.raises(MakerCheckerViolation):
        services.activate_policy(actor=admin, policy_id=row.pk, reason="x")
    assert maker_checker_denials().count() == 1


def test_a_later_editor_is_a_maker_too_even_though_not_the_creator(admin, make_user):
    editor = grant(
        make_user(email="leave-editor@example.com"), perms.CONFIGURE_POLICY, perms.ACTIVATE_POLICY
    )
    row = complete_draft(admin)
    services.update_draft_policy(actor=editor, policy_id=row.pk, values={"notice_days": 5})
    row.refresh_from_db()
    assert row.editor_ids == [admin.pk, editor.pk] and row.created_by == admin
    for maker in (admin, editor):  # the creator AND the later editor are both refused
        with pytest.raises(MakerCheckerViolation):
            services.activate_policy(actor=maker, policy_id=row.pk, reason="x")
    row.refresh_from_db()
    assert row.status == "DRAFT"
    done = services.activate_policy(actor=admin.checker, policy_id=row.pk, reason="Checked")
    assert done.status == "ACTIVE"
    assert maker_checker_denials().count() == 2


def test_each_editor_is_recorded_once(admin):
    row = complete_draft(admin)
    for _ in range(3):
        services.update_draft_policy(actor=admin, policy_id=row.pk, values={"notice_days": 4})
    services.update_draft_policy(actor=admin.checker, policy_id=row.pk, values={"notice_days": 6})
    row.refresh_from_db()
    assert row.editor_ids == [admin.pk, admin.checker.pk]


def test_a_user_who_only_looked_at_the_draft_may_activate_it(admin, make_user):
    outsider = grant(make_user(email="leave-outsider@example.com"), perms.ACTIVATE_POLICY)
    row = complete_draft(admin)
    assert (
        services.activate_policy(
            actor=outsider, policy_id=row.pk, reason="Independent check"
        ).status
        == "ACTIVE"
    )


def test_activation_without_the_permission_or_without_an_actor_is_denied(admin, nobody, reader):
    row = complete_draft(admin)
    for actor in (nobody, reader, None):
        with pytest.raises(LeavePermissionDenied):
            services.activate_policy(actor=actor, policy_id=row.pk, reason="x")
    row.refresh_from_db()
    assert row.status == "DRAFT" and row.params_digest == "" and row.activated_by is None
    assert not maker_checker_denials().exists()  # these were permission refusals, not maker-checker


def test_the_api_refuses_the_preparer_with_403_and_leaves_the_draft(client_for, admin):
    c = client_for(admin)
    created = c.post(
        f"{API}/policies/",
        {"leave_type": "CL", **COMPLETE, "effective_from": "2027-04-01"},
        format="json",
    )
    assert created.status_code == 201
    assert created.json()["you_prepared_or_edited"] is True
    pid = created.json()["id"]
    refused = c.post(f"{API}/policies/{pid}/activate/", {"reason": "Mine"}, format="json")
    assert refused.status_code == 403 and refused.json()["code"] == "leave_maker_checker"
    shown = c.get(f"{API}/policies/{pid}/").json()
    assert shown["status"] == "DRAFT" and shown["params_digest"] == ""
    other = client_for(admin.checker)
    assert other.get(f"{API}/policies/{pid}/").json()["you_prepared_or_edited"] is False
    assert (
        other.post(
            f"{API}/policies/{pid}/activate/", {"reason": "Checked"}, format="json"
        ).status_code
        == 200
    )


def test_the_database_refuses_activation_by_the_creator_through_sql(admin):
    row = complete_draft(admin)
    with pytest.raises(IntegrityError), transaction.atomic():
        sql(
            "UPDATE leave_policy_version SET status = 'ACTIVE', activated_by_id = %s, "
            "activated_at = now(), activation_reason = 'sql', params_digest = 'x' WHERE id = %s",
            [admin.pk, row.pk],
        )
    row.refresh_from_db()
    assert row.status == "DRAFT" and row.params_digest == ""


def test_the_database_refuses_activation_by_a_recorded_editor_through_sql(admin, make_user):
    editor = grant(make_user(email="leave-editor2@example.com"), perms.CONFIGURE_POLICY)
    row = complete_draft(admin)
    services.update_draft_policy(actor=editor, policy_id=row.pk, values={"notice_days": 5})
    with pytest.raises(IntegrityError), transaction.atomic():
        sql(
            "UPDATE leave_policy_version SET status = 'ACTIVE', activated_by_id = %s, "
            "activated_at = now(), activation_reason = 'sql', params_digest = 'x' WHERE id = %s",
            [editor.pk, row.pk],
        )
    row.refresh_from_db()
    assert row.status == "DRAFT"


def test_the_database_refuses_activation_without_an_activator(admin):
    row = complete_draft(admin)
    with pytest.raises(IntegrityError), transaction.atomic():
        sql(
            "UPDATE leave_policy_version SET status = 'ACTIVE', activated_by_id = NULL, "
            "activated_at = now(), activation_reason = 'sql', params_digest = 'x' WHERE id = %s",
            [row.pk],
        )


def test_the_database_accepts_a_different_activator_and_then_keeps_the_editors_fixed(admin):
    row = complete_draft(admin)
    sql(
        "UPDATE leave_policy_version SET status = 'ACTIVE', activated_by_id = %s, "
        "activated_at = now(), activation_reason = 'sql', params_digest = 'x' WHERE id = %s",
        [admin.checker.pk, row.pk],
    )
    row.refresh_from_db()
    assert row.status == "ACTIVE"
    with pytest.raises(IntegrityError), transaction.atomic():  # an active row never changes
        sql("UPDATE leave_policy_version SET editor_ids = '[]'::jsonb WHERE id = %s", [row.pk])


def test_a_failed_activation_does_not_partially_change_the_policy(admin):
    """Even an activation that fails late leaves no digest, activator or status behind."""
    other = complete_draft(admin.checker, start=date(2027, 9, 1))
    services.activate_policy(actor=admin, policy_id=other.pk, reason="Other maker")
    second = complete_draft(admin, start=date(2027, 12, 1))  # overlaps the active version
    with pytest.raises(PeriodOverlap):
        services.activate_policy(actor=admin.checker, policy_id=second.pk, reason="x")
    second.refresh_from_db()
    assert second.status == "DRAFT" and second.params_digest == "" and second.activated_at is None
    assert second.activated_by is None


def test_the_leave_year_activation_rule_is_unchanged(admin):
    """Maker-checker is the approved rule for policy versions only: the same user may still
    prepare and activate a leave-year configuration (this phase does not widen the rule)."""
    row = services.create_draft_year(
        actor=admin, values=year_values(), effective_from=date(2027, 4, 1)
    )
    assert services.activate_year(actor=admin, year_id=row.pk, reason="Set").status == "ACTIVE"


# --- working-day snapshot correction controls ---


def test_a_correction_needs_the_permission_a_reason_and_evidence(employee, admin, reader):
    original = services.create_working_day_snapshot(
        employee=employee, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30)
    )
    from apps.calendars.models import BusinessCalendar, CalendarDay

    CalendarDay.objects.create(
        calendar=BusinessCalendar.objects.get(code="COMPANY"),
        date=date(2026, 11, 10),
        kind="HOLIDAY",
        name="Late",
    )
    with pytest.raises(LeavePermissionDenied):
        services.correct_working_day_snapshot(
            actor=reader, snapshot_id=original.pk, reason="r", evidence="e"
        )
    with pytest.raises(LeavePermissionDenied):
        services.correct_working_day_snapshot(
            actor=None, snapshot_id=original.pk, reason="r", evidence="e"
        )
    for reason, evidence in (("", "e"), ("r", ""), ("  ", "e"), ("r", " ")):
        with pytest.raises(FieldValidationError):
            services.correct_working_day_snapshot(
                actor=admin, snapshot_id=original.pk, reason=reason, evidence=evidence
            )
    assert WorkingDaySnapshot.objects.count() == 1


def test_a_correction_that_changes_nothing_is_refused(employee, admin):
    original = services.create_working_day_snapshot(
        employee=employee, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30)
    )
    with pytest.raises(LeaveStateError):
        services.correct_working_day_snapshot(
            actor=admin, snapshot_id=original.pk, reason="Looked again", evidence="Ref 1"
        )
    assert WorkingDaySnapshot.objects.count() == 1


def test_the_database_requires_reason_evidence_and_an_author_on_a_correction(employee, admin):
    mine = services.create_working_day_snapshot(
        employee=employee, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30)
    )

    def attempt(**over):
        values = dict(
            employee=employee,
            period_start=mine.period_start,
            period_end=mine.period_end,
            metric_code="",
            calendar_snapshot=mine.calendar_snapshot,
            counted_dates=[],
            excluded_dates=[],
            leave_adjustments=[],
            eligible_working_days=0,
            digest="changed",
            supersedes=mine,
            correction_reason="r",
            correction_evidence="e",
            created_by=admin,
        )
        values.update(over)
        with pytest.raises(IntegrityError), transaction.atomic():
            WorkingDaySnapshot.objects.create(**values)

    attempt(correction_reason="")
    attempt(correction_evidence="")
    attempt(created_by=None)  # a correction is always attributable
    attempt(digest=mine.digest)  # and must change something
    assert WorkingDaySnapshot.objects.count() == 1


# --- editor history cannot be rewritten (database) ---


def test_the_database_refuses_to_remove_or_replace_recorded_editors(admin, make_user):
    editor = grant(make_user(email="leave-editor3@example.com"), perms.CONFIGURE_POLICY)
    row = complete_draft(admin)
    services.update_draft_policy(actor=editor, policy_id=row.pk, values={"notice_days": 5})
    row.refresh_from_db()
    assert row.editor_ids == [admin.pk, editor.pk]
    for new_value in ("'[]'", f"'[{admin.pk}]'", f"'[{editor.pk}]'", "'{}'", "'null'", "'7'"):
        with pytest.raises(IntegrityError), transaction.atomic():
            sql(
                f"UPDATE leave_policy_version SET editor_ids = {new_value}::jsonb WHERE id = %s",
                [row.pk],
            )
    row.refresh_from_db()
    assert row.editor_ids == [admin.pk, editor.pk]


def test_the_database_lets_the_editor_history_grow_and_keeps_the_creator(admin):
    row = complete_draft(admin)
    sql(
        "UPDATE leave_policy_version SET editor_ids = %s::jsonb WHERE id = %s",
        [f"[{admin.pk}, {admin.checker.pk}]", row.pk],
    )
    row.refresh_from_db()
    assert row.editor_ids == [admin.pk, admin.checker.pk]
    # growing the history also blocks the added user from activating (maker-checker)
    with pytest.raises(MakerCheckerViolation):
        services.activate_policy(actor=admin.checker, policy_id=row.pk, reason="x")


def test_the_database_requires_the_creator_in_the_history_of_a_new_draft(admin):
    for editors in ("[]", "[999999]", "{}"):
        with pytest.raises(IntegrityError), transaction.atomic():
            sql(
                "INSERT INTO leave_policy_version (leave_type_id, version, status, note, "
                "weekly_off_consumption, public_holiday_consumption, "
                "non_working_saturday_consumption, special_working_day_consumption, "
                "entitlement_method, lapse_rule, editor_ids, created_by_id, created_at, "
                "updated_at, activation_reason, params_digest, retirement_reason) "
                "SELECT id, 90, 'DRAFT', '', '', '', '', '', '', '', %s::jsonb, %s, now(), "
                "now(), '', '', '' FROM leave_type WHERE code = 'CL'",
                [editors, admin.pk],
            )
    assert not LeavePolicyVersion.objects.filter(version=90).exists()


def test_a_direct_sql_edit_that_skips_the_editor_record_is_not_attributed(admin):
    """Documented limitation, pinned so it is never mistaken for a guarantee: the database has
    no trustworthy identity of the application user, so a direct-SQL edit that does not append
    the editor goes through unattributed (the services always record the editor)."""
    row = complete_draft(admin)
    sql("UPDATE leave_policy_version SET notice_days = 11 WHERE id = %s", [row.pk])
    row.refresh_from_db()
    assert row.notice_days == 11 and row.editor_ids == [admin.pk]  # nobody else is recorded


def test_correction_refuses_a_stored_snapshot_whose_digest_no_longer_matches(employee, admin):
    from apps.leave.errors import SnapshotIntegrityError

    original = services.create_working_day_snapshot(
        employee=employee, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30)
    )
    assert services.verify_working_day_snapshot(original) == []
    # Tampering is impossible through the ORM or SQL (append-only trigger), so simulate a damaged
    # row by disabling that trigger inside this rolled-back test transaction only. PostgreSQL
    # refuses ALTER TABLE while deferred foreign-key checks of the insert above are pending, so
    # they are run first (this changes nothing about the data or the integrity check).
    sql("SET CONSTRAINTS ALL IMMEDIATE")
    sql("ALTER TABLE leave_working_day_snapshot DISABLE TRIGGER leave_working_day_snapshot_guard")
    sql(
        "UPDATE leave_working_day_snapshot SET counted_dates = '[]'::jsonb WHERE id = %s",
        [original.pk],
    )
    original.refresh_from_db()
    assert services.verify_working_day_snapshot(original)
    with pytest.raises(SnapshotIntegrityError):
        services.correct_working_day_snapshot(
            actor=admin, snapshot_id=original.pk, reason="Fix", evidence="Ref"
        )
    assert WorkingDaySnapshot.objects.count() == 1


# --- leave without pay: carry-forward is Not Applicable (stored false) ---

LWP_VALUES = {
    k: v
    for k, v in COMPLETE.items()
    if k not in ("entitlement_method", "annual_credit_days", "carry_forward_allowed", "lapse_rule")
}


def test_a_leave_without_pay_draft_stores_false_without_being_told(admin):
    row = services.create_draft_policy(
        actor=admin, leave_type_code="LWP", values=LWP_VALUES, effective_from=date(2027, 4, 1)
    )
    assert row.carry_forward_allowed is False
    assert policy.missing_for_activation(row, generates_balance=False) == {}
    edited = services.update_draft_policy(
        actor=admin, policy_id=row.pk, values={"carry_forward_allowed": None}
    )
    assert edited.carry_forward_allowed is False
    with pytest.raises(FieldValidationError) as refused:
        services.update_draft_policy(
            actor=admin, policy_id=row.pk, values={"carry_forward_allowed": True}
        )
    assert "carry_forward_allowed" in refused.value.fields
    row.refresh_from_db()
    assert row.carry_forward_allowed is False


def test_a_complete_leave_without_pay_policy_activates_by_a_checker(admin):
    row = services.create_draft_policy(
        actor=admin, leave_type_code="LWP", values=LWP_VALUES, effective_from=date(2027, 4, 1)
    )
    done = services.activate_policy(actor=admin.checker, policy_id=row.pk, reason="Checked LWP")
    assert done.status == "ACTIVE" and done.carry_forward_allowed is False
    assert done.params_digest == policy.digest_of(policy.policy_payload(done, "LWP"))
    assert services.resolve_policy("LWP", date(2027, 6, 1)).version.pk == row.pk
    with pytest.raises(IntegrityError), transaction.atomic():  # an active row never changes
        sql("UPDATE leave_policy_version SET carry_forward_allowed = TRUE WHERE id = %s", [row.pk])


def test_the_maker_still_cannot_activate_a_leave_without_pay_policy(admin):
    row = services.create_draft_policy(
        actor=admin, leave_type_code="LWP", values=LWP_VALUES, effective_from=date(2027, 4, 1)
    )
    with pytest.raises(MakerCheckerViolation):
        services.activate_policy(actor=admin, policy_id=row.pk, reason="mine")


def test_the_api_returns_false_for_leave_without_pay_and_refuses_true(client_for, admin):
    c = client_for(admin)
    created = c.post(
        f"{API}/policies/",
        {"leave_type": "LWP", **LWP_VALUES, "effective_from": "2027-04-01"},
        format="json",
    )
    assert created.status_code == 201, created.content
    body = created.json()
    assert body["carry_forward_allowed"] is False and body["missing_for_activation"] == {}
    assert body["entitlement_method"] == "" and body["annual_credit_days"] is None
    bad = c.patch(f"{API}/policies/{body['id']}/", {"carry_forward_allowed": True}, format="json")
    assert bad.status_code == 400 and "carry_forward_allowed" in bad.json()["fields"]
    null = c.patch(f"{API}/policies/{body['id']}/", {"carry_forward_allowed": None}, format="json")
    assert null.status_code == 200 and null.json()["carry_forward_allowed"] is False
    ok = client_for(admin.checker).post(
        f"{API}/policies/{body['id']}/activate/", {"reason": "Checked"}, format="json"
    )
    assert ok.status_code == 200 and ok.json()["status"] == "ACTIVE"
    assert ok.json()["carry_forward_allowed"] is False


def test_other_leave_types_keep_their_configurable_carry_forward_through_the_api(client_for, admin):
    c = client_for(admin)
    for code in ("CL", "SL", "EL"):
        created = c.post(f"{API}/policies/", {"leave_type": code}, format="json").json()
        assert created["carry_forward_allowed"] is None
        assert "carry_forward_allowed" in created["missing_for_activation"]
        yes = c.patch(
            f"{API}/policies/{created['id']}/",
            {
                "carry_forward_allowed": True,
                "carry_forward_limit_days": "5",
                "carry_forward_expiry_months": 2,
            },
            format="json",
        )
        assert yes.status_code == 200 and yes.json()["carry_forward_allowed"] is True
        no = c.patch(
            f"{API}/policies/{created['id']}/",
            {
                "carry_forward_allowed": False,
                "carry_forward_limit_days": None,
                "carry_forward_expiry_months": None,
            },
            format="json",
        )
        assert no.status_code == 200 and no.json()["carry_forward_allowed"] is False


# --- migration 0004: PostgreSQL itself keeps leave-without-pay carry-forward at FALSE ---

LWP_MESSAGE = "leave without pay stores carry-forward as false"


def insert_policy(code, carry, creator, *, version=90, status="DRAFT"):
    """A raw INSERT of a policy version (the way a direct-SQL writer would do it)."""
    import json

    sql(
        "INSERT INTO leave_policy_version (leave_type_id, version, status, note, "
        "weekly_off_consumption, public_holiday_consumption, non_working_saturday_consumption, "
        "special_working_day_consumption, entitlement_method, lapse_rule, carry_forward_allowed, "
        "editor_ids, created_by_id, created_at, updated_at, activation_reason, params_digest, "
        "retirement_reason) SELECT id, %s, %s, '', '', '', '', '', '', '', %s, %s::jsonb, %s, "
        "now(), now(), '', '', '' FROM leave_type WHERE code = %s",
        [version, status, carry, json.dumps([creator.pk]), creator.pk, code],
    )
    return LeavePolicyVersion.objects.get(leave_type__code=code, version=version)


def test_lwp_insert_with_false_succeeds(admin):
    row = insert_policy("LWP", False, admin)
    assert row.carry_forward_allowed is False and row.status == "DRAFT"


@pytest.mark.parametrize("carry", [True, None])
def test_lwp_insert_with_true_or_null_is_refused_by_postgresql(admin, carry):
    with pytest.raises(IntegrityError, match=LWP_MESSAGE), transaction.atomic():
        insert_policy("LWP", carry, admin)
    assert not LeavePolicyVersion.objects.filter(leave_type__code="LWP", version=90).exists()


@pytest.mark.parametrize("new_value", ["TRUE", "NULL"])
def test_lwp_draft_update_to_true_or_null_is_refused_by_postgresql(admin, new_value):
    row = insert_policy("LWP", False, admin)
    with pytest.raises(IntegrityError, match=LWP_MESSAGE), transaction.atomic():
        sql(
            f"UPDATE leave_policy_version SET carry_forward_allowed = {new_value} WHERE id = %s",
            [row.pk],
        )
    row.refresh_from_db()
    assert row.carry_forward_allowed is False


def test_lwp_draft_update_that_keeps_false_succeeds(admin):
    row = insert_policy("LWP", False, admin)
    sql(
        "UPDATE leave_policy_version SET note = 'edited', carry_forward_allowed = FALSE, "
        "notice_days = 3 WHERE id = %s",
        [row.pk],
    )
    row.refresh_from_db()
    assert row.note == "edited" and row.notice_days == 3 and row.carry_forward_allowed is False


def test_lwp_activation_by_sql_cannot_bypass_the_rule(admin):
    """The only way to hold a non-FALSE value on an LWP draft is to switch the guard off first
    (inside this rolled-back test transaction); the guard, back on, still refuses the activation."""
    row = services.create_draft_policy(
        actor=admin, leave_type_code="LWP", values=LWP_VALUES, effective_from=date(2027, 4, 1)
    )
    assert row.carry_forward_allowed is False
    sql("SET CONSTRAINTS ALL IMMEDIATE")
    for stored in ("NULL", "TRUE"):
        sql("ALTER TABLE leave_policy_version DISABLE TRIGGER leave_policy_version_guard")
        sql(
            f"UPDATE leave_policy_version SET carry_forward_allowed = {stored} WHERE id = %s",
            [row.pk],
        )
        sql("ALTER TABLE leave_policy_version ENABLE TRIGGER leave_policy_version_guard")
        with (
            pytest.raises(IntegrityError, match=LWP_MESSAGE + ".*activation"),
            transaction.atomic(),
        ):
            sql(
                "UPDATE leave_policy_version SET status = 'ACTIVE', activated_by_id = %s, "
                "activated_at = now(), activation_reason = 'sql', params_digest = 'x' "
                "WHERE id = %s",
                [admin.checker.pk, row.pk],
            )
        row.refresh_from_db()
        assert row.status == "DRAFT" and row.params_digest == ""


def test_a_valid_lwp_policy_still_activates_by_a_different_checker_in_sql_and_the_service(admin):
    first = services.create_draft_policy(
        actor=admin,
        leave_type_code="LWP",
        values=LWP_VALUES,
        effective_from=date(2027, 4, 1),
        effective_to=date(2027, 12, 31),
    )
    sql(
        "UPDATE leave_policy_version SET status = 'ACTIVE', activated_by_id = %s, "
        "activated_at = now(), activation_reason = 'sql', params_digest = 'x' WHERE id = %s",
        [admin.checker.pk, first.pk],
    )
    first.refresh_from_db()
    assert first.status == "ACTIVE" and first.carry_forward_allowed is False
    second = services.create_draft_policy(
        actor=admin, leave_type_code="LWP", values=LWP_VALUES, effective_from=date(2028, 1, 1)
    )
    done = services.activate_policy(actor=admin.checker, policy_id=second.pk, reason="Checked")
    assert done.status == "ACTIVE" and done.carry_forward_allowed is False


def test_maker_checker_still_fires_for_leave_without_pay(admin):
    row = services.create_draft_policy(
        actor=admin, leave_type_code="LWP", values=LWP_VALUES, effective_from=date(2027, 4, 1)
    )
    with (
        pytest.raises(IntegrityError, match="different user than the one who prepared"),
        transaction.atomic(),
    ):
        sql(
            "UPDATE leave_policy_version SET status = 'ACTIVE', activated_by_id = %s, "
            "activated_at = now(), activation_reason = 'sql', params_digest = 'x' WHERE id = %s",
            [admin.pk, row.pk],
        )
    with pytest.raises(MakerCheckerViolation):
        services.activate_policy(actor=admin, policy_id=row.pk, reason="mine")
    row.refresh_from_db()
    assert row.status == "DRAFT"


@pytest.mark.parametrize("code", ["CL", "SL", "EL"])
def test_balance_leave_types_keep_every_carry_forward_value(admin, code):
    for version, carry in ((91, True), (92, False), (93, None)):
        row = insert_policy(code, carry, admin, version=version)
        assert row.carry_forward_allowed is carry
    row = LeavePolicyVersion.objects.get(leave_type__code=code, version=93)
    for new_value in ("TRUE", "FALSE", "NULL"):
        sql(
            f"UPDATE leave_policy_version SET carry_forward_allowed = {new_value} WHERE id = %s",
            [row.pk],
        )
    row.refresh_from_db()
    assert row.carry_forward_allowed is None


def test_existing_editor_history_and_immutability_guards_still_work_for_lwp(admin):
    row = insert_policy("LWP", False, admin)
    with pytest.raises(IntegrityError, match="editor history"), transaction.atomic():
        sql("UPDATE leave_policy_version SET editor_ids = '[]'::jsonb WHERE id = %s", [row.pk])
    with pytest.raises(IntegrityError, match="identity"), transaction.atomic():
        sql("UPDATE leave_policy_version SET version = 91 WHERE id = %s", [row.pk])
    with pytest.raises(IntegrityError, match="created as a DRAFT"), transaction.atomic():
        insert_policy("LWP", False, admin, version=92, status="ACTIVE")
    # an activated LWP version is still frozen, never deletable, and end-dated once only
    done = services.create_draft_policy(
        actor=admin, leave_type_code="LWP", values=LWP_VALUES, effective_from=date(2027, 4, 1)
    )
    services.activate_policy(actor=admin.checker, policy_id=done.pk, reason="Checked")
    with pytest.raises(IntegrityError, match="end-dated once or retired"), transaction.atomic():
        sql("UPDATE leave_policy_version SET note = 'edit' WHERE id = %s", [done.pk])
    with pytest.raises(IntegrityError, match="only a DRAFT"), transaction.atomic():
        sql("DELETE FROM leave_policy_version WHERE id = %s", [done.pk])
    services.end_date_policy(
        actor=admin, policy_id=done.pk, effective_to=date(2027, 12, 31), reason="Ends"
    )
    with pytest.raises(LeaveStateError):
        services.end_date_policy(
            actor=admin, policy_id=done.pk, effective_to=date(2027, 11, 30), reason="again"
        )


# --- correcting a snapshot never silently drops data (WRITTEN; NOT RUN under the data-preservation
# authorisation: these need the database) ---


def _snapshot_with_all_three(employee, admin):
    """Two excluded dates, one full-day leave and two half-day leaves, as the original."""
    return services.create_working_day_snapshot(
        employee=employee,
        period_start=date(2026, 11, 1),
        period_end=date(2026, 11, 30),
        metric_code="RM_R08",
        actor=admin,
        exclusions={date(2026, 11, 2): "Joined later", date(2026, 11, 3): "Training"},
        leave_adjustments=[
            {"date": date(2026, 11, 4), "kind": "FULL", "reference": "L-1"},
            {"date": date(2026, 11, 5), "kind": "HALF", "slot": "FIRST_HALF", "reference": "L-2"},
            {"date": date(2026, 11, 6), "kind": "HALF", "slot": "SECOND_HALF", "reference": "L-3"},
        ],
    )


def _correct(admin, original, **supplied):
    return services.correct_working_day_snapshot(
        actor=admin, snapshot_id=original.pk, reason="Data fix", evidence="Ref 1", **supplied
    )


def _parts(row):
    return (
        [r["date"] for r in row.excluded_dates],
        [r["date"] for r in row.leave_adjustments if r["kind"] == "FULL"],
        [r["date"] for r in row.leave_adjustments if r["kind"] == "HALF"],
    )


ALL_THREE = (["2026-11-02", "2026-11-03"], ["2026-11-04"], ["2026-11-05", "2026-11-06"])


def test_a_correction_that_changes_one_excluded_date_keeps_every_leave_adjustment(employee, admin):
    original = _snapshot_with_all_three(employee, admin)
    assert _parts(original) == ALL_THREE
    fixed = _correct(
        admin, original, exclusions={date(2026, 11, 2): "Joined later", date(2026, 11, 9): "Moved"}
    )
    assert _parts(fixed) == (
        ["2026-11-02", "2026-11-09"],
        ["2026-11-04"],
        ["2026-11-05", "2026-11-06"],
    )
    assert fixed.leave_adjustments == original.leave_adjustments  # nothing else was touched
    assert fixed.supersedes == original


def test_omitted_exclusions_full_day_and_half_day_are_each_preserved(employee, admin):
    original = _snapshot_with_all_three(employee, admin)
    only_full = _correct(admin, original, full_day_leave=[])
    assert _parts(only_full)[0] == ALL_THREE[0] and _parts(only_full)[2] == ALL_THREE[2]
    only_half = _correct(admin, only_full, half_day_leave=[])
    assert _parts(only_half) == (ALL_THREE[0], [], [])  # the exclusions were kept twice over
    replaced = _correct(admin, only_half, exclusions={date(2026, 11, 9): "New"})
    assert _parts(replaced) == (["2026-11-09"], [], [])  # cleared categories stay cleared


def test_an_explicit_empty_exclusions_clears_only_the_exclusions(employee, admin):
    original = _snapshot_with_all_three(employee, admin)
    fixed = _correct(admin, original, exclusions={})
    assert _parts(fixed) == ([], ALL_THREE[1], ALL_THREE[2])


def test_an_explicit_empty_full_day_leave_clears_only_the_full_day_leave(employee, admin):
    original = _snapshot_with_all_three(employee, admin)
    fixed = _correct(admin, original, full_day_leave=[])
    assert _parts(fixed) == (ALL_THREE[0], [], ALL_THREE[2])


def test_an_explicit_empty_half_day_leave_clears_only_the_half_day_leave(employee, admin):
    original = _snapshot_with_all_three(employee, admin)
    fixed = _correct(admin, original, half_day_leave=[])
    assert _parts(fixed) == (ALL_THREE[0], ALL_THREE[1], [])


def test_replacing_one_category_preserves_the_other_two(employee, admin):
    original = _snapshot_with_all_three(employee, admin)
    fixed = _correct(
        admin, original, full_day_leave=[{"date": date(2026, 11, 9), "reference": "L-9"}]
    )
    assert _parts(fixed) == (ALL_THREE[0], ["2026-11-09"], ALL_THREE[2])
    again = _correct(
        admin, fixed, half_day_leave=[{"date": date(2026, 11, 10), "slot": "FIRST_HALF"}]
    )
    assert _parts(again) == (ALL_THREE[0], ["2026-11-09"], ["2026-11-10"])


def test_the_eligible_days_are_recalculated_after_preservation_and_replacement(employee, admin):
    original = _snapshot_with_all_three(employee, admin)
    counted = len(original.counted_dates)
    # counted dates minus 2 exclusions already removed; then 1 full day and 2 half days
    assert original.eligible_working_days == Decimal(counted) - Decimal("1") - Decimal("1.0")
    cleared = _correct(admin, original, exclusions={})
    assert len(cleared.counted_dates) == counted + 2
    assert cleared.eligible_working_days == Decimal(counted + 2) - Decimal("2.0")
    replaced = _correct(admin, cleared, half_day_leave=[])
    assert replaced.eligible_working_days == Decimal(counted + 2) - Decimal("1")
    assert replaced.eligible_working_days == (Decimal(len(replaced.counted_dates)) - Decimal("1"))


def test_the_correction_supersedes_the_original_which_stays_immutable(employee, admin):
    original = _snapshot_with_all_three(employee, admin)
    before = (
        original.digest,
        list(original.excluded_dates),
        list(original.leave_adjustments),
        list(original.counted_dates),
        original.eligible_working_days,
    )
    fixed = _correct(admin, original, exclusions={})
    assert fixed.supersedes_id == original.pk and fixed.pk != original.pk
    original.refresh_from_db()
    assert (
        original.digest,
        list(original.excluded_dates),
        list(original.leave_adjustments),
        list(original.counted_dates),
        original.eligible_working_days,
    ) == before
    assert (
        services.current_working_day_snapshot(
            employee, date(2026, 11, 1), date(2026, 11, 30), metric_code="RM_R08"
        )
        == fixed
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        sql("UPDATE leave_working_day_snapshot SET metric_code = 'x' WHERE id = %s", [original.pk])
    assert services.verify_working_day_snapshot(original) == []
    assert services.verify_working_day_snapshot(fixed) == []


def test_both_digests_and_what_happened_to_each_category_are_audited(employee, admin):
    original = _snapshot_with_all_three(employee, admin)
    fixed = _correct(admin, original, half_day_leave=[])
    log = AuditLog.objects.filter(action="leave.working_days_snapshot_corrected").get()
    assert log.old_value["digest"] == original.digest and log.new_value["digest"] == fixed.digest
    assert log.old_value["snapshot_id"] == original.pk and log.new_value["snapshot_id"] == fixed.pk
    assert log.new_value["categories"] == {
        "exclusions": "preserved",
        "full_day_leave": "preserved",
        "half_day_leave": "cleared",
    }
    assert log.new_value["counts"] == {"excluded": 2, "leave_adjustments": 1}
    assert log.new_value["reason"] == "Data fix" and log.new_value["evidence"] == "Ref 1"


def test_none_and_mixed_forms_are_refused_and_write_nothing(employee, admin):
    original = _snapshot_with_all_three(employee, admin)
    for kwargs, field in (
        ({"exclusions": None}, "exclusions"),
        ({"full_day_leave": None}, "full_day_leave"),
        ({"half_day_leave": None}, "half_day_leave"),
        ({"leave_adjustments": [], "full_day_leave": []}, "leave_adjustments"),
    ):
        with pytest.raises(FieldValidationError) as caught:
            _correct(admin, original, **kwargs)
        assert field in caught.value.fields
    assert WorkingDaySnapshot.objects.count() == 1
    assert not AuditLog.objects.filter(action="leave.working_days_snapshot_corrected").exists()


def test_a_preserved_item_the_calendar_no_longer_counts_is_refused_not_dropped(employee, admin):
    from apps.calendars.models import BusinessCalendar, CalendarDay

    original = _snapshot_with_all_three(employee, admin)
    CalendarDay.objects.create(
        calendar=BusinessCalendar.objects.get(code="COMPANY"),
        date=date(2026, 11, 4),
        kind="HOLIDAY",
        name="Declared late",
    )
    with pytest.raises(FieldValidationError) as caught:
        _correct(admin, original, exclusions={})
    assert "kept from the original snapshot" in str(caught.value.fields)
    assert WorkingDaySnapshot.objects.count() == 1
    fixed = _correct(admin, original, exclusions={}, full_day_leave=[])  # explicit choice works
    assert _parts(fixed)[1] == []


def test_integrity_authorization_and_the_no_change_refusal_are_unchanged(employee, admin, reader):
    original = _snapshot_with_all_three(employee, admin)
    with pytest.raises(LeavePermissionDenied):
        services.correct_working_day_snapshot(
            actor=reader, snapshot_id=original.pk, reason="r", evidence="e", exclusions={}
        )
    with pytest.raises(LeaveStateError):  # nothing supplied: the same digest, so no new snapshot
        _correct(admin, original)
    with pytest.raises(LeaveStateError):  # the supplied values equal the stored ones
        _correct(
            admin,
            original,
            exclusions={date(2026, 11, 2): "Joined later", date(2026, 11, 3): "Training"},
        )
    assert WorkingDaySnapshot.objects.count() == 1


# --- closeout: PATCH never ignores leave_type; the correction permission is not a configuration
# permission (WRITTEN to run on the disposable PostgreSQL verification) ---


def test_a_patch_that_names_the_leave_type_is_refused_and_changes_nothing(client_for, admin):
    draft = complete_draft(admin)
    c = client_for(admin)
    before = AuditLog.objects.filter(action="leave.policy_updated").count()
    for code in ("SL", "CL"):  # a different type and the type it already has: both are refused
        refused = c.patch(
            f"{API}/policies/{draft.pk}/", {"leave_type": code, "notice_days": 9}, format="json"
        )
        assert refused.status_code == 400, refused.content
        assert "leave_type" in refused.json()["fields"]
    draft.refresh_from_db()
    assert draft.notice_days == COMPLETE["notice_days"] and draft.leave_type.code == "CL"
    assert AuditLog.objects.filter(action="leave.policy_updated").count() == before
    ok = c.patch(f"{API}/policies/{draft.pk}/", {"notice_days": 9}, format="json")
    assert ok.status_code == 200 and ok.json()["notice_days"] == 9  # valid PATCH is unchanged


def test_a_correction_only_user_cannot_read_the_configuration_api(client_for, make_user, reader):
    corrector = grant(make_user(email="leave-corrector@example.com"), perms.CORRECT_WORKING_DAYS)
    c = client_for(corrector)
    for path in ("/types/", "/policies/", "/years/"):
        assert c.get(f"{API}{path}").status_code == 403, path
    viewer = client_for(reader)
    for path in ("/types/", "/policies/", "/years/"):
        assert viewer.get(f"{API}{path}").status_code == 200, path
    assert perms.CORRECT_WORKING_DAYS in perms.ALL
    assert perms.CORRECT_WORKING_DAYS not in perms.READERS


def test_a_correction_only_user_can_still_correct_a_snapshot(employee, make_user, admin):
    corrector = grant(make_user(email="leave-corrector2@example.com"), perms.CORRECT_WORKING_DAYS)
    original = _snapshot_with_all_three(employee, admin)
    fixed = services.correct_working_day_snapshot(
        actor=corrector, snapshot_id=original.pk, reason="Data fix", evidence="Ref 1", exclusions={}
    )
    assert fixed.supersedes_id == original.pk


# --- leave-year end dates: only the last day of a leave year of the configuration's own pattern
# (WRITTEN, NOT RUN under the boundary-validation authorisation: these need the database) ---

CALENDAR_YEAR = {
    "year_start_month": 1,
    "year_start_day": 1,
    "year_end_month": 12,
    "year_end_day": 31,
}
MARCH_FEBRUARY = {
    "year_start_month": 3,
    "year_start_day": 1,
    "year_end_month": 2,
    "year_end_day": 28,
}


def active_year(admin, values=None, start=date(2027, 4, 1), end=None):
    row = services.create_draft_year(
        actor=admin, values=values or year_values(), effective_from=start, effective_to=end
    )
    return services.activate_year(actor=admin, year_id=row.pk, reason="Set")


def year_audit(action):
    return AuditLog.objects.filter(action=action).count()


def test_a_draft_may_end_on_its_own_year_boundary_only(admin):
    ok = services.create_draft_year(
        actor=admin,
        values=year_values(),
        effective_from=date(2027, 4, 1),
        effective_to=date(2028, 3, 31),
    )
    assert ok.effective_to == date(2028, 3, 31)
    calendar = services.create_draft_year(
        actor=admin,
        values=CALENDAR_YEAR,
        effective_from=date(2027, 1, 1),
        effective_to=date(2027, 12, 31),
    )
    assert calendar.effective_to == date(2027, 12, 31)
    for values, start, bad in (
        (year_values(), date(2027, 4, 1), date(2027, 12, 15)),
        (CALENDAR_YEAR, date(2027, 1, 1), date(2027, 7, 15)),
    ):
        before_rows = LeaveYearConfig.objects.count()
        before_audit = year_audit("leave.year_created")
        with pytest.raises(FieldValidationError) as caught:
            services.create_draft_year(
                actor=admin, values=values, effective_from=start, effective_to=bad
            )
        assert "effective_to" in caught.value.fields
        assert LeaveYearConfig.objects.count() == before_rows  # nothing was saved
        assert year_audit("leave.year_created") == before_audit


def test_a_draft_update_is_checked_and_a_refusal_changes_nothing(admin):
    row = services.create_draft_year(
        actor=admin, values=year_values(), effective_from=date(2027, 4, 1)
    )
    updates = year_audit("leave.year_updated")
    with pytest.raises(FieldValidationError) as caught:
        services.update_draft_year(actor=admin, year_id=row.pk, effective_to=date(2027, 12, 15))
    assert "effective_to" in caught.value.fields
    row.refresh_from_db()
    assert row.effective_to is None and year_audit("leave.year_updated") == updates
    fixed = services.update_draft_year(actor=admin, year_id=row.pk, effective_to=date(2028, 3, 31))
    assert fixed.effective_to == date(2028, 3, 31)
    # changing the PATTERN of a draft that already has an end date is checked against the new one
    with pytest.raises(FieldValidationError) as caught:
        services.update_draft_year(
            actor=admin, year_id=row.pk, values=CALENDAR_YEAR, effective_from=date(2027, 1, 1)
        )
    assert "effective_to" in caught.value.fields
    row.refresh_from_db()
    assert row.year_start_month == 4 and row.effective_to == date(2028, 3, 31)


def test_end_dating_an_active_year_needs_its_year_boundary(admin):
    row = active_year(admin)
    ended = year_audit("leave.year_end_dated")
    for bad in (date(2027, 12, 31), date(2028, 3, 30), date(2027, 6, 15)):
        with pytest.raises(FieldValidationError) as caught:
            services.end_date_year(actor=admin, year_id=row.pk, effective_to=bad, reason="x")
        assert "effective_to" in caught.value.fields
        assert "separate approved process" in caught.value.fields["effective_to"][0]
    row.refresh_from_db()  # a refusal wrote nothing: still open-ended, no audit row, no stamps
    assert row.effective_to is None and row.ended_at is None and row.ended_by_id is None
    assert year_audit("leave.year_end_dated") == ended
    done = services.end_date_year(
        actor=admin, year_id=row.pk, effective_to=date(2028, 3, 31), reason="Year closes"
    )
    assert done.effective_to == date(2028, 3, 31) and done.ended_by_id == admin.pk
    assert year_audit("leave.year_end_dated") == ended + 1
    with pytest.raises(LeaveStateError):  # still only once
        services.end_date_year(
            actor=admin, year_id=row.pk, effective_to=date(2028, 3, 31), reason="again"
        )


def test_a_calendar_year_ends_on_31_december_and_the_existing_ordering_still_applies(admin):
    row = active_year(admin, CALENDAR_YEAR, start=date(2027, 1, 1))
    with pytest.raises(FieldValidationError):
        services.end_date_year(
            actor=admin, year_id=row.pk, effective_to=date(2027, 7, 15), reason="x"
        )
    with pytest.raises(FieldValidationError) as caught:  # before the start: the ordering message
        services.end_date_year(
            actor=admin, year_id=row.pk, effective_to=date(2026, 12, 31), reason="x"
        )
    assert "on or after the start" in caught.value.fields["effective_to"][0]
    done = services.end_date_year(
        actor=admin, year_id=row.pk, effective_to=date(2027, 12, 31), reason="Closes"
    )
    assert done.effective_to == date(2027, 12, 31)


def test_leap_year_february_boundaries_follow_the_year_being_ended(admin):
    row = active_year(admin, MARCH_FEBRUARY, start=date(2027, 3, 1))
    with pytest.raises(FieldValidationError):  # 2028 is a leap year: its last day is 29 February
        services.end_date_year(
            actor=admin, year_id=row.pk, effective_to=date(2028, 2, 28), reason="x"
        )
    done = services.end_date_year(
        actor=admin, year_id=row.pk, effective_to=date(2028, 2, 29), reason="Leap year end"
    )
    assert done.effective_to == date(2028, 2, 29)
    common = active_year(admin, MARCH_FEBRUARY, start=date(2030, 3, 1))
    done = services.end_date_year(
        actor=admin, year_id=common.pk, effective_to=date(2031, 2, 28), reason="Common year end"
    )
    assert done.effective_to == date(2031, 2, 28)


def test_the_api_returns_a_field_error_for_a_mid_year_end_date_and_saves_nothing(client_for, admin):
    row = active_year(admin)
    c = client_for(admin)
    refused = c.post(
        f"{API}/years/{row.pk}/end-date/",
        {"effective_to": "2027-12-15", "reason": "Mid-year"},
        format="json",
    )
    assert refused.status_code == 400 and "effective_to" in refused.json()["fields"]
    assert c.get(f"{API}/years/{row.pk}/").json()["effective_to"] is None
    draft = c.post(
        f"{API}/years/",
        {**year_values(), "effective_from": "2027-04-01", "effective_to": "2027-12-15"},
        format="json",
    )
    assert draft.status_code == 400 and "effective_to" in draft.json()["fields"]
    ok = c.post(
        f"{API}/years/{row.pk}/end-date/",
        {"effective_to": "2028-03-31", "reason": "Year closes"},
        format="json",
    )
    assert ok.status_code == 200 and ok.json()["effective_to"] == "2028-03-31"


def test_leave_policy_versions_may_still_end_mid_year(admin):
    row = active_policy(admin)
    ended = services.end_date_policy(
        actor=admin, policy_id=row.pk, effective_to=date(2027, 12, 15), reason="Mid-year"
    )
    assert ended.effective_to == date(2027, 12, 15)
    assert services.resolve_policy("CL", date(2027, 12, 15)).configured
    assert services.resolve_policy("CL", date(2027, 12, 16)).state == policy.UNCONFIGURED


# --- leave-year discard, end-date and retirement (each needs its permission, a reason, a state) ---


def test_a_leave_year_draft_is_discarded_only_with_a_reason_and_an_active_one_never(admin, reader):
    draft = services.create_draft_year(actor=admin, values=year_values())
    with pytest.raises(LeavePermissionDenied):
        services.delete_draft_year(actor=reader, year_id=draft.pk, reason="Not mine")
    with pytest.raises(FieldValidationError) as refused:
        services.delete_draft_year(actor=admin, year_id=draft.pk, reason="  ")
    assert "reason" in refused.value.fields
    assert LeaveYearConfig.objects.filter(pk=draft.pk).exists()  # a refusal changes nothing
    services.delete_draft_year(actor=admin, year_id=draft.pk, reason="Entered by mistake")
    assert not LeaveYearConfig.objects.filter(pk=draft.pk).exists()
    assert AuditLog.objects.filter(action="leave.year_draft_discarded").count() == 1
    with pytest.raises(LeaveNotFound):
        services.delete_draft_year(actor=admin, year_id=draft.pk, reason="Again")
    active = active_year(admin)
    with pytest.raises(LeaveStateError):
        services.delete_draft_year(actor=admin, year_id=active.pk, reason="Not a draft")
    assert LeaveYearConfig.objects.get(pk=active.pk).status == "ACTIVE"


def test_end_dating_a_leave_year_needs_a_day_an_active_row_and_happens_once(admin):
    draft = services.create_draft_year(actor=admin, values=year_values())
    with pytest.raises(LeaveStateError):
        services.end_date_year(
            actor=admin, year_id=draft.pk, effective_to=date(2028, 3, 31), reason="x"
        )
    row = active_year(admin)
    with pytest.raises(FieldValidationError) as refused:
        services.end_date_year(actor=admin, year_id=row.pk, effective_to=None, reason="New terms")
    assert "effective_to" in refused.value.fields
    services.end_date_year(
        actor=admin, year_id=row.pk, effective_to=date(2028, 3, 31), reason="New terms"
    )
    with pytest.raises(LeaveStateError):
        services.end_date_year(
            actor=admin, year_id=row.pk, effective_to=date(2029, 3, 31), reason="Again"
        )
    assert LeaveYearConfig.objects.get(pk=row.pk).effective_to == date(2028, 3, 31)


def test_retiring_a_leave_year_needs_the_activate_permission_a_reason_and_an_active_row(
    admin, make_user
):
    row = active_year(admin)
    configurer = grant(
        make_user(email="leave-year-cfg@example.com"),
        perms.VIEW_CONFIGURATION,
        perms.CONFIGURE_YEAR,
    )
    with pytest.raises(LeavePermissionDenied):  # configuring is not activating or retiring
        services.retire_year(actor=configurer, year_id=row.pk, reason="Replaced")
    with pytest.raises(FieldValidationError) as refused:
        services.retire_year(actor=admin.checker, year_id=row.pk, reason="")
    assert "reason" in refused.value.fields
    assert services.resolve_year(date(2027, 6, 1)).configured  # still in force after refusals
    done = services.retire_year(actor=admin.checker, year_id=row.pk, reason="Replaced")
    assert done.status == "RETIRED" and done.retirement_reason == "Replaced"
    assert done.retired_by == admin.checker and done.retired_at is not None
    # retired: no longer resolves, and there is no fallback to any other configuration
    assert services.resolve_year(date(2027, 6, 1)).state == policy.UNCONFIGURED
    assert AuditLog.objects.filter(action="leave.year_retired").count() == 1
    with pytest.raises(LeaveStateError):
        services.retire_year(actor=admin.checker, year_id=row.pk, reason="Again")
    draft = services.create_draft_year(actor=admin, values=year_values())
    with pytest.raises(LeaveStateError):
        services.retire_year(actor=admin.checker, year_id=draft.pk, reason="Not active")


def test_end_dating_a_policy_needs_a_valid_day_inside_an_active_version_and_happens_once(admin):
    draft = complete_draft(admin, code="SL")
    with pytest.raises(LeaveStateError):  # a draft is not in force, so it has nothing to end
        services.end_date_policy(
            actor=admin.checker, policy_id=draft.pk, effective_to=date(2028, 3, 31), reason="x"
        )
    row = active_policy(admin)
    for bad, why in ((None, "missing"), ("31-03-2028", "not ISO"), (date(2027, 3, 31), "early")):
        with pytest.raises(FieldValidationError) as refused:
            services.end_date_policy(
                actor=admin.checker, policy_id=row.pk, effective_to=bad, reason="New terms"
            )
        assert "effective_to" in refused.value.fields, why
    services.end_date_policy(
        actor=admin.checker, policy_id=row.pk, effective_to=date(2028, 3, 31), reason="New terms"
    )
    with pytest.raises(LeaveStateError):
        services.end_date_policy(
            actor=admin.checker, policy_id=row.pk, effective_to=date(2029, 3, 31), reason="Again"
        )
    assert LeavePolicyVersion.objects.get(pk=row.pk).effective_to == date(2028, 3, 31)
