"""Leave Phase 2 (employee entitlements) on a migrated PostgreSQL test database: the services, the
database guards (maker-checker, self-service, LWP, policy binding, immutability), the API and the
employee's own summary. WRITTEN, NOT EXECUTED under the Phase 2 implementation authorisation (they
need leave migration 0005 applied); the database-free rules are in test_entitlements_pure.py.

Test users receive their permissions directly (test set-up only); the code under test grants nothing
to any role. All numbers are TEST values, not company policy."""

import threading
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import Permission
from django.db import IntegrityError, connection, transaction
from rest_framework.test import APIClient

from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.leave import entitlement_services as svc
from apps.leave import perms, services
from apps.leave.errors import (
    EntitlementChanged,
    EntitlementDraftExists,
    EntitlementExists,
    EntitlementMakerChecker,
    EntitlementSelfService,
    LeavePermissionDenied,
    LeaveStateError,
)
from apps.leave.models import LeaveEntitlement, LeaveType
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db

API = "/api/v1/leave"
COMPLETE = {  # TEST values only
    "weekly_off_consumption": "NOT_CHARGED",
    "public_holiday_consumption": "NOT_CHARGED",
    "non_working_saturday_consumption": "CHARGED",
    "special_working_day_consumption": "CHARGED",
    "notice_days": 3,
    "emergency_window_days": 2,
    "entitlement_method": "ANNUAL_UPFRONT",
    "annual_credit_days": "12",
    "carry_forward_allowed": False,
    "lapse_rule": "LAPSE_UNUSED_AT_YEAR_END",
}
YEAR = {"year_start_month": 4, "year_start_day": 1, "year_end_month": 3, "year_end_day": 31}
Y2027 = date(2027, 4, 1)


def grant(user, *codes):
    for code in codes:
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label="leave", codename=code.split(".", 1)[1])
        )
    return type(user).objects.get(pk=user.pk)


def sql(statement, params=None):
    with connection.cursor() as cursor:
        cursor.execute(statement, params or [])


def audit_count(action):
    return AuditLog.objects.filter(action=action).count()


@pytest.fixture
def staff(make_user):
    return SimpleNamespace(
        hr=grant(
            make_user(email="ent-hr@example.com"), perms.VIEW_ENTITLEMENTS, perms.ENTER_ENTITLEMENT
        ),
        hr2=grant(
            make_user(email="ent-hr2@example.com"), perms.VIEW_ENTITLEMENTS, perms.ENTER_ENTITLEMENT
        ),
        admin=grant(
            make_user(email="ent-admin@example.com"),
            perms.VIEW_ENTITLEMENTS,
            perms.VERIFY_ENTITLEMENT,
        ),
        admin2=grant(
            make_user(email="ent-admin2@example.com"),
            perms.VIEW_ENTITLEMENTS,
            perms.VERIFY_ENTITLEMENT,
        ),
        both=grant(make_user(email="ent-both@example.com"), *perms.ENTITLEMENT),
        config=grant(make_user(email="ent-config@example.com"), *perms.ALL),
        checker=grant(make_user(email="ent-checker@example.com"), *perms.ALL),
        reader=grant(make_user(email="ent-reader@example.com"), perms.VIEW_ENTITLEMENTS),
        config_only=grant(make_user(email="ent-cfgonly@example.com"), perms.VIEW_CONFIGURATION),
    )


def policy_for(staff, code, start=Y2027, end=None, **values):
    row = services.create_draft_policy(
        actor=staff.config,
        leave_type_code=code,
        values={**COMPLETE, **values},
        effective_from=start,
        effective_to=end,
    )
    return services.activate_policy(actor=staff.checker, policy_id=row.pk, reason="Approved")


@pytest.fixture
def world(staff):
    """An active April-March leave year and one ACTIVE policy per balance leave type (CL annual 12,
    SL monthly 1.5, EL manual) plus LWP, which has no entitlement at all."""
    year = services.create_draft_year(actor=staff.config, values=YEAR, effective_from=Y2027)
    services.activate_year(actor=staff.config, year_id=year.pk, reason="Set")
    return SimpleNamespace(
        year=year,
        cl=policy_for(staff, "CL"),
        sl=policy_for(
            staff,
            "SL",
            entitlement_method="MONTHLY_ACCRUAL",
            annual_credit_days=None,
            monthly_accrual_days="1.5",
        ),
        el=policy_for(staff, "EL", entitlement_method="MANUAL_VERIFIED", annual_credit_days=None),
        lwp=services.activate_policy(
            actor=staff.checker,
            policy_id=services.create_draft_policy(
                actor=staff.config,
                leave_type_code="LWP",
                values={
                    k: v
                    for k, v in COMPLETE.items()
                    if k
                    not in (
                        "entitlement_method",
                        "annual_credit_days",
                        "carry_forward_allowed",
                        "lapse_rule",
                    )
                },
                effective_from=Y2027,
            ).pk,
            reason="Approved",
        ),
    )


@pytest.fixture
def employee():
    return EmployeeFactory(full_name="Entitled Employee", date_of_joining=date(2024, 1, 10))


def enter(staff, employee, code="CL", **kw):
    return svc.create_entitlement(
        actor=kw.pop("actor", staff.hr),
        employee_id=employee.pk,
        leave_type_code=code,
        year_start=kw.pop("year_start", Y2027),
        **kw,
    )


def verified(staff, employee, code="CL", **kw):
    row = enter(staff, employee, code, **kw)
    return svc.verify_entitlement(actor=staff.admin, entitlement_id=row.pk, digest=row.facts_digest)


MANUAL = {"days": "9", "reason": "Service award", "evidence": "HR-2027-14"}


# --- entering: the amount comes from the policy, the policy version is kept ---


def test_hr_enters_an_annual_entitlement_from_the_policy_and_it_is_worth_zero_until_verified(
    staff, world, employee
):
    row = enter(staff, employee)
    assert row.status == "DRAFT" and row.kind == "ENTRY" and row.method == "ANNUAL_UPFRONT"
    assert row.days == Decimal("12.00")  # the policy's own value
    assert row.policy_version_id == world.cl.pk and row.policy_digest == world.cl.params_digest
    assert row.effective_from == Y2027 and row.year_end == date(2028, 3, 31)
    assert row.joining_date == date(2024, 1, 10) and row.editor_ids == [staff.hr.pk]
    assert row.facts_digest and len(row.facts_digest) == 64
    assert svc.verified_days(employee.pk, row.leave_type_id, Y2027) == Decimal("0.00")
    assert audit_count("leave.entitlement_entered") == 1


