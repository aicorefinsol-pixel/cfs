# ruff: noqa: F811  (shared fixtures are imported, then used by name as test arguments)
"""Leave Phase 3 (the append-only balance ledger) on a migrated PostgreSQL test database: the
posting services, the database trigger (immutability and the accounting itself), the entitlement
integration, the read-only API and the dry-run reconciliation. WRITTEN, NOT EXECUTED under the
Phase 3 implementation authorisation (they need leave migration 0006 applied and a database); the
database-free rules are in test_ledger_pure.py.

Test users receive their permissions directly (test set-up only); nothing under test grants anything
to any role. All numbers are TEST values, not company policy."""

import uuid
from datetime import date
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction

from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.leave import entitlement_services as ent_svc
from apps.leave import ledger as lg
from apps.leave import ledger_services as svc
from apps.leave import perms
from apps.leave.errors import (
    EntitlementMakerChecker,
    LeavePermissionDenied,
    LedgerCorrectionNotIndependent,
    LedgerIdempotencyConflict,
    LedgerInsufficientBalance,
    LedgerLimitExceeded,
)
from apps.leave.models import LeaveEntitlement, LeaveLedgerEntry, LeaveType
from apps.leave.tests.test_entitlements_db import (  # noqa: F401 - the shared fixtures
    MANUAL,
    Y2027,
    employee,
    enter,
    grant,
    sql,
    staff,
    verified,
    world,
)
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db

API = "/api/v1/leave"
JUNE = date(2027, 6, 10)  # a leave date inside the 2027-28 leave year


def code_id(code):
    return LeaveType.objects.get(code=code).pk


def balance(emp, code="CL", year=Y2027):
    return svc.balance_of(emp.pk, code_id(code), year)


def count(**filters):
    return LeaveLedgerEntry.objects.filter(**filters).count()


def audit_count(action):
    return AuditLog.objects.filter(action=action).count()


def reserve(staff, emp, days, key, leave_date=JUNE, code="CL", source_id=40):
    return svc.reserve(
        actor=staff.hr,
        employee_id=emp.pk,
        leave_type_code=code,
        leave_date=leave_date,
        days=days,
        source_id=source_id,
        idempotency_key=key,
    )


@pytest.fixture
def funded(staff, world, employee):
    """An employee whose verified CL entitlement of 12 days has been credited."""
    row = verified(staff, employee)
    return SimpleCredit(row, LeaveLedgerEntry.objects.get(entitlement=row, entry_type="CREDIT"))


class SimpleCredit:
    def __init__(self, entitlement, credit):
        self.entitlement, self.credit = entitlement, credit


def raw(template, **over):
    """A ledger row written straight through the ORM (bypassing every service), for the tests of
    the database trigger and constraints."""
    values = dict(
        employee=template.employee,
        leave_type=template.leave_type,
        leave_year=template.leave_year,
        year_start=template.year_start,
        year_end=template.year_end,
        entry_type="RESERVE",
        days=Decimal("1"),
        effective_date=JUNE,
        source_type="LEAVE_REQUEST",
        source_id=99,
        idempotency_key=f"raw:{uuid.uuid4()}",
        entry_digest="d" * 64,
        created_by=template.created_by,
    )
    values.update(over)
    return LeaveLedgerEntry.objects.create(**values)


# --- verified entitlement credit, in the verification transaction ---


def test_verifying_an_annual_entitlement_posts_its_credit_with_the_policy_version_and_digest(
    staff, world, employee
):
    row = enter(staff, employee)
    assert count() == 0  # a draft credits nothing
    done = ent_svc.verify_entitlement(
        actor=staff.admin, entitlement_id=row.pk, digest=row.facts_digest
    )
    credit = LeaveLedgerEntry.objects.get()
    assert (
        credit.entry_type == "CREDIT"
        and credit.days == Decimal("12.00")
        and credit.entitlement_id == done.pk
    )
    assert (
        credit.policy_version_id == world.cl.pk and credit.policy_digest == world.cl.params_digest
    )
    assert credit.effective_date == done.effective_from and credit.year_start == Y2027
    assert credit.source_type == "ENTITLEMENT" and credit.source_id == done.pk
    assert credit.idempotency_key == f"entitlement:{done.pk}:credit"
    assert credit.created_by_id == staff.admin.pk and credit.verified_by_id is None
    assert credit.entry_digest == lg.entry_digest(
        lg.facts_payload(
            employee_id=employee.pk,
            leave_type_code="CL",
            year_start=Y2027,
            year_end=date(2028, 3, 31),
            entry_type="CREDIT",
            days=Decimal("12"),
            effective_date=done.effective_from,
            entitlement_id=done.pk,
            reference_entry_id=None,
            source_type="ENTITLEMENT",
            source_id=done.pk,
            policy_version_id=world.cl.pk,
            policy_digest=world.cl.params_digest,
            reason="",
            evidence="",
        )
    )
    assert balance(employee).credited == Decimal("12") and balance(employee).available == Decimal(
        "12"
    )
    assert audit_count("leave.ledger_credit") == 1


