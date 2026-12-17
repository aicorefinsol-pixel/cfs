"""Batch 3 (B3-3): same-day recovery of a SKIPPED occurrence whose ORIGINAL owner was inactive
and became active again the same day (plan rev 2.2 §2.4, tests T3-1 to T3-15).

Sequence: the owner is deactivated, the 10:00 run skips Feed Upload ("The responsible employee
(...) is inactive."), the same owner is reactivated through the app (employee.reactivated audit),
the next run recovers the SAME ledger row. Approved D-29 (18 Oct): a same-day REPLACEMENT owner
(including a same-day correction) is recovered too, for the new owner. A reactivation without an
audit row, a gap decision or a finalized KRA month never recover it, and
FAILED rows are never retried. The threaded part of T3-12 is in test_batch3_concurrency.py.
"""

from datetime import date
from unittest import mock

import pytest
import time_machine

from apps.audit.models import AuditLog
from apps.notifications.models import Notification
from apps.org.models import Employee
from apps.org.services import update_employee
from apps.performance.models import (
    GapDecision,
    GenerationGapDecision,
    MonthlyPerformance,
    PerformanceStatus,
)
from apps.recurring import generator
from apps.recurring.models import ScheduleOccurrence
from apps.recurring.services import NO_OWNER_REASON, assign_owner, resolve_owner
from apps.sla.models import TaskSla
from apps.tasks.models import Task

pytestmark = pytest.mark.django_db

MON = date(2026, 10, 5)
TUE = date(2026, 10, 6)
INACTIVE_PREFIX = "The responsible employee ("


def _at(ist, *parts):
    return time_machine.travel(ist(*parts), tick=False)


def _run(ist, *parts):
    with _at(ist, *parts):
        return generator.generate_due_occurrences()


def _feed_row(day=MON):
    return ScheduleOccurrence.objects.get(
        schedule__responsibility__code="FEED_UPLOAD", occurrence_date=day
    )


def _feed_tasks():
    return Task.objects.filter(responsibility__code="FEED_UPLOAD")


def _set_active(admin_user, employee, active, ist, *parts):
    """Through the app (org.services.update_employee): writes employee.(re|de)activated."""
    with _at(ist, *parts):
        employee.refresh_from_db()
        updated = update_employee(
            actor=admin_user, employee=employee, version=employee.version, is_active=active
        )
        employee.refresh_from_db()  # the fixture object is reused by later calls
        return updated


def _set_active_directly(employee, active):
    """A direct database edit: no audit row (the fail-safe case)."""
    Employee.objects.filter(pk=employee.pk).update(is_active=active)
    employee.refresh_from_db()


@pytest.fixture
def feed(resp):
    return resp("FEED_UPLOAD")


@pytest.fixture
def rahul_owns_feed(admin_user, ops, feed, ist):
    """Rahul owns Feed Upload since 1 Oct (assigned on 1 Oct, long before Monday's run)."""
    with _at(ist, 2026, 10, 1, 9, 0):
        return assign_owner(
            actor=admin_user,
            responsibility=feed,
            employee=ops["rahul_emp"],
            effective_from=date(2026, 10, 1),
        )


@pytest.fixture
def skipped_inactive(admin_user, ops, rahul_owns_feed, ist):
    """Monday: Rahul deactivated at 09:00; the 10:00 run skips Feed Upload."""
    _set_active(admin_user, ops["rahul_emp"], False, ist, 2026, 10, 5, 9, 0)
    _run(ist, 2026, 10, 5, 10, 0)
    row = _feed_row()
    assert row.status == "SKIPPED"
    assert row.detail == f"The responsible employee ({ops['rahul_emp'].full_name}) is inactive."
    assert generator._owner_skip(row.detail) == "inactive"
    return row


# --- T3-1 / T3-2: the original owner reactivated the same day ------------------------------------