def test_annual_and_monthly_values_cannot_be_overridden_by_hr(staff, world, employee):
    with pytest.raises(FieldValidationError) as caught:
        enter(staff, employee, days="20")
    assert caught.value.code == "entitlement_derived" and "days" in caught.value.fields
    with pytest.raises(FieldValidationError):
        enter(staff, employee, "SL", days="3")
    assert LeaveEntitlement.objects.count() == 0 and audit_count("leave.entitlement_entered") == 0
    assert enter(staff, employee, days="12").days == Decimal(
        "12.00"
    )  # the same number is no override


def test_a_new_joiner_receives_the_full_annual_entitlement_from_the_joining_date(staff, world):
    joiner = EmployeeFactory(full_name="Mid Year Joiner", date_of_joining=date(2027, 9, 14))
    row = enter(staff, joiner)
    assert row.effective_from == date(2027, 9, 14) and row.year_start == Y2027
    assert row.days == Decimal("12.00")  # no proration


def test_a_missing_official_joining_date_blocks_the_entitlement(staff, world):
    nobody = EmployeeFactory(full_name="No Joining Date", date_of_joining=None)
    with pytest.raises(FieldValidationError) as caught:
        enter(staff, nobody)
    assert caught.value.code == "entitlement_joining_date_missing"
    assert LeaveEntitlement.objects.count() == 0


def test_leave_without_pay_never_gets_an_entitlement_in_the_service_or_in_the_database(
    staff, world, employee
):
    with pytest.raises(FieldValidationError) as caught:
        enter(staff, employee, "LWP")
    assert caught.value.code == "entitlement_lwp" and LeaveEntitlement.objects.count() == 0
    row = enter(staff, employee)
    with (
        pytest.raises(IntegrityError, match="leave without pay never generates"),
        transaction.atomic(),
    ):
        LeaveEntitlement.objects.create(
            employee=employee,
            leave_type=LeaveType.objects.get(code="LWP"),
            leave_year=world.year,
            year_start=row.year_start,
            year_end=row.year_end,
            effective_from=row.effective_from,
            joining_date=row.joining_date,
            kind="ENTRY",
            policy_version=world.lwp,
            policy_digest=world.lwp.params_digest,
            method="ANNUAL_UPFRONT",
            days=Decimal("12"),
            facts_digest="f" * 64,
            created_by=staff.hr,
            editor_ids=[staff.hr.pk],
        )


def test_a_leave_year_that_is_not_a_year_start_or_a_policy_not_in_force_is_refused(
    staff, world, employee
):
    with pytest.raises(FieldValidationError) as caught:
        enter(staff, employee, year_start=date(2027, 5, 1))
    assert "year_start" in caught.value.fields
    with pytest.raises(FieldValidationError) as caught:  # no leave-year setting covers 2026
        enter(staff, employee, year_start=date(2026, 4, 1))
    assert "year_start" in caught.value.fields
    # the CL policy version is explicitly ended on 31 March 2028, so no ACTIVE policy covers 2028
    services.end_date_policy(
        actor=staff.checker,
        policy_id=world.cl.pk,
        effective_to=date(2028, 3, 31),
        reason="Version ended for this test",
    )
    old_hand = EmployeeFactory(full_name="Old Hand", date_of_joining=date(2020, 1, 1))
    with pytest.raises(FieldValidationError) as caught:
        enter(staff, old_hand, year_start=date(2028, 4, 1))
    assert (
        "leave_type" in caught.value.fields
    )  # UNCONFIGURED: nothing falls back to an older version
    assert "no fallback" in caught.value.fields["leave_type"][0]
    assert LeaveEntitlement.objects.count() == 0
    assert enter(staff, old_hand).year_start == Y2027  # the year the policy covers still works


def test_a_monthly_entitlement_accrues_only_complete_months_in_the_employees_own_summary(
    staff, world, make_user
):
    user = make_user(email="ent-employee@example.com")
    worker = EmployeeFactory(
        full_name="Monthly Worker", user=user, date_of_joining=date(2024, 1, 10)
    )
    verified(staff, worker, "SL")
    summary = svc.my_summary(user, on_date=date(2027, 10, 15))
    sl = next(item for item in summary["entitlements"] if item["leave_type"] == "SL")
    assert sl["verified"] and sl["method"] == "MONTHLY_ACCRUAL" and sl["days"] == Decimal("1.50")
    assert sl["months_counted"] == 6 and sl["accrued_to_date"] == Decimal("9.00")


def test_a_manual_entitlement_needs_days_a_reason_and_evidence(staff, world, employee):
    for missing in ({"days": "9"}, {"reason": "r", "evidence": "e"}, {"days": "9", "reason": "r"}):
        with pytest.raises(FieldValidationError):
            enter(staff, employee, "EL", **missing)
    row = enter(staff, employee, "EL", **MANUAL)
    assert row.method == "MANUAL_VERIFIED" and row.days == Decimal("9.00")
    assert row.reason == "Service award" and row.evidence == "HR-2027-14"


# --- who may enter, edit, decide ---


def test_entry_needs_the_enter_permission_and_a_decision_needs_the_verify_permission(
    staff, world, employee
):
    for actor in (staff.admin, staff.reader, staff.config_only, None):
        with pytest.raises(LeavePermissionDenied):
            enter(staff, employee, actor=actor)
    row = enter(staff, employee)
    for actor in (staff.hr, staff.reader):
        with pytest.raises(LeavePermissionDenied):
            svc.verify_entitlement(actor=actor, entitlement_id=row.pk, digest=row.facts_digest)
    with pytest.raises(LeavePermissionDenied):
        svc.reject_entitlement(actor=staff.hr, entitlement_id=row.pk, reason="x")


