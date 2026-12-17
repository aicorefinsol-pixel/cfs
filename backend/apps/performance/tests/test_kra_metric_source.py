"""System-metric components in the KRA configuration (24 Oct 2026 audit).

Root cause pinned here: the backend has always stored and validated METRIC components with an
explicit `metric_code` (the seeded RM_KRA v1 has 16 of them); the editor did not offer the
source. These tests pin the backend contract the editor now relies on: the metric catalogue,
explicit metric references, source-specific validation, activation readiness, and the daily
tracker's target mapping through the component's metric code."""

from datetime import date

import pytest

from apps.accounts import roles
from apps.performance import config_services as svc
from apps.performance import metrics, target_resolution
from apps.performance.models import KPI, KPIComponent, KPIWeight, KPIWeightVersion

pytestmark = pytest.mark.django_db
CATALOGUE = "/api/v1/performance/metric-catalogue/"


def _rm_plan():
    return KPIWeightVersion.objects.get(configuration="RM_KRA", version=1)


def _line(code):
    return KPIWeight.objects.get(weight_version=_rm_plan(), kpi__code=code)


@pytest.fixture
def hr(make_user):
    return make_user(roles.HR, email="hr-metric@example.com")


# --- catalogue --------------------------------------------------------------------------------


def test_the_catalogue_lists_only_implemented_metrics_with_their_semantics(hr, client_for):
    r = client_for(hr).get(CATALOGUE)
    assert r.status_code == 200
    rows = {m["code"]: m for m in r.json()}
    assert sorted(rows) == sorted(metrics.REGISTRY)  # nothing listed that is not implemented
    assert [c for c in rows if c.startswith("RM_")] == [f"RM_R{n:02d}" for n in range(1, 17)]
    for code, row in rows.items():
        assert set(row) == {
            "code",
            "unit",
            "label",
            "description",
            "period",
            "day_measurable",
            "day_note",
        }
        assert row["period"] == "MONTH" and row["description"], code
        assert row["day_measurable"] is (not row["day_note"]), code
    assert rows["RM_R08"]["day_measurable"] is True and rows["RM_R08"]["unit"] == "COUNT"
    assert rows["RM_R10"]["day_measurable"] is False and "pending" in rows["RM_R10"]["day_note"]


def test_the_catalogue_is_for_kra_configuration_readers_only(make_user, client_for):
    rm = make_user(roles.RELATIONSHIP_MANAGER, email="rm-metric@example.com")
    assert client_for(rm).get(CATALOGUE).status_code == 403


# --- the seeded RM plan: explicit references, not labels --------------------------------------


def test_every_seeded_rm_line_has_one_metric_component_with_a_valid_code():
    for line in _rm_plan().weights.select_related("kpi"):
        components = list(line.components.all())
        assert len(components) == 1, line.kpi.code
        component = components[0]
        assert component.source_type == "METRIC"
        assert component.metric_code == line.kpi.metric_code == line.kpi.code
        assert metrics.known(component.metric_code)
        assert component.responsibility_id is None and component.task_scope == ""


def test_seeded_rm_plan_readiness_has_no_source_problems_only_real_configuration_ones():
    problems = svc.plan_readiness(_rm_plan())
    joined = " | ".join(problems)
    assert "unknown system metric" not in joined
    assert "task scope" not in joined and "verification policy" not in joined
    # What really blocks activation (and is never done automatically): placeholders awaiting
    # approval, and the DRAFT benchmark rule and band scheme.
    assert any("placeholder" in p for p in problems)
    assert any("RM_BENCHMARK" in p for p in problems)
    assert any("KRA_BANDS" in p for p in problems)


def test_plan_detail_returns_the_metric_code_of_each_component(hr, client_for):
    plan = _rm_plan()
    body = client_for(hr).get(f"/api/v1/performance/plans/{plan.pk}/").json()
    components = [c for line in body["lines"] for c in line["components"]]
    assert len(components) == 16
    assert {c["source_type"] for c in components} == {"METRIC"}
    assert sorted(c["metric_code"] for c in components) == [f"RM_R{n:02d}" for n in range(1, 17)]


# --- editing through the API ------------------------------------------------------------------


def test_editing_a_metric_component_keeps_its_metric(hr, client_for):
    component = _line("RM_R01").components.get()
    r = client_for(hr).patch(
        f"/api/v1/performance/components/{component.pk}/",
        {"contribution_share": "2"},
        format="json",
    )
    assert r.status_code == 200, r.content
    component.refresh_from_db()
    assert component.source_type == "METRIC" and component.metric_code == "RM_R01"
    r = client_for(hr).patch(
        f"/api/v1/performance/components/{component.pk}/", {"metric_code": "rm_r02"}, format="json"
    )
    assert r.status_code == 200
    component.refresh_from_db()
    assert component.metric_code == "RM_R02"  # normalised, explicit reference