def test_t3_1_same_owner_reactivated_same_day_is_recovered_on_the_same_row(
    admin_user, ops, skipped_inactive, ist
):
    previous_reason = skipped_inactive.detail
    _set_active(admin_user, ops["rahul_emp"], True, ist, 2026, 10, 5, 11, 0)
    assert (
        AuditLog.objects.filter(
            action="employee.reactivated", entity_id=str(ops["rahul_emp"].pk)
        ).count()
        == 1
    )

    assert _run(ist, 2026, 10, 5, 11, 1)["generated"] == 1
    row = _feed_row()
    assert row.pk == skipped_inactive.pk  # the same ledger row
    assert row.status == "GENERATED" and row.assignee == ops["rahul_emp"]
    assert row.detail == (
        "Recovered after the owner became active again the same day "
        f"(was skipped: {previous_reason})"
    )
    task = _feed_tasks().get()
    assert row.task == task and task.assigned_to == ops["rahul_emp"]
    assert ScheduleOccurrence.objects.filter(schedule=row.schedule).count() == 1
    recovered = AuditLog.objects.get(action="recurring.occurrence_recovered", entity_id=str(row.pk))
    assert recovered.context["previous_status"] == "SKIPPED"
    assert recovered.context["reason"] == previous_reason
    generated = AuditLog.objects.get(action="recurring.task_generated", entity_id=str(row.pk))
    assert generated.context["recovered"] is True
    # the original skip audit is kept
    assert (
        AuditLog.objects.filter(
            action="recurring.occurrence_skipped", entity_id=str(row.pk)
        ).count()
        == 1
    )


def test_t3_2_recovered_task_keeps_the_original_start_and_deadline(
    admin_user, ops, skipped_inactive, ist
):
    _set_active(admin_user, ops["rahul_emp"], True, ist, 2026, 10, 5, 12, 20)
    _run(ist, 2026, 10, 5, 12, 30)  # after the 12:00 deadline
    task = _feed_tasks().get()
    clock = TaskSla.objects.get(task=task, kind="RESOLUTION", is_current=True)
    assert clock.start_at == ist(2026, 10, 5, 10, 0)  # not 12:30: no fresh window
    assert clock.due_at == ist(2026, 10, 5, 12, 0)
    generated = AuditLog.objects.get(
        action="recurring.task_generated", entity_id=str(skipped_inactive.pk)
    )
    assert generated.context["resolution_overdue_on_arrival"] is True
    assert generated.context["delay_seconds"] == 2 * 3600 + 30 * 60
    assert _feed_row().generated_at == ist(2026, 10, 5, 12, 30)


# --- T3-3 / T3-4 / T3-5: replacement owners and corrections --------------------------------------


RECOVERED_FOR_REPLACEMENT = "Recovered for the replacement owner the same day (was skipped: "


@pytest.mark.parametrize("original_reactivated", [False, True])
def test_t3_3_replacement_owner_same_day_is_recovered_for_the_replacement(
    admin_user, ops, feed, skipped_inactive, ist, original_reactivated
):
    """Approved D-29 (18 Oct; Batch 3 left the row SKIPPED): when the inactive owner is replaced
    the same day, today's task is generated for the replacement on the SAME ledger row."""
    if original_reactivated:
        _set_active(admin_user, ops["rahul_emp"], True, ist, 2026, 10, 5, 10, 30)
    with _at(ist, 2026, 10, 5, 11, 0):
        assign_owner(
            actor=admin_user, responsibility=feed, employee=ops["amit_emp"], effective_from=MON
        )

    assert _run(ist, 2026, 10, 5, 11, 1)["generated"] == 1
    row = _feed_row()
    assert row.pk == skipped_inactive.pk
    assert row.status == "GENERATED" and row.assignee == ops["amit_emp"]
    assert row.detail == f"{RECOVERED_FOR_REPLACEMENT}{skipped_inactive.detail})"
    assert _feed_tasks().get().assigned_to == ops["amit_emp"]
    assert ScheduleOccurrence.objects.filter(schedule=row.schedule).count() == 1
    assert (
        AuditLog.objects.filter(
            action="recurring.occurrence_recovered", entity_id=str(row.pk)
        ).count()
        == 1
    )
    # A second run never duplicates it.
    assert _run(ist, 2026, 10, 5, 11, 5)["generated"] == 0
    assert _feed_tasks().count() == 1