def test_a_manual_entitlement_is_credited_and_a_monthly_one_is_not_until_phase_six(
    staff, world, employee
):
    verified(staff, employee, "EL", **MANUAL)
    assert balance(employee, "EL").credited == Decimal("9")
    verified(staff, employee, "SL")  # monthly accrual: 1.5 a month
    assert count(leave_type_id=code_id("SL")) == 0 and balance(employee, "SL").credited == 0


def test_a_rejected_entitlement_and_a_rejected_correction_post_nothing(staff, world, employee):
    row = enter(staff, employee, "EL", **MANUAL)
    ent_svc.reject_entitlement(actor=staff.admin, entitlement_id=row.pk, reason="Wrong")
    assert count() == 0
    old = verified(staff, employee, "EL", **MANUAL)
    before = list(LeaveLedgerEntry.objects.values_list("pk", flat=True))
    draft = ent_svc.start_correction(
        actor=staff.hr, entitlement_id=old.pk, days="14", reason="r", evidence="e"
    )
    ent_svc.reject_entitlement(actor=staff.admin, entitlement_id=draft.pk, reason="No")
    assert list(LeaveLedgerEntry.objects.values_list("pk", flat=True)) == before
    assert balance(employee, "EL").credited == Decimal("9")


def test_a_failure_to_post_rolls_the_whole_verification_back(staff, world, employee, monkeypatch):
    row = enter(staff, employee)

    def broken(**kwargs):
        raise RuntimeError("ledger down")

    monkeypatch.setattr(ent_svc.ledger_services, "post_for_verified_entitlement", broken)
    with pytest.raises(RuntimeError):
        ent_svc.verify_entitlement(
            actor=staff.admin, entitlement_id=row.pk, digest=row.facts_digest
        )
    row.refresh_from_db()
    assert row.status == "DRAFT" and row.decided_by_id is None and count() == 0
    assert audit_count("leave.entitlement_verified") == 0


def test_the_independent_verification_rule_still_blocks_the_credit(staff, world, employee):
    own = enter(
        staff, EmployeeFactory(full_name="Own", date_of_joining=date(2024, 1, 10)), actor=staff.both
    )
    with pytest.raises(EntitlementMakerChecker):
        ent_svc.verify_entitlement(actor=staff.both, entitlement_id=own.pk, digest=own.facts_digest)
    assert count() == 0


# --- leave without pay, immutability and the constraints ---


def test_leave_without_pay_never_has_a_ledger(staff, world, funded, employee):
    with pytest.raises(FieldValidationError) as caught:
        svc.bucket_for_leave_date(employee.pk, "LWP", JUNE)
    assert caught.value.code == "leave_ledger_lwp"
    with pytest.raises(IntegrityError, match="never has a leave ledger"), transaction.atomic():
        raw(funded.credit, leave_type=LeaveType.objects.get(code="LWP"))


def test_an_entry_can_never_be_updated_or_deleted(funded):
    for statement in (
        "UPDATE leave_ledger_entry SET days = 1 WHERE id = %s",
        "UPDATE leave_ledger_entry SET reason = 'x' WHERE id = %s",
        "DELETE FROM leave_ledger_entry WHERE id = %s",
    ):
        with pytest.raises(IntegrityError, match="never updated or deleted"), transaction.atomic():
            sql(statement, [funded.credit.pk])
    with pytest.raises(IntegrityError), transaction.atomic():
        funded.credit.days = Decimal("1")
        funded.credit.save()
    with pytest.raises(IntegrityError), transaction.atomic():
        funded.credit.delete()


def test_the_guard_and_truncate_triggers_exist_and_the_guard_is_enabled(funded):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT t.tgname, t.tgenabled::text FROM pg_trigger t WHERE NOT t.tgisinternal "
            "AND t.tgrelid = to_regclass('leave_ledger_entry') ORDER BY 1"
        )
        found = dict(cursor.fetchall())
    assert found["leave_ledger_guard"] == "O" and "leave_ledger_entry_no_truncate" in found


@pytest.mark.parametrize("days", ["0.25", "0.75", "1.1", "0", "-1"])
def test_the_database_refuses_any_amount_that_is_not_a_positive_half_day_step(funded, days):
    # the BEFORE INSERT guard runs ahead of the CHECK constraints: a negative amount is stopped by
    # its balance rule, every other amount by leave_led_days_chk
    expected = "never goes below zero" if days == "-1" else "leave_led_days_chk"
    with pytest.raises(IntegrityError, match=expected), transaction.atomic():
        raw(funded.credit, days=Decimal(days))


