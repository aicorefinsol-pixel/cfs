"""L1: RM Add Client needs the Relationship Manager role AND clients.add_own_client."""

import uuid

import pytest
from django.contrib.auth.models import Group, Permission

from apps.accounts import roles
from apps.clients import intake
from apps.clients.models import Client
from apps.crm.tests.conftest import (  # shared CRM fixtures
    rm_emp,
)
from apps.crm.tests.intake_support import fresh
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

__all__ = [
    "rm_emp",
]

pytestmark = pytest.mark.django_db
ADD = "/api/v1/clients/intake/"


def _body():
    return {
        "name": "Role Check",
        "mobile": "+91 91234 00001",
        "acquisition_source": "SELF_GENERATED",
        "idempotency_key": str(uuid.uuid4()),
    }


def _permission(code):
    app_label, codename = code.split(".")
    return Permission.objects.get(content_type__app_label=app_label, codename=codename)


def test_the_permissions_without_the_role_are_refused(make_user, client_for):
    user = make_user(roles.EMPLOYEE, email="not.rm@example.com")
    EmployeeFactory(user=user, email=user.email, department=Department.objects.get(code="RM"))
    for code in ("clients.add_own_client", "clients.work_own_clients", "leads.work_own_leads"):
        user.user_permissions.add(_permission(code))
    user = fresh(user)
    assert not intake.can_add_client(user)
    assert client_for(user).post(ADD, _body(), format="json").status_code == 403
    assert not Client.objects.exists()


def test_the_role_without_the_permission_is_refused(rm_emp, client_for):
    Group.objects.get(name=roles.RELATIONSHIP_MANAGER).permissions.remove(
        _permission("clients.add_own_client")
    )
    user = fresh(rm_emp.user)
    assert not intake.can_add_client(user)
    assert client_for(user).post(ADD, _body(), format="json").status_code == 403
    assert not Client.objects.exists()


def test_the_role_with_the_permission_may_add(rm_emp):
    assert intake.can_add_client(fresh(rm_emp.user))