def test_t3_3b_reactivated_replacement_owner_is_recovered(admin_user, ops, feed, ist):
    """D-29: the replacement (Amit, himself reactivated the same day) gets today's task."""
    with _at(ist, 2026, 10, 1, 9, 0):
        assign_owner(
            actor=admin_user,
            responsibility=feed,
            employee=ops["rahul_emp"],
            effective_from=date(2026, 10, 1),
        )
    _set_active(admin_user, ops["amit_emp"], False, ist, 2026, 10, 5, 8, 0)
    _set_active(admin_user, ops["rahul_emp"], False, ist, 2026, 10, 5, 9, 0)
    _run(ist, 2026, 10, 5, 10, 0)
    skipped = _feed_row()
    assert generator._owner_skip(skipped.detail) == "inactive"
    _set_active(admin_user, ops["amit_emp"], True, ist, 2026, 10, 5, 10, 30)
    with _at(ist, 2026, 10, 5, 11, 0):
        assign_owner(
            actor=admin_user, responsibility=feed, employee=ops["amit_emp"], effective_from=MON
        )

    assert _run(ist, 2026, 10, 5, 11, 1)["generated"] == 1
    row = _feed_row()
    assert row.status == "GENERATED" and row.assignee == ops["amit_emp"]
    assert _feed_tasks().get().assigned_to == ops["amit_emp"]


def test_t3_4_replacement_for_a_later_date_does_not_block_todays_recovery(
    admin_user, ops, feed, skipped_inactive, ist
):
    _set_active(admin_user, ops["rahul_emp"], True, ist, 2026, 10, 5, 10, 30)
    with _at(ist, 2026, 10, 5, 10, 40):
        assign_owner(
            actor=admin_user, responsibility=feed, employee=ops["amit_emp"], effective_from=TUE
        )
    assert _run(ist, 2026, 10, 5, 10, 41)["generated"] == 1
    row = _feed_row()
    assert row.status == "GENERATED" and row.assignee == ops["rahul_emp"]
    assert _feed_tasks().get().assigned_to == ops["rahul_emp"]


def test_t3_5_same_day_correction_is_recovered_for_the_corrected_owner(admin_user, ops, feed, ist):
    """D-29: a same-day correction to another (active) owner is a replacement: recovered."""
    # Rahul's period starts today (assigned at 08:00), so a later same-day assignment
    # supersedes it (responsibility.owner_corrected).
    with _at(ist, 2026, 10, 5, 8, 0):
        assign_owner(
            actor=admin_user, responsibility=feed, employee=ops["rahul_emp"], effective_from=MON
        )
    _set_active(admin_user, ops["rahul_emp"], False, ist, 2026, 10, 5, 9, 0)
    _run(ist, 2026, 10, 5, 10, 0)
    assert generator._owner_skip(_feed_row().detail) == "inactive"
    _set_active(admin_user, ops["rahul_emp"], True, ist, 2026, 10, 5, 10, 30)
    with _at(ist, 2026, 10, 5, 11, 0):
        assign_owner(
            actor=admin_user, responsibility=feed, employee=ops["amit_emp"], effective_from=MON
        )
    assert AuditLog.objects.filter(action="responsibility.owner_corrected").count() == 1

    assert _run(ist, 2026, 10, 5, 11, 1)["generated"] == 1
    assert _feed_row().status == "GENERATED"
    assert _feed_tasks().get().assigned_to == ops["amit_emp"]


