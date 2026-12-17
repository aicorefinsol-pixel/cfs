# ruff: noqa: F811  (the shared fixtures are imported, then requested by name)
"""Manual corrections of a closed Daily Progress day are a NAMED PERSON's act (DK-5): an active,
human actor holding performance.manage_performance or performance.finalize_performance; never the
system user, never an unauthorized, inactive or missing actor; never in a FINALIZED month (a
reopened month is not locked, as for remarks). The automatic close keeps the scheduler identity
and writes no human actor. The management command takes the person as --operator."""

from datetime import date, time

import pytest
from django.contrib.auth.models import Permission
from django.core.management import CommandError, call_command

from apps.audit.models import AuditLog
from apps.calendars.models import BusinessCalendar
from apps.core.errors import ConflictError
from apps.performance import daily_progress as daily
from apps.performance import services
from apps.performance.daily_close_schedule import run_scheduled_close
from apps.performance.models import DailyProgressRecord, MonthlyPerformance
from apps.performance.tests.daily_progress_support import (  # noqa: F401
    PENDING,
    approve,
    at,
    cast,
    full,
    ist,
    module_on,
    people,
    request_leave,
    rm_env,
    staff,
    world,
)
from apps.recurring.generator import scheduler_user

pytestmark = pytest.mark.django_db

CLOSE_DAY = date(2027, 6, 18)
CLOSE_AT = ist(2027, 6, 19, 10, 0)
REASON = "Leave of 16 June approved after the close"


@pytest.fixture
def changed(rm_env):
    """The day is closed, then leave is approved afterwards: the live figures now differ."""
    pending = request_leave(rm_env, full(PENDING), decide=None)
    daily.capture_day(CLOSE_DAY, actor=rm_env.people["hr"], now=CLOSE_AT)
    approve(pending, rm_env.cast.hr)
    return rm_env


def correct(env, actor, reason=REASON):
    return daily.append_correction(
        actor=actor, employee=env.rm, day=CLOSE_DAY, reason=reason, now=CLOSE_AT
    )


def snapshots(env):
    return DailyProgressRecord.objects.filter(employee=env.rm, business_date=CLOSE_DAY)


def lock_month(env, status, **fields):
    record = MonthlyPerformance.objects.filter(employee=env.rm, year=2027, month=6).first()
    if record is None:
        record = services.calculate_month(
            actor=None, employee=env.rm, year=2027, month=6, now=ist(2027, 7, 1, 9, 0)
        )
    MonthlyPerformance.objects.filter(pk=record.pk).update(status=status, **fields)


# --- who may correct -------------------------------------------------------------------------


def test_a_missing_actor_is_refused(changed):
    with pytest.raises(daily.CorrectionNotAllowed):
        correct(changed, None)
    assert snapshots(changed).count() == 1


def test_an_inactive_actor_is_refused(changed):
    hr = changed.people["hr"]
    type(hr).objects.filter(pk=hr.pk).update(is_active=False)
    hr.refresh_from_db()
    with pytest.raises(daily.CorrectionNotAllowed) as refused:
        correct(changed, hr)
    assert "not active" in refused.value.message and snapshots(changed).count() == 1


def test_an_actor_without_the_authority_is_refused(changed):
    for who in (changed.people["dm"], changed.people["mis"], changed.rm.user):
        with pytest.raises(daily.CorrectionNotAllowed):
            correct(changed, who)
    assert snapshots(changed).count() == 1


def test_the_system_user_is_refused_even_if_it_were_granted_the_authority(changed):
    system = scheduler_user()
    with pytest.raises(daily.CorrectionNotAllowed) as refused:
        correct(changed, system)
    assert "system user" in refused.value.message
    system.user_permissions.add(Permission.objects.get(codename="manage_performance"))
    system = type(system).objects.get(pk=system.pk)
    with pytest.raises(daily.CorrectionNotAllowed):
        correct(changed, system)
    assert snapshots(changed).count() == 1


