import pytest

from apps.accounts import roles
from apps.leads.tests.conftest import (  # noqa: F401  (shared lead fixtures)
    CANARY,
    dm,
    make_lead,
    payload,
    rm2_emp,
    rm_emp,
)


@pytest.fixture
def assign(dm, client_for):  # noqa: F811 (shared fixtures)
    def _assign(lead_id, emp):
        c = client_for(dm)
        version = c.get(f"/api/v1/leads/{lead_id}/").json()["version"]
        r = c.post(
            f"/api/v1/leads/{lead_id}/assign/", {"rm": emp.pk, "version": version}, format="json"
        )
        assert r.status_code == 200, r.content
        return r.json()

    return _assign


@pytest.fixture
def assigned_lead(make_lead, assign, rm_emp):  # noqa: F811 (shared fixtures)
    def _make(**kw):
        lead = make_lead(**kw)
        assign(lead["id"], rm_emp)
        return lead["id"]

    return _make


@pytest.fixture
def convert(client_for, rm_emp):  # noqa: F811 (shared fixtures)
    def _convert(lead_id, user=None, **body):
        c = client_for(user or rm_emp.user)
        prefill = c.get(f"/api/v1/my-leads/{lead_id}/convert-prefill/")
        version = prefill.json()["version"] if prefill.status_code == 200 else 1
        data = {"version": version, "name": "Asha Verma", "mobile": "+91 98765 43210", **body}
        return c.post(f"/api/v1/my-leads/{lead_id}/convert/", data, format="json")

    return _convert


@pytest.fixture
def mis(make_user):
    # P1 (27 Oct 2026, accounts 0016): MIS verifies only through its department, so the test MIS
    # Executive is filed under Operations (SIP, LUMPSUM, OTHER and KYC).
    from apps.org.tests.factories import EmployeeFactory

    user = make_user(roles.MIS_EXECUTIVE, email="mis@example.com")
    EmployeeFactory(user=user, email=user.email, full_name="Mira MIS")
    return user


@pytest.fixture
def boss(make_user):
    return make_user(roles.ADMIN, roles.BOSS, email="boss@example.com")


@pytest.fixture
def client_obj(assigned_lead, convert):
    from apps.clients.models import Client

    assert convert(assigned_lead()).status_code == 201
    return Client.objects.get()