def test_t3_5b_correction_back_to_the_original_employee_is_recovered(admin_user, ops, feed, ist):
    """D-29: the current owner record is newer than the skip, so the day is recovered for
    whoever owns it now (here the reactivated original employee) - exactly one task."""
    with _at(ist, 2026, 10, 5, 8, 0):
        assign_owner(
            actor=admin_user, responsibility=feed, employee=ops["rahul_emp"], effective_from=MON
        )
    _set_active(admin_user, ops["rahul_emp"], False, ist, 2026, 10, 5, 9, 0)
    _run(ist, 2026, 10, 5, 10, 0)
    _set_active(admin_user, ops["rahul_emp"], True, ist, 2026, 10, 5, 10, 30)
    for minute, who in ((0, "amit_emp"), (10, "rahul_emp")):
        with _at(ist, 2026, 10, 5, 11, minute):
            assign_owner(
                actor=admin_user, responsibility=feed, employee=ops[who], effective_from=MON
            )
    assert AuditLog.objects.filter(action="responsibility.owner_corrected").count() == 2

    assert _run(ist, 2026, 10, 5, 11, 11)["generated"] == 1
    assert _feed_row().status == "GENERATED"
    assert _feed_tasks().get().assigned_to == ops["rahul_emp"]


# --- T3-6 to T3-9: evidence of a same-day reactivation -------------------------------------------


def test_t3_6_reactivation_without_audit_is_not_recovered(ops, skipped_inactive, ist):
    with _at(ist, 2026, 10, 5, 11, 0):
        _set_active_directly(ops["rahul_emp"], True)
    assert _run(ist, 2026, 10, 5, 11, 1)["generated"] == 0
    assert _feed_row().status == "SKIPPED"
    assert not _feed_tasks().exists()


def test_t3_7_reactivated_then_deactivated_again_is_not_recovered(
    admin_user, ops, skipped_inactive, ist
):
    _set_active(admin_user, ops["rahul_emp"], True, ist, 2026, 10, 5, 11, 0)
    _set_active(admin_user, ops["rahul_emp"], False, ist, 2026, 10, 5, 11, 5)
    assert _run(ist, 2026, 10, 5, 11, 6)["generated"] == 0
    assert _feed_row().status == "SKIPPED"
    assert not _feed_tasks().exists()


def test_t3_8_reactivation_audit_dated_before_the_skip_is_not_recovered(
    admin_user, ops, rahul_owns_feed, ist
):
    rahul = ops["rahul_emp"]
    with _at(ist, 2026, 10, 5, 7, 0):
        _set_active_directly(rahul, False)
    _set_active(admin_user, rahul, True, ist, 2026, 10, 5, 8, 0)  # audit at 08:00
    with _at(ist, 2026, 10, 5, 9, 0):
        _set_active_directly(rahul, False)  # no audit
    _run(ist, 2026, 10, 5, 10, 0)
    row = _feed_row()
    assert generator._owner_skip(row.detail) == "inactive"
    with _at(ist, 2026, 10, 5, 11, 0):
        _set_active_directly(rahul, True)  # no audit; the only one is before the skip
    assert AuditLog.objects.get(action="employee.reactivated").occurred_at < row.created_at

    assert _run(ist, 2026, 10, 5, 11, 1)["generated"] == 0
    assert _feed_row().status == "SKIPPED"
    assert not _feed_tasks().exists()


def test_t3_9_owner_reactivated_on_a_later_day_stays_skipped(
    admin_user, ops, skipped_inactive, ist
):
    _set_active(admin_user, ops["rahul_emp"], True, ist, 2026, 10, 6, 9, 0)
    _run(ist, 2026, 10, 6, 10, 0)
    monday = _feed_row(MON)
    assert monday.status == "SKIPPED" and monday.task is None
    assert monday.detail == skipped_inactive.detail
    assert _feed_row(TUE).status == "GENERATED"
    assert _feed_tasks().count() == 1
    assert _feed_tasks().get().occurrence_date == TUE


# --- T3-10: FAILED rows are never retried (S8) ---------------------------------------------------


