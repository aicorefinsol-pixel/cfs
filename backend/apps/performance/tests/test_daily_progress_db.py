# ruff: noqa: F811  (the shared fixtures are imported, then requested by name)
"""Daily Progress on a migrated PostgreSQL database: the owner-approved formula over the real
monthly KRA targets, the verified business records, the company calendar and the Leave module's
approved leave; unsupported KPIs; the append-only day-close snapshots and their behaviour when
leave is approved retroactively.

Month: June 2027 (24 company working days, see daily_progress_support). RM_KRA v1: R01 SIP booked
200000 per month; R08 outbound calls 20 per working day (480 over 24 days)."""

from datetime import date

import pytest
from django.db import IntegrityError, connection, transaction

from apps.audit.models import AuditLog
from apps.calendars import services as calendar
from apps.calendars.models import BusinessCalendar, CalendarDay, DayKind
from apps.core.errors import ConflictError, FieldValidationError
from apps.leave import services as leave_services
from apps.performance import daily_progress as daily
from apps.performance.models import ApprovedLeave, DailyProgressRecord
from apps.performance.tests.daily_progress_support import (  # noqa: F401
    AFTER_MONTH,
    FULL_LEAVE,
    HALF_LEAVE,
    HOLIDAY,
    PENDING,
    REJECTED,
    SAT_OFF,
    SAT_WORKING,
    SUN,
    approve,
    at,
    cast,
    full,
    half,
    ist,
    kpi,
    make_client,
    module_on,
    new_rm,
    people,
    request_leave,
    rm_env,
    rm_env_r01_placeholder,
    staff,
    verified_sip,
    world,
)

pytestmark = pytest.mark.django_db


def view(env, day, employee=None):
    return daily.build_day(employee or env.rm, day, AFTER_MONTH)


# --- the formula on the real monthly targets --------------------------------------------------


def test_with_no_leave_every_company_working_day_carries_one_unit_of_the_monthly_target(rm_env):
    v = view(rm_env, date(2027, 6, 3))
    r01, r08 = kpi(v, "RM_R01"), kpi(v, "RM_R08")
    assert v["calendar"]["total_eligible_units"] == "24.000000"
    assert (r01["target"]["source"], r01["target"]["monthly_target"]) == ("PLAN", "200000.000000")
    assert (r01["total_eligible_units"], r01["weight"]) == ("24.000000", "1.000000")
    assert r01["daily_unit_target"] == "8333.333333"  # 200000 / 24
    assert r01["daily"]["target"] == "8333.333333"
    assert r01["month_to_date"]["expected"] == "25000.000000"  # 3 units: 1 to 3 June
    # a per-working-day target keeps the engine's own monthly figure: 20 x 24 company working days
    assert r08["target"]["basis"] == "PER_WORKING_DAY"
    assert r08["target"]["monthly_target"] == "480.000000"
    assert r08["daily"]["target"] == "20.000000"


def test_the_month_to_date_goal_reaches_the_monthly_target_exactly_on_the_last_eligible_day(rm_env):
    v = view(rm_env, date(2027, 6, 30))
    r01 = kpi(v, "RM_R01")
    assert r01["month_to_date"]["expected"] == "200000.000000"
    assert r01["cumulative_units"] == r01["total_eligible_units"] == "24.000000"


def test_daily_and_month_to_date_achievement_come_from_verified_records_only(rm_env):
    client = make_client(rm_env)
    verified_sip(rm_env, client, date(2027, 6, 2), 10000, "S1")
    verified_sip(rm_env, client, date(2027, 6, 3), 20000, "S2")
    # a booking nobody verified is not a business record the monthly KRA counts either
    from apps.crm import services as crm

    with at(2027, 6, 3, 15, 0):
        crm.submit_transaction(
            actor=rm_env.rm.user,
            client_id=client.pk,
            product_category="SIP",
            transaction_date=date(2027, 6, 3),
            amount="99999",
            frequency="MONTHLY",
            external_ref="S3-UNVERIFIED",
        )
    r01 = kpi(view(rm_env, date(2027, 6, 3)), "RM_R01")
    assert r01["daily"]["actual"] == "20000.000000"
    assert r01["daily"]["achievement_pct"] == "240.0000"  # 20000 / 8333.333333
    assert r01["daily"]["variance"] == "11666.666667"
    assert r01["month_to_date"]["actual"] == "30000.000000"
    assert r01["month_to_date"]["expected"] == "25000.000000"
    assert r01["month_to_date"]["achievement_pct"] == "120.0000"
    assert r01["status"] == "OK"
    earlier = kpi(view(rm_env, date(2027, 6, 2)), "RM_R01")
    assert earlier["daily"]["actual"] == "10000.000000"
    assert earlier["month_to_date"]["actual"] == "10000.000000"


