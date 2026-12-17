"""Two simultaneous submissions of the same completion evidence: exactly one completes, exactly
one credit and one client exist, the loser is a clean idempotent retry or a conflict."""

import threading

import pytest
from django.core.management import call_command
from django.db import connection, connections, transaction

from apps.clients.models import Client
from apps.sourcing import evidence_services
from apps.sourcing.api.serializers import EvidenceSerializer
from apps.sourcing.models import SourcingCredit, SourcingEvidence

from .test_workflow import (  # noqa: F401  (people is a fixture)
    API,
    act,
    people,
    sip_evidence,
    started,
)

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)


@pytest.fixture(scope="module", autouse=True)
def _start_from_an_empty_database(django_db_setup, django_db_blocker):
    """Same pattern as the other test_zz_ concurrency modules: committed data is needed, so empty
    the
    database first and restore the seeded migration data afterwards. Test-only."""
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


def _parsed():
    ser = EvidenceSerializer(data=sip_evidence())
    ser.is_valid(raise_exception=True)  # the same parsing the endpoint applies (dates, decimals)
    return ser.validated_data


def test_two_simultaneous_identical_submissions_complete_once_and_credit_once(people, client_for):  # noqa: F811
    p = people
    pid, ops = started(client_for, p, "SIP", p["ops"])
    actor = p["ops"]
    results, errors = [], []
    barrier = threading.Barrier(2)

    def run():
        try:
            barrier.wait(timeout=10)
            with transaction.atomic():
                results.append(
                    evidence_services.submit_evidence(
                        actor=actor, prospect_id=pid, data=dict(_parsed())
                    )
                )
        except Exception as exc:  # noqa: BLE001 - the loser may legitimately be refused
            errors.append(exc)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=run) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(timeout=60) for t in threads]
    connection.close()

    assert len(results) + len(errors) == 2
    assert any(not r["already_completed"] for r in results), (
        results,
        [getattr(e, "fields", e) for e in errors],
    )
    assert SourcingEvidence.objects.filter(prospect_id=pid, voided_at__isnull=True).count() == 1
    assert SourcingCredit.objects.filter(prospect_id=pid).count() == 1
    assert Client.objects.filter(mobile_normalized="9829011122").count() == 1
