"""KRA configuration API (api/config_views): the HTTP round trip of every configuration resource -
list filters, create / edit / delete of drafts, activation and retirement, plan defaults,
employee overrides, target-override listings, target history and permission refusals. Real
users, services and PostgreSQL; responses are checked by status, body and resulting DB state."""

from datetime import date, datetime

import pytest
import time_machine

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.timeutils import IST
from apps.org.models import Department
from apps.performance.models import (
    KPI,
    BandScheme,
    DeductionRule,
    EmployeeKPIAssignment,
    KPIComponent,
    KPIPlanDefault,
    KPIWeight,
    KPIWeightVersion,
    ScoringRule,
)

pytestmark = pytest.mark.django_db
BASE = "/api/v1/performance"
START = "2026-11-01"


@pytest.fixture(autouse=True)
def frozen_today():
    with time_machine.travel(datetime(2026, 10, 8, 12, 0, tzinfo=IST), tick=False):
        yield


@pytest.fixture
def hr(make_user):
    return make_user(roles.HR, email="cov-view-hr@example.com")


@pytest.fixture
def hr_client(client_for, hr):
    return client_for(hr)


@pytest.fixture
def dept():
    return Department.objects.get_or_create(code="COVV", defaults={"name": "Coverage views"})[0]


def ok(response, status=200):
    assert response.status_code == status, response.content
    return response.json() if response.content else None


def refused(response, status, code=None):
    assert response.status_code == status, response.content
    body = response.json()
    if code is not None:
        assert body["code"] == code
    return body


def _kpi(client, code):
    return ok(
        client.post(f"{BASE}/kpis/", {"code": code, "name": code, "unit": "COUNT"}, format="json"),
        201,
    )


def _active_rule(client, code="COVV_RULE"):
    rule = ok(
        client.post(
            f"{BASE}/scoring-rules/",
            {
                "code": code,
                "name": "Benchmark",
                "effective_from": START,
                "below_min_score_pct": "0",
                "steps": [{"min_achievement_pct": "100", "score_pct": "100"}],
            },
            format="json",
        ),
        201,
    )
    assert (rule["status"], rule["version"]) == ("DRAFT", 1)
    rule = ok(client.post(f"{BASE}/scoring-rules/{rule['id']}/activate/"))
    assert rule["status"] == "ACTIVE"
    return rule


def _active_scheme(client, code="COVV_BANDS"):
    scheme = ok(
        client.post(
            f"{BASE}/band-schemes/",
            {
                "code": code,
                "name": "Bands",
                "effective_from": START,
                "bands": [{"name": "Good", "min_points": "7"}, {"name": "Low", "min_points": "0"}],
            },
            format="json",
        ),
        201,
    )
    scheme = ok(client.post(f"{BASE}/band-schemes/{scheme['id']}/activate/"))
    assert scheme["status"] == "ACTIVE"
    return scheme


def _ready_plan(client, configuration="COVV_KRA"):
    rule, scheme = _active_rule(client), _active_scheme(client)
    plan = ok(
        client.post(
            f"{BASE}/plans/",
            {
                "configuration": configuration,
                "name": "Views plan",
                "effective_from": START,
                "band_scheme": scheme["id"],
            },
            format="json",
        ),
        201,
    )
    kpi = _kpi(client, "COVV_A")
    line = ok(
        client.post(
            f"{BASE}/plans/{plan['id']}/lines/",
            {"kpi": kpi["id"], "weight": "10", "scoring_rule": rule["id"]},
            format="json",
        ),
        201,
    )
    assert line["position"] == 1
    ok(
        client.post(
            f"{BASE}/plan-lines/{line['id']}/components/",
            {"source_type": "MANUAL_ENTRY", "label": "Assessed"},
            format="json",
        ),
        201,
    )
    return plan, rule, scheme


# --- permissions ---------------------------------------------------------------------------


def test_readers_need_a_configuration_permission(client_for, make_user, api_client):
    assert api_client.get(f"{BASE}/kpis/").status_code in (401, 403)
    employee = client_for(make_user(roles.EMPLOYEE))
    refused(employee.get(f"{BASE}/kpis/"), 403)
    refused(employee.post(f"{BASE}/kpis/", {"code": "X", "name": "X"}, format="json"), 403)
    assert not KPI.objects.filter(code="X").exists()


def test_a_refused_target_override_write_is_audited(client_for, make_user):
    user = make_user(roles.EMPLOYEE)
    refused(client_for(user).post(f"{BASE}/target-overrides/77/decide/", {}, format="json"), 403)
    row = AuditLog.objects.get(action="performance.config.target_override_refused")
    assert row.actor_user_id == user.pk and row.entity_id == "77"
    assert row.new_value == {
        "attempted": "POST decide_target_override",
        "refused": True,
        "reason": "permission_denied",
    }


