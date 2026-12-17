"""Product Master API: 404 unless the baseline flag is exactly true; the access answer is computed
on the server; every management endpoint independently refuses a Boss holder and everyone who is
not an Admin; identity fields cannot be changed."""

import json

import pytest

from apps.portfolio_changes.models import InvestmentProduct, InvestmentProductEvent
from apps.portfolio_changes.tests.conftest import EXAMPLE

pytestmark = pytest.mark.django_db
BASE = "/api/v1/portfolio-products/"


def _body(category, **over):
    return {**EXAMPLE, "category": category.pk, **over}


@pytest.fixture
def product(new_product):
    return new_product()


def _call(client, method, url, data=None):
    if method == "get":
        return client.get(url)
    return getattr(client, method)(url, data, format="json")


def _every_endpoint(product):
    pk = product.pk
    return [
        ("get", f"{BASE}access/", None),
        ("get", BASE, None),
        ("post", BASE, {}),
        ("get", f"{BASE}{pk}/", None),
        ("patch", f"{BASE}{pk}/", {"version": 1, "reason": "x", "name": "Other"}),
        ("post", f"{BASE}{pk}/deactivate/", {"version": 1, "reason": "x"}),
        ("post", f"{BASE}{pk}/reactivate/", {"version": 1, "reason": "x"}),
        ("get", f"{BASE}{pk}/history/", None),
    ]


# --- the flag ----------------------------------------------------------------------------------


def test_every_endpoint_answers_404_while_the_baseline_flag_is_off(
    client_for, manager, boss_admin, ops_member, api_client, product
):
    for who in (client_for(manager), client_for(boss_admin), client_for(ops_member), api_client):
        for method, url, data in _every_endpoint(product):
            assert _call(who, method, url, data).status_code == 404, (method, url)


def test_the_changes_flag_alone_does_not_open_anything(settings, client_for, manager, product):
    settings.PORTFOLIO_BASELINE_ENABLED = False
    settings.PORTFOLIO_CHANGES_ENABLED = True
    assert client_for(manager).get(f"{BASE}access/").status_code == 404
    assert client_for(manager).get(BASE).status_code == 404


def test_a_non_boolean_flag_value_does_not_open_the_api(settings, client_for, manager):
    settings.PORTFOLIO_BASELINE_ENABLED = "true"
    assert client_for(manager).get(f"{BASE}access/").status_code == 404


# --- the access endpoint -----------------------------------------------------------------------


def test_the_access_answer_is_computed_on_the_server(
    baseline_on, client_for, manager, boss_admin, ops_member, api_client, make_user
):
    def can_manage(user):
        response = client_for(user).get(f"{BASE}access/")
        assert response.status_code == 200
        assert set(response.json()) == {"can_manage"}
        return response.json()["can_manage"]

    assert can_manage(manager) is True
    assert can_manage(boss_admin) is False  # a Boss holds Admin but is excluded
    assert can_manage(ops_member) is False
    assert can_manage(make_user(email="plain@example.com")) is False
    assert api_client.get(f"{BASE}access/").status_code in (401, 403)


def test_a_boss_holders_permission_list_contains_the_permission_but_access_says_no(
    baseline_on, client_for, boss_admin
):
    client = client_for(boss_admin)
    assert (
        "portfolio_changes.manage_products" in client.get("/api/v1/auth/me/").json()["permissions"]
    )
    assert client.get(f"{BASE}access/").json() == {"can_manage": False}


# --- every management endpoint enforces the same check ------------------------------------------


def test_a_boss_holder_gets_403_on_every_management_endpoint(
    baseline_on, client_for, boss_admin, product
):
    client = client_for(boss_admin)
    for method, url, data in _every_endpoint(product)[1:]:  # all but the access endpoint
        assert _call(client, method, url, data).status_code == 403, (method, url)
    assert InvestmentProduct.objects.count() == 1 and InvestmentProductEvent.objects.count() == 1


def test_a_non_admin_gets_403_on_every_management_endpoint(
    baseline_on, client_for, ops_member, product
):
    client = client_for(ops_member)
    for method, url, data in _every_endpoint(product)[1:]:
        assert _call(client, method, url, data).status_code == 403, (method, url)


@pytest.mark.parametrize(
    "who", ["boss_admin", "permission_holder", "superuser_without_admin", "roleless_user"]
)
def test_only_an_authorized_admin_may_manage_whatever_else_the_login_holds(
    who, request, baseline_on, client_for, product
):
    """D-16: a non-Admin permission holder, a superuser without Admin membership and a roleless
    login get 403 on every management endpoint, exactly like a Boss, and the access answer is no."""
    client = client_for(request.getfixturevalue(who))
    assert client.get(f"{BASE}access/").json() == {"can_manage": False}
    for method, url, data in _every_endpoint(product)[1:]:
        assert _call(client, method, url, data).status_code == 403, (who, method, url)
    assert InvestmentProduct.objects.count() == 1 and InvestmentProductEvent.objects.count() == 1


def test_an_anonymous_caller_is_refused_with_the_flag_on(baseline_on, api_client, product):
    for method, url, data in _every_endpoint(product):
        assert _call(api_client, method, url, data).status_code in (401, 403), (method, url)


# --- an Admin manages the Product Master --------------------------------------------------------


