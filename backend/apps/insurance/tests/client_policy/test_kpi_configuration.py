"""P6: the Insurance child-metric configuration is manageable through the KRA configuration workflow
(component target / direction / benchmark), placeholder targets never activate without an approval
reference, the parent weights stay fixed, and the common I15-I18 weight is not a dead editable
field."""

from decimal import Decimal

import pytest

from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.performance import config_services as svc
from apps.performance.models import KPIComponent, KPIWeightVersion, ScoringRule
from apps.sourcing import services as sourcing_services
from apps.sourcing.models import CommonTarget

pytestmark = pytest.mark.django_db
REF = "Approved by Hemant Sharma, management review 5 Dec 2026"


@pytest.fixture
def plan():
    return KPIWeightVersion.objects.get(
        configuration="INS_KRA", name="Insurance KRA (Role Guide I01-I18)"
    )


def _child(plan, code):
    return next(
        c
        for c in KPIComponent.objects.filter(plan_line__weight_version=plan)
        if c.label.startswith(code)
    )


def test_a_child_target_direction_and_benchmark_can_be_edited_and_are_audited(plan, admin_user):
    c = _child(plan, "I09")
    rule = ScoringRule.objects.get(code="INS_BENCHMARK")
    svc.update_component(
        actor=admin_user,
        component=c,
        target_value=Decimal("10"),
        direction="HIGHER",
        scoring_rule=rule,
    )
    c.refresh_from_db()
    assert (
        c.target_value == Decimal("10") and c.direction == "HIGHER" and c.scoring_rule_id == rule.pk
    )
    event = AuditLog.objects.filter(
        action="performance.config.component_updated", entity_id=str(c.pk)
    ).latest("id")
    assert (
        Decimal(event.old_value["target_value"]) == 8
        and Decimal(event.new_value["target_value"]) == 10
    )


def test_a_benchmark_or_direction_needs_a_target_and_bad_values_are_refused(plan, admin_user):
    c = _child(plan, "I09")
    with pytest.raises(FieldValidationError) as e2:
        svc.update_component(actor=admin_user, component=c, target_value=None)
    assert (
        "scoring_rule" in e2.value.fields
    )  # the benchmark stays on the child, so clearing the target is refused
    with pytest.raises(FieldValidationError):
        svc.update_component(actor=admin_user, component=c, target_value=Decimal("-1"))
    with pytest.raises(FieldValidationError):
        svc.update_component(actor=admin_user, component=c, direction="SIDEWAYS")
    with pytest.raises(FieldValidationError):
        svc.update_component(actor=admin_user, component=c, target_value=Decimal("1.00001"))
    c.refresh_from_db()
    assert c.target_value == Decimal("8")


def test_the_component_api_exposes_and_edits_the_target_fields(plan, admin_client):
    c = _child(plan, "I14")
    got = admin_client.get(f"/api/v1/performance/components/{c.pk}/")
    assert got.status_code == 200, got.content
    assert (
        got.json()["target_value"] is not None
        and got.json()["scoring_rule"]["code"] == "INS_BENCHMARK"
    )
    ok = admin_client.patch(
        f"/api/v1/performance/components/{c.pk}/",
        {"target_value": "3", "direction": "HIGHER"},
        format="json",
    )
    assert ok.status_code == 200, ok.content
    assert Decimal(ok.json()["target_value"]) == Decimal("3")
    bad = admin_client.patch(
        f"/api/v1/performance/components/{c.pk}/", {"direction": "SIDEWAYS"}, format="json"
    )
    assert bad.status_code == 400 and "direction" in bad.json()["fields"]


def test_a_non_admin_cannot_edit_a_child_target(plan, make_user, client_for):
    from apps.accounts import roles

    other = make_user(roles.EMPLOYEE, email="plain@example.com")
    c = _child(plan, "I09")
    assert client_for(other).patch(
        f"/api/v1/performance/components/{c.pk}/",
        {"target_value": "9", "direction": "HIGHER"},
        format="json",
    ).status_code in (403, 404)


