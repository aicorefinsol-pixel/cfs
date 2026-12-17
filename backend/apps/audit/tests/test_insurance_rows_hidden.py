"""Insurance audit rows are readable only by a user with EXACT Insurance access (Insurance role +
active login + active employee). Admin, HR, Boss and superusers without it never see them."""

import pytest
from django.contrib.auth.models import Group

from apps.accounts import roles
from apps.accounts.tests.factories import UserFactory
from apps.accounts.tests.legacy_boss import grant_legacy_boss_permissions
from apps.audit import selectors
from apps.audit.models import AuditLog
from apps.audit.services import record
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

AUDIT = "/api/v1/audit-log/"
pytestmark = pytest.mark.django_db


def _user(email, *held, employee=True, department="INS", employee_active=True):
    user = UserFactory(email=email)
    if roles.BOSS in held:
        grant_legacy_boss_permissions()  # a LEGACY Boss account (the role is retired)
    user.groups.set(Group.objects.filter(name__in=held))
    if employee:
        EmployeeFactory(
            user=user,
            email=email,
            department=Department.objects.get(code=department),
            is_active=employee_active,
        )
    return user


@pytest.fixture
def rows(db):
    record(action="insurance.client_created", entity_type="insurance_client", entity_id=1)
    record(action="insurance.policy_updated", entity_type="insurance_policy", entity_id=2)
    # Insurance business actions recorded under another entity type are still hidden by action.
    record(action="insurance.business_received", entity_type="crm_transaction", entity_id=3)
    record(action="user.created", entity_type="user", entity_id=4)


def _actions(client):
    response = client.get(AUDIT, {"page_size": 100})
    assert response.status_code == 200, response.content
    return {row["action"] for row in response.json()["results"]}


@pytest.mark.parametrize(
    "held", [(roles.HR,), (roles.ADMIN,), (roles.ADMIN, roles.BOSS)], ids=["hr", "admin", "boss"]
)
def test_audit_readers_without_insurance_access_never_see_insurance_rows(client_for, rows, held):
    reader = _user("reader@example.com", *held, department="OPS")
    seen = _actions(client_for(reader))
    assert "user.created" in seen
    assert not [a for a in seen if a.startswith("insurance.")]


def test_a_superuser_without_the_insurance_role_does_not_see_insurance_rows(client_for, rows):
    superuser = _user("su@example.com", department="OPS")
    superuser.is_superuser = True
    superuser.save()
    seen = _actions(client_for(superuser))
    assert not [a for a in seen if a.startswith("insurance.")]


def test_an_audit_reader_who_also_holds_the_insurance_role_sees_only_own_scope_rows(
    client_for, rows
):
    """Exact Insurance access opens only rows of records in the reader's own assigned scope;
    unresolvable rows (fake ids, other entity types) stay hidden."""
    from apps.insurance import client_policy_services

    reader = _user("both@example.com", roles.ADMIN, roles.INSURANCE)
    client_policy_services.create_client(
        actor=reader, data={"name": "Own Client", "mobile": "9811100077"}
    )
    seen = _actions(client_for(reader))
    assert "insurance.client_created" in seen  # the reader's own client only
    assert "insurance.policy_updated" not in seen
    assert "insurance.business_received" not in seen


def test_the_insurance_role_alone_does_not_open_the_audit_log(client_for, rows):
    """Insurance carries no audit.view_audit_log, so the rows are not readable by that role."""
    insurance = _user("ins@example.com", roles.EMPLOYEE, roles.INSURANCE)
    assert client_for(insurance).get(AUDIT).status_code == 403


def test_an_inactive_employee_or_missing_employee_hides_insurance_rows(client_for, rows):
    for email, kwargs in (
        ("noemp@example.com", {"employee": False}),
        ("inactive@example.com", {"employee_active": False}),
    ):
        reader = _user(email, roles.ADMIN, roles.INSURANCE, **kwargs)
        seen = _actions(client_for(reader))
        assert not [a for a in seen if a.startswith("insurance.")], email


def test_the_selector_hides_insurance_from_anonymous_and_none():
    assert "insurance" in selectors.hidden_entity_prefixes(None)
    hidden = selectors.hidden_entity_prefixes(_user("sel@example.com", roles.HR, department="OPS"))
    assert "insurance" in hidden
    visible = selectors.hidden_entity_prefixes(_user("sel2@example.com", roles.HR, roles.INSURANCE))
    assert "insurance" not in visible
    assert AuditLog.objects.count() >= 0
