# ruff: noqa: F811  (pytest fixtures are imported from cov_b_support and then requested by name)
"""Query-string filters of the Insurance client, policy, insurer and unassigned-client lists:
valid filters narrow the answer inside the caller's own scope, malformed ones answer 400."""

import pytest

from apps.insurance.models import InsuranceClient, InsurancePolicy

from .cov_b_support import (  # noqa: F401  (fixtures)
    POLICIES,
    company,
    converted_prospect,
    frozen_today,
    ins_user,
    make_client,
    make_policy,
    plain_client,
    plain_user,
    share_via_policy,
)

pytestmark = pytest.mark.django_db

CLIENTS = "/api/v1/insurance/clients/"
COMPANIES = "/api/v1/insurance/companies/"
UNASSIGNED = "/api/v1/insurance/unassigned-clients/"


def _ids(response):
    assert response.status_code == 200, response.content
    return {row["id"] for row in response.json()["results"]}


# --- insurers ---------------------------------------------------------------------------------


def test_the_insurer_list_filters_on_active_and_rejects_other_words(ins_client, company):
    assert ins_client.get(COMPANIES, {"active": "true"}).status_code == 200
    inactive = ins_client.get(COMPANIES, {"active": "false"})
    assert inactive.status_code == 200 and inactive.json() == []
    refused = ins_client.get(COMPANIES, {"active": "maybe"})
    assert refused.status_code == 400
    assert refused.json()["fields"]["active"] == ["Use true or false."]


# --- clients ----------------------------------------------------------------------------------


def test_the_client_list_filters_on_active_responsible_and_business_rm(
    ins_client, make_client, ins_user
):
    kept = make_client(name="Active Anita", mobile="9810000001")
    parked = make_client(name="Parked Pawan", mobile="9810000002")
    InsuranceClient.objects.filter(pk=parked["id"]).update(is_active=False)
    assert _ids(ins_client.get(CLIENTS, {"active": "true"})) == {kept["id"]}
    assert _ids(ins_client.get(CLIENTS, {"active": "false"})) == {parked["id"]}
    mine = ins_client.get(CLIENTS, {"responsible": ins_user.employee.pk})
    assert _ids(mine) == {kept["id"], parked["id"]}
    assert _ids(ins_client.get(CLIENTS, {"responsible": "9999999"})) == set()
    assert _ids(ins_client.get(CLIENTS, {"responsible": "none"})) == set()
    assert _ids(ins_client.get(CLIENTS, {"business_rm": "9999999"})) == set()
    # A mobile number of four or more digits finds the client as well as the name does.
    assert _ids(ins_client.get(CLIENTS, {"q": "0001"})) == {kept["id"]}
    assert _ids(ins_client.get(CLIENTS, {"q": "parked"})) == {parked["id"]}


@pytest.mark.parametrize(
    ("param", "value", "message"),
    [
        ("active", "yes", "Use true or false."),
        ("responsible", "abc", "Must be a whole number."),
        ("business_rm", "-1", "Must be a whole number."),
    ],
)
def test_malformed_client_filters_answer_400(ins_client, make_client, param, value, message):
    make_client()
    response = ins_client.get(CLIENTS, {param: value})
    assert response.status_code == 400
    assert response.json()["fields"][param] == [message]


def test_a_user_sees_only_clients_in_their_own_scope_even_with_a_filter(
    ins_client, plain_client, make_client
):
    mine = make_client(name="Manager Owned", mobile="9820000001")
    assert _ids(ins_client.get(CLIENTS, {"active": "true"})) == {mine["id"]}
    assert _ids(plain_client.get(CLIENTS, {"active": "true"})) == set()
    assert _ids(plain_client.get(CLIENTS, {"q": "Manager"})) == set()


# --- policies ---------------------------------------------------------------------------------


@pytest.fixture
def two_policies(ins_client, make_client, make_policy, ins_user, frozen_today):
    client = make_client()
    first = make_policy(client, policy_number="LF/1", expiry_date="2026-11-30")
    second = make_policy(
        client, policy_number="LF/2", expiry_date="2027-03-31", start_date="2026-04-01"
    )
    InsurancePolicy.objects.filter(pk=second["id"]).update(responsible_employee=None)
    return first, second