def test_nobody_enters_their_own_entitlement_and_the_refusal_is_audited(staff, world):
    hr_as_employee = EmployeeFactory(
        full_name="HR Person", user=staff.hr, date_of_joining=date(2024, 1, 10)
    )
    with pytest.raises(EntitlementSelfService):
        enter(staff, hr_as_employee)
    assert LeaveEntitlement.objects.count() == 0 and audit_count("leave.entitlement_refused") == 1
    row = enter(staff, EmployeeFactory(full_name="Someone Else", date_of_joining=date(2024, 1, 10)))
    other = EmployeeFactory(
        full_name="Admin Person", user=staff.admin, date_of_joining=date(2024, 1, 10)
    )
    own = enter(staff, other, actor=staff.hr2)
    with pytest.raises(EntitlementSelfService):  # an Admin never verifies their own entitlement
        svc.verify_entitlement(actor=staff.admin, entitlement_id=own.pk, digest=own.facts_digest)
    with pytest.raises(EntitlementSelfService):
        svc.reject_entitlement(actor=staff.admin, entitlement_id=own.pk, reason="mine")
    assert LeaveEntitlement.objects.get(pk=own.pk).status == "DRAFT"
    assert svc.verify_entitlement(actor=staff.admin, entitlement_id=row.pk, digest=row.facts_digest)


def test_the_user_who_prepared_or_edited_an_entitlement_cannot_verify_or_reject_it(
    staff, world, employee
):
    row = enter(staff, employee, "EL", **MANUAL)
    svc.update_draft_entitlement(actor=staff.both, entitlement_id=row.pk, days="10")  # an editor
    row.refresh_from_db()
    assert row.editor_ids == [staff.hr.pk, staff.both.pk]
    for actor in (staff.both,):
        with pytest.raises(EntitlementMakerChecker):
            svc.verify_entitlement(actor=actor, entitlement_id=row.pk, digest=row.facts_digest)
        with pytest.raises(EntitlementMakerChecker):
            svc.reject_entitlement(actor=actor, entitlement_id=row.pk, reason="mine")
    creator_who_can_verify = enter(
        staff,
        EmployeeFactory(full_name="Other", date_of_joining=date(2024, 1, 10)),
        actor=staff.both,
    )
    with pytest.raises(EntitlementMakerChecker):
        svc.verify_entitlement(
            actor=staff.both,
            entitlement_id=creator_who_can_verify.pk,
            digest=creator_who_can_verify.facts_digest,
        )
    assert audit_count("leave.entitlement_refused") == 3
    row.refresh_from_db()
    assert row.status == "DRAFT" and row.decided_by_id is None
    assert svc.verify_entitlement(actor=staff.admin, entitlement_id=row.pk, digest=row.facts_digest)


def test_the_database_enforces_maker_checker_and_self_service_when_the_service_is_bypassed(
    staff, world, make_user
):
    user = make_user(email="ent-emp2@example.com")
    worker = EmployeeFactory(full_name="Linked", user=user, date_of_joining=date(2024, 1, 10))
    row = enter(staff, worker)
    svc.update_draft_entitlement(actor=staff.hr2, entitlement_id=row.pk)  # records hr2 as an editor
    decide = (
        "UPDATE leave_entitlement SET status = 'VERIFIED', decided_by_id = %s, "
        "decided_at = now() WHERE id = %s"
    )
    for decider in (staff.hr.pk, staff.hr2.pk, user.pk):  # creator, editor, the employee concerned
        with (
            pytest.raises(IntegrityError, match="different user than the one who prepared"),
            transaction.atomic(),
        ):
            sql(decide, [decider, row.pk])
    sql(decide, [staff.admin.pk, row.pk])  # an independent user is accepted
    assert LeaveEntitlement.objects.get(pk=row.pk).status == "VERIFIED"


def test_the_database_refuses_an_entry_created_by_the_employee_concerned(staff, world, make_user):
    user = make_user(email="ent-emp3@example.com")
    worker = EmployeeFactory(full_name="Linked Two", user=user, date_of_joining=date(2024, 1, 10))
    row = enter(staff, EmployeeFactory(full_name="Template", date_of_joining=date(2024, 1, 10)))
    with pytest.raises(IntegrityError, match="nobody enters their own"), transaction.atomic():
        LeaveEntitlement.objects.create(
            employee=worker,
            leave_type=row.leave_type,
            leave_year=row.leave_year,
            year_start=row.year_start,
            year_end=row.year_end,
            effective_from=row.effective_from,
            joining_date=date(2024, 1, 10),
            kind="ENTRY",
            policy_version=row.policy_version,
            policy_digest=row.policy_digest,
            method="ANNUAL_UPFRONT",
            days=row.days,
            facts_digest="f" * 64,
            created_by=user,
            editor_ids=[user.pk],
        )


def test_the_database_refuses_an_override_of_a_derived_value_or_another_policy_digest(
    staff, world, employee
):
    row = enter(staff, employee)
    with pytest.raises(IntegrityError, match="values of the leave policy"), transaction.atomic():
        sql("UPDATE leave_entitlement SET days = 20 WHERE id = %s", [row.pk])
    with pytest.raises(IntegrityError, match="keeps the policy version"), transaction.atomic():
        sql("UPDATE leave_entitlement SET policy_digest = %s WHERE id = %s", ["0" * 64, row.pk])


# --- editing and discarding a draft ---


def test_editing_records_the_editor_changes_the_digest_and_makes_an_old_verification_conflict(
    staff, world, employee
):
    row = enter(staff, employee, "EL", **MANUAL)
    old_digest = row.facts_digest
    edited = svc.update_draft_entitlement(actor=staff.hr2, entitlement_id=row.pk, days="11")
    assert edited.days == Decimal("11.00") and edited.facts_digest != old_digest
    assert (
        edited.editor_ids == [staff.hr.pk, staff.hr2.pk]
        and audit_count("leave.entitlement_updated") == 1
    )
    with pytest.raises(EntitlementChanged):  # the verifier reviewed the old version
        svc.verify_entitlement(actor=staff.admin, entitlement_id=row.pk, digest=old_digest)
    assert LeaveEntitlement.objects.get(pk=row.pk).status == "DRAFT"
    assert svc.verify_entitlement(
        actor=staff.admin, entitlement_id=row.pk, digest=edited.facts_digest
    )


