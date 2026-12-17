"""P5 (27 Oct 2026): Operations members read clients only for their KYC duty - identity, KYC
status and masked contact data. No portfolio values, reviews, remarks or lead source, and no
lookup by mobile number or e-mail. Role readers (RM, MIS, Boss, Admin) are unchanged."""

import pytest

from apps.accounts import roles
from apps.clients.models import Client
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db
CLIENTS = "/api/v1/clients/"


@pytest.fixture
def client_row(assigned_lead, convert):
    assert convert(assigned_lead(), email="asha.verma@example.com").status_code == 201
    client = Client.objects.get()
    Client.objects.filter(pk=client.pk).update(remarks="Prefers calls after 6 pm")
    return Client.objects.get()


@pytest.fixture
def ops(make_user, client_for):
    user = make_user(roles.EMPLOYEE, email="ops-kyc@example.com")
    EmployeeFactory(user=user, email=user.email, department=Department.objects.get(code="OPS"))
    return client_for(user)


def test_operations_reads_only_what_kyc_needs(ops, client_row):
    listed = ops.get(CLIENTS).json()["results"][0]
    assert listed["email"] == "a***@example.com" and listed["mobile"].startswith("X")
    assert listed["kyc_status"] == client_row.kyc_status and listed["name"] == client_row.name
    detail = ops.get(f"{CLIENTS}{client_row.pk}/").json()
    assert detail["remarks"] == "" and detail["source_lead"] is None
    assert detail["review_due_on"] is None and detail["email"] == "a***@example.com"
    assert "record_kyc" in detail["allowed_actions"]
    for path in ("portfolio/", "portfolio/changes/", "reviews/"):
        assert ops.get(f"{CLIENTS}{client_row.pk}/{path}").status_code == 403, path


def test_operations_cannot_look_clients_up_by_contact_data(ops, client_row):
    assert ops.get(CLIENTS, {"q": "98765"}).json()["results"] == []
    assert ops.get(CLIENTS, {"q": "asha.verma"}).json()["results"] == []
    assert [r["id"] for r in ops.get(CLIENTS, {"q": "Asha"}).json()["results"]] == [client_row.pk]


def test_role_readers_are_unchanged(mis, client_for, rm_emp, client_row):
    for api in (client_for(mis), client_for(rm_emp.user)):
        detail = api.get(f"{CLIENTS}{client_row.pk}/").json()
        assert detail["email"] == "asha.verma@example.com"
        assert detail["remarks"] == "Prefers calls after 6 pm"
        assert api.get(f"{CLIENTS}{client_row.pk}/portfolio/").status_code == 200
        assert [r["id"] for r in api.get(CLIENTS, {"q": "98765"}).json()["results"]] == [
            client_row.pk
        ]


def test_the_client_history_is_for_role_readers_only(ops, client_row, mis, client_for):
    """Review H3: history events carry remarks, the lead reference and portfolio amounts."""
    assert ops.get(f"{CLIENTS}{client_row.pk}/history/").status_code == 403
    assert client_for(mis).get(f"{CLIENTS}{client_row.pk}/history/").status_code == 200
