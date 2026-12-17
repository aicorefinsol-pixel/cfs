# ruff: noqa: F811, F401
"""Scope and selector rules asserted directly on the selectors (the one place that decides who
sees which Insurance record): fail-closed for everyone without the exact Insurance access,
assigned-only for Insurance users, queue/assignment lookups for the Insurance Manager only."""

import pytest

from apps.accounts import roles
from apps.accounts.models import User
from apps.insurance import renewal_services as rs
from apps.insurance import scope, selectors
from apps.insurance.models import (
    InsuranceClientCall,
    InsuranceClientEvent,
    InsurancePolicyEvent,
    InsurancePolicyTerm,
    Prospect,
    RenewalCase,
    RenewalCaseEvent,
    RenewalReminder,
)
from apps.org.models import Employee
from apps.org.tests.factories import EmployeeFactory

from .cov_a_support import (  # noqa: F401
    CLIENTS,
    TODAY,
    at,
    frozen_today,
    make_mgr_client,
    make_mgr_policy,
    mgr_company,
    outsider,
)

pytestmark = pytest.mark.django_db

# Every selector that takes only the acting user and returns a queryset.
USER_ONLY_SELECTORS = (
    "prospects",
    "prospect_events",
    "prospect_contacts",
    "prospect_follow_ups",
    "clients",
    "unassigned_clients",
    "clients_for_assignment",
    "owned_clients",
    "client_events",
    "receipts",
    "calls",
    "policies",
    "policy_terms",
    "policy_events",
    "cases",
    "case_events",
    "case_follow_ups",
    "case_reminders",
)


@pytest.fixture
def world(
    frozen_today,
    manager_client,
    ins_manager,
    make_mgr_client,
    make_mgr_policy,
):
    """One manager-owned client with a call, a policy expiring in 20 days and its renewal case,
    Everything is assigned to the manager."""
    client = make_mgr_client()
    call = manager_client.post(
        f"{CLIENTS}{client['id']}/calls/",
        {
            "call_type": "OUTGOING",
            "contact_person": "Kavita",
            "notes": "Renewal chat.",
            "outcome": "CONNECTED",
        },
        format="json",
    )
    assert call.status_code == 201, call.content
    policy = make_mgr_policy(
        client,
        policy_number="RN-1",
        start_date="2025-12-01",
        expiry_date=(TODAY.replace(month=11, day=30)).isoformat(),
        responsible_employee=ins_manager.employee.pk,
    )
    rs.run_renewal_schedule(at(TODAY))
    term = InsurancePolicyTerm.objects.get(policy_id=policy["id"], sequence=1)
    case = RenewalCase.objects.get(term=term)
    return {"client": client, "policy": policy, "case": case, "call": call.json()}


# --- fail closed ------------------------------------------------------------------------------


def _no_access_users(make_member):
    users = {
        "employee only": make_member("emp.only@example.com", held=(roles.EMPLOYEE,)),
        "admin": make_member("adm@example.com", held=(roles.EMPLOYEE, roles.ADMIN)),
        "hr": make_member("hr@example.com", held=(roles.EMPLOYEE, roles.HR)),
        "boss": make_member("boss@example.com", held=(roles.EMPLOYEE, roles.BOSS)),
    }
    su = make_member("su@example.com", held=(roles.EMPLOYEE,))
    User.objects.filter(pk=su.pk).update(is_superuser=True)
    users["superuser"] = User.objects.get(pk=su.pk)
    # Insurance role held, but the login is deactivated / the employee is inactive.
    users["inactive login"] = make_member("inact.login@example.com", user_active=False)
    users["inactive employee"] = make_member("inact.emp@example.com", employee_active=False)
    users["no employee"] = make_member("no.emp@example.com", with_employee=False)
    return users


def test_every_scope_selector_is_empty_without_exact_insurance_access(
    make_member, world, ins_manager
):
    # permitted: the manager sees the records of the world
    assert scope.clients(ins_manager).count() == 1
    assert scope.cases(ins_manager).count() == 1
    for label, user in _no_access_users(make_member).items():
        assert scope.acting_employee(user) is None, label
        for name in USER_ONLY_SELECTORS:
            assert not getattr(scope, name)(user).exists(), f"{name} for {label}"
        assert not scope.can_see_client(user, world["client"]["id"]), label
        assert not scope.can_see_policy(user, world["policy"]["id"]), label
        assert not scope.can_see_case(user, world["case"].pk), label
        assert not scope.can_see_prospect(user, 1), label
        assert not selectors.responsible_candidates(user).exists(), label
        assert not selectors.prospects(user).exists(), label