def test_an_annual_value_cannot_be_edited_and_an_entry_has_no_chosen_effective_date(
    staff, world, employee
):
    row = enter(staff, employee)
    with pytest.raises(FieldValidationError):
        svc.update_draft_entitlement(actor=staff.hr, entitlement_id=row.pk, days="20")
    with pytest.raises(FieldValidationError) as caught:
        svc.update_draft_entitlement(
            actor=staff.hr, entitlement_id=row.pk, effective_from=date(2027, 10, 1)
        )
    assert "effective_from" in caught.value.fields


def test_only_a_draft_can_be_edited_or_discarded_and_a_discard_is_audited(staff, world, employee):
    row = enter(staff, employee)
    svc.discard_draft_entitlement(actor=staff.hr, entitlement_id=row.pk, reason="Wrong year")
    assert (
        not LeaveEntitlement.objects.filter(pk=row.pk).exists()
        and audit_count("leave.entitlement_discarded") == 1
    )
    done = verified(staff, employee)
    with pytest.raises(LeaveStateError):
        svc.discard_draft_entitlement(actor=staff.hr, entitlement_id=done.pk, reason="x")
    with pytest.raises(LeaveStateError):
        svc.update_draft_entitlement(actor=staff.hr, entitlement_id=done.pk, reason="x")


# --- verification, immutability, one open record ---