def test_the_database_refuses_an_entry_of_another_type_or_a_wrong_source_or_reference_shape(funded):
    with pytest.raises(IntegrityError), transaction.atomic():
        raw(funded.credit, entry_type="EXPIRE")
    with pytest.raises(IntegrityError), transaction.atomic():
        raw(funded.credit, entry_type="CARRY_IN")
    with pytest.raises(IntegrityError, match="leave_led_source_chk"), transaction.atomic():
        raw(funded.credit, source_type="ENTITLEMENT")  # a reservation comes from a leave request
    # a release needs its reservation: the guard (which runs before the CHECK) refuses it first
    with pytest.raises(IntegrityError, match="refers to its own"), transaction.atomic():
        raw(funded.credit, entry_type="RELEASE")


def test_a_credit_must_come_from_the_current_verified_annual_or_manual_entitlement(
    staff, world, employee
):
    draft = enter(staff, employee, "EL", **MANUAL)
    template = verified(staff, EmployeeFactory(full_name="T", date_of_joining=date(2024, 1, 10)))
    template_credit = LeaveLedgerEntry.objects.get(entitlement=template)
    common = dict(
        entry_type="CREDIT",
        source_type="ENTITLEMENT",
        source_id=draft.pk,
        entitlement=draft,
        employee=employee,
        leave_type=draft.leave_type,
        days=draft.days,
        effective_date=draft.effective_from,
        policy_version=draft.policy_version,
        policy_digest=draft.policy_digest,
    )
    with pytest.raises(IntegrityError, match="credit comes from a verified"), transaction.atomic():
        raw(template_credit, **common)  # still a draft
    monthly = verified(staff, employee, "SL")
    with pytest.raises(IntegrityError, match="credit comes from a verified"), transaction.atomic():
        raw(
            template_credit,
            **{
                **common,
                "entitlement": monthly,
                "leave_type": monthly.leave_type,
                "days": monthly.days,
                "effective_date": monthly.effective_from,
                "policy_version": monthly.policy_version,
                "policy_digest": monthly.policy_digest,
            },
        )
    # the draft above still occupies this employee's EL bucket (a second draft is refused), so the
    # genuinely current verified entitlement belongs to a different employee
    other = EmployeeFactory(full_name="O", date_of_joining=date(2024, 2, 12))
    done = verified(staff, other, "EL", **MANUAL)
    with pytest.raises(IntegrityError, match="credit comes from a verified"), transaction.atomic():
        raw(
            template_credit,
            **{**common, "entitlement": done, "employee": other, "days": Decimal("10")},
        )  # not the entitlement's days
    with pytest.raises(IntegrityError, match="leave_led_one_credit"), transaction.atomic():
        raw(
            template_credit,
            **{
                **common,
                "entitlement": done,
                "employee": other,
                "days": done.days,
                "effective_date": done.effective_from,
                "policy_version": done.policy_version,
                "policy_digest": done.policy_digest,
                "idempotency_key": "another-key",
            },
        )  # credited once


# --- reservation, consumption, release ---


def test_a_reservation_reduces_available_and_uses_the_leave_date_bucket(staff, funded, employee):
    row = reserve(staff, employee, "5", "leave_request:40:reserve:2027")
    assert row.entry_type == "RESERVE" and row.effective_date == JUNE and row.year_start == Y2027
    b = balance(employee)
    assert (b.credited, b.reserved, b.consumed, b.available) == (
        Decimal(12),
        Decimal(5),
        Decimal(0),
        Decimal(7),
    )
    assert audit_count("leave.ledger_reserve") == 1


def test_a_reservation_beyond_the_available_days_is_a_controlled_409_and_writes_nothing(
    staff, funded, employee
):
    with pytest.raises(LedgerInsufficientBalance) as caught:
        reserve(staff, employee, "12.5", "k1")
    assert (
        caught.value.status_code == 409 and caught.value.code == "leave_ledger_insufficient_balance"
    )
    assert count(entry_type="RESERVE") == 0 and audit_count("leave.ledger_reserve") == 0
    with pytest.raises(IntegrityError, match="below zero"), transaction.atomic():
        raw(funded.credit, days=Decimal("12.5"))  # the trigger enforces it too
    reserve(staff, employee, "12", "k2")  # exactly the whole balance is fine
    assert balance(employee).available == 0


def test_quarter_and_hourly_amounts_are_refused_and_half_days_are_accepted(staff, funded, employee):
    for bad in ("0.25", "0.1", "1.75"):
        with pytest.raises(FieldValidationError) as caught:
            reserve(staff, employee, bad, f"k-{bad}")
        assert caught.value.code == "leave_ledger_half_day"
    assert reserve(staff, employee, "0.5", "k-half").days == Decimal("0.50")


