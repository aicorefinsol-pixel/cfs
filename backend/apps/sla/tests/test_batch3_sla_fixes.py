"""Batch 3 (B3-4): SLA clock safeguards D1, D2 and D3 (plan revision 2.2, tests T4-*).

D1-a  Acknowledgment switched off and on again on an ALREADY acknowledged task starts no new ACK
      clock (it would never be stopped: completion requires the acknowledgment).
D1-c  The checker never escalates from a clock of a COMPLETED/CANCELLED task, nor from an ACK
      clock of an already acknowledged task; such pre-existing (orphan) rows are skipped and left
      exactly as they are. The same guard runs again inside evaluate_clock, without locking the
      task row.
D2    A clock whose deadline is not after its start: no threshold instant precedes the start.
D3    Cancelling a task while on HOLD measures the stored state at the hold start.
"""

import re
from datetime import time, timedelta
from unittest import mock

import pytest
from django.db import connection
from django.forms.models import model_to_dict
from django.test.utils import CaptureQueriesContext

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.notifications.models import Notification
from apps.overdue.models import OverdueCase
from apps.recurring.tests.scheduled_helpers import (
    at,
    clock,
    duty,
    ist,
    only,
    run,
    task_of,
    task_type,
    tick,
)
from apps.sla import engine
from apps.sla import services as sla_services
from apps.sla.models import SlaSetting, TaskSla
from apps.tasks import services as task_services
from apps.tasks.models import Task, TaskStatus, TaskTemplate

pytestmark = pytest.mark.django_db


@pytest.fixture
def people(make_user, ops):
    """HR plus a reporting manager, so an escalation has every recipient."""
    hr = make_user(roles.HR)
    for name in ("rahul_emp", "amit_emp"):
        ops[name].reporting_manager = ops["manager_emp"]
        ops[name].save()
    return {"hr": hr}


def _broker():
    return TaskTemplate.objects.get(code="BROKER_MAPPING")  # acknowledgment required


def _ack_task(ops, new_task, *parts):
    """A MANUAL task that needs acknowledgment. Security fix D-2 locks the acknowledgment /
    verification settings of a task created from a task type (template), so the toggling these
    tests exercise is only possible on a task without a template; the SLA behaviour is the same."""
    with at(*parts):
        return new_task(ops["manager"], ops["rahul_emp"], acknowledgment_required=True)


def test_d2_a_template_tasks_acknowledgment_setting_cannot_be_toggled(ops, new_task):
    with at(2026, 10, 5, 10, 0):
        task = new_task(ops["manager"], ops["rahul_emp"], template=_broker())
    with pytest.raises(FieldValidationError) as exc:
        _set_ack_required(task, ops["manager"], False, 2026, 10, 5, 10, 20)
    assert exc.value.fields == {"acknowledgment_required": ["Set by the selected task type."]}
    task.refresh_from_db()
    assert task.acknowledgment_required is True


def _acknowledge(task, user, *parts):
    with at(*parts):
        task.refresh_from_db()
        task_services.acknowledge_task(actor=user, task=task, version=task.version)


def _set_ack_required(task, actor, value, *parts):
    with at(*parts):
        task.refresh_from_db()
        task_services.update_task(
            actor=actor, task=task, version=task.version, acknowledgment_required=value
        )


def _complete(task, user, *parts):
    with at(*parts):
        task.refresh_from_db()
        task_services.start_task(actor=user, task=task, version=task.version)
        task.refresh_from_db()
        task_services.complete_task(
            actor=user, task=task, version=task.version, work_response="Done"
        )


def _block(task, user, *parts):
    with at(*parts):
        task.refresh_from_db()
        task_services.block_task(actor=user, task=task, version=task.version, reason="Wait")


def _unblock(task, user, *parts):
    with at(*parts):
        task.refresh_from_db()
        task_services.unblock_task(actor=user, task=task, version=task.version)


def _cancel(task, actor, *parts):
    with at(*parts):
        task.refresh_from_db()
        task_services.cancel_task(actor=actor, task=task, version=task.version, reason="Dup")


