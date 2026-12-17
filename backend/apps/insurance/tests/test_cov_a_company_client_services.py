# ruff: noqa: F811, F401
"""Insurer and Insurance Client service rules: validation refusals, scope (out-of-scope = missing),
editing a client's name, activation and prospect-link input, race backstops. Service functions are
called directly where the API serializer would refuse the input before the rule is reached."""

from unittest import mock

import pytest
from django.db import IntegrityError

from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.insurance import client_policy_services as cps
from apps.insurance.errors import (
    InsuranceAccessDenied,
    InsuranceClientNotFound,
    InsuranceCompanyNotFound,
    InsurerNameInUse,
)
from apps.insurance.models import InsuranceClient, InsuranceClientEvent, InsuranceCompany

from .cov_a_support import (  # noqa: F401
    CLIENTS,
    COMPANIES,
    frozen_today,
    make_mgr_client,
    make_mgr_policy,
    mgr_company,
    outsider,
)

pytestmark = pytest.mark.django_db

# U+FDFA expands to 18 characters under NFKC: 9 of them are a 9-character name whose
# duplicate-review key is 162 characters, longer than the key column allows.
LONG_KEY_NAME = "ﷺ" * 9


def _fields(exc_info) -> dict:
    return exc_info.value.fields


# --- insurers ---------------------------------------------------------------------------------


def test_company_services_refuse_a_user_without_insurance_access(outsider, ins_manager):
    with pytest.raises(InsuranceAccessDenied):
        cps.create_company(actor=outsider, data={"name": "Bajaj"})
    assert not InsuranceCompany.objects.exists()
    created = cps.create_company(actor=ins_manager, data={"name": "Bajaj"})
    with pytest.raises(InsuranceAccessDenied):
        cps.update_company(actor=outsider, company_id=created.pk, data={"portal_name": "x"})


@pytest.mark.parametrize(
    ("data", "field", "message"),
    [
        ({"name": "A" * 161}, "name", "At most 160 characters."),
        (
            {"name": "Bajaj", "portal_url": "https://x.example.com/" + "a" * 500},
            "portal_url",
            "At most 500 characters.",
        ),
        ({"name": LONG_KEY_NAME}, "name", "Enter a valid insurer name."),
    ],
)
def test_company_input_limits_are_enforced(ins_manager, data, field, message):
    with pytest.raises(FieldValidationError) as exc:
        cps.create_company(actor=ins_manager, data=data)
    assert _fields(exc) == {field: [message]}
    assert not InsuranceCompany.objects.exists()


def test_losing_the_insurer_name_race_answers_a_conflict_and_saves_nothing(ins_manager):
    with mock.patch.object(InsuranceCompany, "save", side_effect=IntegrityError("dup")):
        with pytest.raises(InsurerNameInUse) as exc:
            cps.create_company(actor=ins_manager, data={"name": "Racey Insurer"})
    assert exc.value.fields == {"name": ["An insurer with this name already exists."]}
    assert not InsuranceCompany.objects.exists()


def test_update_missing_insurer_is_404_and_portal_url_is_validated(manager_client, ins_manager):
    assert (
        manager_client.patch(f"{COMPANIES}999999/", {"name": "X"}, format="json").status_code == 404
    )
    with pytest.raises(InsuranceCompanyNotFound):
        cps.update_company(actor=ins_manager, company_id=999999, data={"name": "X"})

    company = cps.create_company(actor=ins_manager, data={"name": "Care Health"})
    changed = manager_client.patch(
        f"{COMPANIES}{company.pk}/", {"portal_url": "https://care.example.com/login"}, format="json"
    )
    assert changed.status_code == 200, changed.content
    company.refresh_from_db()
    assert company.portal_url == "https://care.example.com/login"
    assert AuditLog.objects.filter(
        action="insurance.company_updated", entity_id=str(company.pk)
    ).exists()

    for bad in ("http://care.example.com", "https://user:pw@care.example.com", "care.example.com"):
        response = manager_client.patch(
            f"{COMPANIES}{company.pk}/", {"portal_url": bad}, format="json"
        )
        assert response.status_code == 400, bad
        assert "portal_url" in response.json()["fields"]
    company.refresh_from_db()
    assert company.portal_url == "https://care.example.com/login"


