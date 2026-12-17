# ruff: noqa: F811  (the shared fixture is imported, then used by name as a test argument)
"""Leave Phase 3 ledger under REAL concurrency on PostgreSQL: overspending, duplicate and
conflicting idempotency keys, parent limits, double credit and an entitlement correction racing a
reservation.

Each worker runs in its own thread with its own database connection and committed transaction; a
barrier makes them start together; every wait has a timeout; the assertions are about the FINAL
ledger state and the stable error each loser receives. WRITTEN, NOT EXECUTED under the Phase 3
implementation authorisation (they need leave migration 0006). Like the other *_concurrency tests
this needs committed data, so it uses transaction=True with serialized_rollback and starts from an
empty database. All values are TEST values."""

from datetime import date
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import connection

from apps.audit.models import AuditLog
from apps.leave import entitlement_services as ent_svc
from apps.leave import ledger_services as svc
from apps.leave.errors import (
    LeaveStateError,
    LedgerIdempotencyConflict,
    LedgerInsufficientBalance,
    LedgerLimitExceeded,
)
from apps.leave.models import LeaveLedgerEntry, LeaveType
from apps.leave.tests.test_zz_entitlement_concurrency import MANUAL, Y2027, world  # noqa: F401
from apps.leave.tests.test_zz_leave_concurrency import together

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

JUNE = date(2027, 6, 10)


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


def funded(world, days="9"):
    """A verified manual EL entitlement of `days`, credited to the ledger."""
    row = ent_svc.create_entitlement(
        actor=world.hr,
        employee_id=world.employee.pk,
        leave_type_code="EL",
        year_start=Y2027,
        days=days,
        reason="Service award",
        evidence="HR-2027-14",
    )
    ent_svc.verify_entitlement(actor=world.admin, entitlement_id=row.pk, digest=row.facts_digest)
    return row


def balance(world):
    return svc.balance_of(world.employee.pk, LeaveType.objects.get(code="EL").pk, Y2027)


def reserve(world, days, key):
    return svc.reserve(
        actor=world.hr,
        employee_id=world.employee.pk,
        leave_type_code="EL",
        leave_date=JUNE,
        days=days,
        source_id=40,
        idempotency_key=key,
    )


def test_simultaneous_reservations_can_never_overspend_the_balance(world):
    funded(world)  # 9 days
    results = together([lambda n=n: reserve(world, "2", f"r{n}") for n in range(6)])  # 12 wanted
    won = [r for r in results if isinstance(r, LeaveLedgerEntry)]
    lost = [r for r in results if not isinstance(r, LeaveLedgerEntry)]
    assert len(won) == 4 and len(lost) == 2, results  # 4 x 2 = 8 <= 9; a fifth would make 10
    assert all(isinstance(e, LedgerInsufficientBalance) and e.status_code == 409 for e in lost), (
        lost
    )
    b = balance(world)
    assert (b.reserved, b.available) == (Decimal(8), Decimal(1)) and b.available >= 0
    assert LeaveLedgerEntry.objects.filter(entry_type="RESERVE").count() == 4


def test_the_same_key_and_facts_posted_at_once_gives_one_entry_for_everyone(world):
    funded(world)
    results = together([lambda: reserve(world, "2", "same-key") for _ in range(4)])
    assert all(isinstance(r, LeaveLedgerEntry) for r in results), results
    assert len({r.pk for r in results}) == 1
    assert LeaveLedgerEntry.objects.filter(entry_type="RESERVE").count() == 1
    assert balance(world).reserved == Decimal(2)
    assert AuditLog.objects.filter(action="leave.ledger_reserve").count() == 1


def test_the_same_key_with_different_facts_posted_at_once_has_one_winner(world):
    funded(world)
    results = together([lambda n=n: reserve(world, str(n + 1), "contested") for n in range(4)])
    won = [r for r in results if isinstance(r, LeaveLedgerEntry)]
    lost = [r for r in results if isinstance(r, LedgerIdempotencyConflict)]
    assert len(won) == 1 and len(lost) == 3, results
    assert LeaveLedgerEntry.objects.filter(idempotency_key="contested").count() == 1


