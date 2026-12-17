"""Leave Phase 2 entitlements under REAL concurrency on PostgreSQL: duplicate entry, two verifiers,
verification racing an edit, verification racing a rejection, duplicate corrections.

Each worker runs in its own thread with its own database connection and committed transaction; a
barrier makes them start together; every wait has a timeout; the assertions are about the FINAL
database state and the stable error each loser receives. WRITTEN, NOT EXECUTED under the Phase 2
implementation authorisation (they need leave migration 0005). Like the other *_concurrency tests
this needs committed data, so it uses transaction=True with serialized_rollback and starts from an
empty database. All values are TEST values."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.db import connection

from apps.audit.models import AuditLog
from apps.leave import entitlement_services as svc
from apps.leave import perms, services
from apps.leave.errors import (
    EntitlementChanged,
    EntitlementDraftExists,
    LeaveStateError,
)
from apps.leave.models import LeaveEntitlement
from apps.leave.tests.test_zz_leave_concurrency import COMPLETE, together, year_values
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

Y2027 = date(2027, 4, 1)
MANUAL = {"days": "9", "reason": "Service award", "evidence": "HR-2027-14"}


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


def grant(user, *codes):
    for code in codes:
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label="leave", codename=code.split(".", 1)[1])
        )
    return type(user).objects.get(pk=user.pk)


@pytest.fixture
def world(make_user):
    staff = SimpleNamespace(
        hr=grant(
            make_user(email="cc-hr@example.com"), perms.VIEW_ENTITLEMENTS, perms.ENTER_ENTITLEMENT
        ),
        hr2=grant(
            make_user(email="cc-hr2@example.com"), perms.VIEW_ENTITLEMENTS, perms.ENTER_ENTITLEMENT
        ),
        admin=grant(
            make_user(email="cc-admin@example.com"),
            perms.VIEW_ENTITLEMENTS,
            perms.VERIFY_ENTITLEMENT,
        ),
        admin2=grant(
            make_user(email="cc-admin2@example.com"),
            perms.VIEW_ENTITLEMENTS,
            perms.VERIFY_ENTITLEMENT,
        ),
        config=grant(make_user(email="cc-config@example.com"), *perms.ALL),
        checker=grant(make_user(email="cc-checker@example.com"), *perms.ALL),
    )
    year = services.create_draft_year(
        actor=staff.config, values=year_values(), effective_from=Y2027
    )
    services.activate_year(actor=staff.config, year_id=year.pk, reason="Set")
    for code, values in (
        ("CL", {}),
        ("EL", {"entitlement_method": "MANUAL_VERIFIED", "annual_credit_days": None}),
    ):
        draft = services.create_draft_policy(
            actor=staff.config,
            leave_type_code=code,
            values={**COMPLETE, **values},
            effective_from=Y2027,
        )
        services.activate_policy(actor=staff.checker, policy_id=draft.pk, reason="Approved")
    staff.employee = EmployeeFactory(full_name="Race Employee", date_of_joining=date(2024, 1, 10))
    return staff


def audit_count(action):
    return AuditLog.objects.filter(action=action).count()


def test_simultaneous_entries_for_one_employee_and_year_give_one_draft_and_controlled_conflicts(
    world,
):
    results = together(
        [
            lambda hr=hr: svc.create_entitlement(
                actor=hr, employee_id=world.employee.pk, leave_type_code="CL", year_start=Y2027
            )
            for hr in (world.hr, world.hr2, world.hr, world.hr2)
        ]
    )
    created = [r for r in results if isinstance(r, LeaveEntitlement)]
    refused = [r for r in results if not isinstance(r, LeaveEntitlement)]
    assert len(created) == 1 and len(refused) == 3, results
    assert all(isinstance(e, EntitlementDraftExists) and e.status_code == 409 for e in refused), (
        refused
    )
    assert (
        LeaveEntitlement.objects.count() == 1 and LeaveEntitlement.objects.get().status == "DRAFT"
    )
    assert audit_count("leave.entitlement_entered") == 1  # a refused entry left no audit row


def test_entries_for_different_employees_do_not_wait_for_each_other(world):
    people = [
        EmployeeFactory(full_name=f"Parallel {n}", date_of_joining=date(2024, 1, 10))
        for n in range(4)
    ]
    results = together(
        [
            lambda e=e: svc.create_entitlement(
                actor=world.hr, employee_id=e.pk, leave_type_code="CL", year_start=Y2027
            )
            for e in people
        ]
    )
    assert all(isinstance(r, LeaveEntitlement) for r in results), results
    assert LeaveEntitlement.objects.count() == 4


def test_two_admins_verifying_the_same_draft_at_once_give_one_decision(world):
    row = svc.create_entitlement(
        actor=world.hr, employee_id=world.employee.pk, leave_type_code="CL", year_start=Y2027
    )
    results = together(
        [
            lambda admin=admin: svc.verify_entitlement(
                actor=admin, entitlement_id=row.pk, digest=row.facts_digest
            )
            for admin in (world.admin, world.admin2, world.admin, world.admin2)
        ]
    )
    won = [r for r in results if isinstance(r, LeaveEntitlement)]
    lost = [r for r in results if not isinstance(r, LeaveEntitlement)]
    assert len(won) == 1 and len(lost) == 3, results
    assert all(isinstance(e, LeaveStateError) and e.status_code == 409 for e in lost), lost
    final = LeaveEntitlement.objects.get(pk=row.pk)
    assert final.status == "VERIFIED" and final.decided_by_id in (world.admin.pk, world.admin2.pk)
    assert audit_count("leave.entitlement_verified") == 1
    # the paid entitlement is exactly the annual credit the CL policy in this fixture configures
    configured = final.policy_version.annual_credit_days
    assert configured is not None and configured > 0
    assert final.days == configured
    assert svc.verified_days(world.employee.pk, final.leave_type_id, Y2027) == configured


def test_a_verification_and_a_rejection_at_once_give_exactly_one_decision(world):
    row = svc.create_entitlement(
        actor=world.hr, employee_id=world.employee.pk, leave_type_code="CL", year_start=Y2027
    )
    results = together(
        [
            lambda: svc.verify_entitlement(
                actor=world.admin, entitlement_id=row.pk, digest=row.facts_digest
            ),
            lambda: svc.reject_entitlement(
                actor=world.admin2, entitlement_id=row.pk, reason="Wrong"
            ),
        ]
    )
    decided = [r for r in results if isinstance(r, LeaveEntitlement)]
    refused = [r for r in results if isinstance(r, LeaveStateError)]
    assert len(decided) == 1 and len(refused) == 1, results
    final = LeaveEntitlement.objects.get(pk=row.pk)
    assert final.status in ("VERIFIED", "REJECTED") and final.status == decided[0].status
    assert (
        audit_count("leave.entitlement_verified") + audit_count("leave.entitlement_rejected") == 1
    )


def test_a_verification_racing_an_edit_never_verifies_values_the_verifier_did_not_see(world):
    row = svc.create_entitlement(
        actor=world.hr,
        employee_id=world.employee.pk,
        leave_type_code="EL",
        year_start=Y2027,
        **MANUAL,
    )
    seen = row.facts_digest
    results = together(
        [
            lambda: svc.verify_entitlement(actor=world.admin, entitlement_id=row.pk, digest=seen),
            lambda: svc.update_draft_entitlement(actor=world.hr2, entitlement_id=row.pk, days="11"),
        ]
    )
    verify, edit = results
    final = LeaveEntitlement.objects.get(pk=row.pk)
    if isinstance(verify, LeaveEntitlement):  # verified first: the late edit is refused
        assert isinstance(edit, LeaveStateError), edit
        assert (
            final.status == "VERIFIED"
            and final.days == Decimal("9.00")
            and final.facts_digest == seen
        )
    else:  # edited first: the verification of the OLD digest is a controlled conflict
        assert isinstance(edit, LeaveEntitlement) and isinstance(verify, EntitlementChanged), (
            results
        )
        assert (
            final.status == "DRAFT"
            and final.days == Decimal("11.00")
            and final.facts_digest != seen
        )
    assert svc.verified_days(world.employee.pk, final.leave_type_id, Y2027) in (
        Decimal("9.00"),
        Decimal("0.00"),
    )  # never the unseen 11


def test_two_corrections_of_the_same_verified_entitlement_give_one_open_draft(world):
    old = svc.create_entitlement(
        actor=world.hr,
        employee_id=world.employee.pk,
        leave_type_code="EL",
        year_start=Y2027,
        **MANUAL,
    )
    svc.verify_entitlement(actor=world.admin, entitlement_id=old.pk, digest=old.facts_digest)
    results = together(
        [
            lambda hr=hr, n=n: svc.start_correction(
                actor=hr,
                entitlement_id=old.pk,
                days=str(10 + n),
                reason="Revised",
                evidence=f"HR-{n}",
            )
            for n, hr in enumerate((world.hr, world.hr2, world.hr, world.hr2))
        ]
    )
    created = [r for r in results if isinstance(r, LeaveEntitlement)]
    refused = [r for r in results if not isinstance(r, LeaveEntitlement)]
    assert len(created) == 1 and len(refused) == 3, results
    assert all(isinstance(e, EntitlementDraftExists) for e in refused), refused
    assert LeaveEntitlement.objects.filter(supersedes=old).count() == 1
    assert (
        LeaveEntitlement.objects.count() == 2
        and audit_count("leave.entitlement_correction_entered") == 1
    )
    assert svc.current_entitlement(world.employee.pk, old.leave_type_id, Y2027).pk == old.pk


def test_verifying_a_correction_while_a_second_correction_is_attempted_leaves_one_current_chain(
    world,
):
    old = svc.create_entitlement(
        actor=world.hr,
        employee_id=world.employee.pk,
        leave_type_code="EL",
        year_start=Y2027,
        **MANUAL,
    )
    svc.verify_entitlement(actor=world.admin, entitlement_id=old.pk, digest=old.facts_digest)
    draft = svc.start_correction(
        actor=world.hr, entitlement_id=old.pk, days="12", reason="r", evidence="e"
    )
    results = together(
        [
            lambda: svc.verify_entitlement(
                actor=world.admin, entitlement_id=draft.pk, digest=draft.facts_digest
            ),
            lambda: svc.start_correction(
                actor=world.hr2, entitlement_id=old.pk, days="13", reason="again", evidence="e2"
            ),
        ]
    )
    verify, second = results
    assert isinstance(verify, LeaveEntitlement), results
    assert isinstance(second, (EntitlementDraftExists, LeaveStateError)), (
        second
    )  # never a second draft
    assert LeaveEntitlement.objects.filter(supersedes=old).count() == 1
    current = svc.current_entitlement(world.employee.pk, old.leave_type_id, Y2027)
    assert current.pk == draft.pk and svc.verified_days(
        world.employee.pk, old.leave_type_id, Y2027
    ) == Decimal("12.00")
