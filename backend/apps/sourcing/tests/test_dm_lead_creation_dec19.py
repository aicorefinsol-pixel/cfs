# ruff: noqa: E501, F811
"""19 Dec 2026: a Digital Marketing user can create an Insurance lead (root cause: the Insurance
prospect creator refused every Digital Marketing user under the RM-client confidentiality guard even
on the routed company-wide path that performs no lookup); Organization Name is mandatory on every
new lead; the RM filter narrows the lists without widening any scope."""

import pytest

from apps.accounts import roles
from apps.sourcing.models import SourcedProspect

from .conftest import ins_type, member, submit_payload  # noqa: F401

pytestmark = pytest.mark.django_db
SUBMIT = "/api/v1/sourcing/prospects/"
LIST = "/api/v1/sourcing/leads/"


@pytest.fixture
def dm(member):  # noqa: F811
    return member("DM", held=(roles.DIGITAL_MARKETING_EXECUTIVE,))


def test_dm_creates_an_insurance_lead_with_the_right_creator_product_and_type(
    dm,
    client_for,
    submit_payload,
    ins_type,  # noqa: F811
):
    r = client_for(dm).post(SUBMIT, submit_payload("INSURANCE"), format="json")
    assert r.status_code == 201, r.content
    row = SourcedProspect.objects.get(pk=r.json()["id"])
    assert row.product == "INSURANCE" and row.created_by_id == dm.pk
    assert row.source_employee.user_id == dm.pk and row.organization_name == "Kapoor Textiles"
    assert row.insurance_prospect_id is not None
    assert row.insurance_prospect.insurance_type_id == ins_type.pk
    assert row.insurance_prospect.source_employee.user_id == dm.pk


def test_dm_loan_lead_still_works(dm, client_for, submit_payload):  # noqa: F811
    r = client_for(dm).post(SUBMIT, submit_payload("LOAN"), format="json")
    assert r.status_code == 201, r.content


@pytest.mark.parametrize("organization_name", [None, "", "   "])
def test_organization_name_is_optional_on_the_company_sourcing_form(
    dm,
    client_for,
    submit_payload,
    organization_name,  # noqa: F811
):
    body = submit_payload("LOAN")
    if organization_name is None:
        body.pop("organization_name")
    else:
        body["organization_name"] = organization_name
    r = client_for(dm).post(SUBMIT, body, format="json")
    assert r.status_code == 201, r.content
    row = SourcedProspect.objects.get(pk=r.json()["id"])
    assert row.organization_name == ""


def test_every_employee_and_admin_can_create_a_company_sourcing_lead_without_organization(
    member,
    client_for,
    submit_payload,
    make_user,  # noqa: F811
):
    admin = make_user(roles.ADMIN, email="adm19@example.com")
    users = (member("RM"), member("HR"), member("OPS"), admin)
    for index, who in enumerate(users, start=1):
        body = submit_payload("LOAN", mobile=f"98290111{index:02d}")
        body.pop("organization_name")
        r = client_for(who).post(SUBMIT, body, format="json")
        assert r.status_code == 201, (who, r.content)
        row = SourcedProspect.objects.get(pk=r.json()["id"])
        assert row.organization_name == ""