def test_verification_makes_the_entitlement_current_records_who_and_when_and_never_changes_it_again(
    staff, world, employee
):
    row = enter(staff, employee)
    done = svc.verify_entitlement(
        actor=staff.admin, entitlement_id=row.pk, digest=row.facts_digest, note="Checked"
    )
    assert done.status == "VERIFIED" and done.decided_by_id == staff.admin.pk and done.decided_at
    assert svc.verified_days(employee.pk, done.leave_type_id, Y2027) == Decimal("12.00")
    log = AuditLog.objects.get(action="leave.entitlement_verified")
    assert (
        log.new_value["facts_digest"] == row.facts_digest
        and log.new_value["decided_by"] == staff.admin.pk
    )
    for statement in (
        "UPDATE leave_entitlement SET reason = 'x' WHERE id = %s",
        "UPDATE leave_entitlement SET status = 'REJECTED' WHERE id = %s",
        "DELETE FROM leave_entitlement WHERE id = %s",
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            sql(statement, [row.pk])
    with pytest.raises(LeaveStateError):  # a decision is made once
        svc.verify_entitlement(actor=staff.admin2, entitlement_id=row.pk, digest=row.facts_digest)


def test_a_rejected_record_never_changes_and_is_worth_zero(staff, world, employee):
    row = enter(staff, employee)
    rejected = svc.reject_entitlement(actor=staff.admin, entitlement_id=row.pk, reason="Wrong year")
    assert rejected.status == "REJECTED" and rejected.decision_note == "Wrong year"
    assert svc.verified_days(employee.pk, row.leave_type_id, Y2027) == Decimal("0.00")
    with pytest.raises(IntegrityError), transaction.atomic():
        sql("UPDATE leave_entitlement SET status = 'DRAFT' WHERE id = %s", [row.pk])
    assert enter(staff, employee).status == "DRAFT"  # HR may prepare it again


def test_one_open_record_and_one_verified_original_per_employee_leave_type_and_year(
    staff, world, employee
):
    enter(staff, employee)
    with pytest.raises(EntitlementDraftExists) as caught:
        enter(staff, employee, actor=staff.hr2)
    assert caught.value.status_code == 409 and caught.value.code == "leave_entitlement_draft_exists"
    assert LeaveEntitlement.objects.count() == 1
    other = EmployeeFactory(full_name="Different", date_of_joining=date(2024, 1, 10))
    verified(staff, other)
    with pytest.raises(EntitlementExists) as caught:
        enter(staff, other)
    assert caught.value.status_code == 409 and caught.value.code == "leave_entitlement_exists"


# --- corrections and revocations ---


def test_a_verified_correction_supersedes_without_touching_the_old_record(staff, world, employee):
    old = verified(staff, employee, "EL", **MANUAL)
    before = (old.status, old.days, old.facts_digest, old.decided_by_id, old.updated_at)
    draft = svc.start_correction(
        actor=staff.hr,
        entitlement_id=old.pk,
        days="14",
        reason="Revised award",
        evidence="HR-2027-15",
    )
    assert draft.kind == "CORRECTION" and draft.supersedes_id == old.pk and draft.status == "DRAFT"
    assert svc.verified_days(employee.pk, old.leave_type_id, Y2027) == Decimal(
        "9.00"
    )  # until verified
    assert svc.current_entitlement(employee.pk, old.leave_type_id, Y2027).pk == old.pk
    svc.verify_entitlement(actor=staff.admin2, entitlement_id=draft.pk, digest=draft.facts_digest)
    assert svc.current_entitlement(employee.pk, old.leave_type_id, Y2027).pk == draft.pk
    assert svc.verified_days(employee.pk, old.leave_type_id, Y2027) == Decimal("14.00")
    old.refresh_from_db()
    assert (old.status, old.days, old.facts_digest, old.decided_by_id, old.updated_at) == before
    assert svc.has_verified_successor(old.pk) and not svc.has_verified_successor(draft.pk)


def test_a_rejected_correction_leaves_the_old_entitlement_current(staff, world, employee):
    old = verified(staff, employee, "EL", **MANUAL)
    draft = svc.start_correction(
        actor=staff.hr, entitlement_id=old.pk, days="1", reason="Mistake", evidence="HR-x"
    )
    svc.reject_entitlement(actor=staff.admin, entitlement_id=draft.pk, reason="Not supported")
    assert svc.current_entitlement(employee.pk, old.leave_type_id, Y2027).pk == old.pk
    assert svc.verified_days(employee.pk, old.leave_type_id, Y2027) == Decimal("9.00")
    assert not svc.has_verified_successor(old.pk)
    again = svc.start_correction(
        actor=staff.hr, entitlement_id=old.pk, days="10", reason="Again", evidence="HR-y"
    )
    assert again.supersedes_id == old.pk  # the old one can still be corrected


def test_only_the_current_verified_one_can_be_corrected_and_one_correction_is_open(
    staff, world, employee
):
    old = verified(staff, employee, "EL", **MANUAL)
    draft = svc.start_correction(
        actor=staff.hr, entitlement_id=old.pk, days="10", reason="r", evidence="e"
    )
    with pytest.raises(EntitlementDraftExists):
        svc.start_correction(
            actor=staff.hr2, entitlement_id=old.pk, days="11", reason="r", evidence="e"
        )
    with pytest.raises(LeaveStateError):  # a draft cannot itself be corrected
        svc.start_correction(
            actor=staff.hr, entitlement_id=draft.pk, days="12", reason="r", evidence="e"
        )
    svc.verify_entitlement(actor=staff.admin, entitlement_id=draft.pk, digest=draft.facts_digest)
    with pytest.raises(LeaveStateError):  # the old one has been corrected: correct the current one
        svc.start_correction(
            actor=staff.hr, entitlement_id=old.pk, days="12", reason="r", evidence="e"
        )
    assert LeaveEntitlement.objects.count() == 2


def test_an_annual_correction_is_rederived_and_a_later_date_applies_the_later_policy(
    staff, world, employee
):
    old = verified(staff, employee)
    services.end_date_policy(
        actor=staff.checker,
        policy_id=world.cl.pk,
        effective_to=date(2027, 9, 30),
        reason="New terms",
    )
    new = policy_for(staff, "CL", start=date(2027, 10, 1), annual_credit_days="14")
    note = svc.change_warnings(old.leave_type_id, world.cl, old.effective_from, old.year_end)
    assert note and f"version {new.version}" in note[0]  # warned, not changed and not pro-rated
    assert LeaveEntitlement.objects.get(pk=old.pk).days == Decimal("12.00")
    with pytest.raises(FieldValidationError):  # HR cannot type a number for a derived value
        svc.start_correction(
            actor=staff.hr,
            entitlement_id=old.pk,
            days="30",
            reason="r",
            evidence="e",
            effective_from=date(2027, 10, 1),
        )
    draft = svc.start_correction(
        actor=staff.hr,
        entitlement_id=old.pk,
        reason="Policy changed",
        evidence="Circular 9",
        effective_from=date(2027, 10, 1),
    )
    assert draft.policy_version_id == new.pk and draft.days == Decimal("14.00")
    assert draft.effective_from == date(2027, 10, 1)
    with pytest.raises(FieldValidationError):  # outside the leave year
        svc.start_correction(
            actor=staff.hr2,
            entitlement_id=old.pk,
            reason="r",
            evidence="e",
            effective_from=date(2028, 4, 1),
        )
    svc.verify_entitlement(actor=staff.admin, entitlement_id=draft.pk, digest=draft.facts_digest)
    assert svc.verified_days(employee.pk, old.leave_type_id, Y2027) == Decimal("14.00")


def test_a_policy_cannot_be_end_dated_before_an_entitlement_that_keeps_its_version_takes_effect(
    staff, world
):
    joiner = EmployeeFactory(full_name="Late Joiner", date_of_joining=date(2027, 9, 14))
    enter(staff, joiner)
    with pytest.raises(FieldValidationError) as caught:
        services.end_date_policy(
            actor=staff.checker, policy_id=world.cl.pk, effective_to=date(2027, 8, 31), reason="x"
        )
    assert (
        "effective_to" in caught.value.fields
        and "entitlements already keep this version" in caught.value.fields["effective_to"][0]
    )
    ok = services.end_date_policy(
        actor=staff.checker, policy_id=world.cl.pk, effective_to=date(2027, 12, 31), reason="y"
    )
    assert ok.effective_to == date(2027, 12, 31)  # mid-year end dates stay allowed


def test_a_revocation_takes_the_paid_entitlement_to_zero_once_independently_verified(
    staff, world, employee
):
    old = verified(staff, employee)
    draft = svc.start_revocation(
        actor=staff.hr, entitlement_id=old.pk, reason="Resigned", evidence="HR-77"
    )
    assert (
        draft.kind == "REVOCATION"
        and draft.days == Decimal("0.00")
        and draft.supersedes_id == old.pk
    )
    assert svc.verified_days(employee.pk, old.leave_type_id, Y2027) == Decimal("12.00")  # not yet
    svc.verify_entitlement(actor=staff.admin, entitlement_id=draft.pk, digest=draft.facts_digest)
    assert svc.verified_days(employee.pk, old.leave_type_id, Y2027) == Decimal("0.00")
    with pytest.raises(LeaveStateError):  # already revoked
        svc.start_revocation(actor=staff.hr, entitlement_id=draft.pk, reason="r", evidence="e")


def test_a_rejected_revocation_leaves_the_entitlement_in_force(staff, world, employee):
    old = verified(staff, employee)
    draft = svc.start_revocation(
        actor=staff.hr, entitlement_id=old.pk, reason="Resigned", evidence="HR-77"
    )
    svc.reject_entitlement(actor=staff.admin, entitlement_id=draft.pk, reason="Still employed")
    assert svc.verified_days(employee.pk, old.leave_type_id, Y2027) == Decimal("12.00")


# --- the API ---


def test_the_api_flow_from_entry_to_verification_with_stable_error_codes(
    client_for, staff, world, employee
):
    hr, admin = client_for(staff.hr), client_for(staff.admin)
    created = hr.post(
        f"{API}/entitlements/",
        {"employee": employee.pk, "leave_type": "CL", "year_start": "2027-04-01"},
        format="json",
    )
    assert created.status_code == 201, created.content
    body = created.json()
    assert (
        body["status"] == "DRAFT"
        and body["lifecycle"] == "AWAITING_VERIFICATION"
        and body["effective_days"] == "0.00"
    )
    assert (
        hr.post(
            f"{API}/entitlements/{body['id']}/verify/",
            {"digest": body["facts_digest"]},
            format="json",
        ).status_code
        == 403
    )
    assert (
        admin.post(
            f"{API}/entitlements/",
            {"employee": employee.pk, "leave_type": "CL", "year_start": "2027-04-01"},
            format="json",
        ).status_code
        == 403
    )
    assert (
        hr.post(
            f"{API}/entitlements/",
            {"employee": employee.pk, "leave_type": "CL", "year_start": "2027-04-01"},
            format="json",
        ).json()["code"]
        == "leave_entitlement_draft_exists"
    )
    stale = admin.post(
        f"{API}/entitlements/{body['id']}/verify/", {"digest": "0" * 64}, format="json"
    )
    assert stale.status_code == 409 and stale.json()["code"] == "leave_entitlement_changed"
    done = admin.post(
        f"{API}/entitlements/{body['id']}/verify/",
        {"digest": body["facts_digest"], "note": "ok"},
        format="json",
    )
    assert (
        done.status_code == 200
        and done.json()["lifecycle"] == "CURRENT"
        and done.json()["effective_days"] == "12.00"
    )
    again = admin.post(
        f"{API}/entitlements/{body['id']}/verify/", {"digest": body["facts_digest"]}, format="json"
    )
    assert again.status_code == 409 and again.json()["code"] == "leave_state"
    assert (
        hr.post(
            f"{API}/entitlements/",
            {"employee": employee.pk, "leave_type": "CL", "year_start": "2027-04-01"},
            format="json",
        ).json()["code"]
        == "leave_entitlement_exists"
    )


def test_the_api_refuses_maker_checker_and_self_service_with_403_codes(
    client_for, staff, world, employee
):
    both = client_for(staff.both)
    created = both.post(
        f"{API}/entitlements/",
        {"employee": employee.pk, "leave_type": "CL", "year_start": "2027-04-01"},
        format="json",
    ).json()
    refused = both.post(
        f"{API}/entitlements/{created['id']}/verify/",
        {"digest": created["facts_digest"]},
        format="json",
    )
    assert (
        refused.status_code == 403 and refused.json()["code"] == "leave_entitlement_maker_checker"
    )
    assert refused.json()["code"] != "leave_entitlement_self"
    assert both.get(f"{API}/entitlements/{created['id']}/").json()["you_prepared_or_edited"] is True
    own = EmployeeFactory(full_name="Own", user=staff.both, date_of_joining=date(2024, 1, 10))
    mine = (
        client_for(staff.hr)
        .post(
            f"{API}/entitlements/",
            {"employee": own.pk, "leave_type": "CL", "year_start": "2027-04-01"},
            format="json",
        )
        .json()
    )
    self_refused = both.post(
        f"{API}/entitlements/{mine['id']}/verify/", {"digest": mine["facts_digest"]}, format="json"
    )
    assert (
        self_refused.status_code == 403 and self_refused.json()["code"] == "leave_entitlement_self"
    )


def test_the_api_reports_rule_refusals_as_400_with_the_field_and_a_stable_code(
    client_for, staff, world
):
    nobody = EmployeeFactory(full_name="No Date", date_of_joining=None)
    hr = client_for(staff.hr)
    refused = hr.post(
        f"{API}/entitlements/",
        {"employee": nobody.pk, "leave_type": "CL", "year_start": "2027-04-01"},
        format="json",
    )
    assert (
        refused.status_code == 400 and refused.json()["code"] == "entitlement_joining_date_missing"
    )
    assert "employee" in refused.json()["fields"]
    lwp = hr.post(
        f"{API}/entitlements/",
        {"employee": nobody.pk, "leave_type": "LWP", "year_start": "2027-04-01"},
        format="json",
    )
    assert lwp.status_code == 400 and lwp.json()["code"] == "entitlement_lwp"
    preview = hr.get(
        f"{API}/entitlements/preview/",
        {"employee": nobody.pk, "leave_type": "CL", "year_start": "2027-04-01"},
    )
    assert (
        preview.status_code == 400 and preview.json()["code"] == "entitlement_joining_date_missing"
    )


def test_the_preview_shows_the_method_the_policy_amount_and_a_policy_change_warning(
    client_for, staff, world, employee
):
    services.end_date_policy(
        actor=staff.checker,
        policy_id=world.cl.pk,
        effective_to=date(2027, 9, 30),
        reason="New terms",
    )
    policy_for(staff, "CL", start=date(2027, 10, 1), annual_credit_days="14")
    hr = client_for(staff.hr)
    body = hr.get(
        f"{API}/entitlements/preview/",
        {"employee": employee.pk, "leave_type": "CL", "year_start": "2027-04-01"},
    ).json()
    assert (
        body["method"] == "ANNUAL_UPFRONT"
        and body["derived_days"] == "12.00"
        and body["days_entered_by_hr"] is False
    )
    assert (
        body["effective_from"] == "2027-04-01"
        and body["warnings"]
        and "pro-rated" in body["warnings"][0]
    )
    manual = hr.get(
        f"{API}/entitlements/preview/",
        {"employee": employee.pk, "leave_type": "EL", "year_start": "2027-04-01"},
    ).json()
    assert (
        manual["days_entered_by_hr"] is True
        and manual["derived_days"] is None
        and manual["reason_and_evidence_required"] is True
    )


def test_the_list_and_history_need_an_entitlement_permission_and_show_the_derived_lifecycle(
    client_for, staff, world, employee
):
    old = verified(staff, employee, "EL", **MANUAL)
    draft = svc.start_correction(
        actor=staff.hr, entitlement_id=old.pk, days="14", reason="r", evidence="e"
    )
    svc.verify_entitlement(actor=staff.admin, entitlement_id=draft.pk, digest=draft.facts_digest)
    for user in (staff.config_only, staff.config):
        assert client_for(user).get(f"{API}/entitlements/").status_code == 403
    reader = client_for(staff.reader)
    rows = {r["id"]: r for r in reader.get(f"{API}/entitlements/").json()}
    assert rows[old.pk]["lifecycle"] == "SUPERSEDED" and rows[old.pk]["effective_days"] == "0.00"
    assert rows[draft.pk]["lifecycle"] == "CURRENT" and rows[draft.pk]["effective_days"] == "14.00"
    assert reader.post(f"{API}/entitlements/", {}, format="json").status_code == 403
    actions = [h["action"] for h in reader.get(f"{API}/entitlements/{draft.pk}/history/").json()]
    assert (
        "leave.entitlement_verified" in actions
        and "leave.entitlement_correction_entered" in actions
    )
    assert [r["id"] for r in reader.get(f"{API}/entitlements/", {"status": "DRAFT"}).json()] == []


def test_the_employee_lookup_marks_who_is_blocked_and_who_is_the_caller(client_for, staff, world):
    EmployeeFactory(full_name="Zed Blocked", date_of_joining=None)
    EmployeeFactory(full_name="Zed Self", user=staff.hr, date_of_joining=date(2024, 1, 10))
    rows = {
        r["full_name"]: r
        for r in client_for(staff.hr).get(f"{API}/entitlements/employees/", {"q": "Zed"}).json()
    }
    assert rows["Zed Blocked"]["blocked_reason"] and rows["Zed Self"]["is_you"] is True


def test_an_employee_sees_only_their_own_verified_entitlement(
    client_for, staff, world, make_user, monkeypatch
):
    # a fixed date inside the 2027-28 leave year (the summary is for "today")
    monkeypatch.setattr(svc.timezone, "localdate", lambda: date(2027, 10, 15))
    me_user, other_user = (
        make_user(email="ent-me@example.com"),
        make_user(email="ent-other@example.com"),
    )
    me = EmployeeFactory(full_name="Me", user=me_user, date_of_joining=date(2024, 1, 10))
    other = EmployeeFactory(full_name="Other", user=other_user, date_of_joining=date(2024, 1, 10))
    verified(staff, me, "CL")
    enter(staff, me, "EL", **MANUAL)  # awaiting verification: never shown to the employee
    verified(staff, other, "CL")
    body = client_for(me_user).get(f"{API}/entitlements/mine/").json()
    assert body["employee"]["id"] == me.pk and body["as_of"] == "2027-10-15"
    assert body["leave_year"]["start"] == "2027-04-01" and body["leave_year"]["end"] == "2028-03-31"
    items = {i["leave_type"]: i for i in body["entitlements"]}
    assert items["CL"]["verified"] is True and items["CL"]["days"] == "12.00"
    assert items["EL"]["verified"] is False and items["EL"]["days"] == "0.00"  # unverified is zero
    assert "LWP" not in items  # leave without pay has no paid entitlement
    assert "Other" not in str(body)
    nobody = (
        client_for(make_user(email="ent-nolink@example.com"))
        .get(f"{API}/entitlements/mine/")
        .json()
    )
    assert nobody["employee"] is None and nobody["entitlements"] == []
    assert APIClient().get(f"{API}/entitlements/mine/").status_code in (401, 403)


def test_the_audit_trail_names_each_step_of_an_entitlement(staff, world, employee):
    row = verified(staff, employee)
    actions = list(
        AuditLog.objects.filter(entity_type="leave_entitlement", entity_id=str(row.pk))
        .order_by("id")
        .values_list("action", flat=True)
    )
    assert actions == ["leave.entitlement_entered", "leave.entitlement_verified"]
    assert connection.vendor == "postgresql"


def test_the_shared_advisory_lock_is_held_by_its_transaction_and_released_at_its_end():
    """PostgreSQL: services._advisory_lock (shared by Phases 1 and 2) really takes a
    transaction-scoped advisory lock that this session owns, that another session cannot take while
    it is held, and that is released when the holding transaction ends."""
    assert connection.vendor == "postgresql"
    key = "leave-test-advisory-lock-probe"  # a TEST key no service uses
    wait = 30  # seconds
    held, release, seen = threading.Event(), threading.Event(), {}

    def holder():  # its own thread, so its own connection and transaction
        try:
            with transaction.atomic():
                seen["result"] = services._advisory_lock(key)
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND granted "
                        "AND pid = pg_backend_pid()"
                    )
                    seen["owned"] = cursor.fetchone()[0]
                held.set()
                release.wait(wait)
        except Exception as error:  # noqa: BLE001 - reported by the assertions
            seen["error"] = error
            held.set()
        finally:
            connection.close()

    def try_lock():  # never waits: true when this session could take the same key
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0))", [key])
            return cursor.fetchone()[0]

    worker = threading.Thread(target=holder, daemon=True)
    worker.start()
    try:
        assert held.wait(wait), "the holder never took the lock"
        assert "error" not in seen, seen.get("error")
        assert seen["result"] is None and seen["owned"] == 1  # owned by the holder's session
        assert try_lock() is False  # another session is refused while it is held
    finally:
        release.set()
        worker.join(wait)
    assert not worker.is_alive()
    assert try_lock() is True  # released when the holder's transaction ended


