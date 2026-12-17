"""P2/P3 (27 Oct 2026): real concurrency for the verification-rules lockout guard and for My
Schedule bookings. Like test_zz_round3_conversion_concurrency.py: committed data is needed, so
django_db(transaction=True, serialized_rollback=True) with a module fixture that empties the
database first and restores the seeded migration data afterwards. Test-only."""

import threading
from datetime import datetime

import pytest
import time_machine
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import connection

from apps.accounts import roles
from apps.accounts.services import update_user
from apps.accounts.tests.factories import UserFactory
from apps.core.timeutils import IST
from apps.crm import schedule
from apps.crm.models import RmAppointment
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.verification import rules, services
from apps.verification.models import VerificationRule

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
    return user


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


def test_two_concurrent_deactivations_cannot_both_remove_the_assigned_verifiers():
    """Review H2: person changes take the rules lock first, so they are serialised."""
    admin = UserFactory()
    admin.groups.set(Group.objects.filter(name=roles.ADMIN))
    alice, bob = _person("OPS"), _person("OPS")
    for user in (alice, bob):
        services.add_assignment(
            actor=admin, category="SIP", employee_id=user.employee.pk, reason="Named verifier"
        )
    rule = VerificationRule.objects.get(category="SIP")
    services.set_mode(
        actor=admin,
        category="SIP",
        mode="ASSIGNED",
        version=rule.version,
        reason="Named people only",
    )
    results = _together(
        [lambda u=u: update_user(actor=admin, user=u, is_active=False) for u in (alice, bob)]
    )
    refused = [r for r in results if getattr(r, "code", None) == "would_leave_no_verifier"]
    assert len(refused) == 1, results
    assert len(rules.current_verifiers("SIP")) == 1


def test_concurrent_bookings_of_the_same_slot_give_one_booking():
    rm_user = _person("RM", roles.RELATIONSHIP_MANAGER)
    from apps.leads import services as leads

    dm = UserFactory()
    dm.groups.set(Group.objects.filter(name=roles.DIGITAL_MARKETING_EXECUTIVE))
    with time_machine.travel(datetime(2026, 11, 2, 9, 0, tzinfo=IST), tick=False):
        lead = leads.create_lead(
            actor=dm, data={"name": "Lead", "phone": "9000012345", "source": "REFERRAL"}
        )
        lead = leads.assign_lead(
            actor=dm, lead_id=lead.pk, rm_id=rm_user.employee.pk, version=lead.version
        )

    def book():
        with time_machine.travel(datetime(2026, 11, 2, 9, 0, tzinfo=IST), tick=False):
            return schedule.book_appointment(
                actor=rm_user,
                lead=lead.pk,
                purpose="Intro call",
                mode="VIDEO",
                starts_at=datetime(2026, 11, 3, 11, 0, tzinfo=IST),
                ends_at=datetime(2026, 11, 3, 12, 0, tzinfo=IST),
            )

    results = _together([book, book])
    booked = [r for r in results if isinstance(r, RmAppointment)]
    refused = [r for r in results if getattr(r, "code", None) == "schedule_conflict"]
    assert len(booked) == 1 and len(refused) == 1, results
    assert RmAppointment.objects.count() == 1


def _iap_of(rm_user):
    from apps.crm import services as crm

    with time_machine.travel(datetime(2026, 11, 1, 10, 0, tzinfo=IST), tick=False):
        return crm.create_iap(actor=rm_user, company="Acme")


def _file_direct(rm_user, iap, sheet):
    from datetime import date

    from apps.crm import services as crm

    def run():
        with time_machine.travel(datetime(2026, 11, 5, 19, 0, tzinfo=IST), tick=False):
            return crm.record_iap_session(
                actor=rm_user,
                iap_id=iap.pk,
                held_on=date(2026, 11, 5),
                attendee_count=20,
                attendance_evidence_ref=sheet,
                lead_list_evidence_ref="Leads",
            )

    return run


def test_concurrent_filings_of_one_attendance_sheet_give_one_session():
    """P6: the IAP row is locked before the duplicate check, so the same session filed twice at
    once is stored once."""
    from apps.crm.models import IapSession

    rm_user = _person("RM", roles.RELATIONSHIP_MANAGER)
    iap = _iap_of(rm_user)
    results = _together(
        [_file_direct(rm_user, iap, "Sheet 1"), _file_direct(rm_user, iap, " sheet 1 ")]
    )
    refused = [r for r in results if getattr(r, "code", None) == "iap_session_duplicate"]
    assert len(refused) == 1 and IapSession.objects.count() == 1, results


def test_concurrent_filings_of_two_batches_give_two_sessions():
    from apps.crm.models import IapSession

    rm_user = _person("RM", roles.RELATIONSHIP_MANAGER)
    iap = _iap_of(rm_user)
    results = _together(
        [_file_direct(rm_user, iap, "Sheet 1"), _file_direct(rm_user, iap, "Sheet 2")]
    )
    assert all(isinstance(r, IapSession) for r in results), results
    assert IapSession.objects.count() == 2


def test_a_kyc_downgrade_in_progress_blocks_a_concurrent_business_submission():
    """K2 (28 Oct 2026): submit_transaction reads the client's KYC under the client row lock. While
    an Operations user's KYC change holds that lock, the RM's submission waits and then sees the
    new (PENDING) status - it never slips through on the old COMPLETED value."""
    from datetime import date

    from django.db import transaction

    from apps.clients.models import Client, KycStatus
    from apps.crm import services as crm
    from apps.crm.models import BusinessTransaction
    from apps.leads import services as leads

    rm_user = _person("RM", roles.RELATIONSHIP_MANAGER)
    dm = UserFactory()
    dm.groups.set(Group.objects.filter(name=roles.DIGITAL_MARKETING_EXECUTIVE))
    with time_machine.travel(datetime(2026, 11, 2, 9, 0, tzinfo=IST), tick=False):
        from apps.clients import conversion

        lead = leads.create_lead(
            actor=dm, data={"name": "Client", "phone": "9000054321", "source": "REFERRAL"}
        )
        lead = leads.assign_lead(
            actor=dm, lead_id=lead.pk, rm_id=rm_user.employee.pk, version=lead.version
        )
        client = conversion.convert(
            actor=rm_user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": "Client", "mobile": "9000054321"},
        )
    Client.objects.filter(pk=client.pk).update(
        kyc_status=KycStatus.COMPLETED, kyc_completed_on=date(2026, 11, 1)
    )
    locked, done = threading.Event(), threading.Event()

    def downgrade():
        with transaction.atomic():
            row = Client.objects.select_for_update().get(pk=client.pk)
            row.kyc_status, row.kyc_completed_on = KycStatus.PENDING, None
            row.save(update_fields=["kyc_status", "kyc_completed_on"])
            locked.set()
            done.wait(1.5)  # hold the lock while the submission tries to read the client
        return "downgraded"

    def submit():
        locked.wait(10)
        try:
            return crm.submit_transaction(
                actor=rm_user,
                client_id=client.pk,
                product_category="SIP",
                transaction_date=date(2026, 11, 2),
                amount="5000",
                frequency="MONTHLY",
                external_ref="RACE-1",
            )
        finally:
            done.set()

    results = _together([downgrade, submit])
    refused = [r for r in results if getattr(r, "code", None) == "kyc_not_verified"]
    assert len(refused) == 1, results
    assert not BusinessTransaction.objects.exists()
