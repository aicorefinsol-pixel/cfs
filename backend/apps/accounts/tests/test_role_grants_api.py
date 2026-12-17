"""Insurance Manager role-grant requests: the HTTP API (/api/v1/users/role-grant-requests/), the
bypass refusal in the Users API, IDOR, authentication and the OpenAPI schema."""

import pytest
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounts import roles
from apps.accounts.models import RoleGrantRequest, User
from apps.accounts.tests.role_grant_support import (
    MANAGER,
    make_admin,
    make_candidate,
    make_person,
)

pytestmark = pytest.mark.django_db

BASE = "/api/v1/users/role-grant-requests/"
REASON = "Takes over renewals management for the Insurance team."
DETAIL_KEYS = {
    "id",
    "status",
    "requested_role",
    "reason",
    "target",
    "requested_by",
    "created_at",
    "decided_by",
    "decided_at",
    "decision_note",
    "executed_by",
    "executed_at",
    "version",
    "history",
    "can_approve",
    "can_reject",
    "can_execute",
}


@pytest.fixture
def admin_a():
    return make_admin("admin.a@example.com")


@pytest.fixture
def admin_b():
    return make_admin("admin.b@example.com")


@pytest.fixture
def target():
    return make_candidate("target@example.com")


def _post(client, url, body=None):
    return client.post(url, body if body is not None else {}, format="json")


def _create(client, target, reason=REASON):
    return _post(client, BASE, {"user": target.pk, "reason": reason})


def _roles(user):
    return set(User.objects.get(pk=user.pk).groups.values_list("name", flat=True))


# --- the lifecycle and the exact contract -----------------------------------------------------


def test_full_lifecycle_and_the_detail_contract(client_for, admin_a, admin_b, target):
    a, b = client_for(admin_a), client_for(admin_b)
    created = _create(a, target)
    assert created.status_code == 201, created.content
    body = created.json()
    assert set(body) == DETAIL_KEYS
    assert body["status"] == "PENDING" and body["requested_role"] == MANAGER
    assert body["reason"] == REASON and body["version"] == 1
    assert body["target"] == {
        "id": target.pk,
        "full_name": target.employee.full_name,
        "email": target.email,
        "department": target.employee.department.name,
    }
    assert body["requested_by"] == {"id": admin_a.pk, "full_name": admin_a.get_full_name()}
    assert body["decided_by"] is None and body["decided_at"] is None
    assert body["decision_note"] == "" and body["executed_by"] is None
    assert body["executed_at"] is None and body["created_at"]
    assert [e["event"] for e in body["history"]] == ["REQUESTED"]
    assert set(body["history"][0]) == {"event", "actor", "at", "note"}
    assert body["history"][0]["actor"] == body["requested_by"]
    assert (body["can_approve"], body["can_reject"], body["can_execute"]) == (False, False, False)
    assert MANAGER not in _roles(target)  # submitting grants nothing
    url = f"{BASE}{body['id']}/"

    seen_by_b = b.get(url).json()
    assert (seen_by_b["can_approve"], seen_by_b["can_reject"]) == (True, True)
    assert seen_by_b["can_execute"] is False

    approved = _post(b, f"{url}approve/", {"note": "Fine by me."})
    assert approved.status_code == 200, approved.content
    body = approved.json()
    assert body["status"] == "APPROVED" and body["decision_note"] == "Fine by me."
    assert body["decided_by"]["id"] == admin_b.pk and body["decided_at"]
    assert [e["event"] for e in body["history"]] == ["REQUESTED", "APPROVED"]
    assert (body["can_approve"], body["can_reject"], body["can_execute"]) == (False, False, True)
    assert MANAGER not in _roles(target)

    executed = _post(a, f"{url}execute/")
    assert executed.status_code == 200, executed.content
    body = executed.json()
    assert body["status"] == "EXECUTED" and body["executed_by"]["id"] == admin_a.pk
    assert [e["event"] for e in body["history"]] == ["REQUESTED", "APPROVED", "EXECUTED"]
    assert body["version"] == 3 and body["can_execute"] is False
    assert _roles(target) == {roles.EMPLOYEE, roles.INSURANCE, MANAGER}

    again = _post(b, f"{url}execute/")  # idempotent: the same executed request
    assert again.status_code == 200 and again.json()["id"] == body["id"]
    assert again.json()["executed_by"]["id"] == admin_a.pk and again.json()["version"] == 3