def test_taking_leave_moves_days_from_reserved_to_consumed_in_one_entry(staff, funded, employee):
    reservation = reserve(staff, employee, "5", "r1")
    svc.consume(
        actor=staff.hr, reservation_id=reservation.pk, days="3", source_id=40, idempotency_key="c1"
    )
    svc.release(
        actor=staff.hr, reservation_id=reservation.pk, days="2", source_id=40, idempotency_key="x1"
    )
    b = balance(employee)
    assert (b.reserved, b.consumed, b.available) == (Decimal(0), Decimal(3), Decimal(9))
    consumed = LeaveLedgerEntry.objects.get(entry_type="CONSUME")
    assert (
        consumed.reference_entry_id == reservation.pk
        and consumed.effective_date == reservation.effective_date
    )


def test_revoking_an_approved_leave_before_it_is_taken_releases_the_reservation(
    staff, funded, employee
):
    reservation = reserve(staff, employee, "4", "r1")
    assert balance(employee).available == Decimal(8)
    svc.release(
        actor=staff.hr, reservation_id=reservation.pk, days="4", source_id=40, idempotency_key="x1"
    )
    assert balance(employee).available == Decimal(12) and balance(employee).consumed == 0


def test_a_release_and_a_consumption_never_exceed_their_reservation(staff, funded, employee):
    reservation = reserve(staff, employee, "5", "r1")
    with pytest.raises(LedgerLimitExceeded):
        svc.consume(
            actor=staff.hr,
            reservation_id=reservation.pk,
            days="5.5",
            source_id=40,
            idempotency_key="c0",
        )
    svc.release(
        actor=staff.hr, reservation_id=reservation.pk, days="3", source_id=40, idempotency_key="x1"
    )
    with pytest.raises(LedgerLimitExceeded) as caught:
        svc.consume(
            actor=staff.hr,
            reservation_id=reservation.pk,
            days="2.5",
            source_id=40,
            idempotency_key="c1",
        )
    assert caught.value.status_code == 409
    svc.consume(
        actor=staff.hr, reservation_id=reservation.pk, days="2", source_id=40, idempotency_key="c2"
    )
    with pytest.raises(IntegrityError, match="still allows"), transaction.atomic():
        raw(
            funded.credit,
            entry_type="RELEASE",
            reference_entry=reservation,
            days=Decimal("0.5"),
            source_id=40,
        )  # the trigger enforces it too


def test_a_reference_to_another_bucket_or_the_wrong_kind_of_entry_is_refused(
    staff, world, funded, employee
):
    other = EmployeeFactory(full_name="Other", date_of_joining=date(2024, 1, 10))
    verified(staff, other)
    mine = reserve(staff, employee, "2", "r1")
    with pytest.raises(IntegrityError, match="same bucket"), transaction.atomic():
        raw(
            funded.credit,
            entry_type="RELEASE",
            reference_entry=mine,
            employee=other,
            days=Decimal("1"),
        )
    with pytest.raises(IntegrityError, match="same bucket"), transaction.atomic():
        raw(
            funded.credit, entry_type="CONSUME", reference_entry=funded.credit, days=Decimal("1")
        )  # a credit, not a reservation


def test_leave_across_a_year_end_is_posted_in_each_dates_own_bucket(staff, world, employee):
    verified(staff, employee)  # 2027-28
    verified(staff, employee, year_start=date(2028, 4, 1))  # 2028-29
    last = reserve(staff, employee, "1", "d1", leave_date=date(2028, 3, 31))
    first = reserve(staff, employee, "1", "d2", leave_date=date(2028, 4, 1))
    assert last.year_start == date(2027, 4, 1) and first.year_start == date(2028, 4, 1)
    assert balance(employee).reserved == Decimal(1)
    assert balance(employee, year=date(2028, 4, 1)).reserved == Decimal(1)


# --- the correction of consumed leave: two different authorised Admins ---


def correction_users(make_user):
    return (
        grant(make_user(email="led-c1@example.com"), perms.CORRECT_CONSUMED),
        grant(make_user(email="led-c2@example.com"), perms.CORRECT_CONSUMED),
    )


def consumed_entry(staff, employee):
    reservation = reserve(staff, employee, "5", "r1")
    return svc.consume(
        actor=staff.hr, reservation_id=reservation.pk, days="5", source_id=40, idempotency_key="c1"
    )


def test_a_consumed_leave_correction_is_made_and_independently_verified(
    staff, funded, employee, make_user
):
    one, two = correction_users(make_user)
    consume = consumed_entry(staff, employee)
    fix = svc.reverse_consumption(
        actor=one,
        verified_by=two,
        consume_id=consume.pk,
        days="1",
        reason="Leave shortened",
        evidence="HR-note 77",
        source_id=1,
        idempotency_key="corr-1",
    )
    assert (
        fix.entry_type == "CONSUME_REVERSAL"
        and fix.created_by_id == one.pk
        and fix.verified_by_id == two.pk
    )
    assert (
        fix.reason == "Leave shortened"
        and fix.evidence == "HR-note 77"
        and fix.source_type == "ADMIN_CORRECTION"
    )
    assert balance(employee).consumed == Decimal(4) and balance(employee).available == Decimal(8)
    assert audit_count("leave.ledger_consume_reversal") == 1


