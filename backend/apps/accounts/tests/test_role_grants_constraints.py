"""Insurance Manager role-grant requests: what the DATABASE itself refuses (CHECK constraints and
the partial unique index of migration accounts 0024), whatever the application code does."""

import importlib

import pytest
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.accounts import roles
from apps.accounts.models import RoleGrantRequest
from apps.accounts.tests.role_grant_support import make_admin, make_candidate

pytestmark = pytest.mark.django_db

S = RoleGrantRequest.Status


@pytest.fixture
def world():
    admin_a = make_admin("a@example.com")
    admin_b = make_admin("b@example.com")
    target = make_candidate("t@example.com")
    return admin_a, admin_b, target


def _row(world, **overrides):
    admin_a, _, target = world
    fields = {
        "target_user": target,
        "target_employee": target.employee,
        "reason": "A business reason.",
        "requested_by": admin_a,
    }
    fields.update(overrides)
    return RoleGrantRequest.objects.create(**fields)


def _refused(world, **overrides):
    with pytest.raises(IntegrityError), transaction.atomic():
        _row(world, **overrides)


def _decided(world, status, **extra):
    _, admin_b, _ = world
    base = {"status": status, "decided_by": admin_b, "decided_at": timezone.now()}
    if status != S.REJECTED:
        base["approved_snapshot"] = {"roles": []}
    return {**base, **extra}


def test_valid_rows_for_every_state_are_accepted(world):
    admin_a, admin_b, target = world
    assert _row(world).status == S.PENDING
    RoleGrantRequest.objects.all().delete()
    _row(world, **_decided(world, S.APPROVED))
    RoleGrantRequest.objects.all().delete()
    _row(world, **_decided(world, S.REJECTED, decision_note="No."))
    _row(
        world,
        **_decided(world, S.EXECUTED, executed_by=admin_a, executed_at=timezone.now()),
    )


def test_the_requester_cannot_be_the_approver(world):
    admin_a, _, _ = world
    _refused(world, **_decided(world, S.APPROVED, decided_by=admin_a))


def test_the_approver_the_requester_and_the_executor_cannot_be_the_target(world):
    admin_a, admin_b, target = world
    _refused(world, **_decided(world, S.APPROVED, decided_by=target))
    _refused(world, requested_by=target)
    _refused(
        world,
        **_decided(world, S.EXECUTED, executed_by=target, executed_at=timezone.now()),
    )


def test_a_blank_reason_is_refused_by_the_database(world):
    _refused(world, reason="")
    _refused(world, reason="   ")


def test_a_rejection_needs_a_non_blank_reason(world):
    _refused(world, **_decided(world, S.REJECTED, decision_note=""))
    _refused(world, **_decided(world, S.REJECTED, decision_note="  "))


def test_the_lifecycle_columns_must_match_the_status(world):
    admin_a, admin_b, _ = world
    _refused(world, status=S.APPROVED)  # approved without a decision
    _refused(world, status=S.PENDING, decided_by=admin_b, decided_at=timezone.now())
    _refused(world, **_decided(world, S.APPROVED, executed_by=admin_a))  # approved yet executed
    _refused(world, **_decided(world, S.EXECUTED))  # executed without an executor
    _refused(world, status=S.EXECUTED)
    _refused(world, status="EXPIRED")  # no such state
    _refused(world, status=S.APPROVED, decided_by=admin_b, decided_at=timezone.now())  # no snapshot


def test_only_the_insurance_manager_role_can_be_requested(world):
    _refused(world, requested_role=roles.ADMIN)
    _refused(world, requested_role=roles.BOSS)


def test_one_open_request_per_target_and_role(world):
    first = _row(world)
    _refused(world)  # PENDING + PENDING
    RoleGrantRequest.objects.filter(pk=first.pk).update(**_decided(world, S.APPROVED))
    _refused(world)  # APPROVED is still open
    RoleGrantRequest.objects.filter(pk=first.pk).update(
        **_decided(world, S.REJECTED, decision_note="No."), approved_snapshot=None
    )
    assert _row(world).status == S.PENDING  # a rejected one does not block a new request


def test_the_table_and_constraint_names_are_the_registered_ones():
    from apps.core.management.commands import cfs_precheck as pc

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = 'accounts_role_grant_request'::regclass"
        )
        names = {row[0] for row in cursor.fetchall()}
        cursor.execute(
            "SELECT indexdef FROM pg_indexes WHERE indexname = 'acc_rgr_one_open_per_target_role'"
        )
        definition = cursor.fetchone()[0]
    registered = {name for _, name in pc.REQUIRED_CONSTRAINTS[pc.ROLE_GRANT]}
    assert registered <= names
    assert "CREATE UNIQUE INDEX" in definition and "target_user_id, requested_role" in definition
    assert "PENDING" in definition and "APPROVED" in definition and "REJECTED" not in definition


def test_migration_0024_is_new_models_only_and_reversible():
    module = importlib.import_module("apps.accounts.migrations.0024_role_grant_requests")
    migration = module.Migration
    assert ("accounts", "0023_insurance_and_loan_roles") in migration.dependencies
    assert [type(op).__name__ for op in migration.operations] == ["CreateModel"]
    assert all(op.reversible for op in migration.operations)  # the reverse drops the table
    assert "DELETES the workflow history" in module.__doc__