# --- the remaining entitlement API paths and re-checks (edit, discard, reject, correct, revoke) ---


def test_the_api_edits_and_discards_only_a_draft_and_a_discard_needs_a_reason(
    client_for, staff, world, employee
):
    draft = enter(staff, employee, "EL", **MANUAL)
    hr, reader = client_for(staff.hr), client_for(staff.reader)
    url = f"{API}/entitlements/{draft.pk}/"
    assert reader.patch(url, {"days": "10"}, format="json").status_code == 403  # view only
    edited = hr.patch(url, {"days": "10", "evidence": "HR-2027-15"}, format="json")
    assert edited.status_code == 200, edited.content
    assert edited.json()["days"] == "10.00" and edited.json()["evidence"] == "HR-2027-15"
    assert edited.json()["facts_digest"] != draft.facts_digest  # the verifier must see new facts
    assert hr.delete(url, {"reason": ""}, format="json").status_code == 400
    assert reader.delete(url, {"reason": "Not mine"}, format="json").status_code == 403
    assert LeaveEntitlement.objects.filter(pk=draft.pk).exists()  # refusals changed nothing
    assert hr.delete(url, {"reason": "Entered twice"}, format="json").status_code == 204
    assert not LeaveEntitlement.objects.filter(pk=draft.pk).exists()
    assert audit_count("leave.entitlement_discarded") == 1
    for gone in (
        hr.get(url),
        hr.patch(url, {"days": "8"}, format="json"),
        hr.get(f"{url}history/"),
    ):
        assert gone.status_code == 404
    current = verified(staff, employee, "CL")
    url = f"{API}/entitlements/{current.pk}/"
    refused = hr.patch(url, {"reason": "Late change"}, format="json")
    assert refused.status_code == 409 and refused.json()["code"] == "leave_state"
    assert hr.delete(url, {"reason": "Undo"}, format="json").status_code == 409
    assert LeaveEntitlement.objects.get(pk=current.pk).status == "VERIFIED"


