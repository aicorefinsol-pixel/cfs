"""Package 0: the parameter-schema registry and the R08 outcome-rule schema.

Database-free: lines and components are small stand-ins. All decision references are synthetic
and no status below is a business mapping (see package0_support).
"""

from decimal import Decimal

import pytest

from apps.performance import metric_params as mp
from apps.performance.tests import package0_support as p0

# No query is made here; the directory's autouse fixture known_schedule_start (recurring conftest)
# touches the database, as in test_deduction_math.py.
pytestmark = pytest.mark.django_db

CODES = p0.outcome_codes()
TARGET = Decimal("20")


def activation(params, *, target=TARGET, components=None):
    comps = [p0.metric_component()] if components is None else components
    return mp.line_activation_problems(p0.stub_line(params, target), comps)


def integrity(params, *, components=None):
    comps = [p0.metric_component()] if components is None else components
    return mp.line_integrity_problems(p0.stub_line(params), comps)


def params_with(rules, **extra):
    return {"definition_version": 1, "outcome_rules": rules, **extra}


def joined(problems) -> str:
    return " | ".join(problems)


# --- registry ----------------------------------------------------------------------------------


def test_registry_knows_only_r08_version_1():
    assert mp.schema_for("RM_R08", 1) is not None
    for code, version in [
        ("RM_R08", 2),
        ("RM_R08", 0),
        ("RM_R08", True),
        ("RM_R08", "1"),
        ("RM_R08", None),
        ("RM_R08", 1.0),
        ("RM_R01", 1),
        ("", 1),
    ]:
        assert mp.schema_for(code, version) is None, (code, version)


def test_a_complete_stamped_rule_set_has_no_problems():
    assert activation(params_with(p0.synthetic_rules(stamped=True))) == []


def test_empty_parameters_mean_no_check_at_all():
    assert activation({}) == [] and integrity({}) == []
    assert activation(None) == [] and mp.line_activation_problems(p0.stub_line({}), []) == []


# --- unknown schema / version / component -----------------------------------------------------


def test_unknown_definition_version_is_rejected():
    problems = activation({"definition_version": 2, "outcome_rules": {}})
    assert "No parameter schema for RM_R08" in joined(problems)
    assert "No parameter schema for RM_R08" in joined(
        integrity({"definition_version": 2, "outcome_rules": {}})
    )


def test_parameters_on_a_metric_without_a_schema_are_rejected():
    problems = activation(params_with({}), components=[p0.metric_component("RM_R01")])
    assert "No parameter schema for RM_R01" in joined(problems)


@pytest.mark.parametrize(
    "components",
    [
        [],
        [p0.metric_component(), p0.metric_component()],
        [type("C", (), {"source_type": "MANUAL_ENTRY", "metric_code": ""})()],
    ],
)
def test_parameters_need_exactly_one_metric_component(components):
    problems = activation(params_with(p0.synthetic_rules(stamped=True)), components=components)
    assert "exactly one system-metric component" in joined(problems)


# --- malformed structures never raise ---------------------------------------------------------

MALFORMED = [
    [1],
    "text",
    5,
    {1: 2},
    {"definition_version": 1, "extra": 1},
    {"outcome_rules": {}},
    {"definition_version": None},
    {"definition_version": True},
    {"definition_version": "1"},
    {"definition_version": 1.5},
    {"definition_version": 0},
    {"definition_version": -3},
    {"definition_version": [1]},
    {"definition_version": {"a": 1}},
    params_with([]),
    params_with("x"),
    params_with(None),
    params_with(5),
    params_with({CODES[0]: None}),
    params_with({CODES[0]: "x"}),
    params_with({CODES[0]: []}),
    params_with({CODES[0]: {}}),
    params_with({CODES[0]: {"status": ["COUNTS"]}}),
    params_with({CODES[0]: {"status": {"a": 1}}}),
    params_with({CODES[0]: {"status": 5}}),
    params_with({CODES[0]: {"status": "COUNTS", "decision_ref": 5}}),
    params_with({CODES[0]: {"status": "COUNTS", "x": 1.5}}),
    params_with({CODES[0]: {"status": "COUNTS", "decision_ref": ["a"]}}),
    params_with({"NOT_A_CODE": {"status": "COUNTS"}}),
    params_with({CODES[0]: {"status": "COUNTS", "recorded_at": 7}}),
    params_with({CODES[0]: {"status": "COUNTS", "recorded_by_user_id": [1]}}),
]


