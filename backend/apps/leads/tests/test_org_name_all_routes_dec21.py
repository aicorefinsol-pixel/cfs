"""21 Dec 2026: Organization Name is enforced on every route that creates a lead - the API, the
service itself (create_lead), CSV/XLSX preview and commit, and the HR IAP rotation. Nothing
historical is edited and no organization name is ever invented."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.accounts import roles
from apps.core.errors import FieldValidationError
from apps.leads import services
from apps.leads.models import Lead

pytestmark = pytest.mark.django_db
PREVIEW = "/api/v1/leads/import/preview/"
COMMIT = "/api/v1/leads/import/commit/"


@pytest.fixture
def dm(make_user):
    return make_user(roles.DIGITAL_MARKETING_EXECUTIVE, email="dm.org21@example.com")


def _csv(text):
    return SimpleUploadedFile("leads.csv", text.encode(), content_type="text/csv")


@pytest.mark.parametrize("value", [None, "", "   "])
def test_service_create_lead_refuses_a_missing_organization(dm, value):
    data = {"name": "Asha", "phone": "9829011101", "source": "META_ADS"}
    if value is not None:
        data["organization_name"] = value
    with pytest.raises(FieldValidationError) as exc:
        services.create_lead(actor=dm, data=data)
    assert "organization_name" in exc.value.fields
    assert Lead.objects.count() == 0


def test_service_create_lead_keeps_the_given_organization(dm):
    lead = services.create_lead(
        actor=dm,
        data={
            "name": "Asha",
            "organization_name": " Verma Exports ",
            "phone": "9829011102",
            "source": "META_ADS",
        },
    )
    assert lead.organization_name == "Verma Exports"


def test_csv_row_without_an_organization_is_an_error_and_nothing_is_created(dm, client_for):
    body = (
        "Name,Organization Name,Mobile,Source\n"
        "Asha,Verma Exports,9829011103,META_ADS\n"
        "Bina,,9829011104,META_ADS\n"
    )
    c = client_for(dm)
    r = c.post(PREVIEW, {"file": _csv(body)}, format="multipart")
    assert r.status_code == 200, r.content
    rows = r.json()["rows"]
    assert [x["status"] for x in rows] == ["OK", "ERROR"]
    assert "Organization name is required." in rows[1]["errors"]
    assert Lead.objects.count() == 0
    done = c.post(COMMIT, {"file": _csv(body)}, format="multipart")
    assert done.status_code == 201, done.content
    assert [x["row"] for x in done.json()["created"]] == [2]
    assert list(Lead.objects.values_list("name", "organization_name")) == [
        ("Asha", "Verma Exports")
    ]


def test_csv_without_the_column_imports_nothing(dm, client_for):
    body = "Name,Mobile,Source\nAsha,9829011105,META_ADS\n"
    r = client_for(dm).post(COMMIT, {"file": _csv(body)}, format="multipart")
    assert r.status_code == 201, r.content
    assert r.json()["created"] == []
    assert Lead.objects.count() == 0


def test_csv_accepts_the_organisation_aliases(dm, client_for):
    body = "Name,Company,Mobile,Source\nAsha,Verma Exports,9829011106,META_ADS\n"
    r = client_for(dm).post(COMMIT, {"file": _csv(body)}, format="multipart")
    assert r.status_code == 201 and len(r.json()["created"]) == 1
    assert Lead.objects.get().organization_name == "Verma Exports"


def test_an_existing_lead_without_an_organization_is_untouched(dm):
    old = Lead.objects.create(
        name="Old", phone_raw="9829011107", phone_normalized="9829011107", created_by=dm
    )
    assert old.organization_name == ""
    old.refresh_from_db()
    assert old.organization_name == ""
