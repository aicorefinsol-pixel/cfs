"""Package 9: lifecycle notifications under real concurrency - the same event delivered by several
workers at once writes one notification per recipient. Committed data is needed
(django_db(transaction=True)); a module fixture empties the database first and restores the seeded
data afterwards, like the other concurrency tests."""

import threading

import pytest
from django.core.management import call_command
from django.db import connection

from apps.accounts.tests.factories import UserFactory
from apps.notifications.models import Notification, NotificationKind
from apps.redemptions import lifecycle

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)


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
        thread.join(timeout=60)
    return results


def test_the_same_event_delivered_by_many_workers_notifies_each_person_once():
    people = [UserFactory(), UserFactory(), UserFactory()]
    jobs = [
        lambda: lifecycle._notify(
            people,
            "rq",
            4242,
            NotificationKind.REDEMPTION,
            "Redemption request #1 approved",
            "Approved.",
        )
        for _ in range(6)
    ]
    results = _together(jobs)
    assert not [r for r in results if isinstance(r, Exception)], results
    assert Notification.objects.filter(dedup_key__startswith="rq:4242:").count() == 3
    for person in people:
        mine = Notification.objects.filter(recipient=person, kind=NotificationKind.REDEMPTION)
        assert mine.count() == 1