def test_hr_cannot_activate_a_plan_through_the_api(admin_client, hr_client):
    plan, _, _ = _ready_plan(admin_client)
    refused(hr_client.post(f"{BASE}/plans/{plan['id']}/activate/"), 403)
    assert KPIWeightVersion.objects.get(pk=plan["id"]).status == "DRAFT"


# --- KPIs and plans ------------------------------------------------------------------------


def test_kpi_detail_read_and_edit(admin_client):
    kpi = _kpi(admin_client, "COVV_K")
    assert ok(admin_client.get(f"{BASE}/kpis/{kpi['id']}/"))["code"] == "COVV_K"
    body = ok(
        admin_client.patch(f"{BASE}/kpis/{kpi['id']}/", {"description": "Counted"}, format="json")
    )
    assert body["description"] == "Counted"
    assert KPI.objects.get(pk=kpi["id"]).description == "Counted"


def test_plan_list_filters_and_draft_delete(admin_client):
    plan = ok(
        admin_client.post(
            f"{BASE}/plans/",
            {"configuration": "COVV_KRA", "name": "P", "effective_from": START},
            format="json",
        ),
        201,
    )
    rows = ok(
        admin_client.get(f"{BASE}/plans/", {"configuration": " covv_kra ", "status": "draft"})
    )
    assert [row["id"] for row in rows] == [plan["id"]]
    assert (
        ok(admin_client.get(f"{BASE}/plans/", {"configuration": "COVV_KRA", "status": "ACTIVE"}))
        == []
    )
    legacy = ok(admin_client.get(f"{BASE}/plans/", {"calculation_model": "legacy_weighted"}))
    assert legacy and all(row["calculation_model"] == "LEGACY_WEIGHTED" for row in legacy)
    body = ok(admin_client.patch(f"{BASE}/plans/{plan['id']}/", {"name": "Renamed"}, format="json"))
    assert body["name"] == "Renamed"
    assert admin_client.delete(f"{BASE}/plans/{plan['id']}/").status_code == 204
    assert not KPIWeightVersion.objects.filter(pk=plan["id"]).exists()
    refused(admin_client.get(f"{BASE}/plans/{plan['id']}/"), 404)


def test_plan_readiness_activation_clone_and_retirement(admin_client):
    plan, _, _ = _ready_plan(admin_client)
    readiness = ok(admin_client.get(f"{BASE}/plans/{plan['id']}/readiness/"))
    assert (readiness["ready"], readiness["problems"], readiness["checked_on"]) == (
        True,
        [],
        "2026-10-08",
    )
    active = ok(admin_client.post(f"{BASE}/plans/{plan['id']}/activate/"))
    assert active["status"] == "ACTIVE"
    readiness = ok(admin_client.get(f"{BASE}/plans/{plan['id']}/readiness/"))
    assert (readiness["ready"], readiness["problems"]) == (
        False,
        ["Only a draft plan can be activated."],
    )
    clone = ok(admin_client.post(f"{BASE}/plans/{plan['id']}/clone/"), 201)
    assert (clone["version"], clone["status"]) == (2, "DRAFT")
    refused(
        admin_client.post(
            f"{BASE}/plans/{plan['id']}/retire/", {"last_day": "2026-12-31"}, format="json"
        ),
        400,
        "validation_error",
    )
    retired = ok(
        admin_client.post(
            f"{BASE}/plans/{plan['id']}/retire/",
            {"last_day": "2026-12-31", "reason": "Replaced"},
            format="json",
        )
    )
    assert (retired["status"], retired["effective_to"]) == ("RETIRED", "2026-12-31")


# --- lines, components and deduction rules --------------------------------------------------


