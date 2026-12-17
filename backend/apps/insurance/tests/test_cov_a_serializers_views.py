# ruff: noqa: F811, F401
"""List filters of the client / policy / unassigned-client endpoints (invalid values answer 400,
valid ones narrow within the caller's own scope) and the client / policy serializers when they
are given plain, un-annotated model instances (single-record responses)."""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from apps.insurance import client_policy_services as cps
from apps.insurance import renewal_services as rs
from apps.insurance.api.serializers import InsuranceClientSerializer, InsurancePolicySerializer
from apps.insurance.models import (
    InsuranceClient,
    InsurancePolicy,
    RenewalCase,
)
from apps.org.models import Employee

from .cov_a_support import (
    CLIENTS,
    POLICIES,
    TODAY,
    UNASSIGNED,
    at,
    frozen_today,
    make_mgr_client,
    make_mgr_policy,
    mgr_company,
    outsider,
)

pytestmark = pytest.mark.django_db


def _ids(response):
    assert response.status_code == 200, response.content
    return {row["id"] for row in response.json()["results"]}


# --- client list filters ----------------------------------------------------------------------


@pytest.fixture
def two_clients(make_mgr_client):
    active = make_mgr_client(name="Active Person", mobile="90000 11111")
    dormant = make_mgr_client(name="Dormant Person", mobile="90000 22222")
    cps.set_client_active(
        actor=InsuranceClient.objects.get(pk=dormant["id"]).created_by,
        client_id=dormant["id"],
        version=dormant["version"],
        active=False,
    )
    return active, dormant


def test_client_list_active_filter_and_invalid_values(manager_client, two_clients):
    active, dormant = two_clients
    assert _ids(manager_client.get(CLIENTS)) == {active["id"], dormant["id"]}
    assert _ids(manager_client.get(CLIENTS, {"active": "true"})) == {active["id"]}
    assert _ids(manager_client.get(CLIENTS, {"active": "FALSE"})) == {dormant["id"]}
    bad = manager_client.get(CLIENTS, {"active": "maybe"})
    assert bad.status_code == 400 and bad.json()["fields"]["active"] == ["Use true or false."]


def test_client_list_responsible_filter_stays_inside_the_callers_scope(
    manager_client, ins_manager, ins_user, two_clients
):
    active, dormant = two_clients
    mine = ins_manager.employee.pk
    assert _ids(manager_client.get(CLIENTS, {"responsible": mine})) == {
        active["id"],
        dormant["id"],
    }
    # another employee's id and "none" never reveal anything outside the assigned scope
    assert _ids(manager_client.get(CLIENTS, {"responsible": ins_user.employee.pk})) == set()
    assert _ids(manager_client.get(CLIENTS, {"responsible": "none"})) == set()
    for param, value in (("responsible", "abc"), ("business_rm", "x1"), ("responsible", "-2")):
        bad = manager_client.get(CLIENTS, {param: value})
        assert bad.status_code == 400, (param, value)
        assert bad.json()["fields"][param] == ["Must be a whole number."]


# --- policy list filters ----------------------------------------------------------------------


def test_policy_list_status_and_responsible_filters(
    manager_client, ins_manager, make_mgr_client, make_mgr_policy, frozen_today
):
    client = make_mgr_client()
    owned = make_mgr_policy(client, policy_number="OWN-1", responsible_employee=None)
    held = make_mgr_policy(
        client, policy_number="HELD-1", responsible_employee=ins_manager.employee.pk
    )
    cancelled = make_mgr_policy(client, policy_number="CAN-1")
    InsurancePolicy.objects.filter(pk=owned["id"]).update(responsible_employee=None)
    done = manager_client.post(
        f"{POLICIES}{cancelled['id']}/cancel/", {"version": cancelled["version"]}, format="json"
    )
    assert done.status_code == 200, done.content

    assert _ids(manager_client.get(POLICIES, {"status": "ACTIVE"})) == {owned["id"], held["id"]}
    assert _ids(manager_client.get(POLICIES, {"status": "CANCELLED"})) == {cancelled["id"]}
    bad = manager_client.get(POLICIES, {"status": "DELETED"})
    assert bad.status_code == 400 and bad.json()["fields"]["status"] == ["Not a valid status."]
    assert _ids(manager_client.get(POLICIES, {"responsible": "none"})) == {owned["id"]}
    mine = {"responsible": ins_manager.employee.pk}
    assert _ids(manager_client.get(POLICIES, mine)) == {held["id"], cancelled["id"]}
    assert _ids(manager_client.get(POLICIES, {**mine, "status": "ACTIVE"})) == {held["id"]}
    odd = manager_client.get(POLICIES, {"renewal": "later"})
    assert odd.status_code == 400
    assert odd.json()["fields"]["renewal"] == ["Use pending, declined or renewed."]


# --- the manager's unassigned queue ------------------------------------------------------------


def test_unassigned_queue_search_by_name_and_mobile_digits(
    manager_client, ins_client, make_mgr_client
):
    first = make_mgr_client(name="Anita Orphan", mobile="98100 12345")
    second = make_mgr_client(name="Bharat Orphan", mobile="98200 67890")
    kept = make_mgr_client(name="Kept Client", mobile="98300 11122")
    InsuranceClient.objects.filter(pk__in=[first["id"], second["id"]]).update(
        responsible_employee=None
    )
    assert _ids(manager_client.get(UNASSIGNED)) == {first["id"], second["id"]}
    assert _ids(manager_client.get(UNASSIGNED, {"q": "anita"})) == {first["id"]}
    assert _ids(manager_client.get(UNASSIGNED, {"q": "Orphan"})) == {first["id"], second["id"]}
    assert _ids(manager_client.get(UNASSIGNED, {"q": "98200 6789"})) == {second["id"]}
    assert _ids(manager_client.get(UNASSIGNED, {"q": "982"})) == set()  # under 4 digits: no match
    assert _ids(manager_client.get(UNASSIGNED, {"q": "Kept"})) == set()  # assigned: not queued
    assert kept["id"] not in _ids(manager_client.get(UNASSIGNED))
    # the queue is for the manager only
    assert ins_client.get(UNASSIGNED, {"q": "anita"}).status_code == 403