@pytest.mark.parametrize(
    "body, field",
    [
        ({"source_type": "METRIC"}, "metric_code"),  # missing
        ({"source_type": "METRIC", "metric_code": "RM_R99"}, "metric_code"),  # unknown
        (
            {"source_type": "METRIC", "metric_code": "System metric RM_R01"},
            "metric_code",
        ),  # a label
        (
            {"source_type": "MANUAL_ENTRY", "label": "HR check", "metric_code": "RM_R01"},
            "metric_code",
        ),
        ({"source_type": "MANUAL_ACTUAL"}, "label"),
        (
            {"source_type": "METRIC", "metric_code": "RM_R01", "task_scope": "SCHEDULED"},
            "source_type",
        ),
    ],
)
def test_invalid_metric_references_are_refused(hr, client_for, body, field):
    line = _line("RM_R16")
    r = client_for(hr).post(
        f"/api/v1/performance/plan-lines/{line.pk}/components/", body, format="json"
    )
    assert r.status_code == 400, r.content
    assert field in r.json()["fields"]
    assert line.components.count() == 1  # nothing created


def test_a_metric_component_is_created_with_an_explicit_code_and_a_default_label(hr, client_for):
    line = _line("RM_R16")
    r = client_for(hr).post(
        f"/api/v1/performance/plan-lines/{line.pk}/components/",
        {"source_type": "METRIC", "metric_code": "RM_R15"},
        format="json",
    )
    assert r.status_code == 201, r.content
    assert r.json()["metric_code"] == "RM_R15"
    assert r.json()["label"] == metrics.REGISTRY["RM_R15"]["label"]


def test_switching_sources_clears_or_requires_the_metric(hr, client_for):
    component = _line("RM_R03").components.get()
    url = f"/api/v1/performance/components/{component.pk}/"
    refused = client_for(hr).patch(
        url, {"source_type": "MANUAL_ENTRY", "label": "HR score"}, format="json"
    )
    assert refused.status_code == 400 and "metric_code" in refused.json()["fields"]
    ok = client_for(hr).patch(
        url, {"source_type": "MANUAL_ENTRY", "label": "HR score", "metric_code": ""}, format="json"
    )
    assert ok.status_code == 200
    component.refresh_from_db()
    assert (component.source_type, component.metric_code) == ("MANUAL_ENTRY", "")
    back = client_for(hr).patch(
        url, {"source_type": "METRIC", "metric_code": "RM_R03"}, format="json"
    )
    assert back.status_code == 200
    component.refresh_from_db()
    assert (component.source_type, component.metric_code) == ("METRIC", "RM_R03")


# --- activation readiness ---------------------------------------------------------------------


def test_an_unknown_stored_metric_blocks_activation():
    component = _line("RM_R12").components.get()
    KPIComponent.objects.filter(pk=component.pk).update(metric_code="RM_R99")  # legacy bad data
    problems = svc.plan_readiness(_rm_plan())
    assert any("unknown system metric RM_R99" in p for p in problems)


def test_task_and_manual_sources_keep_their_rules(hr):
    from apps.core.errors import FieldValidationError
    from apps.recurring.models import Responsibility

    line = _line("RM_R13")
    responsibility = Responsibility.objects.filter(is_active=True).first()
    assert responsibility is not None  # seeded (OPERATIONS_KRA uses task components)
    with pytest.raises(FieldValidationError):  # a task component still needs its responsibility
        svc.create_component(actor=hr, line=line, source_type="RESPONSIBILITY_TASKS")
    svc.create_component(
        actor=hr, line=line, source_type="RESPONSIBILITY_TASKS", responsibility=responsibility
    )
    svc.create_component(actor=hr, line=line, source_type="MANUAL_ENTRY", label="HR check")
    problems = " | ".join(svc.plan_readiness(_rm_plan()))
    assert "choose the task scope" in problems and "choose the verification policy" in problems


# --- the daily tracker maps targets through the component's metric code -----------------------


def test_target_resolution_uses_the_components_explicit_metric_code(make_user):
    from apps.org.models import Department
    from apps.org.tests.factories import EmployeeFactory
    from apps.performance.tests.test_rm_plan_end_to_end import _activate_rm_plan

    people = {
        "rm": EmployeeFactory(
            user=make_user(roles.RELATIONSHIP_MANAGER, email="rm-t@example.com"),
            department=Department.objects.get(code="RM"),
        ),
        "boss": make_user(roles.ADMIN, roles.BOSS, email="boss-t@example.com"),
        "hr": make_user(roles.HR, email="hr-t@example.com"),
    }
    KPI.objects.filter(code="RM_R08").update(metric_code="")  # only the component names it now
    _activate_rm_plan(people)
    targets = target_resolution.resolve_targets(people["rm"], date(2026, 12, 2))
    assert targets.plan_state == "ACTIVE"
    r08 = targets.for_metric("RM_R08")
    assert r08.state == "CONFIGURED" and r08.basis == "PER_WORKING_DAY"
    assert str(r08.value) == "20.0000"