def test_a_correction_needs_two_different_authorised_users_a_reason_and_evidence(
    staff, funded, employee, make_user
):
    one, two = correction_users(make_user)
    consume = consumed_entry(staff, employee)
    args = dict(consume_id=consume.pk, days="1", reason="r", evidence="e", source_id=1)
    with pytest.raises(LedgerCorrectionNotIndependent):
        svc.reverse_consumption(actor=one, verified_by=one, idempotency_key="a", **args)
    assert audit_count("leave.ledger_refused") == 1
    for actor, verifier in ((staff.hr, two), (one, staff.hr), (None, two)):
        with pytest.raises(LeavePermissionDenied):
            svc.reverse_consumption(actor=actor, verified_by=verifier, idempotency_key="b", **args)
    with pytest.raises(FieldValidationError):
        svc.reverse_consumption(
            actor=one, verified_by=two, idempotency_key="c", **{**args, "reason": ""}
        )
    with pytest.raises(FieldValidationError):
        svc.reverse_consumption(
            actor=one, verified_by=two, idempotency_key="d", **{**args, "evidence": ""}
        )
    with pytest.raises(LedgerLimitExceeded):
        svc.reverse_consumption(
            actor=one, verified_by=two, idempotency_key="e", **{**args, "days": "5.5"}
        )
    assert count(entry_type="CONSUME_REVERSAL") == 0
    with pytest.raises(IntegrityError, match="leave_led_correction_chk"), transaction.atomic():
        raw(
            funded.credit,
            entry_type="CONSUME_REVERSAL",
            reference_entry=consume,
            days=Decimal("1"),
            source_type="ADMIN_CORRECTION",
            reason="r",
            evidence="e",
            verified_by=one,
            created_by=one,
        )


def test_a_consumption_is_reversed_at_most_up_to_its_own_days(staff, funded, employee, make_user):
    one, two = correction_users(make_user)
    consume = consumed_entry(staff, employee)
    for n in range(2):
        svc.reverse_consumption(
            actor=one,
            verified_by=two,
            consume_id=consume.pk,
            days="2.5",
            reason="r",
            evidence="e",
            source_id=n + 1,
            idempotency_key=f"corr-{n}",
        )
    with pytest.raises(LedgerLimitExceeded):
        svc.reverse_consumption(
            actor=one,
            verified_by=two,
            consume_id=consume.pk,
            days="0.5",
            reason="r",
            evidence="e",
            source_id=3,
            idempotency_key="corr-3",
        )
    assert balance(employee).consumed == 0


# --- idempotency ---


def test_a_repeated_key_with_identical_facts_returns_the_existing_entry(staff, funded, employee):
    first = reserve(staff, employee, "2", "same-key")
    again = reserve(staff, employee, "2", "same-key")
    assert (
        again.pk == first.pk
        and count(entry_type="RESERVE") == 1
        and balance(employee).reserved == Decimal(2)
    )
    assert audit_count("leave.ledger_reserve") == 1


def test_a_repeated_key_with_different_facts_is_a_controlled_conflict_and_writes_nothing(
    staff, funded, employee
):
    reserve(staff, employee, "2", "same-key")
    with pytest.raises(LedgerIdempotencyConflict) as caught:
        reserve(staff, employee, "3", "same-key")
    assert (
        caught.value.status_code == 409 and caught.value.code == "leave_ledger_idempotency_conflict"
    )
    assert count(entry_type="RESERVE") == 1 and balance(employee).reserved == Decimal(2)


def test_posting_the_credit_again_does_not_double_credit(staff, funded, employee):
    ent_svc.ledger_services.post_for_verified_entitlement(actor=staff.admin, row=funded.entitlement)
    assert count(entry_type="CREDIT") == 1 and balance(employee).credited == Decimal(12)


def test_a_credit_is_reversed_once_whatever_key_is_used(staff, funded, employee):
    row = funded.entitlement
    bucket = svc.Bucket(employee.pk, row.leave_type, row.leave_year, row.year_start, row.year_end)
    args = dict(
        actor=staff.admin,
        bucket=bucket,
        entry_type="CREDIT_REVERSAL",
        days=Decimal("12"),
        effective_date=row.effective_from,
        entitlement=row,
        reference=funded.credit,
        source_type="ENTITLEMENT",
        source_id=row.pk,
    )
    svc._post(key="rev-1", **args)
    with pytest.raises(LedgerLimitExceeded):
        svc._post(key="rev-2", **args)
    assert count(entry_type="CREDIT_REVERSAL") == 1
    with (
        pytest.raises(IntegrityError, match="at most once|leave_led_one_reversal"),
        transaction.atomic(),
    ):
        raw(
            funded.credit,
            entry_type="CREDIT_REVERSAL",
            reference_entry=funded.credit,
            days=Decimal("12"),
            source_type="ENTITLEMENT",
            source_id=row.pk,
            entitlement=row,
        )