def test_approved_full_day_leave_has_weight_zero_and_the_other_days_carry_more(rm_env):
    request_leave(rm_env, full(FULL_LEAVE))
    on_leave = kpi(view(rm_env, FULL_LEAVE), "RM_R01")
    assert on_leave["weight"] == "0.000000" and on_leave["daily"]["target"] == "0.000000"
    assert on_leave["total_eligible_units"] == "23.000000"
    assert on_leave["daily"]["achievement_pct"] is None  # no target that day: no percentage
    ordinary = kpi(view(rm_env, date(2027, 6, 2)), "RM_R01")
    assert ordinary["daily_unit_target"] == "8695.652174"  # 200000 / 23
    v = view(rm_env, FULL_LEAVE)
    assert v["calendar"]["day_kind"] == "FULL_DAY_LEAVE"
    assert [f["source"] for f in v["calendar"]["leave_on_date"]] == ["LEAVE_REQUEST_DAY"]


def test_approved_half_day_leave_counts_half_a_unit(rm_env):
    request_leave(rm_env, half(HALF_LEAVE))
    v = view(rm_env, HALF_LEAVE)
    r01, r08 = kpi(v, "RM_R01"), kpi(v, "RM_R08")
    assert v["calendar"]["total_eligible_units"] == "23.500000"
    assert v["calendar"]["day_kind"] == "HALF_DAY_LEAVE" and r01["weight"] == "0.500000"
    assert r01["daily"]["target"] == "4255.319149"  # 200000 / 23.5 x 0.5
    assert r08["daily"]["target"] == "10.212766"  # 480 / 23.5 x 0.5


def test_full_and_half_day_leave_together_month_to_date_goal_follows_the_cumulative_units(rm_env):
    request_leave(rm_env, full(FULL_LEAVE))
    request_leave(rm_env, half(HALF_LEAVE), key="second")
    r01 = kpi(view(rm_env, HALF_LEAVE), "RM_R01")
    assert r01["total_eligible_units"] == "22.500000"
    # 1-4 June (4) + Sat 5 (1) + 7-11 June (5) + 14 June (0, full leave) + 15 June (0.5) = 10.5
    assert r01["cumulative_units"] == "10.500000"
    assert r01["month_to_date"]["expected"] == "93333.333333"  # 200000 x 10.5 / 22.5


def test_pending_rejected_and_withdrawn_leave_reduce_nothing(rm_env):
    request_leave(rm_env, full(PENDING), decide=None)
    request_leave(rm_env, full(REJECTED), decide="reject", key="rej")
    request_leave(rm_env, full(date(2027, 6, 18)), decide=None, key="wd")
    from apps.leave import request_services as leave_svc
    from apps.leave.models import LeaveRequest

    withdrawn = LeaveRequest.objects.get(first_date=date(2027, 6, 18))
    leave_svc.withdraw_request(actor=rm_env.rm_user, request_id=withdrawn.pk)
    for day in (PENDING, REJECTED, date(2027, 6, 18)):
        v = view(rm_env, day)
        r01 = kpi(v, "RM_R01")
        assert r01["weight"] == "1.000000", day
        assert v["calendar"]["day_kind"] == "WORKING_DAY" and v["calendar"]["leave_on_date"] == []
    assert view(rm_env, PENDING)["calendar"]["total_eligible_units"] == "24.000000"


