"""Real concurrency for deferred-check intake decisions. Committed data is needed, so this
follows test_zz_p2_p3_concurrency.py: django_db(transaction=True, serialized_rollback=True) and
a module fixture that empties the database first and restores the seeded data afterwards."""

import threading
from datetime import date

import pytest
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import connection

from apps.accounts import roles
from apps.accounts.tests.factories import UserFactory
from apps.clients import conversion
from apps.crm import transaction_intake
from apps.crm.models import BusinessTransaction, TransactionIntake
from apps.leads import services as leads
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.verification.tests.support import complete_kyc

from .intake_support import fresh, intake_body, restrict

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


def _person(code, role=roles.EMPLOYEE):
    user = UserFactory()
    user.groups.set(Group.objects.filter(name=role))
    EmployeeFactory(user=user, email=user.email, department=Department.objects.get(code=code))
    return fresh(user)


def together(jobs):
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


def make_rm_client(phone="+91 98765 43210"):
    """An RM with one converted, KYC-complete client, all through the real services."""
    dm = UserFactory()
    dm.groups.set(Group.objects.filter(name=roles.DIGITAL_MARKETING_EXECUTIVE))
    rm_user = _person("OPS", roles.RELATIONSHIP_MANAGER)
    lead = leads.create_lead(
        actor=dm, data={"name": "Concurrent Client", "phone": phone, "source": "REFERRAL"}
    )
    lead = leads.assign_lead(
        actor=dm, lead_id=lead.pk, rm_id=rm_user.employee.pk, version=lead.version
    )
    client = conversion.convert(
        actor=rm_user,
        lead_id=lead.pk,
        version=lead.version,
        data={"name": "Concurrent Client", "mobile": phone},
    )
    return rm_user, complete_kyc(client)


def _submit(actor, client, ref):
    body = intake_body(client, external_ref=ref)
    return transaction_intake.submit_intake(
        actor=fresh(actor),
        client_id=client.pk,
        idempotency_key=body["idempotency_key"],
        product_category=body["product_category"],
        transaction_date=date.fromisoformat(body["transaction_date"]),
        amount=body["amount"],
        external_ref=ref,
    )


def _accept(reviewer, intake):
    return transaction_intake.decide_intake(
        actor=fresh(reviewer),
        intake_id=intake.pk,
        version=intake.version,
        decision="ACCEPT",
        evidence_checked=True,
        evidence_ref="log",
    )


def test_two_intakes_with_one_reference_accepted_at_once_create_one_transaction():
    rm_user, client = make_rm_client()
    rm_user = restrict(rm_user, "direct")
    first, second = _submit(rm_user, client, "SAME-1"), _submit(rm_user, client, "SAME-1")
    reviewers = [_person("OPS"), _person("OPS")]

    results = together(
        [lambda: _accept(reviewers[0], first), lambda: _accept(reviewers[1], second)]
    )

    assert not [r for r in results if isinstance(r, Exception)], results
    assert sorted(r.status for r in results) == ["ACCEPTED", "NOT_ACCEPTED"]
    assert BusinessTransaction.objects.filter(external_ref="SAME-1").count() == 1


def test_one_intake_decided_twice_at_once_is_decided_once():
    rm_user, client = make_rm_client()
    rm_user = restrict(rm_user, "direct")
    intake = _submit(rm_user, client, "ONCE-1")
    reviewers = [_person("OPS"), _person("OPS")]

    results = together(
        [lambda: _accept(reviewers[0], intake), lambda: _accept(reviewers[1], intake)]
    )

    assert len([r for r in results if isinstance(r, Exception)]) == 1, results
    assert BusinessTransaction.objects.count() == 1
    assert TransactionIntake.objects.get().status == "ACCEPTED"