def test_line_component_and_deduction_round_trip(admin_client):
    plan = ok(
        admin_client.post(
            f"{BASE}/plans/",
            {"configuration": "COVV_KRA", "name": "P", "effective_from": START},
            format="json",
        ),
        201,
    )
    kpi = _kpi(admin_client, "COVV_L")
    line = ok(
        admin_client.post(
            f"{BASE}/plans/{plan['id']}/lines/", {"kpi": kpi["id"], "weight": "4"}, format="json"
        ),
        201,
    )
    assert [row["id"] for row in ok(admin_client.get(f"{BASE}/plans/{plan['id']}/lines/"))] == [
        line["id"]
    ]
    body = ok(
        admin_client.patch(
            f"{BASE}/plan-lines/{line['id']}/", {"target_value": "12"}, format="json"
        )
    )
    assert KPIWeight.objects.get(pk=line["id"]).target_value == 12
    assert body["id"] == line["id"]

    component = ok(
        admin_client.post(
            f"{BASE}/plan-lines/{line['id']}/components/",
            {"source_type": "MANUAL_ENTRY", "label": "Assessed"},
            format="json",
        ),
        201,
    )
    listed = ok(admin_client.get(f"{BASE}/plan-lines/{line['id']}/components/"))
    assert [row["id"] for row in listed] == [component["id"]]
    assert ok(admin_client.get(f"{BASE}/components/{component['id']}/"))["label"] == "Assessed"
    patched = ok(
        admin_client.patch(
            f"{BASE}/components/{component['id']}/", {"label": "Reviewed"}, format="json"
        )
    )
    assert patched["label"] == "Reviewed"
    assert admin_client.delete(f"{BASE}/components/{component['id']}/").status_code == 204
    assert not KPIComponent.objects.filter(pk=component["id"]).exists()

    rule = ok(
        admin_client.post(
            f"{BASE}/plans/{plan['id']}/deduction-rules/",
            {
                "code": "LATE",
                "name": "Late",
                "kind": "PERCENT_RANGE",
                "min_pct": "5",
                "max_pct": "10",
            },
            format="json",
        ),
        201,
    )
    assert rule["code"] == "LATE"
    assert [
        r["id"] for r in ok(admin_client.get(f"{BASE}/plans/{plan['id']}/deduction-rules/"))
    ] == [rule["id"]]
    assert ok(admin_client.get(f"{BASE}/deduction-rules/{rule['id']}/"))["name"] == "Late"
    patched = ok(
        admin_client.patch(f"{BASE}/deduction-rules/{rule['id']}/", {"priority": 3}, format="json")
    )
    assert patched["priority"] == 3 and DeductionRule.objects.get(pk=rule["id"]).priority == 3
    assert admin_client.delete(f"{BASE}/deduction-rules/{rule['id']}/").status_code == 204
    assert not DeductionRule.objects.filter(pk=rule["id"]).exists()

    assert admin_client.delete(f"{BASE}/plan-lines/{line['id']}/").status_code == 204
    assert not KPIWeight.objects.filter(pk=line["id"]).exists()


# --- scoring rules and band schemes ---------------------------------------------------------


def test_scoring_rule_round_trip(admin_client):
    rule = _active_rule(admin_client)
    listed = ok(admin_client.get(f"{BASE}/scoring-rules/"))
    assert rule["id"] in [row["id"] for row in listed]
    assert ok(admin_client.get(f"{BASE}/scoring-rules/{rule['id']}/"))["code"] == "COVV_RULE"
    copy = ok(admin_client.post(f"{BASE}/scoring-rules/{rule['id']}/clone/"), 201)
    assert (copy["version"], copy["status"]) == (2, "DRAFT")
    patched = ok(
        admin_client.patch(f"{BASE}/scoring-rules/{copy['id']}/", {"name": "Next"}, format="json")
    )
    assert patched["name"] == "Next"
    refused(
        admin_client.patch(f"{BASE}/scoring-rules/{rule['id']}/", {"name": "X"}, format="json"),
        409,
        "configuration_locked",
    )
    retired = ok(
        admin_client.post(
            f"{BASE}/scoring-rules/{rule['id']}/retire/",
            {"last_day": "2026-12-31", "reason": "Old"},
            format="json",
        )
    )
    assert (retired["status"], retired["effective_to"]) == ("RETIRED", "2026-12-31")
    assert ScoringRule.objects.get(pk=rule["id"]).status == "RETIRED"


def test_band_scheme_round_trip(admin_client):
    scheme = _active_scheme(admin_client)
    assert scheme["id"] in [row["id"] for row in ok(admin_client.get(f"{BASE}/band-schemes/"))]
    assert ok(admin_client.get(f"{BASE}/band-schemes/{scheme['id']}/"))["code"] == "COVV_BANDS"
    copy = ok(admin_client.post(f"{BASE}/band-schemes/{scheme['id']}/clone/"), 201)
    patched = ok(
        admin_client.patch(
            f"{BASE}/band-schemes/{copy['id']}/",
            {"bands": [{"name": "Only", "min_points": "0"}]},
            format="json",
        )
    )
    assert [band["name"] for band in patched["bands"]] == ["Only"]
    retired = ok(
        admin_client.post(
            f"{BASE}/band-schemes/{scheme['id']}/retire/",
            {"last_day": "2026-11-30", "reason": "Old"},
            format="json",
        )
    )
    assert retired["status"] == "RETIRED"
    assert BandScheme.objects.get(pk=scheme["id"]).effective_to == date(2026, 11, 30)


# --- plan defaults and employee overrides ---------------------------------------------------