@pytest.mark.parametrize("params", MALFORMED)
def test_malformed_parameters_give_problems_and_never_raise(params):
    assert activation(params), params
    assert integrity(params), params


def test_clean_metric_params_rejects_malformed_values_with_value_error():
    for bad in (
        [1],
        "text",
        5,
        {"definition_version": 0},
        {"definition_version": True},
        {"definition_version": "1"},
        {"definition_version": 1.5},
        {"outcome_rules": {}},
        {"definition_version": 1, "a": 1.5},
    ):
        with pytest.raises(ValueError):
            mp.clean_metric_params(bad)


def test_clean_metric_params_accepts_valid_and_empty_values():
    assert mp.clean_metric_params(None) == {} and mp.clean_metric_params("") == {}
    assert mp.clean_metric_params({}) == {}
    value = {"definition_version": 1, "anything": {"nested": [1, "a", None, True]}}
    assert mp.clean_metric_params(value) == value


# --- R08 shape --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "entry, fragment",
    [
        ({"status": "MAYBE"}, "status must be one of"),
        ({"status": "COUNTS", "decision_ref": ""}, "decision_ref must be text"),
        ({"status": "COUNTS", "decision_ref": "   "}, "decision_ref must be text"),
        ({"status": "COUNTS", "decision_ref": "x" * 201}, "decision_ref must be text"),
        ({"status": "COUNTS", "decision_ref": 5}, "decision_ref must be text"),
        ({"status": "COUNTS", "previous_status": "UNDECIDED"}, "previous_status must be one of"),
        ({"status": "COUNTS", "recorded_by_user_id": True}, "recorded_by_user_id"),
        ({"status": "COUNTS", "recorded_by_user_id": 0}, "recorded_by_user_id"),
        ({"status": "COUNTS", "recorded_by_user_id": "1"}, "recorded_by_user_id"),
        ({"status": "COUNTS", "recorded_by": "  "}, "recorded_by must be text"),
        ({"status": "COUNTS", "recorded_at": "not a time"}, "recorded_at must be an ISO"),
        ({"status": "COUNTS", "unknown_key": 1}, "use only"),
    ],
)
def test_r08_entry_shape_problems(entry, fragment):
    problems = integrity(params_with({CODES[0]: entry}))
    assert fragment in joined(problems)


def test_r08_unknown_code_and_unknown_parameter_are_reported():
    problems = joined(integrity(params_with({"NOT_A_CODE": {"status": "COUNTS"}}, other=1)))
    assert "NOT_A_CODE is not a call-outcome code" in problems
    assert "Unknown parameter" in problems


def test_integrity_check_is_shape_only_so_unsettled_rules_are_not_a_problem():
    assert integrity(params_with(p0.synthetic_rules(status="PENDING_CONFIRMATION"))) == []
    assert integrity(params_with({})) == []


# --- R08 completeness at activation -----------------------------------------------------------


@pytest.mark.parametrize("code", CODES)
def test_every_call_outcome_code_is_required(code):
    rules = p0.synthetic_rules(stamped=True)
    del rules[code]
    assert f"no rule recorded for {code}" in joined(activation(params_with(rules)))


@pytest.mark.parametrize("status", ["PENDING_CONFIRMATION", "UNDECIDED"])
def test_unsettled_rules_block_activation(status):
    rules = p0.synthetic_rules(stamped=True)
    rules[CODES[0]]["status"] = status
    problems = joined(activation(params_with(rules)))
    assert f"{CODES[0]}: still {status}" in problems


def test_a_final_rule_without_a_decision_reference_blocks_activation():
    rules = p0.synthetic_rules(stamped=True)
    del rules[CODES[0]]["decision_ref"]
    assert "record the decision-register reference" in joined(activation(params_with(rules)))