def test_reject_flow_and_reason_required(client_for, admin_a, admin_b, target):
    a, b = client_for(admin_a), client_for(admin_b)
    rid = _create(a, target).json()["id"]
    url = f"{BASE}{rid}/"
    assert _post(b, f"{url}reject/", {}).status_code == 400
    blank = _post(b, f"{url}reject/", {"reason": "   "})
    assert blank.status_code == 400 and blank.json()["code"] == "validation_error"
    rejected = _post(b, f"{url}reject/", {"reason": "Not needed."})
    assert rejected.status_code == 200 and rejected.json()["status"] == "REJECTED"
    assert rejected.json()["decision_note"] == "Not needed."
    assert [e["event"] for e in rejected.json()["history"]] == ["REQUESTED", "REJECTED"]
    for action in ("approve", "reject"):  # final
        again = _post(b, f"{url}{action}/", {"reason": "x"})
        assert again.status_code == 409 and again.json()["code"] == "request_not_pending"
    execute = _post(b, f"{url}execute/")
    assert execute.status_code == 409 and execute.json()["code"] == "request_not_approved"
    assert MANAGER not in _roles(target)


def test_the_create_body_is_validated(client_for, admin_a, target):
    a = client_for(admin_a)
    assert _post(a, BASE, {"user": target.pk}).status_code == 400
    assert _post(a, BASE, {"user": target.pk, "reason": "  "}).status_code == 400
    assert _post(a, BASE, {"reason": REASON}).status_code == 400
    assert _post(a, BASE, {"user": "abc", "reason": REASON}).status_code == 400
    assert _create(a, target, reason="").json()["code"] == "validation_error"
    assert RoleGrantRequest.objects.count() == 0


def test_the_requester_cannot_decide_through_the_api(client_for, admin_a, target):
    a = client_for(admin_a)
    rid = _create(a, target).json()["id"]
    response = _post(a, f"{BASE}{rid}/approve/")
    assert response.status_code == 403 and response.json()["code"] == "requester_cannot_decide"
    assert set(response.json()) == {"code", "message", "fields"}


def test_listing_filter_and_pagination(client_for, admin_a, admin_b):
    a, b = client_for(admin_a), client_for(admin_b)
    ids = []
    for n in range(3):
        ids.append(_create(a, make_candidate(f"t{n}@example.com")).json()["id"])
    _post(b, f"{BASE}{ids[0]}/approve/")
    _post(b, f"{BASE}{ids[1]}/reject/", {"reason": "No."})
    page = a.get(BASE).json()
    assert set(page) == {"count", "next", "previous", "results"} and page["count"] == 3
    assert [r["id"] for r in page["results"]] == sorted(ids, reverse=True)  # newest first
    assert all(set(r) == DETAIL_KEYS for r in page["results"])
    for status_name, expected in (
        ("PENDING", [ids[2]]),
        ("APPROVED", [ids[0]]),
        ("REJECTED", [ids[1]]),
    ):
        got = a.get(BASE, {"status": status_name}).json()
        assert [r["id"] for r in got["results"]] == expected
    assert a.get(BASE, {"status": "EXECUTED"}).json()["count"] == 0
    assert a.get(BASE, {"status": "NOPE"}).status_code == 400
    small = a.get(BASE, {"page_size": 2}).json()
    assert len(small["results"]) == 2 and small["next"]


