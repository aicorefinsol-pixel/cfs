"""Insurer master (2 Nov 2026): create, edit, deactivate/reactivate, normalised unique name,
HTTPS-only portal URL, no credentials, audit coverage (D-D) visible only with Insurance access."""

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.insurance.models import InsuranceCompany

from .support import AUDIT, COMPANIES

pytestmark = pytest.mark.django_db


def test_create_edit_and_deactivate_an_insurer(ins_client):
    created = ins_client.post(
        COMPANIES,
        {"name": "  ICICI   Lombard ", "portal_url": "https://ipartner.example.com"},
        format="json",
    )
    assert created.status_code == 201, created.content
    company_id = created.json()["id"]
    assert created.json()["name"] == "ICICI   Lombard"
    url = f"{COMPANIES}{company_id}/"
    edited = ins_client.patch(url, {"portal_name": "iPartner"}, format="json")
    assert edited.status_code == 200 and edited.json()["portal_name"] == "iPartner"
    off = ins_client.patch(url, {"is_active": False}, format="json")
    assert off.status_code == 200 and off.json()["is_active"] is False
    assert ins_client.get(COMPANIES, {"active": "true"}).json() == []
    on = ins_client.patch(url, {"is_active": True}, format="json")
    assert on.json()["is_active"] is True
    assert ins_client.patch(url, {"is_active": True}, format="json").status_code == 400  # no-op
    actions = list(
        AuditLog.objects.filter(entity_type="insurance_company")
        .order_by("id")
        .values_list("action", flat=True)
    )
    assert actions == [
        "insurance.company_created",
        "insurance.company_updated",
        "insurance.company_deactivated",
        "insurance.company_reactivated",
    ]
    updated = AuditLog.objects.get(action="insurance.company_updated")
    assert updated.old_value == {"portal_name": ""}
    assert updated.new_value == {"portal_name": "iPartner"}


def test_there_is_no_delete(ins_client):
    company_id = ins_client.post(COMPANIES, {"name": "Niva Bupa"}, format="json").json()["id"]
    assert ins_client.delete(f"{COMPANIES}{company_id}/").status_code == 405
    assert InsuranceCompany.objects.filter(pk=company_id).exists()


@pytest.mark.parametrize("name", ["star health", "STAR  HEALTH", " Star Health "])
def test_the_insurer_name_is_unique_after_normalisation(ins_client, name):
    assert ins_client.post(COMPANIES, {"name": "Star Health"}, format="json").status_code == 201
    duplicate = ins_client.post(COMPANIES, {"name": name}, format="json")
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "insurer_name_in_use"
    other = ins_client.post(COMPANIES, {"name": "Care Health"}, format="json").json()
    renamed = ins_client.patch(f"{COMPANIES}{other['id']}/", {"name": name}, format="json")
    assert renamed.status_code == 409


@pytest.mark.parametrize(
    "url",
    [
        "http://portal.example.com",
        "ftp://portal.example.com",
        "portal.example.com",
        "https://",
        "https://user:secret@portal.example.com",
        "https://portal.example.com:99999",
    ],
)
def test_the_portal_url_must_be_plain_https(ins_client, url):
    response = ins_client.post(COMPANIES, {"name": "Bad URL Co", "portal_url": url}, format="json")
    assert response.status_code == 400 and "portal_url" in response.json()["fields"]
    assert not InsuranceCompany.objects.filter(name="Bad URL Co").exists()


@pytest.mark.parametrize("field", ["portal_username", "portal_password", "password"])
def test_no_credential_field_is_accepted(ins_client, field):
    response = ins_client.post(COMPANIES, {"name": "Creds Co", field: "secret"}, format="json")
    assert response.status_code == 400 and field in response.json()["fields"]


def test_only_insurance_access_manages_insurers(make_member, client_for):
    admin = make_member("plain.admin@example.com", held=(roles.ADMIN,))
    client = client_for(admin)
    assert client.get(COMPANIES).status_code == 403
    assert client.post(COMPANIES, {"name": "X"}, format="json").status_code == 403
    assert client.get(f"{COMPANIES}999999/").status_code == 403


def test_a_missing_insurer_is_404(ins_client):
    assert ins_client.get(f"{COMPANIES}999999/").status_code == 404
    assert ins_client.patch(f"{COMPANIES}999999/", {"name": "X"}, format="json").status_code == 404


def test_insurer_audit_rows_are_hidden_without_insurance_access(
    ins_client, make_member, client_for
):
    ins_client.post(COMPANIES, {"name": "Tata AIG"}, format="json")
    hr = make_member("hr.reader@example.com", held=(roles.HR,))
    body = client_for(hr).get(AUDIT, {"entity_type": "insurance_company"}).json()
    assert body["count"] == 0
    insider = make_member("hr.ins@example.com", held=(roles.HR, roles.INSURANCE))
    # Insurer rows are reference-data rows with no assigned record: hidden from audit readers.
    assert client_for(insider).get(AUDIT, {"entity_type": "insurance_company"}).json()["count"] == 0