@pytest.mark.parametrize("key", p0.STAMP_KEYS)
def test_a_final_rule_without_the_system_stamp_blocks_activation(key):
    rules = p0.synthetic_rules(stamped=True)
    del rules[CODES[0]][key]
    assert "not stamped by the system" in joined(activation(params_with(rules)))


def test_a_reference_alone_does_not_satisfy_activation():
    rules = p0.synthetic_rules(stamped=False)  # final statuses and references, but no stamp
    problems = joined(activation(params_with(rules)))
    assert problems.count("not stamped by the system") == len(CODES)


@pytest.mark.parametrize("target", [None, Decimal("0"), Decimal("-1")])
def test_the_daily_maximum_must_be_set_and_positive(target):
    problems = activation(params_with(p0.synthetic_rules(stamped=True)), target=target)
    assert "daily maximum" in joined(problems)


def test_a_positive_target_is_accepted():
    assert activation(params_with(p0.synthetic_rules(stamped=True)), target=Decimal("0.0001")) == []


def test_shape_problems_stop_completeness_checks_from_running():
    problems = activation(params_with([]), target=None)
    assert joined(problems) == "outcome_rules must be an object keyed by call-outcome code."


# --- HR H05 parameters on a combined multi-metric line -----------------------------------------

H05_PARAMS = {"definition_version": 1, "monthly_target": 12, "min_attendees": 10}
H05_COMPONENTS = [
    p0.metric_component("HR_H05"),
    p0.metric_component("HR_H01"),
    p0.metric_component("HR_H02"),
    p0.metric_component("HR_H06"),
    p0.metric_component("HR_H03"),
    p0.metric_component("HR_H07"),
    p0.metric_component("HR_H04"),
]


def test_h05_params_resolve_to_the_unique_h05_component_on_a_multi_metric_line():
    assert mp.metric_component(H05_COMPONENTS, H05_PARAMS).metric_code == "HR_H05"
    assert activation(H05_PARAMS, components=H05_COMPONENTS) == []
    assert integrity(H05_PARAMS, components=H05_COMPONENTS) == []


def test_incomplete_h05_params_still_resolve_and_report_missing_fields():
    params = {"definition_version": 1}
    problems = joined(activation(params, components=H05_COMPONENTS))
    assert "monthly_target is required" in problems
    assert "min_attendees is required" in problems
    # Draft integrity is shape-only; completeness is checked when activating.
    assert integrity(params, components=H05_COMPONENTS) == []


@pytest.mark.parametrize(
    "components",
    [
        H05_COMPONENTS[1:],  # the H05 metric is absent
        [
            p0.metric_component("HR_H05"),
            p0.metric_component("HR_H05"),
            p0.metric_component("HR_H01"),
        ],
    ],
)
def test_multi_metric_h05_params_fail_closed_without_one_unique_h05_component(components):
    problems = activation(H05_PARAMS, components=components)
    assert "exactly one system-metric component" in joined(problems)


def test_r08_params_still_select_the_r08_metric_when_other_metrics_share_the_line():
    components = [
        p0.metric_component("HR_H05"),
        p0.metric_component("RM_R08"),
        p0.metric_component("HR_H01"),
    ]
    params = params_with(p0.synthetic_rules(stamped=True))
    assert mp.metric_component(components, params).metric_code == "RM_R08"
    assert activation(params, components=components) == []


def test_h05_multi_metric_line_digest_uses_the_h05_metric_code():
    from types import SimpleNamespace

    target = Decimal("95")
    line = SimpleNamespace(
        pk=701,
        kpi=SimpleNamespace(code="HR_BUSINESS_CONTRIBUTION"),
        metric_params=H05_PARAMS,
        target_value=target,
        target_basis="PER_MONTH",
        components=SimpleNamespace(all=lambda: H05_COMPONENTS),
    )
    per_line, manifest, digest = mp.compute_digests([line])
    expected = mp.line_digest(
        metric_code="HR_H05",
        metric_params=H05_PARAMS,
        target_value=target,
        target_basis="PER_MONTH",
    )
    assert per_line == {701: expected}
    assert manifest == {"HR_BUSINESS_CONTRIBUTION": expected}
    assert digest == mp.plan_digest(manifest)
