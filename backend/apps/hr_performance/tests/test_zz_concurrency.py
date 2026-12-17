"""Real concurrent database connections. Needs committed data, hence the transaction mark and the
test_zz_ file name (same convention as the other concurrency tests)."""

import threading

import pytest
from django.core.management import call_command
from django.db import connection, connections

from apps.core.errors import AppError
from apps.hr_performance import services
from apps.hr_performance.models import Event, Revision, RevisionState
from apps.tasks.tests.conftest import private_media  # noqa: F401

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


def race(*jobs):
    barrier = threading.Barrier(len(jobs))
    outcome = {}

    def attempt(i, job):
        try:
            barrier.wait(timeout=20)
            outcome[i] = job()
        except Exception as exc:  # noqa: BLE001 - the test inspects whatever happened
            outcome[i] = exc
        finally:
            connections.close_all()

    threads = [threading.Thread(target=attempt, args=(i, j)) for i, j in enumerate(jobs)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    return [outcome[i] for i in range(len(jobs))]


def test_two_open_draft_calls_make_one_revision(hr, period):
    results = race(*[lambda: services.open_draft(hr, period[0], period[1]).pk] * 2)
    assert all(isinstance(r, int) for r in results), results
    assert len(set(results)) == 1
    assert Revision.objects.filter(month__employee=hr.employee).count() == 1


def test_two_admins_approving_same_submission_one_wins(submitted, verifier, verifier_two):
    results = race(
        lambda: services.decide(verifier, submitted.pk, "APPROVE"),
        lambda: services.decide(verifier_two, submitted.pk, "APPROVE"),
    )
    wins = [r for r in results if isinstance(r, dict)]
    losses = [r for r in results if isinstance(r, AppError)]
    assert len(wins) == 1 and len(losses) == 1, results
    assert Event.objects.filter(revision=submitted, kind="APPROVED").count() == 1
    assert Revision.objects.filter(month=submitted.month, state=RevisionState.APPROVED).count() == 1


def test_approve_and_reject_race_ends_in_one_state(submitted, verifier, verifier_two):
    results = race(
        lambda: services.decide(verifier, submitted.pk, "APPROVE"),
        lambda: services.decide(verifier_two, submitted.pk, "REJECT", "Does not match the sheet."),
    )
    assert sum(isinstance(r, dict) for r in results) == 1, results
    submitted.refresh_from_db()
    assert submitted.state in (RevisionState.APPROVED, RevisionState.REJECTED)
    assert Event.objects.filter(revision=submitted, kind__in=["APPROVED", "REJECTED"]).count() == 1


def test_double_submit_one_wins(hr, period, entry_data, upload, private_media):
    draft = services.open_draft(hr, period[0], period[1])
    services.add_entry(hr, draft.pk, entry_data)
    services.add_evidence(hr, draft.pk, upload())
    results = race(
        lambda: services.submit(hr, draft.pk),
        lambda: services.submit(hr, draft.pk),
    )
    assert sum(isinstance(r, Revision) for r in results) == 1, results
    assert Event.objects.filter(revision=draft, kind="SUBMITTED").count() == 1