def _orphan_ack_clock(task, *parts):
    """A running ACK clock as the pre-Batch-3 code could leave it (D1): created directly with
    the old code path, start_ack_clock(), on a task that is already acknowledged."""
    task.refresh_from_db()
    assignment = task.assignments.order_by("-assigned_at", "-id").first()
    with at(*parts):
        return sla_services.start_ack_clock(task, assignment, ist(*parts))


def _row(pk):
    return model_to_dict(TaskSla.objects.get(pk=pk))


def _ack_activity(clock_pk):
    return (
        Notification.objects.filter(clock_id=clock_pk).count(),
        AuditLog.objects.filter(
            action="task.sla_threshold_reached", new_value__clock_id=clock_pk
        ).count(),
    )


# --- D1-a --------------------------------------------------------------------------------------


def test_t4_1_toggle_after_acknowledgment_starts_no_clock(ops, new_task, people):
    task = _ack_task(ops, new_task, 2026, 10, 5, 10, 0)
    _acknowledge(task, ops["rahul"], 2026, 10, 5, 10, 10)
    _set_ack_required(task, ops["manager"], False, 2026, 10, 5, 10, 20)
    _set_ack_required(task, ops["manager"], True, 2026, 10, 5, 10, 21)
    assert not TaskSla.objects.filter(task=task, kind="ACK", stopped_at__isnull=True).exists()
    _complete(task, ops["rahul"], 2026, 10, 5, 10, 30)
    tick(2026, 10, 6, 13, 0)  # long after any 24 h acknowledgment deadline
    assert not Notification.objects.filter(task=task, clock__kind="ACK").exists()


def test_t4_2_toggle_on_for_a_never_acknowledged_task_still_starts_a_clock(ops, new_task):
    task = _ack_task(ops, new_task, 2026, 10, 5, 10, 0)
    _set_ack_required(task, ops["manager"], False, 2026, 10, 5, 10, 20)
    _set_ack_required(task, ops["manager"], True, 2026, 10, 5, 10, 30)
    running = TaskSla.objects.get(task=task, kind="ACK", stopped_at__isnull=True)
    assert running.start_at == ist(2026, 10, 5, 10, 30)
    assert running.trigger == "ASSIGNMENT"  # unchanged label for a clock started later
    assert TaskSla.objects.filter(task=task, kind="ACK", stop_reason="NOT_REQUIRED").count() == 1


def test_t4_3_switching_off_an_outstanding_acknowledgment_stops_its_clock(ops, new_task):
    task = _ack_task(ops, new_task, 2026, 10, 5, 10, 0)
    _set_ack_required(task, ops["manager"], False, 2026, 10, 5, 10, 20)
    assert not TaskSla.objects.filter(task=task, kind="ACK", stopped_at__isnull=True).exists()
    assert TaskSla.objects.get(task=task, kind="ACK").stop_reason == "NOT_REQUIRED"


# --- D1-c: pre-existing orphans are skipped and never modified ------------------------------------


def test_t4_4_orphan_on_an_open_acknowledged_task_is_skipped_and_unchanged(ops, new_task, people):
    task = _ack_task(ops, new_task, 2026, 10, 5, 10, 0)
    _acknowledge(task, ops["rahul"], 2026, 10, 5, 10, 10)
    orphan = _orphan_ack_clock(task, 2026, 10, 5, 10, 20)
    before = _row(orphan.pk)
    for day in (6, 7, 9):
        tick(2026, 10, day, 12, 0)
    assert _row(orphan.pk) == before  # field for field
    assert _ack_activity(orphan.pk) == (0, 0)


def test_t4_5_completing_a_task_leaves_its_orphan_row_unchanged(ops, new_task, people):
    task = _ack_task(ops, new_task, 2026, 10, 5, 10, 0)
    _acknowledge(task, ops["rahul"], 2026, 10, 5, 10, 10)
    orphan = _orphan_ack_clock(task, 2026, 10, 5, 10, 20)
    before = _row(orphan.pk)
    _complete(task, ops["rahul"], 2026, 10, 5, 10, 30)
    assert _row(orphan.pk) == before  # stopped_at still NULL, is_current unchanged
    tick(2026, 10, 7, 12, 0)
    assert _row(orphan.pk) == before
    assert _ack_activity(orphan.pk) == (0, 0)