# --- entitlement correction and revocation ---


def test_a_verified_correction_posts_the_new_credit_and_reverses_the_old_one(
    staff, world, employee
):
    old = verified(staff, employee, "EL", **MANUAL)
    draft = ent_svc.start_correction(
        actor=staff.hr, entitlement_id=old.pk, days="14", reason="Revised", evidence="HR-1"
    )
    done = ent_svc.verify_entitlement(
        actor=staff.admin2, entitlement_id=draft.pk, digest=draft.facts_digest
    )
    credits = LeaveLedgerEntry.objects.filter(entry_type="CREDIT").order_by("id")
    assert [c.days for c in credits] == [Decimal("9.00"), Decimal("14.00")]
    reversal = LeaveLedgerEntry.objects.get(entry_type="CREDIT_REVERSAL")
    assert reversal.reference_entry_id == credits[0].pk and reversal.entitlement_id == done.pk
    assert reversal.idempotency_key == f"entitlement:{done.pk}:reverse:{credits[0].pk}"
    assert balance(employee, "EL").credited == Decimal("14")
    assert (
        LeaveEntitlement.objects.get(pk=old.pk).status == "VERIFIED"
    )  # the old entitlement is untouched


def test_a_correction_that_lowers_the_credit_is_allowed_while_the_balance_stays_non_negative(
    staff, world, employee
):
    old = verified(staff, employee, "EL", **MANUAL)  # 9
    reserve(staff, employee, "3", "r1", code="EL")
    draft = ent_svc.start_correction(
        actor=staff.hr, entitlement_id=old.pk, days="4", reason="Lowered", evidence="HR-2"
    )
    ent_svc.verify_entitlement(
        actor=staff.admin, entitlement_id=draft.pk, digest=draft.facts_digest
    )
    b = balance(employee, "EL")
    assert (b.credited, b.reserved, b.available) == (Decimal(4), Decimal(3), Decimal(1))


def test_a_correction_below_reserved_plus_consumed_is_refused_and_changes_nothing(
    staff, world, employee
):
    old = verified(staff, employee, "EL", **MANUAL)  # 9
    reservation = reserve(staff, employee, "5", "r1", code="EL")
    svc.consume(
        actor=staff.hr, reservation_id=reservation.pk, days="3", source_id=40, idempotency_key="c1"
    )  # 2 reserved, 3 consumed
    draft = ent_svc.start_correction(
        actor=staff.hr, entitlement_id=old.pk, days="4", reason="Too low", evidence="HR-3"
    )
    before = list(LeaveLedgerEntry.objects.values_list("pk", flat=True))
    with pytest.raises(LedgerInsufficientBalance) as caught:
        ent_svc.verify_entitlement(
            actor=staff.admin, entitlement_id=draft.pk, digest=draft.facts_digest
        )
    assert caught.value.status_code == 409
    assert LeaveEntitlement.objects.get(pk=draft.pk).status == "DRAFT"  # nothing was decided
    assert ent_svc.current_entitlement(employee.pk, old.leave_type_id, Y2027).pk == old.pk
    assert list(LeaveLedgerEntry.objects.values_list("pk", flat=True)) == before
    assert audit_count("leave.entitlement_verified") == 1  # only the original verification
    ok = ent_svc.start_correction  # a correction exactly to what is used (5) is allowed
    ent_svc.reject_entitlement(actor=staff.admin, entitlement_id=draft.pk, reason="Too low")
    fine = ok(actor=staff.hr, entitlement_id=old.pk, days="5", reason="Exact", evidence="HR-4")
    ent_svc.verify_entitlement(actor=staff.admin, entitlement_id=fine.pk, digest=fine.facts_digest)
    assert balance(employee, "EL").available == Decimal(0)


def test_a_revocation_reverses_the_credit_only_when_nothing_is_reserved_or_consumed(
    staff, world, employee
):
    old = verified(staff, employee, "EL", **MANUAL)
    reserve(staff, employee, "2", "r1", code="EL")
    draft = ent_svc.start_revocation(
        actor=staff.hr, entitlement_id=old.pk, reason="Resigned", evidence="HR-5"
    )
    with pytest.raises(LedgerInsufficientBalance):
        ent_svc.verify_entitlement(
            actor=staff.admin, entitlement_id=draft.pk, digest=draft.facts_digest
        )
    svc.release(
        actor=staff.hr,
        reservation_id=LeaveLedgerEntry.objects.get(entry_type="RESERVE").pk,
        days="2",
        source_id=40,
        idempotency_key="x1",
    )
    ent_svc.verify_entitlement(
        actor=staff.admin, entitlement_id=draft.pk, digest=draft.facts_digest
    )
    assert balance(employee, "EL").credited == 0 and count(entry_type="CREDIT_REVERSAL") == 1
    assert count(entry_type="CREDIT") == 1  # no replacement credit for a revocation