def test_t3_10_failed_rows_are_never_retried(admin_user, ops, rahul_owns_feed, ist):
    with mock.patch.object(generator, "create_scheduled_task", side_effect=RuntimeError("boom")):
        assert _run(ist, 2026, 10, 5, 10, 0)["failed"] == 1
    failed = _feed_row()
    assert failed.status == "FAILED"
    # the cause is gone and the owner is (re)confirmed active through the app; same day
    _set_active(admin_user, ops["rahul_emp"], False, ist, 2026, 10, 5, 10, 30)
    _set_active(admin_user, ops["rahul_emp"], True, ist, 2026, 10, 5, 10, 31)
    for minute in (32, 33):
        _run(ist, 2026, 10, 5, 10, minute)
    with _at(ist, 2026, 10, 5, 10, 34):
        results = generator.generate_today(rahul_owns_feed.responsibility)
    assert [r["result"] for r in results] == ["failed"]
    row = _feed_row()
    assert row.status == "FAILED" and row.detail == failed.detail and row.task is None
    assert not _feed_tasks().exists()


# --- T3-11: gap decision and finalized-month guards ----------------------------------------------


def _month(employee, status):
    return MonthlyPerformance.objects.create(
        employee=employee,
        year=2026,
        month=10,
        period_start=date(2026, 10, 1),
        period_end=date(2026, 10, 31),
        status=status,
    )


def test_t3_11a_gap_decision_on_the_row_blocks_recovery(admin_user, ops, skipped_inactive, ist):
    GenerationGapDecision.objects.create(
        occurrence=skipped_inactive,
        decision=GapDecision.SYSTEM_ISSUE_EXCLUDE,
        reason="Created directly for the guard test.",
        decided_by=admin_user,
    )
    _set_active(admin_user, ops["rahul_emp"], True, ist, 2026, 10, 5, 11, 0)
    assert _run(ist, 2026, 10, 5, 11, 1)["generated"] == 0
    assert _feed_row().status == "SKIPPED"
    assert not _feed_tasks().exists()


def test_t3_11b_finalized_month_blocks_recovery(admin_user, ops, skipped_inactive, ist):
    _month(ops["rahul_emp"], PerformanceStatus.FINALIZED)
    _set_active(admin_user, ops["rahul_emp"], True, ist, 2026, 10, 5, 11, 0)
    assert _run(ist, 2026, 10, 5, 11, 1)["generated"] == 0
    assert _feed_row().status == "SKIPPED"
    assert not _feed_tasks().exists()


@pytest.mark.parametrize(
    "status",
    [PerformanceStatus.UNDER_REVIEW, PerformanceStatus.DRAFT, PerformanceStatus.CALCULATED],
)
def test_t3_11c_reopened_or_open_month_allows_recovery(
    admin_user, ops, skipped_inactive, ist, status
):
    _month(ops["rahul_emp"], status)  # a reopened month is UNDER_REVIEW
    _set_active(admin_user, ops["rahul_emp"], True, ist, 2026, 10, 5, 11, 0)
    assert _run(ist, 2026, 10, 5, 11, 1)["generated"] == 1
    assert _feed_row().status == "GENERATED"


def test_t3_11d_another_employees_finalized_month_does_not_block(
    admin_user, ops, skipped_inactive, ist
):
    _month(ops["amit_emp"], PerformanceStatus.FINALIZED)
    _set_active(admin_user, ops["rahul_emp"], True, ist, 2026, 10, 5, 11, 0)
    assert _run(ist, 2026, 10, 5, 11, 1)["generated"] == 1


# --- T3-12 / T3-13: idempotency and rollback -----------------------------------------------------


def test_t3_12_two_recovery_calls_create_one_task(admin_user, ops, feed, skipped_inactive, ist):
    _set_active(admin_user, ops["rahul_emp"], True, ist, 2026, 10, 5, 11, 0)
    stale = ScheduleOccurrence.objects.get(pk=skipped_inactive.pk)  # both callers saw SKIPPED
    with _at(ist, 2026, 10, 5, 11, 1):
        scheduler = generator.scheduler_user()
        assert generator._recover_skipped(stale, generator.timezone.now(), scheduler) is True
        assert generator._recover_skipped(stale, generator.timezone.now(), scheduler) is False
    with _at(ist, 2026, 10, 5, 11, 2):
        assert [r["result"] for r in generator.generate_today(feed)] == ["existing"]
    _run(ist, 2026, 10, 5, 11, 3)
    assert _feed_tasks().count() == 1
    assert ScheduleOccurrence.objects.filter(schedule=stale.schedule).count() == 1
    assert AuditLog.objects.filter(action="recurring.occurrence_recovered").count() == 1