def test_placeholder_lines_block_activation_until_cleared_with_an_approval_reference(
    plan, admin_user
):
    flagged = [w for w in plan.weights.all() if w.target_is_placeholder]
    assert flagged, "the seeded Insurance plan carries placeholder (dagger) targets"
    assert any("placeholder" in p for p in svc.plan_activation_problems(plan))
    line = flagged[0]
    with pytest.raises(FieldValidationError) as exc:
        svc.update_plan_line(actor=admin_user, line=line, target_is_placeholder=False)
    assert "placeholder_approval_reference" in exc.value.fields
    line.refresh_from_db()
    assert line.target_is_placeholder
    svc.update_plan_line(
        actor=admin_user, line=line, target_is_placeholder=False, placeholder_approval_reference=REF
    )
    line.refresh_from_db()
    assert not line.target_is_placeholder
    cleared = AuditLog.objects.get(
        action="performance.config.line_placeholder_cleared", entity_id=str(line.pk)
    )
    assert cleared.context["placeholder_approval_reference"] == REF


def test_parent_weights_are_fixed_and_not_changed_by_editing_children(plan, admin_user):
    before = {w.pk: w.weight for w in plan.weights.all()}
    svc.update_component(
        actor=admin_user,
        component=_child(plan, "I01"),
        target_value=Decimal("96"),
        direction="HIGHER",
    )
    svc.update_component(
        actor=admin_user, component=_child(plan, "I10"), contribution_share=Decimal("0.5")
    )
    svc.update_component(actor=admin_user, component=_child(plan, "I09"), target_value=Decimal("9"))
    assert {w.pk: w.weight for w in plan.weights.all()} == before
    assert sum(before.values()) == Decimal("10.000")


def test_the_common_target_weight_is_fixed_and_cannot_be_set_through_the_api(
    admin_client, admin_user
):
    from datetime import date

    refused = admin_client.post(
        "/api/v1/sourcing/targets/",
        {
            "code": "I15",
            "effective_from": "2099-01-01",
            "target_value": "1000000",
            "weight": "0.5",
            "reason": "x",
        },
        format="json",
    )
    assert (
        refused.status_code == 400 and "weight" in refused.json()["fields"]
    )  # not editable: it is part of the approved plan
    res = admin_client.post(
        "/api/v1/sourcing/targets/",
        {"code": "I15", "effective_from": "2099-01-01", "target_value": "1000000", "reason": "x"},
        format="json",
    )
    assert res.status_code == 201, res.content
    assert res.json()["weight"] == "0.125"
    with pytest.raises(TypeError):
        sourcing_services.set_target(
            actor=admin_user,
            code="I15",
            effective_from=date(2099, 4, 1),
            target_value=1,
            weight=Decimal("0.4"),
        )
    assert {t.weight for t in CommonTarget.objects.all()} == {Decimal("0.125")}


def test_i15_to_i18_actual_scoring_points_are_the_normalised_child_shares_of_the_one_point_parent(
    plan,
):
    """The guide's 0.125 is a SHARE. Scoring normalises shares over the parent line, so each of the
        four
    common lines is worth 1.00 x 0.125 / 0.500 = 0.25 points (the four together = the 1.00
    parent)."""
    line = next(w for w in plan.weights.select_related("kpi") if w.kpi.code == "INS_REVENUE")
    kids = list(line.components.all())
    total = sum(c.contribution_share for c in kids)
    points = {c.label[:3]: line.weight * c.contribution_share / total for c in kids}
    assert sorted(points) == ["I15", "I16", "I17", "I18"]
    assert set(points.values()) == {Decimal("0.25")} and sum(
        points.values()
    ) == line.weight == Decimal("1.00")
    assert {c.metric_code for c in kids} == {"INS_I15", "INS_I16", "INS_I17", "INS_I18"}