# --- the read-only API ---


def test_balances_and_the_complete_ledger_need_the_view_balance_permission_and_nothing_else(
    client_for, staff, funded, make_user
):
    viewer = grant(make_user(email="led-viewer@example.com"), perms.VIEW_BALANCE)
    body = client_for(viewer).get(f"{API}/balances/").json()
    assert (
        body[0]["credited"] == "12.00"
        and body[0]["available"] == "12.00"
        and body[0]["leave_type"] == "CL"
    )
    for other in (
        staff.hr,
        staff.admin,
        staff.both,
        staff.config,
        staff.reader,
        staff.config_only,
        grant(make_user(email="led-corr@example.com"), perms.CORRECT_CONSUMED),
    ):
        assert client_for(other).get(f"{API}/balances/").status_code == 403
        assert client_for(other).get(f"{API}/ledger/").status_code == 403
    assert client_for(viewer).post(f"{API}/balances/", {}, format="json").status_code in (403, 405)
    assert client_for(viewer).delete(f"{API}/ledger/1/").status_code in (403, 405)


def test_hr_and_admin_see_the_full_audit_detail_of_an_entry(
    client_for, staff, funded, employee, make_user
):
    one, two = correction_users(make_user)
    consume = consumed_entry(staff, employee)
    fix = svc.reverse_consumption(
        actor=one,
        verified_by=two,
        consume_id=consume.pk,
        days="1",
        reason="Leave shortened",
        evidence="HR-note 77",
        source_id=1,
        idempotency_key="corr-1",
    )
    viewer = grant(make_user(email="led-viewer2@example.com"), perms.VIEW_BALANCE)
    detail = client_for(viewer).get(f"{API}/ledger/{fix.pk}/").json()
    assert detail["reason"] == "Leave shortened" and detail["evidence"] == "HR-note 77"
    assert (
        detail["created_by_name"]
        and detail["verified_by_name"]
        and detail["entry_digest"] == fix.entry_digest
    )
    assert [a["action"] for a in detail["audit"]] == ["leave.ledger_consume_reversal"]
    listed = (
        client_for(viewer)
        .get(f"{API}/ledger/", {"employee": employee.pk, "entry_type": "CONSUME"})
        .json()
    )
    assert [e["entry_type"] for e in listed] == ["CONSUME"]


def test_an_employee_sees_only_their_own_entries_without_internal_detail(
    client_for, staff, world, make_user
):
    me_user, other_user = (
        make_user(email="led-me@example.com"),
        make_user(email="led-other@example.com"),
    )
    me = EmployeeFactory(full_name="Me", user=me_user, date_of_joining=date(2024, 1, 10))
    other = EmployeeFactory(full_name="Other", user=other_user, date_of_joining=date(2024, 1, 10))
    verified(staff, me)
    verified(staff, other)
    reserve(staff, me, "2", "mine-1")
    reserve(staff, other, "3", "theirs-1")
    entries = client_for(me_user).get(f"{API}/ledger/mine/").json()
    assert {e["entry_type"] for e in entries} == {"CREDIT", "RESERVE"} and len(entries) == 2
    assert {
        "reason",
        "evidence",
        "created_by_name",
        "verified_by_name",
        "entry_digest",
        "idempotency_key",
        "policy_digest",
        "source_id",
    }.isdisjoint(entries[0])
    assert "Other" not in str(entries) and "theirs" not in str(entries)
    nobody = client_for(make_user(email="led-nolink@example.com")).get(f"{API}/ledger/mine/").json()
    assert nobody == []


def test_the_employee_summary_shows_all_four_balances_for_the_leave_year(
    staff, world, make_user, monkeypatch
):
    monkeypatch.setattr(ent_svc.timezone, "localdate", lambda: date(2027, 10, 15))
    user = make_user(email="led-sum@example.com")
    emp = EmployeeFactory(full_name="Sum", user=user, date_of_joining=date(2024, 1, 10))
    verified(staff, emp)
    reservation = reserve(staff, emp, "5", "r1")
    svc.consume(
        actor=staff.hr, reservation_id=reservation.pk, days="3", source_id=40, idempotency_key="c1"
    )
    summary = ent_svc.my_summary(user)
    cl = next(i for i in summary["entitlements"] if i["leave_type"] == "CL")
    assert (cl["credited"], cl["reserved"], cl["consumed"], cl["available"]) == (
        Decimal(12),
        Decimal(2),
        Decimal(3),
        Decimal(7),
    )