def test_plan_default_list_create_and_end(admin_client, dept):
    plan, _, _ = _ready_plan(admin_client)
    refused(
        admin_client.get(f"{BASE}/plan-defaults/", {"department": "abc"}), 400, "validation_error"
    )
    created = ok(
        admin_client.post(
            f"{BASE}/plan-defaults/",
            {
                "department": dept.pk,
                "role": roles.EMPLOYEE,
                "configuration": "COVV_KRA",
                "effective_from": START,
            },
            format="json",
        ),
        201,
    )
    rows = ok(admin_client.get(f"{BASE}/plan-defaults/", {"department": str(dept.pk)}))
    assert [row["id"] for row in rows] == [created["id"]]
    ended = ok(
        admin_client.post(
            f"{BASE}/plan-defaults/{created['id']}/end/", {"last_day": "2026-12-31"}, format="json"
        )
    )
    assert ended["effective_to"] == "2026-12-31"
    assert KPIPlanDefault.objects.get(pk=created["id"]).effective_to == date(2026, 12, 31)
    assert plan["configuration"] == "COVV_KRA"


def test_override_list_create_and_end(admin_client, staff):
    plan, _, _ = _ready_plan(admin_client)
    ok(admin_client.post(f"{BASE}/plans/{plan['id']}/activate/"))
    _, employee = staff(roles.EMPLOYEE)
    refused(admin_client.get(f"{BASE}/assignments/", {"employee": "x1"}), 400, "validation_error")
    created = ok(
        admin_client.post(
            f"{BASE}/assignments/",
            {
                "employee": employee.pk,
                "plan_version": plan["id"],
                "effective_from": START,
                "reason": "Pilot",
            },
            format="json",
        ),
        201,
    )
    rows = ok(admin_client.get(f"{BASE}/assignments/", {"employee": str(employee.pk)}))
    assert [row["id"] for row in rows] == [created["id"]]
    ended = ok(
        admin_client.post(
            f"{BASE}/assignments/{created['id']}/end/",
            {"last_day": "2026-12-31", "reason": "Moved"},
            format="json",
        )
    )
    assert ended["effective_to"] == "2026-12-31"
    assert EmployeeKPIAssignment.objects.get(pk=created["id"]).effective_to == date(2026, 12, 31)
    resolution = ok(
        admin_client.get(
            f"{BASE}/plan-resolution/", {"employee": employee.pk, "date": "2026-11-15"}
        )
    )
    assert (resolution["state"], resolution["source"], resolution["override_id"]) == (
        "RESOLVED",
        "OVERRIDE",
        created["id"],
    )


# --- target overrides, end requests and target history -------------------------------------


@pytest.mark.parametrize(
    ("path", "params", "field"),
    [
        ("target-overrides/", {"kpi": "abc"}, "kpi"),
        ("target-overrides/", {"employee": "1x"}, "employee"),
        ("target-override-end-requests/", {"employee": "abc"}, "employee"),
        ("target-override-end-requests/", {"override": "-1"}, "override"),
        ("target-override-end-requests/", {"status": "MAYBE"}, "status"),
        ("target-history/", {"kpi": "1"}, "configuration"),
        ("target-history/", {"configuration": "RM_KRA", "kpi": "one"}, "kpi"),
    ],
)
def test_listing_filters_refuse_malformed_values(admin_client, path, params, field):
    body = refused(admin_client.get(f"{BASE}/{path}", params), 400, "validation_error")
    assert field in body["fields"]


def test_listing_filters_accept_whole_numbers(admin_client):
    kpi = KPI.objects.get(code="ACCURACY")
    assert (
        ok(admin_client.get(f"{BASE}/target-overrides/", {"kpi": str(kpi.pk), "employee": "1"}))
        == []
    )
    assert (
        ok(
            admin_client.get(
                f"{BASE}/target-override-end-requests/",
                {"override": "1", "employee": "1", "status": "PROPOSED"},
            )
        )
        == []
    )


def test_target_history_of_an_hr_family_needs_hr_authority(admin_client, hr_client):
    kpi = KPI.objects.get(code="ACCURACY")
    params = {"configuration": "HR_KRA", "kpi": str(kpi.pk)}
    refused(admin_client.get(f"{BASE}/target-history/", params), 403, "hr_plan_boss_only")
    refusal = AuditLog.objects.get(action="performance.config.hr_plan_refused")
    assert refusal.new_value == {"attempted": "target_history", "refused": True}
    body = ok(hr_client.get(f"{BASE}/target-history/", params))
    assert (body["configuration"], body["kpi"]) == ("HR_KRA", "ACCURACY")
    assert body["versions"] and all(v["in_plan"] is False for v in body["versions"])


def test_the_retired_direct_end_route_answers_gone(admin_client):
    body = refused(admin_client.post(f"{BASE}/target-overrides/1/end/", {}, format="json"), 410)
    assert body["code"] == "target_override_end_retired"