def test_t4_6_orphan_on_an_already_cancelled_task_is_skipped_and_unchanged(ops, new_task, people):
    """Pre-existing data: a running clock on a task that is already CANCELLED."""
    task = _ack_task(ops, new_task, 2026, 10, 5, 10, 0)
    _acknowledge(task, ops["rahul"], 2026, 10, 5, 10, 10)
    orphan = _orphan_ack_clock(task, 2026, 10, 5, 10, 20)
    Task.objects.filter(pk=task.pk).update(status=TaskStatus.CANCELLED)  # as found in old data
    before = _row(orphan.pk)
    tick(2026, 10, 7, 12, 0)
    assert _row(orphan.pk) == before
    assert _ack_activity(orphan.pk) == (0, 0)


def test_t4_6b_existing_cancel_logic_is_unchanged(ops, new_task):
    """Pinned, NOT changed by Batch 3: cancelling an OPEN task stops its current clocks, as it
    always has (on_cancelled), including a current ACK clock. Reported in the Batch 3 report."""
    task = _ack_task(ops, new_task, 2026, 10, 5, 10, 0)
    _cancel(task, ops["manager"], 2026, 10, 5, 11, 0)
    ack = TaskSla.objects.get(task=task, kind="ACK")
    assert ack.stop_reason == "CANCELLED" and ack.stopped_at == ist(2026, 10, 5, 11, 0)


def test_t4_7_reassigned_task_new_ack_clock_escalates_normally(ops, new_task, people):
    task = _ack_task(ops, new_task, 2026, 10, 5, 10, 0)
    _acknowledge(task, ops["rahul"], 2026, 10, 5, 10, 10)
    with at(2026, 10, 5, 11, 0):
        task.refresh_from_db()
        task_services.reassign_task(
            actor=ops["manager"], task=task, version=task.version, assigned_to=ops["amit_emp"]
        )
    task.refresh_from_db()
    assert task.acknowledged_at is None  # the new assignee must acknowledge
    new_clock = TaskSla.objects.get(task=task, kind="ACK", stopped_at__isnull=True)
    tick(2026, 10, 9, 12, 0)  # well past any acknowledgment deadline
    new_clock.refresh_from_db()
    assert new_clock.warning_at and new_clock.critical_at and new_clock.overdue_at
    assert Notification.objects.filter(
        clock=new_clock, kind="SLA_OVERDUE", recipient=ops["amit"]
    ).exists()


def test_t4_8_evaluate_clock_rechecks_the_task_without_locking_it(admin_user, ops):
    """A clock listed while its task was open; the task is closed (committed) before the clock is
    evaluated. Simulated with pre-existing inconsistent data: status COMPLETED, clock running."""
    schedule = only(duty(ops["rahul_emp"], admin_user, template=task_type("ASSIGNMENT")))
    run(2026, 10, 5, 10, 0)
    res = clock(task_of(schedule))
    now = ist(2026, 10, 5, 13, 0)
    listed = [res.pk]  # what evaluate_clocks listed a moment earlier
    Task.objects.filter(pk=res.task_id).update(
        status=TaskStatus.COMPLETED, completed_at=ist(2026, 10, 5, 12, 59)
    )
    before = _row(res.pk)
    with CaptureQueriesContext(connection) as queries:
        results = [sla_services.evaluate_clock(pk, now) for pk in listed]
    assert results[0].levels == []
    assert _row(res.pk) == before
    task_table = Task._meta.db_table
    row_lock = re.compile(r"\bFOR (NO KEY )?UPDATE\b|\bFOR (KEY )?SHARE\b")
    locking = [
        q["sql"]
        for q in queries.captured_queries
        if row_lock.search(q["sql"]) and f'"{task_table}"' in q["sql"]
    ]
    assert locking == []  # the task row is never locked by the checker (any lock mode, any join)