# --- the dry-run reconciliation ---


def test_the_report_lists_verified_entitlements_without_a_credit_and_writes_nothing(
    staff, world, employee
):
    done = verified(staff, employee)  # credited by the service
    legacy = enter(staff, EmployeeFactory(full_name="Legacy", date_of_joining=date(2024, 1, 10)))
    sql(
        "UPDATE leave_entitlement SET status = 'VERIFIED', decided_by_id = %s, "
        "decided_at = now() WHERE id = %s",
        [staff.admin.pk, legacy.pk],
    )  # verified outside the service: no credit was posted
    monthly = verified(staff, employee, "SL")
    before = count()
    report = svc.reconciliation_report()
    assert report["missing_credit"] == [legacy.pk] and done.pk in report["already_credited"]
    assert monthly.pk in report["excluded_monthly"] and monthly.pk not in report["missing_credit"]
    assert report["would_post"][0]["idempotency_key"] == f"entitlement:{legacy.pk}:credit"
    out = StringIO()
    call_command("leave_ledger_reconcile", stdout=out)
    assert "DRY RUN" in out.getvalue() and f"entitlement {legacy.pk}" in out.getvalue()
    assert count() == before  # nothing was written
    precheck_ids = []
    with connection.cursor() as cursor:
        from apps.core.management.commands.cfs_precheck import MISSING_CREDITS_SQL

        cursor.execute(MISSING_CREDITS_SQL)
        precheck_ids = [r[0] for r in cursor.fetchall()]
    assert precheck_ids == report["missing_credit"]


def test_superseded_and_revoked_entitlements_are_handled_correctly_in_the_report(
    staff, world, employee
):
    old = verified(staff, employee, "EL", **MANUAL)
    draft = ent_svc.start_correction(
        actor=staff.hr, entitlement_id=old.pk, days="12", reason="r", evidence="e"
    )
    ent_svc.verify_entitlement(
        actor=staff.admin, entitlement_id=draft.pk, digest=draft.facts_digest
    )
    revoke = ent_svc.start_revocation(
        actor=staff.hr, entitlement_id=draft.pk, reason="r", evidence="e"
    )
    ent_svc.verify_entitlement(
        actor=staff.admin, entitlement_id=revoke.pk, digest=revoke.facts_digest
    )
    report = svc.reconciliation_report()
    assert set(report["superseded"]) == {old.pk, draft.pk} and report["revoked"] == [revoke.pk]
    assert report["missing_credit"] == [] and report["anomalies"] == []


# --- filters, an unknown entry, and the posting guards ---


def test_balances_and_the_ledger_filter_by_employee_type_and_year_and_an_unknown_entry_is_404(
    client_for, staff, funded, employee, make_user
):
    second = EmployeeFactory(full_name="Second Employee", date_of_joining=date(2024, 1, 10))
    verified(staff, second, "EL", **MANUAL)
    viewer = client_for(grant(make_user(email="led-filter@example.com"), perms.VIEW_BALANCE))

    def balances(**query):
        response = viewer.get(f"{API}/balances/", query)
        assert response.status_code == 200, response.content
        return sorted((r["employee"], r["leave_type"]) for r in response.json())

    def entries(**query):
        response = viewer.get(f"{API}/ledger/", query)
        assert response.status_code == 200, response.content
        return sorted((r["employee"], r["leave_type_code"]) for r in response.json())

    assert balances() == sorted([(employee.pk, "CL"), (second.pk, "EL")])
    assert balances(employee=employee.pk) == [(employee.pk, "CL")]
    assert balances(leave_type="EL") == [(second.pk, "EL")]
    assert balances(year_start="2027-04-01") == sorted([(employee.pk, "CL"), (second.pk, "EL")])
    assert balances(year_start="2028-04-01") == []
    assert entries(leave_type="EL") == [(second.pk, "EL")]
    assert entries(year_start="2028-04-01") == []
    assert viewer.get(f"{API}/ledger/999999/").status_code == 404


def test_a_posting_refuses_an_unknown_type_a_date_outside_any_leave_year_and_a_missing_key(
    staff, funded, employee
):
    with pytest.raises(FieldValidationError) as unknown:
        reserve(staff, employee, "1", "k-unknown", code="XX")
    assert "leave_type" in unknown.value.fields
    with pytest.raises(FieldValidationError) as no_year:  # no leave year before 1 April 2027
        reserve(staff, employee, "1", "k-early", leave_date=date(2026, 6, 10))
    assert "leave_date" in no_year.value.fields
    with pytest.raises(FieldValidationError) as no_key:
        reserve(staff, employee, "1", "")
    assert "idempotency_key" in no_key.value.fields
    assert count(entry_type="RESERVE") == 0 and balance(employee).available == Decimal("12")
