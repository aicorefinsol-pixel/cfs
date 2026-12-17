"""Late credit after month end (approved 16 Oct 2026).

A task whose deadline passed in November and that is completed in December earns LATE credit for
November - not OVERDUE 0 - whenever November is recalculated after the completion: the daily run
while the month is CALCULATED, or HR's return for recalculation. It stays in November (never in
December), its SLA clock is untouched, and a FINALIZED month never changes by itself.
Verification-required components use the submission verified as of the calculation; a rejection
after month end is honoured as of the calculation time.
"""

from decimal import Decimal

import pytest
import time_machine

from apps.performance import review_services as review
from apps.performance import scheduling
from apps.performance.models import MonthlyPerformance, MonthlyTaskCredit
from apps.sla.models import ClockKind, TaskSla
from apps.tasks import services as task_services

from .test_kra_calculation import (  # noqa: F401
    LATE,
    ON_TIME,
    OVERDUE,
    _act,
    _activate,
    _calc,
    _category,
    _credits,
    _feed,
    _kpi,
    _kyc_component,
    _raise_verifiable,
    _reject,
    hr,
    kyc,
)
from .test_kra_review import _fill_manual, _submitted

pytestmark = pytest.mark.django_db
D = Decimal


def _november(emp):
    return MonthlyPerformance.objects.get(employee=emp, year=2026, month=11)


def _four_on_time_and_one_open(work, rahul, emp):
    for day in (2, 3, 4, 5):  # due next day 10:00, done the same day: on time
        task = work.raise_task(emp, 2026, 11, day, 10, 0, title=f"On time {day}")
        work.complete(task, rahul, 2026, 11, day, 12, 0)
    return work.raise_task(emp, 2026, 11, 19, 10, 0, title="Done in December")  # due 20 Nov


def test_the_daily_run_upgrades_a_post_month_end_completion_to_late(
    admin_user,
    hr,  # noqa: F811 (shared fixture)
    ops,
    work,
    sla_24h,
    ist,
):
    _activate(admin_user, hr, ist, _category(_feed()))
    rahul, emp = ops["rahul"], ops["rahul_emp"]
    task = _four_on_time_and_one_open(work, rahul, emp)
    scheduling.run_month_close(now=ist(2026, 12, 1, 2, 0))
    closed = _november(emp)
    assert _credits(closed)["Done in December"] == OVERDUE
    assert _kpi(closed).auto_points == D("1.8")  # 4 / 5 = 80% -> 60% of 3

    work.complete(task, rahul, 2026, 12, 2, 10, 0)
    clock = TaskSla.objects.get(task=task, kind=ClockKind.RESOLUTION)
    sla_before = (clock.due_at, clock.outcome, clock.stopped_at)
    scheduling.run_daily(now=ist(2026, 12, 3, 1, 0))
    upgraded = _november(emp)
    assert upgraded.pk == closed.pk and upgraded.cutoff_at == ist(2026, 12, 1, 0, 0)
    assert _credits(upgraded)["Done in December"] == LATE
    assert _kpi(upgraded).auto_points == D("2.4")  # 4.25 / 5 = 85% -> 80% of 3
    credit = MonthlyTaskCredit.objects.get(
        component_result__kpi_score__monthly_performance=upgraded,
        task_reference="Done in December",
    )
    assert credit.completed_at == ist(2026, 12, 2, 10, 0)
    december = MonthlyPerformance.objects.get(employee=emp, year=2026, month=12)
    assert "Done in December" not in _credits(december)  # never counted twice
    clock.refresh_from_db()
    assert (clock.due_at, clock.outcome, clock.stopped_at) == sla_before  # SLA untouched


def test_under_review_waits_for_return_and_finalized_never_changes(
    admin_user,
    hr,  # noqa: F811 (shared fixture)
    ops,
    work,
    sla_24h,
    ist,
):
    _activate(admin_user, hr, ist, _category(_feed()))
    rahul, emp = ops["rahul"], ops["rahul_emp"]
    task = _four_on_time_and_one_open(work, rahul, emp)
    record = _fill_manual(_calc(emp, ist, 2026, 12, 1, 2, 0), hr)
    record = _submitted(record, hr)
    work.complete(task, rahul, 2026, 12, 2, 10, 0)
    scheduling.run_daily(now=ist(2026, 12, 3, 1, 0))  # skips a month under review
    assert _credits(_november(emp))["Done in December"] == OVERDUE
    record = review.return_for_recalculation(
        actor=hr,
        performance=_november(emp),
        version=_november(emp).version,
        reason="Late completion arrived",
        now=ist(2026, 12, 4, 9, 0),
    )
    assert _credits(record)["Done in December"] == LATE

    other = ops["amit_emp"]  # a colleague whose month is finalized before the completion
    late = work.raise_task(other, 2026, 11, 19, 10, 0, title="Finalized first")
    final = _fill_manual(_calc(other, ist, 2026, 12, 1, 2, 0), hr)
    final = _submitted(final, hr)
    final = review.finalize(actor=hr, performance=final, version=final.version)
    total = final.final_total
    work.complete(late, ops["amit"], 2026, 12, 2, 10, 0)
    scheduling.run_daily(now=ist(2026, 12, 3, 1, 0))
    final.refresh_from_db()
    assert final.status == "FINALIZED" and final.final_total == total
    assert _credits(final)["Finalized first"] == OVERDUE


