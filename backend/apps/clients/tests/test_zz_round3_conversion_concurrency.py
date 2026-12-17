"""Round 3 (WS-C): lead -> client conversion under real concurrency (CONV-02).

Real concurrent transactions need committed data, so these tests use django_db(transaction=True)
with serialized_rollback=True, exactly like apps/recurring/tests/test_batch3_concurrency.py (see
its docstring for why the module fixture empties the database first and restores the seeded
migration data afterwards). A barrier makes the threads enter conversion together. Test-only.
"""

import threading

import pytest
from django.core.management import call_command
from django.db import connection

from apps.accounts import roles
from apps.clients import conversion
from apps.clients.models import Client
from apps.leads import services as leads
from apps.leads.models import Lead
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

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


@pytest.fixture
def setup(make_user):
    dm = make_user(roles.DIGITAL_MARKETING_EXECUTIVE, email="conc-dm@example.com")
    rm = EmployeeFactory(
        user=make_user(roles.RELATIONSHIP_MANAGER, email="conc-rm@example.com"),
        department=Department.objects.get(code="RM"),
        full_name="Conc RM",
    )

    def lead(phone):
        row = leads.create_lead(
            actor=dm, data={"name": f"Lead {phone}", "phone": phone, "source": "REFERRAL"}
        )
        return leads.assign_lead(actor=dm, lead_id=row.pk, rm_id=rm.pk, version=row.version)

    return rm, lead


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
        thread.join(60)
    return results


def test_the_same_lead_converted_twice_at_once_gives_exactly_one_client(setup):
    rm, make_lead = setup
    lead = make_lead("9000011111")

    def convert():
        return conversion.convert(
            actor=rm.user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": "Asha", "mobile": "9000011111"},
        )

    results = _together([convert, convert, convert])
    clients = [r for r in results if isinstance(r, Client)]
    errors = [r for r in results if not isinstance(r, Client)]
    assert len(clients) == 1, results
    # the losers are refused cleanly: the lead is already converted (404, no longer the RM's
    # active lead) or its version moved on (409) - never a second client or a server error
    assert len(errors) == 2 and all(
        getattr(e, "status_code", None) in (404, 409) for e in errors
    ), errors
    assert Client.objects.count() == 1
    assert Lead.objects.get(pk=lead.pk).stage == "CONVERTED"


def test_different_leads_converted_at_once_get_distinct_sequential_ids(setup):
    rm, make_lead = setup
    targets = [make_lead(f"90000222{n:02d}") for n in range(4)]

    def job(lead, n):
        return lambda: conversion.convert(
            actor=rm.user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": f"Client {n}", "mobile": f"90000222{n:02d}"},
        )

    results = _together([job(lead, n) for n, lead in enumerate(targets)])
    assert all(isinstance(r, Client) for r in results), results
    codes = sorted(r.client_code for r in results)
    assert len(set(codes)) == 4
    numbers = sorted(int(code.split("-")[1]) for code in codes)
    assert numbers == list(range(numbers[0], numbers[0] + 4))  # no gap, no duplicate