def test_acting_employee_is_the_users_own_active_employee(ins_manager, ins_user):
    assert scope.acting_employee(ins_manager) == ins_manager.employee
    assert scope.acting_employee(ins_user) == ins_user.employee
    assert scope.acting_employee(ins_user) != scope.acting_employee(ins_manager)


# --- assigned-only visibility of the renewal case chain ---------------------------------------


def test_renewal_case_records_are_visible_only_to_the_assigned_employee(
    world, ins_manager, ins_user
):
    case = world["case"]
    assert scope.can_see_case(ins_manager, case.pk)
    assert not scope.can_see_case(ins_user, case.pk)  # another Insurance user: same as missing
    assert not scope.can_see_case(ins_manager, case.pk + 9999)

    events = RenewalCaseEvent.objects.filter(case=case)
    assert events.exists()
    assert set(scope.case_events(ins_manager).values_list("pk", flat=True)) == set(
        events.values_list("pk", flat=True)
    )
    assert not scope.case_events(ins_user).exists()

    term = case.term
    assert set(scope.case_reminders(ins_manager).values_list("pk", flat=True)) == set(
        RenewalReminder.objects.filter(term=term).values_list("pk", flat=True)
    )
    assert not scope.case_reminders(ins_user).exists()


def test_policy_and_client_history_and_calls_follow_ownership(world, ins_manager, ins_user):
    assert InsurancePolicyEvent.objects.exists()
    assert scope.policy_events(ins_manager).count() == InsurancePolicyEvent.objects.count()
    assert not scope.policy_events(ins_user).exists()
    assert scope.client_events(ins_manager).count() == InsuranceClientEvent.objects.count()
    assert not scope.client_events(ins_user).exists()
    assert scope.calls(ins_manager).count() == InsuranceClientCall.objects.count() == 1
    assert not scope.calls(ins_user).exists()


def test_can_see_employee_case_checks_assignee_policy_owner_or_client_owner(
    world, ins_manager, ins_user
):
    case = world["case"]
    mine = ins_manager.employee
    # The manager owns the client, the policy and the case.
    assert scope.can_see_employee_case(mine, case)
    # A colleague who owns none of them cannot be handed the case.
    assert not scope.can_see_employee_case(ins_user.employee, case)
    # Owning the policy alone is enough ...
    case.policy.responsible_employee = ins_user.employee
    assert scope.can_see_employee_case(ins_user.employee, case)
    # ... and so is owning only the client.
    case.policy.responsible_employee = mine
    case.assigned_to = mine
    case.policy.client.responsible_employee = ins_user.employee
    assert scope.can_see_employee_case(ins_user.employee, case)
    # An inactive-agnostic stranger (unsaved employee ids) never matches.
    stranger = EmployeeFactory()
    assert not scope.can_see_employee_case(stranger, case)


# --- manager queue lookups ---------------------------------------------------------------------


def test_unassigned_queue_and_assignment_lookups_are_manager_only(
    make_mgr_client, manager_client, ins_manager, ins_user
):
    mine = make_mgr_client(name="Owned Client", mobile="90000 11111")
    orphan = make_mgr_client(name="Orphan Client", mobile="90000 22222")
    from apps.insurance.models import InsuranceClient

    InsuranceClient.objects.filter(pk=orphan["id"]).update(responsible_employee=None)

    assert list(scope.unassigned_clients(ins_manager).values_list("pk", flat=True)) == [
        orphan["id"]
    ]
    assert set(scope.clients_for_assignment(ins_manager).values_list("pk", flat=True)) == {
        mine["id"],
        orphan["id"],
    }
    # ordinary scope of the manager never includes the queue (no team-wide visibility)
    assert set(scope.clients(ins_manager).values_list("pk", flat=True)) == {mine["id"]}
    # an ordinary Insurance user gets nothing from either manager lookup
    assert not scope.unassigned_clients(ins_user).exists()
    assert not scope.clients_for_assignment(ins_user).exists()


def test_responsible_candidates_manager_lists_active_ins_department_others_only_self(
    ins_manager, ins_user, make_member, ops_department
):
    make_member("ins.gone@example.com", employee_active=False)
    ops = make_member("ops.guy@example.com", held=(roles.EMPLOYEE,), department=ops_department)
    manager_view = set(selectors.responsible_candidates(ins_manager))
    assert ins_manager.employee in manager_view and ins_user.employee in manager_view
    assert ops.employee not in manager_view
    assert all(e.is_active and e.department.code == "INS" for e in manager_view)
    assert list(selectors.responsible_candidates(ins_user)) == [ins_user.employee]
    assert Employee.objects.filter(department__code="INS", is_active=False).exists()
    assert Prospect.objects.count() == 0
