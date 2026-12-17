"""R1 / R4: who may be chosen as the responsible employee, and who may unassign.

R1: a manager may only hand a record to an active Insurance-department employee with a valid,
active Insurance login (same rule as renewal assignees). Keeping the current value is always
allowed. R4: only a manager may unassign (blank / null); a non-manager can never claim or clear
ownership by sending a blank value on edit."""

import pytest

from apps.accounts import roles
from apps.core.errors import FieldValidationError
from apps.insurance import services
from apps.insurance.models import InsuranceClient, InsurancePolicy, Prospect
from apps.org.tests.factories import EmployeeFactory

from .support import CLIENTS, POLICIES, PROSPECTS

# ins_user / ins_client are the Insurance MANAGER here; plain_user / plain_client are ordinary.


@pytest.fixture
def good(make_member):
    return make_member("good.target@example.com")


@pytest.fixture(
    params=["no_login", "inactive_login", "no_insurance_role", "inactive_employee", "other_dept"]
)
def bad(request, make_member, ins_department, ops_department):
    kind = request.param
    if kind == "no_login":
        return EmployeeFactory(
            user=None, email="nologin@example.com", department=ins_department, is_active=True
        )
    if kind == "inactive_login":
        return make_member("inactive.login@example.com", user_active=False).employee
    if kind == "no_insurance_role":
        return make_member("norole@example.com", held=(roles.EMPLOYEE,)).employee
    if kind == "inactive_employee":
        return make_member("inactive.emp@example.com", employee_active=False).employee
    return make_member("ops.person@example.com", department=ops_department).employee


def _error(response):
    assert response.status_code == 400, response.content
    assert "responsible_employee" in response.json()["fields"]


# --- R1: client edit, prospect edit, assign_client, policy ------------------------------------