def test_verification_and_rejection_after_month_end(
    admin_user,
    hr,  # noqa: F811 (shared fixture)
    ops,
    work,
    sla_24h,
    ist,
    new_task,
    kyc,  # noqa: F811 (shared fixture)
):
    template, responsibility = kyc
    _activate(admin_user, hr, ist, _kyc_component(responsibility))
    rahul, emp, manager = ops["rahul"], ops["rahul_emp"], ops["manager"]

    def raise_kyc(day, title):
        return _raise_verifiable(
            new_task, manager, emp, ist, 2026, 11, day, 10, 0, title=title, template=template
        )

    verified_late = raise_kyc(16, "Submitted in time, verified in December")  # due 17 Nov
    work.complete(verified_late, rahul, 2026, 11, 16, 12, 0)
    rejected = raise_kyc(18, "Submitted in December, rejected")  # due 19 Nov
    work.complete(rejected, rahul, 2026, 12, 2, 9, 0)

    at_close = _calc(emp, ist, 2026, 12, 1, 2, 0)
    assert _credits(at_close) == {
        "Submitted in time, verified in December": OVERDUE,  # P7: pending after the deadline
        "Submitted in December, rejected": OVERDUE,
    }
    _act(task_services.verify_task, verified_late, manager, ist, 2026, 12, 2, 13, 0)
    _reject(rejected, manager, ist, 2026, 12, 3, 10, 0)
    later = _calc(emp, ist, 2026, 12, 4, 9, 0)
    assert _credits(later) == {
        "Submitted in time, verified in December": LATE,  # accepted only after month end
        "Submitted in December, rejected": OVERDUE,  # the rejection counts as of now
    }
    _act(
        task_services.complete_task,
        rejected,
        rahul,
        ist,
        2026,
        12,
        5,
        10,
        0,
        work_response="Corrected.",
    )
    _act(task_services.verify_task, rejected, manager, ist, 2026, 12, 5, 12, 0)
    redone = _calc(emp, ist, 2026, 12, 6, 9, 0)
    assert _credits(redone)["Submitted in December, rejected"] == LATE


def test_a_task_held_after_month_end_is_never_credited_in_two_months(
    admin_user,
    hr,  # noqa: F811 (shared fixture)
    ops,
    work,
    sla_24h,
    ist,
):
    """Review finding (16 Oct 2026): a task overdue at month end, then put on hold, unblocked and
    completed in the next month earns credit in ONE month only. The hold moves the SLA engine's
    stored deadline into December, so the deadline-based month selection gives the task to
    December (as before this change) and November's recalculation no longer lists it.
    Known limit (unchanged by this package): if November had been FINALIZED before the hold, it
    keeps its OVERDUE row and December also counts the task."""
    _activate(admin_user, hr, ist, _category(_feed()))
    rahul, emp = ops["rahul"], ops["rahul_emp"]
    task = work.raise_task(emp, 2026, 11, 28, 10, 0, title="Held over month end")  # due 29 Nov
    closed = _calc(emp, ist, 2026, 12, 1, 2, 0)
    assert _credits(closed)["Held over month end"] == OVERDUE
    for action, day in ((task_services.block_task, 2), (task_services.unblock_task, 10)):
        with time_machine.travel(ist(2026, 12, day, 9, 0), tick=False):
            task.refresh_from_db()
            blocking = action is task_services.block_task
            kwargs = {"reason": "Waiting for the client"} if blocking else {}
            action(actor=ops["manager"], task=task, version=task.version, **kwargs)
    work.complete(task, rahul, 2026, 12, 11, 10, 0)
    november = _calc(emp, ist, 2026, 12, 12, 9, 0)
    december = _calc(emp, ist, 2027, 1, 2, 9, 0, month=12)
    in_november = _credits(november).get("Held over month end")
    in_december = _credits(december).get("Held over month end")
    counted = [
        c for c in (in_november, in_december) if c is not None and c[0] in ("ON_TIME", "LATE")
    ]
    assert len(counted) == 1, (in_november, in_december)  # credited exactly once
    assert (in_november, in_december) == (None, LATE), (in_november, in_december)