def test_the_error_shape_for_ineligible_and_duplicate_targets(client_for, admin_a):
    a = client_for(admin_a)
    cases = {
        "target_inactive": make_candidate("c1@example.com", active=False),
        "target_has_no_employee": make_candidate("c2@example.com", employee=None),
        "target_employee_inactive": make_candidate("c3@example.com", employee_active=False),
        "target_lacks_insurance_role": make_person(
            "c4@example.com", roles.EMPLOYEE, employee="INS"
        ),
        "target_already_manager": make_person(
            "c5@example.com", roles.EMPLOYEE, roles.INSURANCE, MANAGER
        ),
        "target_is_admin_or_boss": make_person(
            "c6@example.com", roles.EMPLOYEE, roles.INSURANCE, roles.ADMIN
        ),
    }
    for code, bad in cases.items():
        response = _create(a, bad)
        assert response.status_code == 400, (code, response.content)
        body = response.json()
        assert body["code"] == code and set(body) == {"code", "message", "fields"}
        assert body["fields"]["user"] and body["message"]
    boss = make_person("c7@example.com", roles.EMPLOYEE, roles.INSURANCE, roles.BOSS)
    assert _create(a, boss).json()["code"] == "target_is_admin_or_boss"
    fine = make_candidate("c8@example.com")
    assert _create(a, fine).status_code == 201
    duplicate = _create(a, fine)
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "duplicate_open_request"


def test_a_stale_approval_is_a_409(client_for, admin_a, admin_b, target):
    a, b = client_for(admin_a), client_for(admin_b)
    rid = _create(a, target).json()["id"]
    _post(b, f"{BASE}{rid}/approve/")
    target.groups.add(Group.objects.get(name=roles.LOAN))
    response = _post(a, f"{BASE}{rid}/execute/")
    assert response.status_code == 409 and response.json()["code"] == "approval_stale"
    assert MANAGER not in _roles(target)
    assert a.get(f"{BASE}{rid}/").json()["status"] == "APPROVED"


# --- IDOR, permissions, authentication ----------------------------------------------------------


def test_the_target_cannot_see_or_act_on_their_own_request(client_for, admin_a, admin_b, target):
    rid = _create(client_for(admin_a), target).json()["id"]
    target.user_permissions.add(Permission.objects.get(codename="manage_users"))
    t = client_for(User.objects.get(pk=target.pk))
    assert t.get(f"{BASE}{rid}/").status_code == 404
    assert t.get(f"{BASE}{rid}/").json()["code"] == "not_found"
    assert t.get(BASE).json()["count"] == 0
    for action in ("approve", "reject", "execute"):
        assert _post(t, f"{BASE}{rid}/{action}/", {"reason": "x"}).status_code == 404
    assert RoleGrantRequest.objects.get(pk=rid).status == "PENDING"
    assert MANAGER not in _roles(target)
    # an unknown id answers the same way
    assert t.get(f"{BASE}999999/").status_code == 404
    assert client_for(admin_b).get(f"{BASE}999999/").status_code == 404
    assert client_for(admin_b).get(f"{BASE}abc/").status_code == 404


@pytest.mark.parametrize(
    "build",
    [
        lambda: make_person("u1@example.com", roles.EMPLOYEE),
        lambda: make_person("u2@example.com", roles.EMPLOYEE, roles.HR),
        lambda: make_person("u3@example.com", roles.EMPLOYEE, roles.BOSS, employee="OPS"),
        lambda: make_person("u4@example.com", roles.EMPLOYEE, roles.INSURANCE, MANAGER),
    ],
)
def test_users_without_user_management_get_403_everywhere(
    client_for, admin_a, admin_b, target, build
):
    rid = _create(client_for(admin_a), target).json()["id"]
    _post(client_for(admin_b), f"{BASE}{rid}/approve/")
    c = client_for(build())
    assert c.get(BASE).status_code == 403
    assert c.get(f"{BASE}{rid}/").status_code == 403
    assert _create(c, make_candidate("another@example.com")).status_code == 403
    for action in ("approve", "reject", "execute"):
        response = _post(c, f"{BASE}{rid}/{action}/", {"reason": "x"})
        assert response.status_code == 403 and response.json()["code"] == "permission_denied"
    assert RoleGrantRequest.objects.get(pk=rid).status == "APPROVED"
    assert MANAGER not in _roles(target)