def test_legacy_approved_leave_reduces_and_the_same_date_is_never_counted_twice(rm_env):
    ApprovedLeave.objects.create(
        employee=rm_env.rm,
        start_date=FULL_LEAVE,
        end_date=FULL_LEAVE,
        recorded_by=rm_env.people["hr"],
    )
    assert view(rm_env, FULL_LEAVE)["calendar"]["total_eligible_units"] == "23.000000"
    request_leave(rm_env, full(FULL_LEAVE))  # the same date, now also approved in the Leave module
    v = view(rm_env, FULL_LEAVE)
    assert v["calendar"]["total_eligible_units"] == "23.000000"  # 23, not 22
    assert {f["source"] for f in v["calendar"]["leave_on_date"]} == {
        "PERFORMANCE_APPROVED_LEAVE",
        "LEAVE_REQUEST_DAY",
    }


def test_weekends_and_company_holidays_have_weight_zero(rm_env):
    calendar_row = BusinessCalendar.objects.get(code="COMPANY")
    CalendarDay.objects.create(
        calendar=calendar_row, date=HOLIDAY, kind=DayKind.HOLIDAY, name="Test holiday"
    )
    assert view(rm_env, HOLIDAY)["calendar"]["total_eligible_units"] == "23.000000"
    for day, calendar_class in (
        (HOLIDAY, "PUBLIC_HOLIDAY"),
        (SUN, "WEEKLY_OFF"),
        (SAT_OFF, "NON_WORKING_SATURDAY"),
    ):
        v = view(rm_env, day)
        assert v["calendar"]["day_kind"] == "NON_WORKING_DAY", day
        assert v["calendar"]["calendar_class"] == calendar_class
        assert kpi(v, "RM_R01")["daily"]["target"] == "0.000000"
        assert kpi(v, "RM_R01")["weight"] == "0.000000"
    assert kpi(view(rm_env, SAT_WORKING), "RM_R01")["weight"] == "1.000000"  # a working Saturday


def test_the_weights_follow_the_company_calendar_service_for_every_date(rm_env):
    calendar_row = BusinessCalendar.objects.get(code="COMPANY")
    CalendarDay.objects.create(
        calendar=calendar_row, date=HOLIDAY, kind=DayKind.HOLIDAY, name="Test holiday"
    )
    CalendarDay.objects.create(
        calendar=calendar_row, date=SUN, kind=DayKind.SPECIAL_WORKING_DAY, name="Special"
    )
    weights = daily.month_weights(rm_env.rm, 2027, 6).weights
    assert len(weights) == 30
    for w in weights:
        assert (w.weight == 1) == calendar.is_working_day(w.day), w.day
    assert leave_services.load_calendar_facts().is_working_day(SUN) is True


def test_every_employee_has_their_own_units_one_employees_leave_never_touches_another(rm_env):
    request_leave(rm_env, full(FULL_LEAVE))
    other = new_rm(rm_env, "rm-two@example.com", "Rina RM")
    joiner = new_rm(rm_env, "rm-three@example.com", "Jai Joiner", joined=date(2027, 6, 10))
    mine = kpi(view(rm_env, date(2027, 6, 2)), "RM_R01")
    theirs = kpi(view(rm_env, date(2027, 6, 2), other), "RM_R01")
    late = view(rm_env, date(2027, 6, 11), joiner)
    assert mine["total_eligible_units"] == "23.000000"
    assert theirs["total_eligible_units"] == "24.000000"  # nobody else's leave is theirs
    # joined on 10 June: 16 company working days from then on (10-11, 14-19, 21-25, 28-30)
    assert kpi(late, "RM_R01")["total_eligible_units"] == "16.000000"
    assert kpi(late, "RM_R08")["target"]["monthly_target"] == "320.000000"  # the engine's 20 x 16
    before = view(rm_env, date(2027, 6, 9), joiner)
    assert before["calendar"]["day_kind"] == "NOT_EMPLOYED"
    assert kpi(before, "RM_R01")["weight"] == "0.000000"
    left = new_rm(rm_env, "rm-four@example.com", "Lena Leaver")
    from apps.org.models import Employee

    Employee.objects.filter(pk=left.pk).update(date_of_leaving=date(2027, 6, 11))
    left.refresh_from_db()
    assert kpi(view(rm_env, date(2027, 6, 11), left), "RM_R01")["total_eligible_units"] == (
        "10.000000"  # 1-4, 5, 7-11
    )


