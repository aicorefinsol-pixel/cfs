"""Phase 5, package 3: the reminder job under real concurrency - two workers running the same stage
at once record it once and notify once, and the job running beside a reassignment or the RM marking
the obligation unable neither deadlocks nor loses a record. Like the other concurrency tests,
committed data is needed (django_db(transaction=True)); a module fixture empties the database first
and restores the seeded data afterwards."""

import threading
from datetime import datetime, timedelta

import pytest
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

from apps.clients import services as client_services
from apps.core.timeutils import IST
from apps.notifications.models import Notification, NotificationKind
from apps.redemptions import portfolio_reminders as reminders
from apps.redemptions import portfolio_updates
from apps.redemptions.models import PortfolioUpdateEvent
from apps.redemptions.tests.pu_helpers import at, item_of, verified_execution

pytestmark = [
    pytest.mark.django_db(transaction=True, serialized_rollback=True),
    pytest.mark.usefixtures("open_recording"),
]
NOW = datetime(2026, 11, 24, 10, tzinfo=IST)  # 3 business days after the verification
STAGES = ("pu.reminder_sent", "pu.escalation_sent", "pu.followup_due_sent", "pu.no_recipient")


@pytest.fixture(scope="module", autouse=True)
def _start_from_an_empty_database(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        call_command(
            "flush",
            interactive=False,
            inhibit_post_migrate=True,
            reset_sequences=False,
            verbosity=0,
        )
    yield
    with django_db_blocker.unblock():
        call_command(
            "flush",
            interactive=False,
            inhibit_post_migrate=True,
            reset_sequences=False,
            verbosity=0,
        )
        seeded = getattr(connection, "_test_serialized_contents", None)
        if seeded:
            connection.creation.deserialize_db_from_string(seeded)
        else:
            call_command("flush", interactive=False, reset_sequences=False, verbosity=0)


def _together(jobs):
    barrier = threading.Barrier(len(jobs), timeout=20)
    results = []

    def run(job):
        try:
            barrier.wait()
            results.append(job())
        except Exception as error:  # noqa: BLE001 - reported by the assertions
            results.append(error)
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(job,)) for job in jobs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(90)
    return results


def _errors(results):
    return [r for r in results if isinstance(r, Exception)]


@pytest.fixture
def obligation(kyc_client, rm_emp, ops_a, ops_b, ops_c):
    with at(0):
        return item_of(
            verified_execution(rm_emp, kyc_client, (ops_a, ops_b, ops_c), "UTR CR1")
        ).obligation


def _stage_events(obligation):
    return PortfolioUpdateEvent.objects.filter(obligation=obligation, action__in=STAGES)


def test_two_workers_running_the_same_stage_record_and_notify_it_once(obligation, rm_emp):
    results = _together([lambda: reminders.run_portfolio_update_reminders(now=NOW)] * 4)
    assert not _errors(results), results
    assert sum(r["sent"] for r in results) == 1  # exactly one worker sent it
    assert _stage_events(obligation).count() == 1
    notes = Notification.objects.filter(
        kind=NotificationKind.PORTFOLIO_UPDATE, recipient=rm_emp.user
    )
    assert notes.count() == 2  # the initial one and the single reminder
    assert len({n.dedup_key for n in notes}) == 2


def test_the_job_and_a_reassignment_together_neither_deadlock_nor_lose_a_record(
    obligation, kyc_client, rm_emp, rm2_emp, admin_user
):
    results = _together(
        [
            lambda: reminders.run_portfolio_update_reminders(now=NOW),
            lambda: client_services.reassign(
                actor=admin_user,
                client_id=kyc_client.pk,
                rm_id=rm2_emp.pk,
                reason="Territory change",
            ),
        ]
    )
    assert not _errors(results), results
    assert _stage_events(obligation).count() == 1  # the stage is recorded once
    obligation.refresh_from_db()
    assert obligation.responsible_rm_id == rm2_emp.pk  # and the transfer was applied
    reminder = Notification.objects.filter(dedup_key__contains=":rm:3:")
    assert reminder.count() == 1  # to whichever RM held the obligation when the job ran


def test_the_job_and_the_rm_marking_it_unable_together_leave_a_consistent_record(
    obligation, rm_emp
):
    results = _together(
        [
            lambda: reminders.run_portfolio_update_reminders(now=NOW),
            lambda: portfolio_updates.record_unable(
                actor=rm_emp.user,
                obligation_id=obligation.pk,
                reason="Client is travelling",
                next_followup_on=timezone.localdate() + timedelta(days=3),
            ),
        ]
    )
    assert not _errors(results), results
    obligation.refresh_from_db()
    assert obligation.status == "UNABLE"
    assert _stage_events(obligation).count() in (0, 1)  # the reminder ran before or after it
    assert (
        len({e.stage_key for e in _stage_events(obligation)}) == _stage_events(obligation).count()
    )