def test_the_api_rejects_corrects_and_revokes_with_separate_permissions(
    client_for, staff, world, employee
):
    current = verified(staff, employee, "EL", **MANUAL)
    hr, admin = client_for(staff.hr), client_for(staff.admin)
    corrected = hr.post(
        f"{API}/entitlements/{current.pk}/correct/",
        {"days": "11", "reason": "Award confirmed", "evidence": "HR-2027-20"},
        format="json",
    )
    assert corrected.status_code == 201, corrected.content
    draft = corrected.json()
    assert draft["kind"] == "CORRECTION" and draft["supersedes"] == current.pk
    reject = f"{API}/entitlements/{draft['id']}/reject/"
    assert hr.post(reject, {"reason": "No"}, format="json").status_code == 403  # entering only
    assert admin.post(reject, {}, format="json").status_code == 400  # a reason is required
    rejected = admin.post(
        reject,
        {"reason": "Evidence does not match", "digest": draft["facts_digest"]},
        format="json",
    )
    assert rejected.status_code == 200 and rejected.json()["lifecycle"] == "REJECTED"
    still = hr.get(f"{API}/entitlements/{current.pk}/").json()
    assert still["lifecycle"] == "CURRENT" and still["effective_days"] == "9.00"  # untouched
    revoke = f"{API}/entitlements/{current.pk}/revoke/"
    assert admin.post(revoke, {"reason": "x", "evidence": "y"}, format="json").status_code == 403
    assert hr.post(revoke, {"reason": "Joined in error"}, format="json").status_code == 400
    started = hr.post(
        revoke, {"reason": "Joined in error", "evidence": "HR-2027-21"}, format="json"
    )
    assert started.status_code == 201 and started.json()["kind"] == "REVOCATION"
    revocation = started.json()
    svc.verify_entitlement(
        actor=staff.admin, entitlement_id=revocation["id"], digest=revocation["facts_digest"]
    )
    again = hr.post(
        f"{API}/entitlements/{revocation['id']}/revoke/",
        {"reason": "Again", "evidence": "HR-2027-22"},
        format="json",
    )
    assert again.status_code == 409 and again.json()["code"] == "leave_state"  # already revoked