# --- clients ----------------------------------------------------------------------------------


def _data(**overrides):
    body = {"name": "Meena Kapoor", "mobile": "99000 11122"}
    body.update(overrides)
    return body


def test_client_name_whose_key_is_too_long_is_refused(ins_manager):
    with pytest.raises(FieldValidationError) as exc:
        cps.create_client(actor=ins_manager, data=_data(name=LONG_KEY_NAME))
    assert _fields(exc) == {"name": ["Enter a valid client name."]}
    assert not InsuranceClient.objects.exists()


def test_linking_a_prospect_needs_a_numeric_prospect_id(ins_manager):
    for bad in ("abc", [1], {"id": 1}):
        with pytest.raises(FieldValidationError) as exc:
            cps.create_client(actor=ins_manager, data=_data(source_prospect=bad))
        assert _fields(exc) == {"source_prospect": ["Choose a prospect."]}
    assert not InsuranceClient.objects.exists()


def test_editing_a_clients_name_updates_key_history_and_audit(
    manager_client, make_mgr_client, ins_manager
):
    client = make_mgr_client(name="Old  Name", mobile="90000 33333")
    response = manager_client.patch(
        f"{CLIENTS}{client['id']}/",
        {"version": client["version"], "name": "New Name"},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert response.json()["name"] == "New Name" and response.json()["version"] == 2
    row = InsuranceClient.objects.get(pk=client["id"])
    assert row.name_key == "new name"
    event = InsuranceClientEvent.objects.filter(client=row, event_type="UPDATED").get()
    assert event.changes["fields"]["name"]["new"] == "New Name"
    assert event.actor == ins_manager
    assert AuditLog.objects.filter(
        action="insurance.client_updated", entity_id=str(row.pk)
    ).exists()
    # a name that normalises to a too-long key is refused and nothing changes
    refused = manager_client.patch(
        f"{CLIENTS}{client['id']}/", {"version": 2, "name": LONG_KEY_NAME}, format="json"
    )
    assert refused.status_code == 400
    assert refused.json()["fields"]["name"] == ["Enter a valid client name."]
    assert InsuranceClient.objects.get(pk=client["id"]).version == 2


def test_update_client_rejects_fields_that_change_elsewhere(ins_manager, make_mgr_client):
    client = make_mgr_client()
    for field in ("is_active", "source_prospect"):
        with pytest.raises(FieldValidationError) as exc:
            cps.update_client(
                actor=ins_manager,
                client_id=client["id"],
                version=client["version"],
                data={field: True},
            )
        assert _fields(exc) == {field: ["This field cannot be changed here."]}


def test_set_client_active_requires_a_real_boolean(ins_manager, make_mgr_client):
    client = make_mgr_client()
    for bad in ("false", 0, None):
        with pytest.raises(FieldValidationError) as exc:
            cps.set_client_active(
                actor=ins_manager, client_id=client["id"], version=client["version"], active=bad
            )
        assert _fields(exc) == {"active": ["Must be true or false."]}
    assert InsuranceClient.objects.get(pk=client["id"]).is_active is True
    done = cps.set_client_active(
        actor=ins_manager, client_id=client["id"], version=client["version"], active=False
    )
    assert done.is_active is False


def test_client_lookup_for_update_treats_other_users_clients_like_missing_ones(
    ins_manager, ins_user, make_mgr_client
):
    client = make_mgr_client()
    # the owner reaches it; another Insurance user and a missing id get the same refusal
    assert cps.set_client_active(
        actor=ins_manager, client_id=client["id"], version=client["version"], active=False
    )
    with pytest.raises(InsuranceClientNotFound) as other:
        cps.update_client(
            actor=ins_user, client_id=client["id"], version=2, data={"remarks": "mine now"}
        )
    with pytest.raises(InsuranceClientNotFound) as missing:
        cps.update_client(actor=ins_user, client_id=999999, version=1, data={"remarks": "x"})
    assert str(other.value) == str(missing.value)
    assert InsuranceClient.objects.get(pk=client["id"]).remarks == ""