def test_with_no_eligible_units_the_result_is_not_applicable_and_nothing_is_divided(rm_env):
    future_joiner = new_rm(rm_env, "rm-five@example.com", "Fay Future", joined=date(2027, 7, 1))
    v = view(rm_env, date(2027, 6, 15), future_joiner)
    assert v["calendar"]["total_eligible_units"] == "0.000000"
    assert v["kpis"], "the supported lines are still listed"
    configured = [r for r in v["kpis"] if r["target"]["state"] == "CONFIGURED"]
    assert configured
    for row in configured:
        assert row["status"] == "NO_ELIGIBLE_UNITS", row["kpi_code"]
        assert row["daily_unit_target"] is None and row["daily"]["target"] is None
        assert row["month_to_date"]["expected"] is None
        assert row["daily"]["achievement_pct"] is None
        assert row["month_to_date"]["achievement_pct"] is None


def test_a_target_the_plan_does_not_configure_is_reported_never_guessed(rm_env_r01_placeholder):
    row = kpi(view(rm_env_r01_placeholder, date(2027, 6, 3)), "RM_R01")
    assert row["status"] == "TARGET_NOT_CONFIGURED"
    assert row["target"]["state"] == "PLACEHOLDER" and row["target"]["monthly_target"] is None
    assert "daily" not in row


# --- unsupported KPI types ----------------------------------------------------------------------


def test_ratios_snapshots_and_month_only_kpis_are_reported_unsupported_with_the_reason(rm_env):
    v = view(rm_env, date(2027, 6, 3))
    supported = {k["kpi_code"] for k in v["kpis"]}
    unsupported = {k["kpi_code"]: k for k in v["unsupported_kpis"]}
    assert supported <= {"RM_R01", "RM_R02", "RM_R03", "RM_R04", "RM_R08", "RM_R11", "RM_R12"}
    assert {"RM_R01", "RM_R08"} <= supported
    assert supported.isdisjoint(unsupported)
    assert len(supported) + len(unsupported) == 16  # every line of the plan is accounted for
    for code in ("RM_R09", "RM_R15"):  # percentages: not additive
        assert unsupported[code]["reason_code"] == "NOT_ADDITIVE_RATIO_OR_PERCENT"
    for code in ("RM_R05", "RM_R06", "RM_R07", "RM_R10", "RM_R13", "RM_R14", "RM_R16"):
        assert unsupported[code]["reason_code"] == "MONTH_ONLY_MEASURE", code
        assert unsupported[code]["reason"], code
    assert all("daily" not in row for row in unsupported.values())  # no invented daily figure


def test_unsupported_lines_keep_their_configured_target_untouched(rm_env):
    from apps.performance.models import KPIWeight

    r09 = KPIWeight.objects.get(kpi__code="RM_R09", weight_version__status="ACTIVE")
    row = next(
        k for k in view(rm_env, date(2027, 6, 3))["unsupported_kpis"] if k["kpi_code"] == "RM_R09"
    )
    assert row["target"]["basis"] == r09.target_basis
    assert row["target"]["value"] == daily_text(r09.target_value)
    r09.refresh_from_db()
    assert r09.target_value is not None  # reading never changes a plan line


def daily_text(value):
    from apps.performance.daily_formula import text

    return text(value, daily.PLACES)


# --- the day-close snapshots ----------------------------------------------------------------------

CLOSE_DAY = date(2027, 6, 18)
CLOSE_AT = ist(2027, 6, 19, 10, 0)


def rm_records(env):
    return DailyProgressRecord.objects.filter(employee=env.rm, business_date=CLOSE_DAY)


def close(env, actor=None):
    return daily.capture_day(CLOSE_DAY, actor=actor or env.people["hr"], now=CLOSE_AT)