def test_create_read_update_deactivate_reactivate_and_history(
    baseline_on, client_for, manager, category
):
    client = client_for(manager)
    created = client.post(BASE, _body(category), format="json")
    assert created.status_code == 201, created.content
    row = created.json()
    assert row["code"] == EXAMPLE["code"] and row["version"] == 1 and row["is_active"] is True
    assert row["category"] == category.pk and row["category_code"] == category.code
    pk = row["id"]
    assert client.get(f"{BASE}{pk}/").json()["name"] == EXAMPLE["name"]

    renamed = client.patch(
        f"{BASE}{pk}/", {"version": 1, "reason": "Corrected", "name": "Renamed"}, format="json"
    )
    assert renamed.status_code == 200 and renamed.json()["version"] == 2
    off = client.post(f"{BASE}{pk}/deactivate/", {"version": 2, "reason": "Closed"}, format="json")
    assert off.status_code == 200 and off.json()["is_active"] is False
    on = client.post(f"{BASE}{pk}/reactivate/", {"version": 3, "reason": "Reopened"}, format="json")
    assert on.status_code == 200 and on.json()["is_active"] is True

    history = client.get(f"{BASE}{pk}/history/").json()
    assert [e["action"] for e in history] == ["CREATED", "UPDATED", "DEACTIVATED", "REACTIVATED"]
    assert [e["version"] for e in history] == [1, 2, 3, 4]
    assert all(e["reason"] and e["actor_name"] for e in history)


def test_validation_and_conflicts_are_reported_with_field_errors(
    baseline_on, client_for, manager, category, product
):
    client = client_for(manager)
    bad = client.post(BASE, _body(category, code="bad code", reason=""), format="json")
    assert bad.status_code == 400
    duplicate = client.post(BASE, _body(category), format="json")
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "duplicate_code"
    stale = client.patch(
        f"{BASE}{product.pk}/", {"version": 5, "reason": "Stale", "name": "X"}, format="json"
    )
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
    missing = client.get(f"{BASE}999999/")
    assert missing.status_code == 404


@pytest.mark.parametrize(
    "field", ["code", "product_type", "category", "provider", "plan", "option"]
)
def test_an_identity_field_cannot_be_changed_through_the_api(
    baseline_on, client_for, manager, product, field
):
    response = client_for(manager).patch(
        f"{BASE}{product.pk}/",
        {"version": 1, "reason": "Try to change it", field: "CHANGED_VALUE"},
        format="json",
    )
    assert response.status_code == 400
    assert field in response.json()["fields"]
    product.refresh_from_db()
    assert product.version == 1


def _patch_raw(client, url, raw_body):
    """PATCH with a body that is sent exactly as given (the test client would otherwise encode
    it)."""
    return client.generic("PATCH", url, raw_body, content_type="application/json")


@pytest.mark.parametrize(
    "payload",
    [[], [1, 2], [{"name": "Other"}], "just a string", "", None],
    ids=["empty list", "list of numbers", "list of objects", "string", "empty string", "null"],
)
def test_a_patch_body_that_is_not_an_object_is_a_controlled_400(
    baseline_on, client_for, manager, product, payload
):
    """D-11: a JSON list, string or null is refused with a field error before any field is read:
    never a 500, and nothing is changed."""
    response = _patch_raw(client_for(manager), f"{BASE}{product.pk}/", json.dumps(payload))
    assert response.status_code == 400, response.content
    body = response.json()
    assert body["code"] == "validation_error" and "body" in body["fields"]
    product.refresh_from_db()
    assert product.version == 1 and InvestmentProductEvent.objects.count() == 1


def test_a_malformed_patch_body_from_someone_who_may_not_manage_is_still_a_403(
    baseline_on, client_for, ops_member, boss_admin, product
):
    for who in (ops_member, boss_admin):
        response = _patch_raw(client_for(who), f"{BASE}{product.pk}/", json.dumps([{"a": 1}]))
        assert response.status_code == 403


def test_a_valid_patch_object_still_works_after_the_body_check(
    baseline_on, client_for, manager, product
):
    response = client_for(manager).patch(
        f"{BASE}{product.pk}/",
        {"version": 1, "reason": "Corrected", "name": "Renamed"},
        format="json",
    )
    assert response.status_code == 200 and response.json()["version"] == 2


def test_is_active_cannot_be_changed_through_the_update_endpoint(
    baseline_on, client_for, manager, product
):
    response = client_for(manager).patch(
        f"{BASE}{product.pk}/",
        {"version": 1, "reason": "Switch it off", "is_active": False},
        format="json",
    )
    assert response.status_code == 400 and "is_active" in response.json()["fields"]
    product.refresh_from_db()
    assert product.is_active is True and product.version == 1


def test_the_list_is_paginated_and_can_be_filtered(baseline_on, client_for, manager, new_product):
    new_product(code="FUND_ONE", name="Alpha fund")
    second = new_product(code="FUND_TWO", name="Beta fund")
    third = new_product(code="FUND_THREE", name="Gamma fund", product_type="OTHER_TYPE")
    client = client_for(manager)
    client.post(f"{BASE}{second.pk}/deactivate/", {"version": 1, "reason": "Closed"}, format="json")
    page = client.get(BASE).json()
    assert page["count"] == 3 and [r["code"] for r in page["results"]] == [
        "FUND_ONE",
        "FUND_THREE",
        "FUND_TWO",
    ]
    assert [r["code"] for r in client.get(BASE, {"active": "1"}).json()["results"]] == [
        "FUND_ONE",
        "FUND_THREE",
    ]
    assert [r["code"] for r in client.get(BASE, {"active": "0"}).json()["results"]] == ["FUND_TWO"]
    assert [r["code"] for r in client.get(BASE, {"q": "gamma"}).json()["results"]] == [third.code]
    assert [
        r["code"] for r in client.get(BASE, {"product_type": "OTHER_TYPE"}).json()["results"]
    ] == [third.code]