def test_t4_8b_the_checker_does_not_even_list_clocks_of_closed_or_acknowledged_tasks(
    ops, new_task, people
):
    """D1-c listing filter in evaluate_clocks, tested on its own (the in-lock guard is T4-8)."""
    acknowledged = _ack_task(ops, new_task, 2026, 10, 5, 10, 0)
    _acknowledge(acknowledged, ops["rahul"], 2026, 10, 5, 10, 10)
    orphan = _orphan_ack_clock(acknowledged, 2026, 10, 5, 10, 20)
    closed = _ack_task(ops, new_task, 2026, 10, 5, 10, 0)
    closed_ack = TaskSla.objects.get(task=closed, kind="ACK", is_current=True)
    Task.objects.filter(pk=closed.pk).update(status=TaskStatus.CANCELLED)  # as found in old data
    open_task = _ack_task(ops, new_task, 2026, 10, 5, 10, 0)
    open_ack = TaskSla.objects.get(task=open_task, kind="ACK", is_current=True)
    seen = []
    real = sla_services.evaluate_clock

    def spy(pk, now):
        seen.append(pk)
        return real(pk, now)

    with mock.patch.object(sla_services, "evaluate_clock", side_effect=spy):
        tick(2026, 10, 5, 11, 0)
    assert open_ack.pk in seen
    assert orphan.pk not in seen and closed_ack.pk not in seen


# --- D2 ------------------------------------------------------------------------------------------


@pytest.fixture
def end_of_day_2330(admin_user, ops):
    SlaSetting.objects.update_or_create(pk=1, defaults={"company_work_end": time(18, 0)})
    return only(
        duty(
            ops["rahul_emp"],
            admin_user,
            run_time=time(23, 30),
            template=task_type("ASSIGNMENT", rule="MAIL_SAME_DAY"),
        )
    )


def test_t4_9_end_of_day_rule_after_work_end_thresholds_never_precede_start(end_of_day_2330):
    run(2026, 10, 5, 23, 30)
    res = clock(task_of(end_of_day_2330))
    assert res.due_at <= res.start_at  # the situation D2 is about
    tick(2026, 10, 5, 23, 31)
    res.refresh_from_db()
    assert res.start_at == res.warning_at == res.critical_at == res.overdue_at
    case = OverdueCase.objects.get(task_id=res.task_id)
    assert case.overdue_at >= res.start_at


def test_t4_10_completed_before_the_checker_case_is_never_dated_before_the_start(
    end_of_day_2330, ops
):
    run(2026, 10, 5, 23, 30)
    task = task_of(end_of_day_2330)
    _complete(task, ops["rahul"], 2026, 10, 5, 23, 31)  # before any checker pass
    res = clock(task)
    case = OverdueCase.objects.get(task=task)
    assert case.opened_via == "COMPLETION"
    assert case.overdue_at == res.start_at


def test_t4_11_threshold_instant_unit():
    start = ist(2026, 10, 5, 10, 0)
    due = start + timedelta(hours=2)
    assert engine.threshold_instant(start, due, 50) == ist(2026, 10, 5, 11, 0)
    assert engine.threshold_instant(start, due, 100) == ist(2026, 10, 5, 12, 0)
    assert engine.threshold_instant(start, start, 75) == start  # equal
    assert engine.threshold_instant(start, start - timedelta(hours=5), 50) == start  # inverted


# --- D3 ------------------------------------------------------------------------------------------


@pytest.fixture
def two_hour_task(admin_user, ops):
    schedule = only(duty(ops["rahul_emp"], admin_user, template=task_type("ASSIGNMENT")))
    run(2026, 10, 5, 10, 0)  # 10:00-12:00 IST (FEED_UPLOAD_2H)
    return task_of(schedule)


def _expected_state(res, at_):
    return engine.state_for(engine.elapsed_pct(res.start_at, res.due_at, at_), res.rule_snapshot)