# --- serializers given plain instances --------------------------------------------------------


def _ctx(user):
    return {"request": SimpleNamespace(user=user)}


@pytest.fixture
def linked_client(manager_client, ins_manager, payload, make_mgr_client):
    prospect = manager_client.post("/api/v1/insurance/prospects/", payload(), format="json")
    assert prospect.status_code == 201, prospect.content
    body = prospect.json()
    converted = manager_client.patch(
        f"/api/v1/insurance/prospects/{body['id']}/",
        {"version": body["version"], "status": "CONVERTED"},
        format="json",
    )
    assert converted.status_code == 200, converted.content
    client = make_mgr_client(source_prospect=body["id"])
    assert client["source_prospect"]["id"] == body["id"]
    return client


def test_client_serializer_shows_the_source_prospect_only_to_someone_who_may_see_it(
    ins_manager, ins_user, linked_client
):
    row = InsuranceClient.objects.get(pk=linked_client["id"])
    shown = InsuranceClientSerializer(row, context=_ctx(ins_manager)).data
    assert shown["source_prospect"]["id"] == row.source_prospect_id
    # the prospect has its own owner: another Insurance user, or no request at all, never sees it
    assert InsuranceClientSerializer(row, context=_ctx(ins_user)).data["source_prospect"] is None
    assert InsuranceClientSerializer(row).data["source_prospect"] is None
    assert InsuranceClientSerializer(row, context={"request": None}).data["source_prospect"] is None


def test_client_serializer_derives_business_rm_and_policy_count_without_annotations(
    ins_manager, make_mgr_client, make_mgr_policy, mgr_company, options, make_member, frozen_today
):
    client = make_mgr_client()
    row = InsuranceClient.objects.get(pk=client["id"])
    empty = InsuranceClientSerializer(row, context=_ctx(ins_manager)).data
    assert empty["original_business_rm"] is None
    assert empty["first_business_received_on"] is None
    assert empty["active_policy_count"] == 0

    rm = Employee.objects.get(user=make_member("rm.one@example.com", full_name="Rita RM"))
    for day, rm_row in ((date(2026, 11, 5), rm), (date(2026, 11, 2), ins_manager.employee)):
        cps.onboard_business(
            actor=ins_manager,
            data={"client": client["id"], "referring_rm": rm_row.pk, "received_on": day},
        )
    make_mgr_policy(client, policy_number="ACT-1")
    make_mgr_policy(client, policy_number="ACT-2")
    ended = make_mgr_policy(client, policy_number="END-1")
    InsurancePolicy.objects.filter(pk=ended["id"]).update(status=InsurancePolicy.Status.CANCELLED)

    row = InsuranceClient.objects.get(pk=client["id"])
    data = InsuranceClientSerializer(row, context=_ctx(ins_manager)).data
    # the FIRST business received (by date) decides the original RM, whoever came later
    assert data["original_business_rm"] == {
        "id": ins_manager.employee.pk,
        "full_name": ins_manager.employee.full_name,
        "is_active": True,
    }
    assert str(data["first_business_received_on"]) == "2026-11-02"
    assert data["active_policy_count"] == 2


def test_policy_serializer_finds_the_renewal_case_without_annotations(
    ins_manager, make_mgr_client, make_mgr_policy, frozen_today
):
    client = make_mgr_client()
    due = make_mgr_policy(
        client,
        policy_number="DUE-9",
        start_date="2025-12-01",
        expiry_date=(TODAY + timedelta(days=20)).isoformat(),
        responsible_employee=ins_manager.employee.pk,
    )
    far = make_mgr_policy(
        client, policy_number="FAR-9", start_date="2026-11-01", expiry_date="2027-10-31"
    )
    rs.run_renewal_schedule(at(TODAY))
    due_row = InsurancePolicy.objects.get(pk=due["id"])
    far_row = InsurancePolicy.objects.get(pk=far["id"])
    case = RenewalCase.objects.get(term=due_row.current_term)
    assert (
        InsurancePolicySerializer(due_row, context=_ctx(ins_manager)).data["renewal_case_id"]
        == case.pk
    )
    assert (
        InsurancePolicySerializer(far_row, context=_ctx(ins_manager)).data["renewal_case_id"]
        is None
    )


def test_policy_search_with_only_punctuation_matches_by_name_not_by_number(
    manager_client, make_mgr_client, make_mgr_policy, frozen_today
):
    client = make_mgr_client(name="Dash - Person", mobile="97000 11111")
    policy = make_mgr_policy(client, policy_number="AB-123")
    # no letters or digits to build a policy-number key from: the name/insurer match still works
    assert _ids(manager_client.get(POLICIES, {"q": "-"})) == {policy["id"]}
    assert _ids(manager_client.get(POLICIES, {"q": "!!!"})) == set()
    assert _ids(manager_client.get(POLICIES, {"q": "ab123"})) == {policy["id"]}
