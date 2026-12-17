"""Batch 3: the threaded halves of T1-5b (one-off pause note) and T3-12 (same-owner recovery).

Real concurrent transactions need committed data, so these tests use
django_db(transaction=True); serialized_rollback=True restores the seeded migration data
(scheduler account, task types, departments) that a transactional test would otherwise flush.
Django loads that data into an EMPTY database; an earlier transaction=True test elsewhere in the
suite (apps/realtime) leaves the content types and permissions that its flush re-creates, with
new ids, which collide with the loaded ones. The module fixture below therefore empties the
database first (as Django's own serialized teardown does) and, afterwards, loads the seeded
data back, so the test database is left as migrations created it (also for --reuse-db).
Test-only.
A barrier makes both threads finish their unlocked reads before either takes a lock, which is
the race the deterministic tests in the other Batch 3 modules simulate step by step.
"""

import threading
from datetime import date

import pytest
from django.core.management import call_command
from django.db import connection

from apps.audit.models import AuditLog
from apps.notifications.models import Notification, NotificationKind
from apps.org.services import update_employee
from apps.recurring import generator
from apps.recurring import services as rs
from apps.recurring.models import RecurringSchedule, Responsibility, ScheduleOccurrence
from apps.tasks.models import Task, TaskTemplate

from .scheduled_helpers import at, duty, only, run

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)
NOTE = generator.ONCE_PAUSED_ACTION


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
        else:  # not serialized: leave it as any other transactional test does
            call_command("flush", interactive=False, reset_sequences=False, verbosity=0)


def _race(target, wrap_name, count=2):
    """Run `target` in `count` threads; `generator.<wrap_name>` waits at a barrier first."""
    barrier = threading.Barrier(count, timeout=20)
    real = getattr(generator, wrap_name)
    results, errors = [], []

    def waiting(*args, **kwargs):
        value = real(*args, **kwargs) if wrap_name == "_paused_once" else None
        barrier.wait()  # both threads have done their unlocked read
        return value if wrap_name == "_paused_once" else real(*args, **kwargs)

    def body():
        try:
            results.append(target())
        except Exception as error:  # reported by the assertion below
            errors.append(error)
        finally:
            connection.close()

    setattr(generator, wrap_name, waiting)
    try:
        threads = [threading.Thread(target=body) for _ in range(count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
    finally:
        setattr(generator, wrap_name, real)
    assert not errors, errors
    assert all(not thread.is_alive() for thread in threads)
    return results


def _set_active(admin_user, employee, active, *parts):
    with at(*parts):
        employee.refresh_from_db()
        update_employee(
            actor=admin_user, employee=employee, version=employee.version, is_active=active
        )


def test_t1_5b_threaded_two_runs_write_one_pause_note(admin_user, ops):
    feed = TaskTemplate.objects.get(code="FEED_UPLOAD")
    schedule = only(
        duty(
            ops["rahul_emp"],
            admin_user,
            template=feed,
            frequency="ONCE",
            run_date=date(2026, 10, 6),
            start=date(2026, 10, 1),
            end=date(2026, 10, 31),
        )
    )
    for day, active in ((2, False), (12, True)):
        with at(2026, 10, day, 9, 0):
            schedule.refresh_from_db()
            rs.update_schedule(
                actor=admin_user, schedule=schedule, version=schedule.version, is_active=active
            )

    with at(2026, 10, 12, 9, 1):
        summaries = _race(generator.generate_due_occurrences, "_paused_once")
    assert len(summaries) == 2
    notes = AuditLog.objects.filter(
        action=NOTE, entity_type="recurring_schedule", entity_id=str(schedule.pk)
    )
    assert notes.count() == 1
    assert not Task.objects.filter(schedule=schedule).exists()
    assert not ScheduleOccurrence.objects.filter(schedule=schedule).exists()


def test_t3_12_threaded_two_recoveries_create_one_task(admin_user, ops):
    RecurringSchedule.objects.filter(frequency="DAILY").update(effective_from=date(2026, 10, 5))
    feed = Responsibility.objects.get(code="FEED_UPLOAD")
    rahul = ops["rahul_emp"]
    with at(2026, 10, 1, 9, 0):
        rs.assign_owner(
            actor=admin_user, responsibility=feed, employee=rahul, effective_from=date(2026, 10, 1)
        )
    _set_active(admin_user, rahul, False, 2026, 10, 5, 9, 0)
    run(2026, 10, 5, 10, 0)  # skipped: Rahul is inactive
    _set_active(admin_user, rahul, True, 2026, 10, 5, 10, 30)
    row = ScheduleOccurrence.objects.get(
        schedule__responsibility=feed, occurrence_date=date(2026, 10, 5)
    )
    assert row.status == "SKIPPED" and generator._owner_skip(row.detail) == "inactive"

    # each caller has its own copy, read while the row was still SKIPPED (as two processes would)
    copies = [ScheduleOccurrence.objects.get(pk=row.pk) for _ in range(2)]
    with at(2026, 10, 5, 10, 31):
        scheduler = generator.scheduler_user()
        now = generator.timezone.now()
        results = _race(
            lambda: generator._recover_skipped(copies.pop(), now, scheduler), "_owner_locked"
        )
    assert sorted(results) == [False, True]
    assert Task.objects.filter(responsibility=feed).count() == 1
    row.refresh_from_db()
    assert row.status == "GENERATED" and row.task is not None
    assert ScheduleOccurrence.objects.filter(schedule=row.schedule).count() == 1
    assert AuditLog.objects.filter(action="recurring.occurrence_recovered").count() == 1
    assert Notification.objects.filter(kind=NotificationKind.TASK_GENERATED).count() == 1