def test_closing_a_day_snapshots_the_inputs_and_the_results(rm_env):
    request_leave(rm_env, full(FULL_LEAVE))
    client = make_client(rm_env)
    verified_sip(rm_env, client, date(2027, 6, 18), 5000, "C1")
    result = close(rm_env)
    assert result["written"] >= 1 and result["error"] == 0
    row = rm_records(rm_env).get()
    assert (row.revision, row.supersedes_id, row.formula_version) == (1, None, "daily-progress/1")
    assert row.plan_version_id and row.captured_by_id == rm_env.people["hr"].pk
    inputs, results = row.inputs, row.results
    assert inputs["total_eligible_units"] == "23.000000"
    assert inputs["calendar_code"] == "COMPANY" and len(inputs["calendar_digest"]) == 64
    assert len(inputs["day_weights"]) == 30
    weights = {w["date"]: w for w in inputs["day_weights"]}
    assert weights["2027-06-14"]["kind"] == "FULL_DAY_LEAVE"
    assert weights["2027-06-06"]["calendar_class"] == "WEEKLY_OFF"
    assert [f["source"] for f in inputs["leave_facts"]] == ["LEAVE_REQUEST_DAY"]
    r01_in = next(k for k in inputs["kpi_targets"] if k["kpi_code"] == "RM_R01")
    assert (r01_in["target_source"], r01_in["monthly_target"]) == ("PLAN", "200000.000000")
    r01 = next(k for k in results["kpis"] if k["kpi_code"] == "RM_R01")
    assert r01["daily"]["actual"] == "5000.000000" and r01["daily_unit_target"] == "8695.652174"
    assert r01["evidence"]["day"]["transaction_ids"]  # the verified records the actual came from
    assert {u["kpi_code"] for u in results["unsupported"]} >= {"RM_R09"}
    assert row.digest == daily.digest_of(inputs, results)


def test_closing_twice_is_idempotent_and_never_rewrites_a_snapshot(rm_env):
    first = close(rm_env)
    original = rm_records(rm_env).get()
    second = close(rm_env)
    assert first["written"] >= 1 and second["written"] == 0
    assert second["existing"] == first["written"] + first["existing"]
    assert rm_records(rm_env).count() == 1
    again = rm_records(rm_env).get()
    assert (again.pk, again.digest, again.captured_at) == (
        original.pk,
        original.digest,
        original.captured_at,
    )


def test_a_day_can_only_be_closed_once_it_is_past(rm_env):
    with pytest.raises(FieldValidationError):
        daily.capture_day(date(2027, 6, 19), actor=rm_env.people["hr"], now=CLOSE_AT)
    with pytest.raises(FieldValidationError):
        daily.capture_day(date(2027, 6, 20), actor=rm_env.people["hr"], now=CLOSE_AT)


def test_the_nightly_close_writes_the_previous_ist_date(rm_env):
    with at(2027, 6, 19, 0, 30):
        result = daily.close_previous_day()
    assert result["date"] == "2027-06-18" and result["written"] >= 1
    assert rm_records(rm_env).count() == 1
    assert AuditLog.objects.filter(action="daily_progress.day_closed").exists()


def test_a_closed_snapshot_cannot_be_updated_or_deleted_even_around_the_application(rm_env):
    close(rm_env)
    row = rm_records(rm_env).get()
    digest, results = row.digest, row.results
    from apps.performance.models import AppendOnly

    with pytest.raises(AppendOnly):
        row.digest = "x"
        row.save()
    with pytest.raises(AppendOnly):
        row.delete()
    with pytest.raises(IntegrityError), transaction.atomic():
        DailyProgressRecord.objects.filter(pk=row.pk).update(results={})
    with pytest.raises(IntegrityError), transaction.atomic():
        DailyProgressRecord.objects.filter(pk=row.pk).delete()
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "UPDATE performance_daily_progress_record SET digest = 'x' WHERE id = %s", [row.pk]
        )
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("DELETE FROM performance_daily_progress_record WHERE id = %s", [row.pk])
    untouched = DailyProgressRecord.objects.get(pk=row.pk)
    assert (untouched.digest, untouched.results) == (digest, results)