def test_client_edit_accepts_an_authorised_insurance_employee(ins_client, make_client, good):
    client = make_client()
    response = ins_client.patch(
        f"{CLIENTS}{client['id']}/",
        {"version": client["version"], "responsible_employee": good.employee.pk},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert InsuranceClient.objects.get(pk=client["id"]).responsible_employee_id == good.employee.pk


def test_client_edit_rejects_a_bad_target(ins_client, ins_user, make_client, bad):
    client = make_client()
    response = ins_client.patch(
        f"{CLIENTS}{client['id']}/",
        {"version": client["version"], "responsible_employee": bad.pk},
        format="json",
    )
    _error(response)
    assert (
        InsuranceClient.objects.get(pk=client["id"]).responsible_employee_id == ins_user.employee.pk
    )


def test_prospect_edit_accepts_an_authorised_insurance_employee(ins_client, make_prospect, good):
    prospect = make_prospect()
    response = ins_client.patch(
        f"{PROSPECTS}{prospect['id']}/",
        {"version": prospect["version"], "responsible_employee": good.employee.pk},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert Prospect.objects.get(pk=prospect["id"]).responsible_employee_id == good.employee.pk


def test_prospect_edit_rejects_a_bad_target(ins_client, ins_user, make_prospect, bad):
    prospect = make_prospect()
    response = ins_client.patch(
        f"{PROSPECTS}{prospect['id']}/",
        {"version": prospect["version"], "responsible_employee": bad.pk},
        format="json",
    )
    _error(response)
    assert Prospect.objects.get(pk=prospect["id"]).responsible_employee_id == ins_user.employee.pk


def test_policy_edit_rejects_a_bad_target(ins_client, make_client, make_policy, bad):
    policy = make_policy(make_client())
    response = ins_client.patch(
        f"{POLICIES}{policy['id']}/",
        {"version": policy["version"], "responsible_employee": bad.pk},
        format="json",
    )
    _error(response)


def test_create_rejects_a_bad_target_for_a_manager(ins_client, payload, bad):
    response = ins_client.post(
        PROSPECTS, payload(name="Zed Person", responsible_employee=bad.pk), format="json"
    )
    _error(response)
    response = ins_client.post(
        CLIENTS,
        {"name": "Zed Client", "mobile": "9811100055", "responsible_employee": bad.pk},
        format="json",
    )
    _error(response)


def test_assign_client_accepts_good_and_rejects_bad_targets(
    ins_client, ins_user, make_client, good, bad
):
    client = make_client(responsible_employee=None)
    # create by a manager with a blank owner defaults to the manager; make it unassigned
    InsuranceClient.objects.filter(pk=client["id"]).update(responsible_employee=None)
    row = InsuranceClient.objects.get(pk=client["id"])
    url = f"{CLIENTS}{client['id']}/assign/"
    refused = ins_client.post(
        url, {"version": row.version, "responsible_employee": bad.pk}, format="json"
    )
    _error(refused)
    assert InsuranceClient.objects.get(pk=client["id"]).responsible_employee_id is None
    done = ins_client.post(
        url, {"version": row.version, "responsible_employee": good.employee.pk}, format="json"
    )
    assert done.status_code == 200, done.content
    assert InsuranceClient.objects.get(pk=client["id"]).responsible_employee_id == good.employee.pk


def test_keeping_the_current_owner_is_allowed_even_after_they_lost_access(ins_user, make_member):
    former = make_member("former.owner@example.com", employee_active=False).employee
    kept = services._responsible(ins_user, former.pk, current_id=former.pk)
    assert kept.pk == former.pk
    # ...but a CHANGE to that same person is refused.
    with pytest.raises(FieldValidationError) as caught:
        services._responsible(ins_user, former.pk, current_id=ins_user.employee.pk)
    assert "responsible_employee" in caught.value.fields


# --- R4: blank / null / omitted -------------------------------------------------------------


def test_service_blank_matrix_for_a_non_manager(plain_user, ins_employee, ins_user):
    me = plain_user.employee
    other = ins_user.employee
    # create: defaults to the creator
    for blank in (None, ""):
        assert services._responsible(plain_user, blank, create=True) == me
    # edit, record has no owner: nothing is claimed
    for blank in (None, ""):
        assert services._responsible(plain_user, blank, current_id=None) is None
    # edit, record owned by me or by someone else: cannot clear it
    for blank in (None, ""):
        for current in (me.pk, other.pk):
            with pytest.raises(FieldValidationError) as caught:
                services._responsible(plain_user, blank, current_id=current)
            assert "responsible_employee" in caught.value.fields


def test_service_blank_matrix_for_a_manager(ins_user, plain_user):
    me = ins_user.employee
    for blank in (None, ""):
        # create keeps the existing behaviour: the creator owns it
        assert services._responsible(ins_user, blank, create=True) == me
        # edit: an explicit unassign
        assert services._responsible(ins_user, blank, current_id=me.pk) is None
        assert services._responsible(ins_user, blank, current_id=plain_user.employee.pk) is None


def test_a_non_manager_cannot_clear_ownership_through_the_api(plain_client, plain_user, payload):
    created = plain_client.post(PROSPECTS, payload(name="Plain Prospect"), format="json")
    assert created.status_code == 201, created.content
    prospect = created.json()
    assert prospect["responsible_employee"]["id"] == plain_user.employee.pk
    for blank in (None,):
        response = plain_client.patch(
            f"{PROSPECTS}{prospect['id']}/",
            {"version": prospect["version"], "responsible_employee": blank},
            format="json",
        )
        _error(response)
    row = Prospect.objects.get(pk=prospect["id"])
    assert row.responsible_employee_id == plain_user.employee.pk and row.version == 1
    # an empty string is refused by the serializer, and also changes nothing
    response = plain_client.patch(
        f"{PROSPECTS}{prospect['id']}/",
        {"version": 1, "responsible_employee": ""},
        format="json",
    )
    assert response.status_code == 400
    assert Prospect.objects.get(pk=prospect["id"]).responsible_employee_id == (
        plain_user.employee.pk
    )


def test_a_non_manager_cannot_claim_an_unowned_prospect_with_a_blank_owner(
    plain_client, plain_user, payload
):
    prospect = plain_client.post(PROSPECTS, payload(name="Plain Two"), format="json").json()
    Prospect.objects.filter(pk=prospect["id"]).update(responsible_employee=None)
    response = plain_client.patch(
        f"{PROSPECTS}{prospect['id']}/",
        {"version": prospect["version"], "responsible_employee": None, "initial_remarks": "x"},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert Prospect.objects.get(pk=prospect["id"]).responsible_employee_id is None


def test_an_omitted_owner_changes_nothing_for_everyone(
    plain_client, plain_user, ins_client, make_client, payload
):
    prospect = plain_client.post(PROSPECTS, payload(name="Plain Three"), format="json").json()
    response = plain_client.patch(
        f"{PROSPECTS}{prospect['id']}/",
        {"version": prospect["version"], "initial_remarks": "edited"},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert Prospect.objects.get(pk=prospect["id"]).responsible_employee_id == (
        plain_user.employee.pk
    )
    client = make_client()
    response = ins_client.patch(
        f"{CLIENTS}{client['id']}/",
        {"version": client["version"], "remarks": "edited"},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert InsuranceClient.objects.get(pk=client["id"]).responsible_employee_id is not None


def test_a_non_manager_cannot_clear_a_client_or_policy_owner(
    plain_client, plain_user, ins_client, make_client, make_policy
):
    client = plain_client.post(
        CLIENTS, {"name": "Plain Client", "mobile": "9811100066"}, format="json"
    ).json()
    response = plain_client.patch(
        f"{CLIENTS}{client['id']}/",
        {"version": client["version"], "responsible_employee": None},
        format="json",
    )
    _error(response)
    assert (
        InsuranceClient.objects.get(pk=client["id"]).responsible_employee_id
        == plain_user.employee.pk
    )
    policy = make_policy(make_client(name="Policy Owner", mobile="9811100067"))
    InsurancePolicy.objects.filter(pk=policy["id"]).update(responsible_employee=plain_user.employee)
    row = InsurancePolicy.objects.get(pk=policy["id"])
    response = plain_client.patch(
        f"{POLICIES}{policy['id']}/",
        {"version": row.version, "responsible_employee": None},
        format="json",
    )
    assert response.status_code in (400, 404), response.content
    assert (
        InsurancePolicy.objects.get(pk=policy["id"]).responsible_employee_id
        == plain_user.employee.pk
    )


def test_a_manager_can_unassign_a_prospect_a_client_and_a_policy(
    ins_client, make_prospect, make_client, make_policy
):
    prospect = make_prospect()
    client = make_client()
    policy = make_policy(client)
    for url, body, model in (
        (PROSPECTS, prospect, Prospect),
        (CLIENTS, client, InsuranceClient),
        (POLICIES, policy, InsurancePolicy),
    ):
        response = ins_client.patch(
            f"{url}{body['id']}/",
            {"version": body["version"], "responsible_employee": None},
            format="json",
        )
        assert response.status_code == 200, (url, response.content)
        assert model.objects.get(pk=body["id"]).responsible_employee_id is None