def test_t4_12_cancel_during_hold_is_measured_at_the_hold_start(two_hour_task, ops):
    _block(two_hour_task, ops["rahul"], 2026, 10, 5, 10, 30)  # 25 %
    _cancel(two_hour_task, ops["manager"], 2026, 10, 5, 13, 0)  # after the deadline
    res = clock(two_hour_task)
    assert res.stop_reason == "CANCELLED" and res.outcome is None
    assert res.stopped_at == ist(2026, 10, 5, 13, 0)  # stop time is still the cancel time
    assert res.state == "ON_TRACK"
    assert engine.elapsed_pct(res.start_at, res.due_at, ist(2026, 10, 5, 10, 30)) == 25.0


def test_t4_13_second_hold_is_measured_at_the_second_hold_start(two_hour_task, ops):
    _block(two_hour_task, ops["rahul"], 2026, 10, 5, 10, 30)
    _unblock(two_hour_task, ops["rahul"], 2026, 10, 5, 11, 0)  # shifted 30 min: 10:30-12:30
    _block(two_hour_task, ops["rahul"], 2026, 10, 5, 12, 0)  # 75 % of the shifted clock
    _cancel(two_hour_task, ops["manager"], 2026, 10, 5, 15, 0)
    res = clock(two_hour_task)
    assert (res.start_at, res.due_at) == (ist(2026, 10, 5, 10, 30), ist(2026, 10, 5, 12, 30))
    assert res.state == _expected_state(res, ist(2026, 10, 5, 12, 0))
    assert res.state != "OVERDUE"


def test_t4_14_hold_that_began_before_the_clock_start_counts_nothing(ops, new_task):
    fixed = task_type("FIXED_TIME", fixed_time=time(15, 0))  # the clock starts at 15:00
    with at(2026, 10, 5, 10, 0):
        task = new_task(ops["manager"], ops["rahul_emp"], template=fixed)
    _block(task, ops["rahul"], 2026, 10, 5, 11, 0)  # before the clock starts
    _cancel(task, ops["manager"], 2026, 10, 5, 16, 0)
    res = clock(task)
    assert res.start_at == ist(2026, 10, 5, 15, 0)
    assert res.state == "ON_TRACK"
    assert _expected_state(res, res.start_at) == "ON_TRACK"


def test_t4_14b_cancel_on_hold_before_the_clock_started_stays_not_started(ops, new_task):
    """As before Batch 3: a clock stopped before its start is never given a state."""
    fixed = task_type("FIXED_TIME", fixed_time=time(15, 0))
    with at(2026, 10, 5, 10, 0):
        task = new_task(ops["manager"], ops["rahul_emp"], template=fixed)
    _block(task, ops["rahul"], 2026, 10, 5, 11, 0)
    _cancel(task, ops["manager"], 2026, 10, 5, 12, 0)  # before 15:00
    res = clock(task)
    assert res.start_at == ist(2026, 10, 5, 15, 0) and res.stopped_at == ist(2026, 10, 5, 12, 0)
    assert res.state == "NOT_STARTED" and res.outcome is None


def test_t4_15_cancel_without_hold_or_after_unblock_is_measured_at_the_cancel(admin_user, ops):
    first = only(duty(ops["rahul_emp"], admin_user, template=task_type("ASSIGNMENT")))
    run(2026, 10, 5, 10, 0)
    plain = task_of(first)
    _cancel(plain, ops["manager"], 2026, 10, 5, 11, 45)  # 87.5 %, never on hold
    res = clock(plain)
    assert res.state == _expected_state(res, ist(2026, 10, 5, 11, 45))
    second = duty(ops["amit_emp"], admin_user, template=task_type("ASSIGNMENT"))
    run(2026, 10, 6, 10, 0)
    resumed = task_of(second)
    _block(resumed, ops["amit"], 2026, 10, 6, 10, 30)
    _unblock(resumed, ops["amit"], 2026, 10, 6, 11, 0)  # blocked_at cleared
    _cancel(resumed, ops["manager"], 2026, 10, 6, 12, 15)
    res = clock(resumed)
    resumed.refresh_from_db()
    assert resumed.blocked_at is None
    assert res.state == _expected_state(res, ist(2026, 10, 6, 12, 15))