def test_the_database_enforces_the_revision_chain(rm_env):
    close(rm_env)
    first = rm_records(rm_env).get()
    other = new_rm(rm_env, "rm-six@example.com", "Sam Second")
    fields = dict(
        employee=rm_env.rm,
        business_date=CLOSE_DAY,
        formula_version="daily-progress/1",
        inputs={},
        results={},
        digest="d" * 64,
        captured_by=rm_env.people["hr"],
    )
    with pytest.raises(IntegrityError), transaction.atomic():  # revision 2 without a predecessor
        DailyProgressRecord.objects.create(revision=2, correction_reason="r", **fields)
    with pytest.raises(IntegrityError), transaction.atomic():  # revision 1 twice
        DailyProgressRecord.objects.create(revision=1, **fields)
    with pytest.raises(IntegrityError), transaction.atomic():  # a predecessor of someone else
        DailyProgressRecord.objects.create(
            **{**fields, "employee": other},
            revision=2,
            supersedes=first,
            correction_reason="r",
        )
    with pytest.raises(IntegrityError), transaction.atomic():  # a correction needs its reason
        DailyProgressRecord.objects.create(revision=2, supersedes=first, **fields)
    ok = DailyProgressRecord.objects.create(
        revision=2, supersedes=first, correction_reason="Leave approved late", **fields
    )
    assert ok.revision == 2 and DailyProgressRecord.objects.filter(employee=rm_env.rm).count() == 2


def test_the_guard_trigger_reverse_sql_is_valid(rm_env):
    import importlib

    migration = importlib.import_module("apps.performance.migrations.0019_daily_progress")
    reverse = [op for op in migration.Migration.operations if hasattr(op, "reverse_sql")][0]
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM pg_trigger WHERE tgname = %s",
            ["performance_daily_progress_record_guard"],
        )
        assert cursor.fetchone()[0] == 1
        sid = transaction.savepoint()
        for statement in reverse.reverse_sql:
            cursor.execute(statement)
        cursor.execute(
            "SELECT count(*) FROM pg_trigger WHERE tgname = %s",
            ["performance_daily_progress_record_guard"],
        )
        assert cursor.fetchone()[0] == 0
        transaction.savepoint_rollback(sid)
        cursor.execute(
            "SELECT count(*) FROM pg_trigger WHERE tgname = %s",
            ["performance_daily_progress_record_guard"],
        )
        assert cursor.fetchone()[0] == 1


def test_retroactive_leave_approval_never_rewrites_a_closed_snapshot(rm_env):
    pending = request_leave(rm_env, full(PENDING), decide=None)  # 16 June: not yet approved
    close(rm_env)
    closed = rm_records(rm_env).get()
    assert closed.inputs["total_eligible_units"] == "24.000000"
    before_live = view(rm_env, CLOSE_DAY)
    assert before_live["closed_snapshot"]["differs"] is False
    approve(pending, rm_env.cast.hr)  # approved AFTER the day was closed
    live = daily.build_day(rm_env.rm, CLOSE_DAY, ist(2027, 6, 20, 9, 0))
    r01 = kpi(live, "RM_R01")
    assert r01["total_eligible_units"] == "23.000000"  # the live view uses the current facts
    snap = live["closed_snapshot"]
    assert snap["revision"] == 1 and snap["differs"] is True
    fields = {(d["field"], d.get("date")) for d in snap["differences"]}
    assert ("date_weight", "2027-06-16") in fields
    assert ("total_eligible_units", None) in fields
    # the stored snapshot is exactly as it was written
    again = DailyProgressRecord.objects.get(pk=closed.pk)
    assert (again.inputs, again.results, again.digest) == (
        closed.inputs,
        closed.results,
        closed.digest,
    )
    assert again.inputs["total_eligible_units"] == "24.000000"
    # closing again does not "fix" it either
    assert daily.capture_day(CLOSE_DAY, actor=rm_env.people["hr"], now=CLOSE_AT)["written"] == 0
    assert rm_records(rm_env).count() == 1


