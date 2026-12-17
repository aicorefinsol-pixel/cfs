"""The quarterly job (idempotent, late-safe, heartbeat) and the isolation of the metric from the
existing KRA machinery (Package 4, rules 6 and 7): R01-R16 untouched, nothing scored, nothing
finalized
reopened."""

import pathlib
import re
from datetime import date

import pytest

from apps.command_center.models import SchedulerHeartbeat
from apps.portfolio_review_kra import completion, quarters, scheduling
from apps.portfolio_review_kra.models import QuarterAssignmentSnapshot, QuarterCompletionResult
from apps.portfolio_review_kra.quarters import Quarter
from apps.portfolio_review_kra.tasks import quarter_job
from apps.portfolio_review_kra.tests.helpers import assign_at, ist, make_client, make_rm, review

pytestmark = pytest.mark.django_db

Q4_2026 = Quarter(date(2026, 10, 1))
Q1 = Quarter(date(2027, 1, 1))
Q2 = Quarter(date(2027, 4, 1))
APP = pathlib.Path(__file__).resolve().parents[1]


@pytest.fixture
def rm(make_user):
    return make_rm(make_user, "Ravi RM")


@pytest.fixture
def enabled(settings):
    settings.PORTFOLIO_REVIEW_TRACKER_ENABLED = True


def _rows():
    return (QuarterAssignmentSnapshot.objects.count(), QuarterCompletionResult.objects.count())


# --- the flag -------------------------------------------------------------------------------------


@pytest.mark.parametrize("value", [False, None, "true", 1, "yes"])
def test_the_job_does_nothing_unless_the_flag_is_exactly_true(rm, settings, value):
    make_client(rm, ist(2026, 8, 1, 10))
    settings.PORTFOLIO_REVIEW_TRACKER_ENABLED = value
    assert scheduling.run_quarter_job(ist(2027, 1, 1, 0, 30)) == {"enabled": False}
    assert _rows() == (0, 0)


def test_the_flag_defaults_off(settings):
    from apps.portfolio_review_kra.flags import tracker_enabled

    assert tracker_enabled() is False


# --- scheduling -----------------------------------------------------------------------------------


def test_the_first_quarter_start_run_builds_q1_scheduled_and_q4_2026_reconstructed(rm, enabled):
    make_client(rm, ist(2026, 8, 1, 10))
    summary = scheduling.run_quarter_job(ist(2027, 1, 1, 0, 30))
    assert summary["quarter"] == "2027Q1" and summary["error"] == 0
    q1 = QuarterAssignmentSnapshot.objects.get(rm=rm, quarter_start=Q1.start)
    q4 = QuarterAssignmentSnapshot.objects.get(rm=rm, quarter_start=Q4_2026.start)
    assert (q1.source, q1.is_official) == ("SCHEDULED", True)
    assert (q4.source, q4.is_official) == ("RECONSTRUCTED", False)
    # Q4 2026 has just closed: its (informational) result is stored once, Q1's is not due yet
    assert QuarterCompletionResult.objects.filter(snapshot=q4).count() == 1
    assert not QuarterCompletionResult.objects.filter(snapshot=q1).exists()


def test_repeating_the_job_changes_nothing(rm, enabled):
    make_client(rm, ist(2026, 8, 1, 10))
    now = ist(2027, 1, 1, 0, 30)
    scheduling.run_quarter_job(now)
    before = _rows()
    for minute in (31, 45):
        again = scheduling.run_quarter_job(ist(2027, 1, 1, 0, minute))
        assert again["snapshots_created"] == 0 and again["results_created"] == 0
    assert _rows() == before


def test_a_late_run_builds_the_same_snapshot_from_history(rm, make_user, enabled):
    other = make_rm(make_user, "Rina RM")
    client = make_client(rm, ist(2026, 8, 1, 10))
    assign_at(client, other, ist(2027, 1, 15, 10))  # reassigned two weeks into the quarter
    scheduling.run_quarter_job(ist(2027, 1, 20, 0, 30))  # the job only ran on Jan 20
    mine = QuarterAssignmentSnapshot.objects.get(rm=rm, quarter_start=Q1.start)
    assert set(mine.clients.values_list("client_id", flat=True)) == {client.pk}
    assert mine.source == "RECONSTRUCTED"
    assert QuarterAssignmentSnapshot.objects.get(rm=other, quarter_start=Q1.start).client_count == 0