def test_the_list_filters_and_the_preview_refuse_what_cannot_be_planned(
    client_for, staff, world, employee
):
    other = EmployeeFactory(full_name="Other Employee", date_of_joining=date(2024, 1, 10))
    done = verified(staff, employee, "CL")
    draft = enter(staff, other, "EL", **MANUAL)
    reader = client_for(staff.reader)

    def ids(**query):
        response = reader.get(f"{API}/entitlements/", query)
        assert response.status_code == 200, response.content
        return sorted(r["id"] for r in response.json())

    assert ids(employee=employee.pk) == [done.pk]
    assert ids(leave_type="EL") == [draft.pk]
    assert ids(year_start="2027-04-01") == sorted([done.pk, draft.pk])
    assert ids(year_start="2028-04-01") == []
    assert ids(awaiting="1") == [draft.pk]
    bad = reader.get(f"{API}/entitlements/", {"employee": "E-001"})
    assert bad.status_code == 400 and "employee" in bad.json()["fields"]
    hr = client_for(staff.hr)
    leaver = EmployeeFactory(full_name="Gone", date_of_joining=date(2024, 1, 10), is_active=False)
    for query, field in (
        ({"leave_type": "CL", "year_start": "2027-04-01"}, "employee"),
        ({"employee": leaver.pk, "leave_type": "CL", "year_start": "2027-04-01"}, "employee"),
        ({"employee": employee.pk, "leave_type": "XX", "year_start": "2027-04-01"}, "leave_type"),
        ({"employee": employee.pk, "leave_type": "CL"}, "year_start"),
    ):
        refused = hr.get(f"{API}/entitlements/preview/", query)
        assert refused.status_code == 400 and field in refused.json()["fields"], query


def test_edits_and_verifications_recheck_the_facts_and_the_people_involved(staff, world, employee):
    own = EmployeeFactory(full_name="Own HR", user=staff.hr2, date_of_joining=date(2024, 1, 10))
    mine = enter(staff, own, "EL", **MANUAL)  # prepared by staff.hr for staff.hr2's own record
    with pytest.raises(EntitlementSelfService):
        svc.update_draft_entitlement(actor=staff.hr2, entitlement_id=mine.pk, days="10")
    with pytest.raises(EntitlementSelfService):
        svc.discard_draft_entitlement(actor=staff.hr2, entitlement_id=mine.pk, reason="Mine")
    own_current = verified(staff, own, "CL")
    with pytest.raises(EntitlementSelfService):
        svc.start_correction(
            actor=staff.hr2, entitlement_id=own_current.pk, reason="r", evidence="e"
        )
    with pytest.raises(FieldValidationError) as long_reason:
        enter(staff, employee, "EL", days="9", reason="x" * 1001, evidence="HR-1")
    assert "reason" in long_reason.value.fields

    draft = enter(staff, employee, "EL", **MANUAL)
    employee.date_of_joining = date(2024, 2, 1)  # the official joining date changes afterwards
    employee.save()
    with pytest.raises(EntitlementChanged):
        svc.update_draft_entitlement(actor=staff.hr, entitlement_id=draft.pk, days="10")
    with pytest.raises(EntitlementChanged):
        svc.verify_entitlement(
            actor=staff.admin, entitlement_id=draft.pk, digest=draft.facts_digest
        )
    with pytest.raises(FieldValidationError) as no_digest:
        svc.verify_entitlement(actor=staff.admin, entitlement_id=draft.pk, digest="")
    assert "digest" in no_digest.value.fields
    assert LeaveEntitlement.objects.get(pk=draft.pk).status == "DRAFT"

    leaver = EmployeeFactory(full_name="Leaver", date_of_joining=date(2024, 1, 10))
    pending = enter(staff, leaver, "CL")
    leaver.is_active = False  # deactivated before the verifier decides
    leaver.save()
    with pytest.raises(EntitlementChanged):
        svc.verify_entitlement(
            actor=staff.admin, entitlement_id=pending.pk, digest=pending.facts_digest
        )
    assert LeaveEntitlement.objects.get(pk=pending.pk).status == "DRAFT"
