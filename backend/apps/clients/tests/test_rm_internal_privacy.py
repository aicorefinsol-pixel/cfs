"""RM Add Client and RM-internal confidentiality. Anyone with Digital Marketing access (role,
group, direct grant, Admin who also holds it, superuser) may not see an RM-internal client or
use RM Add Client; ordinary RMs keep it."""

import uuid

import pytest
from django.db import connection

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.clients import confidentiality
from apps.clients.models import Client, ClientIntake
from apps.crm.tests.intake_support import (
    RESTRICTION_KINDS,
    department_member,
    fresh,
    restrict,
)

pytestmark = pytest.mark.django_db

ADD = "/api/v1/clients/intake/"
CLIENTS = "/api/v1/clients/"


def body(**overrides):
    data = {
        "name": "Internal Person",
        "mobile": "+91 91234 56780",
        "acquisition_source": "SELF_GENERATED",
        "idempotency_key": str(uuid.uuid4()),
    }
    data.update(overrides)
    return data


@pytest.fixture
def internal_client(rm_emp, client_for):
    response = client_for(rm_emp.user).post(ADD, body(), format="json")
    assert response.status_code == 201, response.content
    return Client.objects.get(pk=response.json()["id"])


def test_an_ordinary_rm_adds_a_client_and_the_database_proof_holds(rm_emp, client_for):
    response = client_for(rm_emp.user).post(ADD, body(), format="json")
    assert response.status_code == 201, response.content
    # run the deferred commit-time checks of clients 0009 inside the test transaction
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    client = Client.objects.get(pk=response.json()["id"])
    assert client.assigned_rm_id == rm_emp.pk
    assert ClientIntake.objects.get().client_id == client.pk


def test_an_exact_retry_returns_the_same_client(rm_emp, client_for):
    api, data = client_for(rm_emp.user), body()
    first, second = api.post(ADD, data, format="json"), api.post(ADD, data, format="json")
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json()["id"] == second.json()["id"] and ClientIntake.objects.count() == 1


@pytest.mark.parametrize("how", [*RESTRICTION_KINDS, "superuser"])
def test_an_rm_with_any_dm_access_cannot_add_a_client(how, rm_emp, client_for):
    user = restrict(rm_emp.user, how)
    response = client_for(user).post(ADD, body(), format="json")
    assert response.status_code == 403, response.content
    assert ClientIntake.objects.count() == 0


@pytest.mark.parametrize("how", [*RESTRICTION_KINDS, "superuser"])
def test_every_kind_of_dm_access_hides_the_internal_client(how, internal_client, make_user):
    admin = make_user(roles.ADMIN, email="admin.dm@example.com")
    assert not confidentiality.hidden_from(fresh(admin), internal_client.pk)
    restricted = restrict(admin, how)
    assert confidentiality.is_restricted_viewer(restricted)
    assert confidentiality.hidden_from(restricted, internal_client.pk)
    visible = confidentiality.hide(Client.objects.all(), restricted, "pk")
    assert internal_client.pk not in visible.values_list("pk", flat=True)


def test_a_restricted_admin_gets_not_found_and_no_list_row(internal_client, admin_user, client_for):
    assert client_for(admin_user).get(f"{CLIENTS}{internal_client.pk}/").status_code == 200
    api = client_for(restrict(admin_user, "direct"))
    assert api.get(f"{CLIENTS}{internal_client.pk}/").status_code == 404
    listed = api.get(CLIENTS).json()["results"]
    assert internal_client.pk not in [row["id"] for row in listed]


def test_a_restricted_rm_gets_one_generic_answer_for_summaries(rm_emp, client_for):
    api = client_for(restrict(rm_emp.user, "direct"))
    response = api.get("/api/v1/crm/dashboard/me/", {"year": 2026, "month": 11})
    assert response.status_code == 403
    assert response.json()["code"] == "summary_unavailable"


def test_restricted_audit_readers_see_no_internal_or_insurance_work_rows(internal_client):
    AuditLog.objects.create(action="x", entity_type="insurance_work_item", entity_id="1")
    visible = AuditLog.objects.exclude(confidentiality.audit_q())
    assert not visible.filter(entity_type="client", entity_id=str(internal_client.pk)).exists()
    assert not visible.filter(entity_type="insurance_work_item").exists()


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/insurance/work/",
        "/api/v1/insurance/work/summary/",
        "/api/v1/insurance/work/access-requests/",
    ],
)
def test_insurance_work_refuses_a_restricted_verifier_before_reading(path, make_user, client_for):
    user = department_member(
        make_user, "INS", "dm.insurance@example.com", roles.EMPLOYEE, roles.INSURANCE
    )
    api = client_for(restrict(user, "direct"))
    response = api.get(path)
    assert response.status_code == 403
    assert response.json()["code"] == "operation_unavailable"