def test_the_quarter_close_stores_each_result_once_and_opens_the_next_quarter(rm, enabled):
    clients = [make_client(rm, ist(2026, 8, 1, 10)) for _ in range(4)]
    review(clients[0], "APPROVED", decided_at=ist(2027, 2, 2, 10))
    scheduling.run_quarter_job(ist(2027, 1, 1, 0, 30))
    scheduling.run_quarter_job(ist(2027, 3, 31, 0, 30))
    assert not QuarterCompletionResult.objects.filter(quarter_start=Q1.start).exists()
    first = scheduling.run_quarter_job(ist(2027, 4, 1, 0, 30))
    assert first["quarter"] == "2027Q2" and first["results_created"] == 1
    result = QuarterCompletionResult.objects.get(rm=rm, quarter_start=Q1.start)
    assert (result.numerator, result.denominator, str(result.percentage)) == (1, 4, "25.0000")
    assert result.is_official
    assert QuarterAssignmentSnapshot.objects.filter(rm=rm, quarter_start=Q2.start).exists()
    for day in (2, 10):
        assert scheduling.run_quarter_job(ist(2027, 4, day, 0, 30))["results_created"] == 0
    assert QuarterCompletionResult.objects.filter(rm=rm, quarter_start=Q1.start).count() == 1


def test_a_missed_quarter_is_closed_by_a_later_run(rm, enabled):
    make_client(rm, ist(2026, 8, 1, 10))
    summary = scheduling.run_quarter_job(ist(2027, 5, 10, 0, 30))  # never ran in Q4 2026 / Q1 2027
    assert summary["quarter"] == "2027Q2"
    assert QuarterCompletionResult.objects.filter(rm=rm).count() == 2  # Q4 2026 and Q1 2027


def test_the_celery_task_records_a_heartbeat_and_returns_the_summary(rm, enabled):
    import time_machine

    make_client(rm, ist(2026, 8, 1, 10))
    with time_machine.travel(ist(2027, 1, 1, 0, 30), tick=False):
        result = quarter_job()
    assert result["enabled"] and result["snapshots_created"] >= 2
    heartbeat = SchedulerHeartbeat.objects.get(job="portfolio_review_kra.quarter_job")
    assert heartbeat.last_status == SchedulerHeartbeat.STATUS_SUCCESS
    assert heartbeat.last_summary["quarter"] == "2027Q1"


def test_the_task_is_registered_in_beat_at_0030_ist(settings):
    entry = settings.CELERY_BEAT_SCHEDULE["portfolio-review-quarter-job"]
    assert entry["task"] == "portfolio_review_kra.quarter_job"
    assert (str(entry["schedule"].minute), str(entry["schedule"].hour)) == ("{30}", "{0}")


# --- isolation from the KRA
# ----------------------------------------------------------------------------------


def test_the_rm_metric_catalogue_is_exactly_r01_to_r16_and_the_new_metric_is_not_in_it(enabled, rm):
    from apps.performance import metrics

    codes = [m["code"] for m in metrics.catalogue()]
    assert [c for c in codes if c.startswith("RM_")] == [f"RM_R{n:02d}" for n in range(1, 17)]
    scheduling.run_quarter_job(ist(2027, 1, 1, 0, 30))
    assert sorted(metrics.REGISTRY) == sorted(codes)


def test_no_performance_table_is_read_or_written_by_the_job(rm, enabled):
    from apps.performance.models import KPIWeight, KPIWeightVersion, MonthlyPerformance

    counts = (
        KPIWeightVersion.objects.count(),
        KPIWeight.objects.count(),
        MonthlyPerformance.objects.count(),
    )
    make_client(rm, ist(2026, 8, 1, 10))
    scheduling.run_quarter_job(ist(2027, 4, 1, 0, 30))
    assert counts == (
        KPIWeightVersion.objects.count(),
        KPIWeight.objects.count(),
        MonthlyPerformance.objects.count(),
    )


def test_a_finalized_kra_month_and_active_plans_are_unchanged_by_the_job(rm, enabled):
    from apps.performance.models import (
        KPIWeightVersion,
        MonthlyPerformance,
        PerformanceStatus,
        WeightVersionStatus,
    )

    def state():
        return (
            list(
                KPIWeightVersion.objects.filter(status=WeightVersionStatus.ACTIVE).values_list(
                    "pk", "version"
                )
            ),
            list(
                MonthlyPerformance.objects.filter(status=PerformanceStatus.FINALIZED).values_list(
                    "pk", "version", "final_total", "updated_at"
                )
            ),
        )

    before = state()
    make_client(rm, ist(2026, 8, 1, 10))
    scheduling.run_quarter_job(ist(2027, 4, 1, 0, 30))
    assert state() == before


def test_the_app_never_imports_the_performance_app():
    """A static guard: no code file of the app imports apps.performance (so it cannot register a
    metric, read a plan or write a KRA table)."""
    imports = re.compile(r"^\s*(from|import)\s+apps\.performance", re.M)
    offenders = [
        path.name
        for path in APP.rglob("*.py")
        if "tests" not in path.parts and imports.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_the_new_code_is_not_an_rm_code():
    assert not any(name.startswith("RM_") for name in dir(completion) + dir(quarters))