def test_an_authorized_person_corrects_and_the_audit_names_them(changed):
    hr = changed.people["hr"]
    row = correct(changed, hr)
    assert row.revision == 2 and row.captured_by_id == hr.pk
    first = snapshots(changed).get(revision=1)
    audit = AuditLog.objects.get(action="daily_progress.snapshot_corrected")
    assert audit.actor_user_id == hr.pk and audit.context["actor_email"] == hr.email
    assert audit.context["actor_id"] == hr.pk and audit.context["employee_id"] == changed.rm.pk
    assert audit.new_value["reason"] == REASON
    assert audit.old_value == {"revision": 1, "digest": first.digest}
    assert (audit.new_value["revision"], audit.new_value["digest"]) == (2, row.digest)


def test_the_boss_who_holds_the_authority_may_correct_too(changed):
    assert correct(changed, changed.people["boss"]).revision == 2


# --- the finalized-month lock ----------------------------------------------------------------


def test_a_finalized_month_refuses_the_correction(changed):
    lock_month(changed, "FINALIZED")
    with pytest.raises(ConflictError) as refused:
        correct(changed, changed.people["hr"])
    assert refused.value.code == "month_finalized" and snapshots(changed).count() == 1
    assert not AuditLog.objects.filter(action="daily_progress.snapshot_corrected").exists()


def test_a_reopened_month_is_not_locked_so_the_correction_is_allowed(changed):
    lock_month(changed, "UNDER_REVIEW", reopen_count=1)
    assert correct(changed, changed.people["hr"]).revision == 2


# --- the automatic close keeps the scheduler identity ----------------------------------------


def test_the_scheduled_close_runs_as_the_scheduler_and_writes_no_human_actor(rm_env):
    row = BusinessCalendar.objects.get(code="COMPANY")
    row.work_start, row.work_end = time(9, 30), time(18, 30)
    row.save()
    with at(2027, 6, 18, 19, 0):
        result = run_scheduled_close()
    assert result["closed_ok"] >= 1
    scheduler = scheduler_user()
    rows = DailyProgressRecord.objects.filter(employee=rm_env.rm)
    assert rows.exists() and {r.captured_by_id for r in rows} == {scheduler.pk}
    audits = AuditLog.objects.filter(action="daily_progress.day_closed")
    assert audits.exists() and {a.actor_user_id for a in audits} == {scheduler.pk}


# --- the command: --operator -----------------------------------------------------------------


def run_command(env, *extra):
    call_command(
        "capture_daily_progress",
        "--date",
        CLOSE_DAY.isoformat(),
        "--correct",
        "--employee",
        str(env.rm.pk),
        "--reason",
        REASON,
        *extra,
    )


def test_the_command_needs_an_operator_who_exists(changed):
    with pytest.raises(CommandError) as none:
        run_command(changed)
    assert "--operator" in str(none.value)
    with pytest.raises(CommandError) as unknown:
        run_command(changed, "--operator", "nobody@example.com")
    assert "--operator" in str(unknown.value) and snapshots(changed).count() == 1


def test_the_command_refuses_unauthorized_inactive_and_system_operators(changed):
    with at(2027, 6, 19, 10, 0):
        for email in (changed.people["dm"].email, "scheduler@cfs.system"):
            with pytest.raises(CommandError):
                run_command(changed, "--operator", email)
        hr = changed.people["hr"]
        type(hr).objects.filter(pk=hr.pk).update(is_active=False)
        with pytest.raises(CommandError) as inactive:
            run_command(changed, "--operator", hr.email)
    assert "not active" in str(inactive.value) and snapshots(changed).count() == 1


def test_the_command_with_an_authorized_operator_writes_the_revision_as_that_person(
    changed, capsys
):
    hr = changed.people["hr"]
    with at(2027, 6, 19, 10, 0):
        run_command(changed, "--operator", hr.email.upper())
    assert "revision 2 written" in capsys.readouterr().out
    audit = AuditLog.objects.get(action="daily_progress.snapshot_corrected")
    assert audit.actor_user_id == hr.pk and audit.new_value["reason"] == REASON