def test_a_correction_is_an_explicit_audited_new_revision(rm_env):
    pending = request_leave(rm_env, full(PENDING), decide=None)
    close(rm_env)
    hr = rm_env.people["hr"]
    with pytest.raises(ConflictError) as same:
        daily.append_correction(
            actor=hr, employee=rm_env.rm, day=CLOSE_DAY, reason="x", now=CLOSE_AT
        )
    assert same.value.code == "nothing_to_correct"  # nothing differs yet
    approve(pending, rm_env.cast.hr)
    with pytest.raises(FieldValidationError):
        daily.append_correction(
            actor=hr, employee=rm_env.rm, day=CLOSE_DAY, reason=" ", now=CLOSE_AT
        )
    with pytest.raises(ConflictError) as open_day:
        daily.append_correction(
            actor=hr, employee=rm_env.rm, day=date(2027, 6, 17), reason="r", now=CLOSE_AT
        )
    assert open_day.value.code == "day_not_closed"
    second = daily.append_correction(
        actor=hr,
        employee=rm_env.rm,
        day=CLOSE_DAY,
        reason="Leave of 16 June approved after the close",
        now=CLOSE_AT,
    )
    assert (second.revision, second.supersedes_id) == (2, rm_records(rm_env).get(revision=1).pk)
    assert second.inputs["total_eligible_units"] == "23.000000"
    assert rm_records(rm_env).get(revision=1).inputs["total_eligible_units"] == "24.000000"
    audit = AuditLog.objects.get(action="daily_progress.snapshot_corrected")
    assert audit.new_value["reason"].startswith("Leave of 16 June")
    live = daily.build_day(rm_env.rm, CLOSE_DAY, ist(2027, 6, 20, 9, 0))
    assert live["closed_snapshot"]["revision"] == 2 and live["closed_snapshot"]["differs"] is False
    with pytest.raises(ConflictError):  # equal again: no third revision
        daily.append_correction(
            actor=hr, employee=rm_env.rm, day=CLOSE_DAY, reason="again", now=ist(2027, 6, 20, 9, 0)
        )


# --- snapshot integrity: TRUNCATE guard, and no silent rewrite of history ---------------------

SNAPSHOT_COLUMNS = (
    "employee_id",
    "business_date",
    "revision",
    "supersedes_id",
    "correction_reason",
    "formula_version",
    "plan_version_id",
    "inputs",
    "results",
    "digest",
    "captured_by_id",
    "captured_at",
)


def _frozen(row):
    return {name: getattr(row, name) for name in SNAPSHOT_COLUMNS}


def test_the_snapshot_table_cannot_be_truncated(rm_env):
    """The conftest disables every append-only TRUNCATE guard for the session (transactional tests
    flush with TRUNCATE): enable this one for the test and put the session state back after."""
    table = "performance_daily_progress_record"
    trigger = f"{table}_no_truncate"
    with connection.cursor() as cursor:  # before any insert: no pending trigger events yet
        cursor.execute(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}")
    close(rm_env)
    with connection.cursor() as cursor:  # settle the deferred FK checks of the insert above
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    try:
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f"TRUNCATE {table}")
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f"TRUNCATE {table} CASCADE")
        assert rm_records(rm_env).count() == 1  # the snapshot is still there
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cursor.execute(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}")


def test_the_truncate_guard_is_a_before_truncate_statement_trigger_on_the_snapshot_table():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgenabled, tgtype FROM pg_trigger WHERE NOT tgisinternal "
            "AND tgname = 'performance_daily_progress_record_no_truncate' "
            "AND tgrelid = 'performance_daily_progress_record'::regclass"
        )
        rows = cursor.fetchall()
    assert len(rows) == 1
    tgtype = rows[0][1]
    assert tgtype & 32  # TRUNCATE
    assert not tgtype & 1  # a statement trigger, not a row trigger
    assert tgtype & 2  # BEFORE