@pytest.mark.parametrize("target", ["create_scheduled_task", "arrival_facts"])
def test_t3_13_failure_during_recovery_rolls_back(admin_user, ops, skipped_inactive, ist, target):
    _set_active(admin_user, ops["rahul_emp"], True, ist, 2026, 10, 5, 11, 0)
    notifications = Notification.objects.count()
    patch = (
        mock.patch.object(generator, "create_scheduled_task", side_effect=RuntimeError("boom"))
        if target == "create_scheduled_task"
        else mock.patch.object(generator.sla, "arrival_facts", side_effect=RuntimeError("boom"))
    )  # after the task exists
    with patch:
        summary = _run(ist, 2026, 10, 5, 11, 1)
    assert summary["failed"] == 1 and summary["generated"] == 0
    row = _feed_row()
    assert row.status == "SKIPPED" and row.detail == skipped_inactive.detail and row.task is None
    assert not _feed_tasks().exists()
    assert not TaskSla.objects.filter(task__responsibility__code="FEED_UPLOAD").exists()
    assert Notification.objects.count() == notifications
    assert not AuditLog.objects.filter(action="recurring.occurrence_recovered").exists()
    # retried on the next run (the row is still SKIPPED, the evidence still holds)
    assert _run(ist, 2026, 10, 5, 11, 2)["generated"] == 1


# --- T3-14: classification of resolve_owner's texts ----------------------------------------------


def test_t3_14_owner_skip_classifies_resolve_owners_texts(admin_user, ops, feed, ist):
    assert resolve_owner(feed, MON) == (None, NO_OWNER_REASON)
    assert generator._owner_skip(NO_OWNER_REASON) == "none"

    with _at(ist, 2026, 10, 1, 9, 0):
        assign_owner(
            actor=admin_user,
            responsibility=feed,
            employee=ops["rahul_emp"],
            effective_from=date(2026, 10, 1),
        )
    rahul = ops["rahul_emp"]
    for name in ("Rahul Sharma", "Rahul (Ops) Sharma", "R. K. (Jaipur) Meena)"):
        Employee.objects.filter(pk=rahul.pk).update(full_name=name, is_active=False)
        _, reason = resolve_owner(feed, MON)
        assert reason == f"The responsible employee ({name}) is inactive."
        assert generator._owner_skip(reason) == "inactive"

    for other in (
        "",
        "Generation failed: RuntimeError: boom",
        "The responsible employee (X) is inactive. extra",
        f"Recovered after a same-day owner correction (was skipped: {NO_OWNER_REASON})",
        "Recovered after the owner became active again the same day (was skipped: "
        "The responsible employee (X) is inactive.)",
        None,
    ):
        assert generator._owner_skip(other) == "other"


# --- T3-15: the existing no-owner recovery is unchanged ------------------------------------------


def test_t3_15_no_owner_recovery_still_accepts_any_owner(admin_user, ops, feed, ist):
    """The NO_OWNER_REASON path keeps its rule (any owner set today recovers it, no reactivation
    evidence needed); the existing test_skip_recovery.py module is run unchanged as well."""
    _run(ist, 2026, 10, 5, 10, 0)
    assert _feed_row().detail == NO_OWNER_REASON
    with _at(ist, 2026, 10, 5, 10, 20):
        assign_owner(
            actor=admin_user, responsibility=feed, employee=ops["amit_emp"], effective_from=MON
        )
    assert _run(ist, 2026, 10, 5, 10, 21)["generated"] == 1
    row = _feed_row()
    assert row.status == "GENERATED" and row.assignee == ops["amit_emp"]
    assert row.detail == (
        f"Recovered after a same-day owner correction (was skipped: {NO_OWNER_REASON})"
    )