def test_unauthenticated_requests_get_401(admin_a, target):
    anon = APIClient()
    assert anon.get(BASE).status_code == 401
    assert _post(anon, BASE, {"user": target.pk, "reason": REASON}).status_code == 401
    assert anon.get(f"{BASE}1/").status_code == 401
    for action in ("approve", "reject", "execute"):
        assert _post(anon, f"{BASE}1/{action}/").status_code == 401


def test_only_get_and_post_are_allowed(client_for, admin_a, admin_b, target):
    a = client_for(admin_a)
    rid = _create(a, target).json()["id"]
    assert a.patch(f"{BASE}{rid}/", {}, format="json").status_code == 405
    assert a.delete(f"{BASE}{rid}/").status_code == 405
    assert a.put(f"{BASE}{rid}/", {}, format="json").status_code == 405


def test_the_users_api_routes_are_not_shadowed(client_for, admin_a):
    a = client_for(admin_a)
    assert a.get("/api/v1/users/").status_code == 200
    assert a.get(f"/api/v1/users/{admin_a.pk}/").status_code == 200


# --- the bypass through the Users API ----------------------------------------------------------


def test_the_users_api_refuses_to_grant_the_insurance_manager_role(client_for, admin_a, target):
    a = client_for(admin_a)
    created = a.post(
        "/api/v1/users/",
        {
            "email": "direct.mgr@example.com",
            "password": "Ledger-Sandstone-2026",
            "roles": [roles.EMPLOYEE, roles.INSURANCE, MANAGER],
        },
        format="json",
    )
    assert created.status_code == 400
    body = created.json()
    assert body["code"] == "insurance_manager_requires_approval"
    assert "role-grant-requests" in body["message"] and body["fields"]["roles"]
    assert not User.objects.filter(email="direct.mgr@example.com").exists()
    patched = a.patch(
        f"/api/v1/users/{target.pk}/",
        {"roles": [roles.EMPLOYEE, roles.INSURANCE, MANAGER]},
        format="json",
    )
    assert patched.status_code == 400
    assert patched.json()["code"] == "insurance_manager_requires_approval"
    assert MANAGER not in _roles(target)


def test_the_users_api_still_grants_other_roles_and_removes_the_manager_role(
    client_for, admin_a, target
):
    a = client_for(admin_a)
    ok = a.patch(
        f"/api/v1/users/{target.pk}/",
        {"roles": [roles.EMPLOYEE, roles.INSURANCE, roles.LOAN]},
        format="json",
    )
    assert ok.status_code == 200
    holder = make_person("holder@example.com", roles.EMPLOYEE, roles.INSURANCE, MANAGER)
    removed = a.patch(
        f"/api/v1/users/{holder.pk}/", {"roles": [roles.EMPLOYEE, roles.INSURANCE]}, format="json"
    )
    assert removed.status_code == 200 and MANAGER not in _roles(holder)


# --- schema ---------------------------------------------------------------------------------------


def test_the_openapi_schema_is_valid_and_documents_the_endpoints(tmp_path):
    out = tmp_path / "schema.yml"
    call_command("spectacular", "--validate", "--fail-on-warn", "--file", str(out))
    import yaml

    schema = yaml.safe_load(out.read_text(encoding="utf-8"))
    paths = schema["paths"]
    base = "/api/v1/users/role-grant-requests/"
    assert set(paths[base]) == {"get", "post"}
    assert set(paths[base + "{id}/"]) == {"get"}
    for action in ("approve", "reject", "execute"):
        assert set(paths[f"{base}{{id}}/{action}/"]) == {"post"}
    detail = schema["components"]["schemas"]["RoleGrantRequest"]
    assert set(detail["properties"]) == DETAIL_KEYS
    assert detail["properties"]["can_approve"]["type"] == "boolean"
