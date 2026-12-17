import pytest

from apps.accounts import roles
from apps.crm.tests.conftest import (  # shared CRM fixtures
    CANARY,
    assign,
    assigned_lead,
    convert,
    dm,
    make_lead,
    mis,
    payload,
    rm2_emp,
    rm_emp,
)
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.verification.tests.support import complete_kyc

__all__ = [
    "CANARY",
    "assign",
    "assigned_lead",
    "convert",
    "dm",
    "make_lead",
    "mis",
    "payload",
    "rm2_emp",
    "rm_emp",
]


@pytest.fixture
def make_handler(make_user):
    """An eligible Operations handler (active login, active OPS employee, not an originator)."""

    def _make(email, code="OPS"):
        user = make_user(roles.EMPLOYEE, email=email)
        EmployeeFactory(user=user, email=user.email, department=Department.objects.get(code=code))
        return user

    return _make


@pytest.fixture
def ops_a(make_handler):
    return make_handler("ops-a@example.com")


@pytest.fixture
def ops_b(make_handler):
    return make_handler("ops-b@example.com")


@pytest.fixture
def client_obj(assigned_lead, convert):
    """The converted client (assigned to rm_emp), as in the shared CRM fixture, but converted at a
    fixed instant BEFORE the 20 Nov 2026 base these tests use for their steps (pu_helpers.at). A
    client onboarded "today" would make a review dated at that base "before the client was
    onboarded", so the suite would depend on the day it runs (onboarded_at is immutable)."""
    from datetime import UTC, datetime

    import time_machine

    from apps.clients.models import Client

    with time_machine.travel(datetime(2026, 11, 1, 4, 30, tzinfo=UTC), tick=True):
        assert convert(assigned_lead()).status_code == 201
    return Client.objects.get()


@pytest.fixture
def kyc_client(client_obj):
    """The converted client (assigned to rm_emp) with KYC COMPLETED."""
    return complete_kyc(client_obj)


@pytest.fixture
def ops_c(make_handler):
    return make_handler("ops-c@example.com")


@pytest.fixture
def open_recording(settings):
    """Executions are normally refused before 2026-11-06 (go-live); the tests open the window."""
    from datetime import date

    settings.OUTFLOW_RECORDING_START = date(2020, 1, 1)
