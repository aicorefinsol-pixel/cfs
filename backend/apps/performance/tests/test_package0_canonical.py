"""Package 0: canonical serialization, deterministic SHA-256 digests and decimal normalisation.

Pure functions, no database. The expected texts and digests are written out by hand here (and
hashed with hashlib), so these tests pin the reviewed format and not just today's implementation.
"""

import hashlib
from decimal import Decimal

import pytest

from apps.performance import metric_params as mp

# No query is made here; the directory's autouse fixture known_schedule_start (recurring conftest)
# touches the database, as in test_deduction_math.py.
pytestmark = pytest.mark.django_db


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- canonical JSON ---------------------------------------------------------------------------


def test_schema_tag_is_literally_the_first_key():
    assert mp.canonical_json("tag", {"b": 1, "a": 2}) == '{"schema":"tag","a":2,"b":1}'


def test_keys_are_sorted_at_every_level_and_lists_keep_their_order():
    text = mp.canonical_json("t", {"z": {"y": 1, "x": [3, 1, 2]}, "a": {"d": True, "c": None}})
    assert text == '{"schema":"t","a":{"c":null,"d":true},"z":{"x":[3,1,2],"y":1}}'


def test_no_whitespace_and_non_ascii_text_stays_utf8():
    text = mp.canonical_json("t", {"k": "é ₹"})
    assert text == '{"schema":"t","k":"é ₹"}'
    assert " " not in text.replace("é ₹", "")


def test_booleans_and_integers_are_not_confused():
    assert mp.canonical_json("t", {"a": True, "b": 1, "c": False, "d": 0}) == (
        '{"schema":"t","a":true,"b":1,"c":false,"d":0}'
    )


def test_tuples_serialise_like_lists():
    assert mp.canonical_json("t", {"a": (1, 2)}) == '{"schema":"t","a":[1,2]}'


@pytest.mark.parametrize(
    "bad",
    [
        {"a": 1.5},
        {"a": float("nan")},
        {"a": Decimal("1")},
        {1: "x"},
        {"a": {1, 2}},
        {"a": object()},
        {"a": {"b": [1, {"c": 2.0}]}},
    ],
)
def test_ambiguous_values_are_rejected(bad):
    with pytest.raises(ValueError):
        mp.canonical_json("t", bad)


def test_the_schema_key_is_reserved():
    with pytest.raises(ValueError):
        mp.canonical_json("t", {"schema": "x"})


# --- line digest -------------------------------------------------------------------------------

PARAMS = {
    "definition_version": 1,
    "outcome_rules": {
        "B_CODE": {"status": "UNDECIDED"},
        "A_CODE": {"status": "PENDING_CONFIRMATION"},
    },
}


def digest(**overrides):
    kwargs = dict(
        metric_code="RM_R08",
        metric_params=PARAMS,
        target_value=Decimal("20.0000"),
        target_basis="PER_WORKING_DAY",
    )
    kwargs.update(overrides)
    return mp.line_digest(**kwargs)


def test_line_digest_matches_the_reviewed_format_known_answer():
    expected = (
        '{"schema":"cfs.metric-params.v1","definition_version":1,"metric_code":"RM_R08",'
        '"params":{"outcome_rules":{"A_CODE":{"status":"PENDING_CONFIRMATION"},'
        '"B_CODE":{"status":"UNDECIDED"}}},"target_basis":"PER_WORKING_DAY",'
        '"target_value":"20"}'
    )
    assert digest() == sha(expected)


def test_digest_is_hex_sha256_and_stable():
    first, second = digest(), digest()
    assert first == second and len(first) == 64 and int(first, 16) >= 0


def test_digest_ignores_key_insertion_order():
    shuffled = {
        "outcome_rules": {
            "A_CODE": {"status": "PENDING_CONFIRMATION"},
            "B_CODE": {"status": "UNDECIDED"},
        },
        "definition_version": 1,
    }
    assert digest(metric_params=shuffled) == digest()


@pytest.mark.parametrize(
    "change",
    [
        {"metric_code": "RM_R01"},
        {"metric_params": {**PARAMS, "definition_version": 2}},
        {
            "metric_params": {
                "definition_version": 1,
                "outcome_rules": {"A_CODE": {"status": "COUNTS"}},
            }
        },
        {"target_value": Decimal("21")},
        {"target_value": None},
        {"target_basis": "PER_MONTH"},
    ],
)
def test_digest_changes_with_each_covered_field(change):
    assert digest(**change) != digest()


def test_digest_is_independent_of_the_decimal_scale():
    assert digest(target_value=Decimal("20")) == digest(target_value=Decimal("20.0000"))
    assert digest(target_value="20.00") == digest()


# --- plan digest -------------------------------------------------------------------------------


def test_plan_digest_is_sorted_by_kpi_code_and_matches_the_format():
    expected = '{"schema":"cfs.plan-params.v1","lines":[["A","y"],["B","x"]]}'
    assert mp.plan_digest({"B": "x", "A": "y"}) == sha(expected)
    assert mp.plan_digest({"A": "y", "B": "x"}) == mp.plan_digest({"B": "x", "A": "y"})


def test_plan_digest_of_an_empty_manifest_is_empty():
    assert mp.plan_digest({}) == ""


def test_plan_digest_changes_when_any_line_digest_changes():
    assert mp.plan_digest({"A": "1"}) != mp.plan_digest({"A": "2"})
    assert mp.plan_digest({"A": "1"}) != mp.plan_digest({"B": "1"})


# --- decimal normalisation ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "value, text",
    [
        ("20", "20"),
        ("20.0", "20"),
        ("20.0000", "20"),
        (Decimal("20.0000"), "20"),
        (20, "20"),
        ("0.50", "0.5"),
        ("0", "0"),
        ("0.0000", "0"),
        ("-0", "0"),
        ("-0.00", "0"),
        ("1E+3", "1000"),
        ("1234.5600", "1234.56"),
        ("-5.10", "-5.1"),
        ("0.0001", "0.0001"),
        ("100", "100"),
        ("1E-4", "0.0001"),
    ],
)
def test_decimal_text_is_plain_and_independent_of_scale(value, text):
    assert mp.decimal_text(value) == text


def test_decimal_text_of_none_is_none():
    assert mp.decimal_text(None) is None


@pytest.mark.parametrize("value", [1.5, 20.0, float("nan")])
def test_decimal_text_rejects_floats(value):
    with pytest.raises(ValueError):
        mp.decimal_text(value)
