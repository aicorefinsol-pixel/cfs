# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""R3: deactivating an Insurance employee releases what they own, atomically (no stranded records).

The release runs inside the existing deactivation services (accounts.services.update_user and
org.services.update_employee). Fixtures come from the renewal-case tests."""

import pytest
from django.utils import timezone

from apps.accounts import roles
from apps.accounts.services import update_user
from apps.audit.models import AuditLog
from apps.insurance import deactivation, scope
from apps.insurance.client_policy_services import assign_client
from apps.insurance.models import (
    InsuranceClient,
    InsuranceClientEvent,
    InsurancePolicy,
    InsurancePolicyEvent,
    RenewalCase,
    RenewalCaseEvent,
    RenewalCaseStatus,
)
from apps.notifications.models import Notification
from apps.org import services as org_services
from apps.org.models import Employee

from .cov_b_support import (  # noqa: F401  (fixtures + helpers)
    TODAY,
    as_user,
    case_of,
    company,
    converted_prospect,
    frozen_today,
    ins_user,
    make_client,
    make_policy,
    manager,
    other,
    plain_client,
    plain_user,
    policy_due,
    rm,
    run,
    share_via_policy,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin(make_user):
    return make_user(roles.ADMIN, email="r3.admin@example.com")


@pytest.fixture
def owned(policy_due, rm):
    """Rita owns the client, the policy and the open case (with its task)."""
    policy = policy_due(20)
    run(TODAY)
    case = case_of(policy)
    InsuranceClient.objects.filter(pk=case.policy.client_id).update(responsible_employee=rm)
    case.refresh_from_db()
    assert case.assigned_to_id == rm.pk and case.task_id is not None
    return case


def _deactivate(admin, employee):
    return update_user(actor=admin, user=employee.user, is_active=False)


def _released(case):
    case = RenewalCase.objects.select_related("policy__client").get(pk=case.pk)
    return case, case.policy, case.policy.client


def test_deactivating_releases_client_policy_and_open_case(owned, rm, admin):
    task_id = owned.task_id
    _deactivate(admin, rm)
    rm.user.refresh_from_db()
    assert rm.user.is_active is False
    case, policy, client = _released(owned)
    assert client.responsible_employee_id is None
    assert policy.responsible_employee_id is None
    assert case.assigned_to_id is None
    assert case.status == RenewalCaseStatus.PENDING
    assert case.task_id == task_id  # nothing deleted; the task follows the next reassignment
    for event in (
        InsuranceClientEvent.objects.get(client=client, event_type="RELEASED_ON_DEACTIVATION"),
        InsurancePolicyEvent.objects.get(policy=policy, event_type="RELEASED_ON_DEACTIVATION"),
        RenewalCaseEvent.objects.get(case=case, event_type="RELEASED"),
    ):
        assert event.actor_id == admin.pk
        assert (event.changes.get("previous_owner") or event.changes["previous"])["id"] == rm.pk


def test_the_audit_rows_name_the_previous_owner_the_actor_and_the_reason(owned, rm, admin):
    _deactivate(admin, rm)
    rows = {
        row.action: row
        for row in AuditLog.objects.filter(action__endswith="_released_on_deactivation")
    }
    assert set(rows) == {
        "insurance.client_released_on_deactivation",
        "insurance.policy_released_on_deactivation",
        "insurance.renewal_released_on_deactivation",
    }
    for row in rows.values():
        assert row.actor_user_id == admin.pk
        assert row.context["previous_owner_employee_id"] == rm.pk
        assert row.context["deactivated_by_user_id"] == admin.pk
        assert row.context["reason"] == "Employee deactivated"
        assert row.context["trigger"] == "user_deactivated"
    client_row = rows["insurance.client_released_on_deactivation"]
    assert client_row.old_value == {"responsible_employee_id": rm.pk}
    assert client_row.new_value == {"responsible_employee_id": None}


def test_managers_are_notified_once_with_counts_only(owned, rm, admin, manager, plain_user):
    _deactivate(admin, rm)
    notes = Notification.objects.filter(kind="INS_RENEWAL_FLAG", title__startswith="Insurance rec")
    assert notes.filter(recipient=manager.user).count() == 1
    assert notes.filter(recipient=plain_user).count() == 0
    assert notes.count() == 1
    body = notes.get().body
    assert "1 client(s), 1 policy(ies) and 1 open renewal case(s)" in body
    assert "Kavita" not in body


def test_running_the_release_again_changes_nothing(owned, rm, admin):
    _deactivate(admin, rm)
    snapshot = (
        AuditLog.objects.count(),
        Notification.objects.count(),
        InsuranceClientEvent.objects.count(),
        InsurancePolicyEvent.objects.count(),
        RenewalCaseEvent.objects.count(),
        RenewalCase.objects.get(pk=owned.pk).version,
    )
    again = deactivation.release_on_deactivation(actor=admin, employee=rm, trigger="x")
    assert again == {"clients": 0, "policies": 0, "cases": 0, "prospects_not_released": 0}
    _deactivate(admin, rm)  # already inactive: nothing happens again
    assert snapshot == (
        AuditLog.objects.count(),
        Notification.objects.count(),
        InsuranceClientEvent.objects.count(),
        InsurancePolicyEvent.objects.count(),
        RenewalCaseEvent.objects.count(),
        RenewalCase.objects.get(pk=owned.pk).version,
    )


def test_a_failure_part_way_rolls_back_everything_and_the_user_stays_active(
    owned, rm, admin, monkeypatch
):
    def boom(*args, **kwargs):
        raise RuntimeError("forced failure after the release")

    monkeypatch.setattr(deactivation, "_notify_managers", boom)
    with pytest.raises(RuntimeError):
        _deactivate(admin, rm)
    rm.user.refresh_from_db()
    assert rm.user.is_active is True
    case, policy, client = _released(owned)
    assert (client.responsible_employee_id, policy.responsible_employee_id) == (rm.pk, rm.pk)
    assert case.assigned_to_id == rm.pk
    assert not InsuranceClientEvent.objects.filter(event_type="RELEASED_ON_DEACTIVATION").exists()
    assert not RenewalCaseEvent.objects.filter(event_type="RELEASED").exists()
    assert not AuditLog.objects.filter(action__endswith="_released_on_deactivation").exists()
    assert not AuditLog.objects.filter(action="user.deactivated").exists()


def test_the_employee_deactivation_path_releases_too(owned, rm, admin):
    employee = Employee.objects.get(pk=rm.pk)
    org_services.update_employee(
        actor=admin, employee=employee, version=employee.version, is_active=False
    )
    case, policy, client = _released(owned)
    assert (client.responsible_employee_id, policy.responsible_employee_id) == (None, None)
    assert case.assigned_to_id is None
    row = AuditLog.objects.get(action="insurance.client_released_on_deactivation")
    assert row.context["trigger"] == "employee_deactivated"


def test_a_user_who_owns_nothing_is_untouched(make_member, admin):
    stranger = make_member("nobody@example.com", held=(roles.EMPLOYEE,))
    update_user(actor=admin, user=stranger, is_active=False)
    assert not AuditLog.objects.filter(action__contains="released_on_deactivation").exists()
    assert not Notification.objects.filter(title__startswith="Insurance records").exists()
    assert deactivation.release_on_deactivation(
        actor=admin, user=stranger, trigger="user_deactivated"
    ) == {"clients": 0, "policies": 0, "cases": 0, "prospects_not_released": 0}


def test_closed_cases_and_other_peoples_records_are_untouched(owned, rm, other, admin):
    RenewalCase.objects.filter(pk=owned.pk).update(
        status=RenewalCaseStatus.DECLINED,
        outcome_owner=rm,
        closed_at=timezone.now(),
        closed_by=admin,
        close_reason="Declined",
    )
    keep = InsurancePolicy.objects.exclude(pk=owned.policy_id).count()
    _deactivate(admin, rm)
    case = RenewalCase.objects.get(pk=owned.pk)
    assert case.assigned_to_id == rm.pk  # closed: outcome ownership kept
    assert not RenewalCaseEvent.objects.filter(case=case, event_type="RELEASED").exists()
    assert InsurancePolicy.objects.exclude(pk=owned.policy_id).count() == keep
    # the client and policy were still released
    assert InsuranceClient.objects.get(pk=owned.policy.client_id).responsible_employee_id is None


def test_a_manager_can_then_find_and_reassign_the_released_records(
    owned, rm, other, manager, admin
):
    _deactivate(admin, rm)
    queue = scope.unassigned_clients(manager.user)
    assert list(queue.values_list("pk", flat=True)) == [owned.policy.client_id]
    client = queue.get()
    assign_client(
        actor=manager.user, client_id=client.pk, version=client.version, employee_id=other.pk
    )
    case, policy, client = _released(owned)
    assert client.responsible_employee_id == other.pk
    assert policy.responsible_employee_id == other.pk
    assert case.assigned_to_id == other.pk
    assert case.task.assigned_to_id == other.pk  # the existing task followed the case
    assert scope.cases(other.user).filter(pk=case.pk).exists()


def test_an_ordinary_insurance_user_cannot_see_the_released_records(
    owned, rm, other, plain_user, admin
):
    _deactivate(admin, rm)
    for user in (other.user, plain_user):
        assert not scope.clients(user).filter(pk=owned.policy.client_id).exists()
        assert not scope.policies(user).filter(pk=owned.policy_id).exists()
        assert not scope.cases(user).filter(pk=owned.pk).exists()
        assert not scope.unassigned_clients(user).exists()