def test_the_policy_list_filters_on_status_responsible_and_renewal(
    ins_client, two_policies, ins_user
):
    first, second = two_policies
    listing = ins_client.get(POLICIES)
    assert _ids(listing) == {first["id"], second["id"]}
    assert _ids(ins_client.get(POLICIES, {"status": "ACTIVE"})) == {first["id"], second["id"]}
    assert _ids(ins_client.get(POLICIES, {"status": "CANCELLED"})) == set()
    assert _ids(ins_client.get(POLICIES, {"responsible": "none"})) == {second["id"]}
    mine = ins_client.get(POLICIES, {"responsible": ins_user.employee.pk})
    assert _ids(mine) == {first["id"]}
    assert _ids(ins_client.get(POLICIES, {"renewal": "pending"})) <= {
        first["id"],
        second["id"],
    }
    assert _ids(ins_client.get(POLICIES, {"renewal": "declined"})) == set()
    assert _ids(ins_client.get(POLICIES, {"renewal": "renewed", "month": "2026-11"})) == set()


@pytest.mark.parametrize(
    ("param", "value", "message"),
    [
        ("status", "DORMANT", "Not a valid status."),
        ("renewal", "soon", "Use pending, declined or renewed."),
        ("responsible", "x1", "Must be a whole number."),
        ("client", "1.5", "Must be a whole number."),
    ],
)
def test_malformed_policy_filters_answer_400(ins_client, two_policies, param, value, message):
    response = ins_client.get(POLICIES, {param: value})
    assert response.status_code == 400
    assert response.json()["fields"][param] == [message]


def test_policy_filters_never_reach_a_policy_outside_the_callers_scope(plain_client, two_policies):
    first, second = two_policies
    assert _ids(plain_client.get(POLICIES, {"status": "ACTIVE"})) == set()
    assert _ids(plain_client.get(POLICIES, {"responsible": "none"})) == set()
    assert plain_client.get(f"{POLICIES}{first['id']}/").status_code == 404


# --- the manager's unassigned-client queue -----------------------------------------------------


def test_the_unassigned_queue_is_manager_only_and_searchable_by_name_or_mobile(
    ins_client, plain_client, make_client
):
    anil = make_client(name="Anil Unowned", mobile="9830000111")
    bela = make_client(name="Bela Unowned", mobile="9830000222")
    owned = make_client(name="Owned Olga", mobile="9830000333")
    InsuranceClient.objects.filter(pk__in=[anil["id"], bela["id"]]).update(
        responsible_employee=None
    )
    assert _ids(ins_client.get(UNASSIGNED)) == {anil["id"], bela["id"]}
    assert _ids(ins_client.get(UNASSIGNED, {"q": "anil"})) == {anil["id"]}
    assert _ids(ins_client.get(UNASSIGNED, {"q": "0222"})) == {bela["id"]}
    assert _ids(ins_client.get(UNASSIGNED, {"q": "olga"})) == set()
    assert owned["id"] not in _ids(ins_client.get(UNASSIGNED))
    refused = plain_client.get(UNASSIGNED)
    assert refused.status_code == 403
    assert plain_client.get(UNASSIGNED, {"q": "anil"}).status_code == 403


def test_a_policy_search_without_ascii_letters_or_digits_matches_on_names_only(
    ins_client, make_client, make_policy, frozen_today
):
    hindi = make_client(name="शर्मा परिवार", mobile="9840000001")
    latin = make_client(name="Plain Pooja", mobile="9840000002")
    on_hindi = make_policy(hindi, policy_number="HI/1")
    on_latin = make_policy(latin, policy_number="LA/1")
    assert _ids(ins_client.get(POLICIES, {"q": "शर्मा"})) == {on_hindi["id"]}
    # Only punctuation: no usable policy-number key, nothing matches by name either.
    assert _ids(ins_client.get(POLICIES, {"q": "---"})) == set()
    assert _ids(ins_client.get(POLICIES, {"q": "la/1"})) == {on_latin["id"]}