def test_history_stays_exactly_as_closed_after_a_retroactive_leave_and_a_correction(rm_env):
    pending = request_leave(rm_env, full(PENDING), decide=None)
    close(rm_env)
    first = rm_records(rm_env).get(revision=1)
    before = _frozen(first)
    approve(pending, rm_env.cast.hr)
    # the live view shows the difference, the stored snapshot does not move
    live = daily.build_day(rm_env.rm, CLOSE_DAY, ist(2027, 6, 20, 9, 0))
    assert live["closed_snapshot"]["revision"] == 1 and live["closed_snapshot"]["differs"] is True
    assert _frozen(rm_records(rm_env).get(revision=1)) == before
    # closing again never writes a second revision (no silent rewrite)
    assert close(rm_env)["written"] == 0
    assert _frozen(rm_records(rm_env).get(revision=1)) == before
    # only the explicit correction adds revision 2, and revision 1 is still untouched
    second = daily.append_correction(
        actor=rm_env.people["hr"],
        employee=rm_env.rm,
        day=CLOSE_DAY,
        reason="Leave approved after the close",
        now=ist(2027, 6, 20, 9, 0),
    )
    assert second.revision == 2 and second.supersedes_id == first.pk
    assert second.digest != first.digest
    assert _frozen(rm_records(rm_env).get(revision=1)) == before
    assert rm_records(rm_env).count() == 2
    # and neither revision can be updated or deleted afterwards
    for revision in (1, 2):
        pk = rm_records(rm_env).get(revision=revision).pk
        with pytest.raises(IntegrityError), transaction.atomic():
            DailyProgressRecord.objects.filter(pk=pk).update(results={})
        with pytest.raises(IntegrityError), transaction.atomic():
            DailyProgressRecord.objects.filter(pk=pk).delete()
    assert _frozen(rm_records(rm_env).get(revision=1)) == before


# --- history shown next to the live day: closed revisions and saved remarks ---------------------


def test_the_day_lists_every_closed_revision_with_its_correction_reason(rm_env):
    pending = request_leave(rm_env, full(PENDING), decide=None)
    close(rm_env)
    later = ist(2027, 6, 20, 9, 0)
    first = daily.build_day(rm_env.rm, CLOSE_DAY, later)["snapshot_history"]
    assert [(h["revision"], h["supersedes_revision"], h["is_latest"]) for h in first] == [
        (1, None, True)
    ]
    approve(pending, rm_env.cast.hr)
    daily.append_correction(
        actor=rm_env.people["hr"],
        employee=rm_env.rm,
        day=CLOSE_DAY,
        reason="Leave approved after the close",
        now=later,
    )
    history = daily.build_day(rm_env.rm, CLOSE_DAY, later)["snapshot_history"]
    assert [(h["revision"], h["supersedes_revision"], h["is_latest"]) for h in history] == [
        (1, None, False),
        (2, 1, True),
    ]
    assert history[0]["correction_reason"] == "" and history[1]["digest"] != history[0]["digest"]
    assert history[1]["correction_reason"] == "Leave approved after the close"
    assert daily.build_day(rm_env.rm, date(2027, 6, 17), later)["snapshot_history"] == []


def test_the_day_lists_the_saved_versions_of_a_remark(rm_env):
    day = date(2027, 6, 16)
    now = ist(2027, 6, 16, 17, 0)
    kpi_id = daily.build_day(rm_env.rm, day, now)["kpis"][0]["kpi_id"]
    first = daily.save_remark(
        actor=rm_env.rm_user,
        employee=rm_env.rm,
        day=day,
        kpi_id=kpi_id,
        remark="Two calls",
        now=now,
    )
    daily.save_remark(
        actor=rm_env.rm_user,
        employee=rm_env.rm,
        day=day,
        kpi_id=kpi_id,
        remark="Two calls and a visit",
        version=first.version,
        now=now,
    )
    history = daily.build_day(rm_env.rm, day, now, own=True)["remark_history"]
    assert [(h["kpi_id"], h["version"], h["remark"], h["previous_remark"]) for h in history] == [
        (kpi_id, 1, "Two calls", None),
        (kpi_id, 2, "Two calls and a visit", "Two calls"),
    ]
    assert daily.build_day(rm_env.rm, date(2027, 6, 15), now)["remark_history"] == []