def test_consumptions_racing_for_one_reservation_cannot_exceed_it(world):
    funded(world)
    reservation = reserve(world, "5", "r1")
    results = together(
        [
            lambda n=n: svc.consume(
                actor=world.hr,
                reservation_id=reservation.pk,
                days="3",
                source_id=40,
                idempotency_key=f"c{n}",
            )
            for n in range(3)
        ]
    )
    won = [r for r in results if isinstance(r, LeaveLedgerEntry)]
    lost = [r for r in results if not isinstance(r, LeaveLedgerEntry)]
    assert len(won) == 1 and len(lost) == 2, results  # 3 + 3 > 5
    assert all(isinstance(e, LedgerLimitExceeded) for e in lost), lost
    b = balance(world)
    assert (b.reserved, b.consumed) == (Decimal(2), Decimal(3))


def test_a_consumption_and_a_release_racing_for_one_reservation_never_total_more_than_it(world):
    funded(world)
    reservation = reserve(world, "4", "r1")
    results = together(
        [
            lambda: svc.consume(
                actor=world.hr,
                reservation_id=reservation.pk,
                days="3",
                source_id=40,
                idempotency_key="c1",
            ),
            lambda: svc.release(
                actor=world.hr,
                reservation_id=reservation.pk,
                days="3",
                source_id=40,
                idempotency_key="x1",
            ),
        ]
    )
    assert sum(isinstance(r, LeaveLedgerEntry) for r in results) == 1, results  # 3 + 3 > 4
    assert any(isinstance(r, LedgerLimitExceeded) for r in results)
    b = balance(world)
    assert b.reserved == Decimal(1) and b.consumed in (Decimal(0), Decimal(3))  # 4 - 3 either way
    assert b.available == Decimal(9) - b.reserved - b.consumed  # the identity holds either way


def test_two_admins_verifying_one_entitlement_at_once_credit_it_exactly_once(world):
    row = ent_svc.create_entitlement(
        actor=world.hr,
        employee_id=world.employee.pk,
        leave_type_code="EL",
        year_start=Y2027,
        **MANUAL,
    )
    results = together(
        [
            lambda admin=admin: ent_svc.verify_entitlement(
                actor=admin, entitlement_id=row.pk, digest=row.facts_digest
            )
            for admin in (world.admin, world.admin2, world.admin, world.admin2)
        ]
    )
    assert sum(not isinstance(r, Exception) for r in results) == 1, results
    assert all(isinstance(e, LeaveStateError) for e in results if isinstance(e, Exception))
    assert LeaveLedgerEntry.objects.filter(entry_type="CREDIT").count() == 1
    assert balance(world).credited == Decimal(9)
    assert AuditLog.objects.filter(action="leave.ledger_credit").count() == 1


def test_a_lowering_correction_racing_a_reservation_never_leaves_a_negative_balance(world):
    old = funded(world)  # 9 days
    draft = ent_svc.start_correction(
        actor=world.hr, entitlement_id=old.pk, days="4", reason="Lowered", evidence="HR-9"
    )
    results = together(
        [
            lambda: ent_svc.verify_entitlement(
                actor=world.admin2, entitlement_id=draft.pk, digest=draft.facts_digest
            ),
            lambda: reserve(world, "6", "race-r"),
        ]
    )
    verify, reserved = results
    b = balance(world)
    assert b.available >= 0 and b.reserved >= 0
    if not isinstance(
        verify, Exception
    ):  # the correction was verified first: 4 credited, no room for 6
        assert isinstance(reserved, LedgerInsufficientBalance), results
        assert (b.credited, b.reserved) == (Decimal(4), Decimal(0))
    else:  # the reservation came first: the correction below 6 is refused, the old credit stays
        assert isinstance(verify, LedgerInsufficientBalance) and isinstance(
            reserved, LeaveLedgerEntry
        ), results
        assert (b.credited, b.reserved) == (Decimal(9), Decimal(6))
        assert ent_svc.current_entitlement(world.employee.pk, old.leave_type_id, Y2027).pk == old.pk
