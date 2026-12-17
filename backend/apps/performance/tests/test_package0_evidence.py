"""Package 0: recording evidence (server-side stamps), clone carry-over and recorder ids.

Pure functions with a database-free actor stand-in. Synthetic data only (see package0_support):
a stamp is evidence of WHO recorded WHICH reference, never proof of any business approval.
"""

import copy
from datetime import UTC, datetime

import pytest

from apps.performance import metric_params as mp
from apps.performance.tests import package0_support as p0

# No query is made here; the directory's autouse fixture known_schedule_start (recurring conftest)
# touches the database, as in test_deduction_math.py.
pytestmark = pytest.mark.django_db

NOW = datetime(2026, 10, 18, 6, 30, tzinfo=UTC)
LATER = datetime(2026, 10, 19, 6, 30, tzinfo=UTC)
ACTOR = p0.stub_actor(pk=7, name="Synthetic Recorder")
OTHER = p0.stub_actor(pk=8, name="Another Synthetic Recorder")
CODE = p0.outcome_codes()[0]


class NamelessActor:
    pk = 9

    def get_full_name(self):
        return ""

    def __str__(self):
        return "login-name"


def params(entry, code=CODE):
    return {"definition_version": 1, "outcome_rules": {code: entry}}


def stamp(old, new, actor=ACTOR, now=NOW):
    return mp.stamp_recorded_evidence(old, new, actor=actor, now=now)


def entry_of(result, code=CODE):
    return result["outcome_rules"][code]


# --- recording_needed -------------------------------------------------------------------------


def test_recording_is_needed_for_a_new_final_decision_with_a_reference():
    assert mp.recording_needed({}, params({"status": "COUNTS", "decision_ref": "SYNTHETIC-1"}))
    assert mp.recording_needed({}, params({"status": "NOT_COUNTED", "decision_ref": "SYNTHETIC-1"}))


def test_recording_is_not_needed_without_a_final_status_or_reference():
    for entry in (
        {"status": "PENDING_CONFIRMATION", "decision_ref": "SYNTHETIC-1"},
        {"status": "UNDECIDED"},
        {"status": "COUNTS"},
        {"status": "COUNTS", "decision_ref": "   "},
    ):
        assert not mp.recording_needed({}, params(entry)), entry


def test_recording_is_not_needed_when_nothing_relevant_is_present():
    for new in (
        {},
        {"definition_version": 1},
        {"outcome_rules": []},
        None,
        "x",
        [1],
        params("not-an-entry"),
        params(None),
    ):
        assert not mp.recording_needed({}, new), new


def test_an_unchanged_stamped_entry_needs_no_new_recording():
    old = params({"status": "COUNTS", "decision_ref": "SYNTHETIC-1", **p0.SYNTHETIC_STAMP})
    assert not mp.recording_needed(old, params({"status": "COUNTS", "decision_ref": "SYNTHETIC-1"}))
    # the caller re-sending the stored stamp changes nothing either
    assert not mp.recording_needed(old, copy.deepcopy(old))


def test_a_changed_status_or_reference_needs_a_new_recording():
    old = params({"status": "COUNTS", "decision_ref": "SYNTHETIC-1", **p0.SYNTHETIC_STAMP})
    assert mp.recording_needed(
        old, params({"status": "NOT_COUNTED", "decision_ref": "SYNTHETIC-1"})
    )
    assert mp.recording_needed(old, params({"status": "COUNTS", "decision_ref": "SYNTHETIC-2"}))
    assert mp.recording_needed(old, params({"status": "COUNTS", "decision_ref": "SYNTHETIC-1 "}))


def test_a_final_entry_stored_without_a_stamp_needs_recording_again():
    old = params({"status": "COUNTS", "decision_ref": "SYNTHETIC-1"})
    assert mp.recording_needed(old, params({"status": "COUNTS", "decision_ref": "SYNTHETIC-1"}))


def test_a_caller_supplied_stamp_never_avoids_the_recording_requirement():
    new = params({"status": "COUNTS", "decision_ref": "SYNTHETIC-1", **p0.FORGED_STAMP})
    assert mp.recording_needed({}, new)


def test_a_new_code_is_detected_even_when_other_codes_are_stamped():
    codes = p0.outcome_codes()
    old = {
        "definition_version": 1,
        "outcome_rules": {
            codes[0]: {"status": "COUNTS", "decision_ref": "SYNTHETIC-1", **p0.SYNTHETIC_STAMP}
        },
    }
    new = copy.deepcopy(old)
    new["outcome_rules"][codes[1]] = {"status": "COUNTS", "decision_ref": "SYNTHETIC-2"}
    assert mp.recording_needed(old, new)


# --- stamp_recorded_evidence ------------------------------------------------------------------


def test_the_server_stamps_actor_name_and_time_on_a_new_final_decision():
    result = stamp({}, params({"status": "COUNTS", "decision_ref": "SYNTHETIC-1"}))
    assert entry_of(result) == {
        "status": "COUNTS",
        "decision_ref": "SYNTHETIC-1",
        "recorded_by_user_id": 7,
        "recorded_by": "Synthetic Recorder",
        "recorded_at": "2026-10-18T06:30:00+00:00",
    }


def test_the_actor_name_falls_back_to_str_when_the_full_name_is_blank():
    result = stamp({}, params({"status": "COUNTS", "decision_ref": "R-1"}), actor=NamelessActor())
    assert entry_of(result)["recorded_by"] == "login-name"


def test_caller_supplied_stamp_fields_are_discarded_and_replaced():
    result = stamp(
        {}, params({"status": "COUNTS", "decision_ref": "SYNTHETIC-1", **p0.FORGED_STAMP})
    )
    entry = entry_of(result)
    assert entry["recorded_by_user_id"] == 7 and entry["recorded_by"] == "Synthetic Recorder"
    assert entry["recorded_at"] == "2026-10-18T06:30:00+00:00"
    assert "Forged" not in str(result) and "999999" not in str(result)


def test_caller_supplied_stamps_on_pending_and_incomplete_entries_are_stripped():
    for entry in (
        {"status": "PENDING_CONFIRMATION", "decision_ref": "S-1"},
        {"status": "UNDECIDED"},
        {"status": "COUNTS"},  # final but no reference
        {"status": "COUNTS", "decision_ref": " "},
    ):
        result = stamp({}, params({**entry, **p0.FORGED_STAMP}))
        assert not set(p0.STAMP_KEYS) & set(entry_of(result)), entry


def test_an_unchanged_entry_keeps_the_stored_stamp_whoever_saves():
    old = params({"status": "COUNTS", "decision_ref": "SYNTHETIC-1", **p0.SYNTHETIC_STAMP})
    result = stamp(
        old,
        params({"status": "COUNTS", "decision_ref": "SYNTHETIC-1", **p0.FORGED_STAMP}),
        actor=OTHER,
        now=LATER,
    )
    assert {k: entry_of(result)[k] for k in p0.STAMP_KEYS} == p0.SYNTHETIC_STAMP


def test_a_changed_decision_is_restamped_with_the_new_actor_and_time():
    old = params({"status": "COUNTS", "decision_ref": "SYNTHETIC-1", **p0.SYNTHETIC_STAMP})
    result = stamp(
        old,
        params({"status": "NOT_COUNTED", "decision_ref": "SYNTHETIC-1"}),
        actor=OTHER,
        now=LATER,
    )
    entry = entry_of(result)
    assert (entry["recorded_by_user_id"], entry["recorded_at"]) == (8, "2026-10-19T06:30:00+00:00")


def test_stamping_does_not_touch_the_inputs():
    new = params({"status": "COUNTS", "decision_ref": "SYNTHETIC-1", **p0.FORGED_STAMP})
    before = copy.deepcopy(new)
    stamp({}, new)
    assert new == before


def test_other_parameters_and_malformed_entries_pass_through():
    new = {"definition_version": 1, "extra": {"a": 1}, "outcome_rules": {CODE: "not-an-entry"}}
    assert stamp({}, new) == new
    assert stamp({}, {"definition_version": 1}) == {"definition_version": 1}
    assert stamp({}, "x") == "x"


def test_pending_entries_carry_no_stamp_from_the_actor():
    result = stamp({}, params({"status": "PENDING_CONFIRMATION", "decision_ref": "S-1"}))
    assert entry_of(result) == {"status": "PENDING_CONFIRMATION", "decision_ref": "S-1"}


# --- carry_for_clone --------------------------------------------------------------------------


def test_a_clone_keeps_values_but_resets_final_decisions_to_pending_without_stamps():
    codes = p0.outcome_codes()
    source = {
        "definition_version": 1,
        "outcome_rules": {
            codes[0]: {"status": "COUNTS", "decision_ref": "SYNTHETIC-A", **p0.SYNTHETIC_STAMP},
            codes[1]: {
                "status": "NOT_COUNTED",
                "decision_ref": "SYNTHETIC-B",
                **p0.SYNTHETIC_STAMP,
            },
            codes[2]: {"status": "UNDECIDED"},
            codes[3]: {"status": "PENDING_CONFIRMATION", "decision_ref": "SYNTHETIC-C"},
        },
    }
    result = mp.carry_for_clone(source)
    rules = result["outcome_rules"]
    assert result["definition_version"] == 1
    assert rules[codes[0]] == {
        "status": "PENDING_CONFIRMATION",
        "previous_status": "COUNTS",
        "decision_ref": "SYNTHETIC-A",
    }
    assert rules[codes[1]] == {
        "status": "PENDING_CONFIRMATION",
        "previous_status": "NOT_COUNTED",
        "decision_ref": "SYNTHETIC-B",
    }
    assert rules[codes[2]] == {"status": "UNDECIDED"}
    assert rules[codes[3]] == {"status": "PENDING_CONFIRMATION", "decision_ref": "SYNTHETIC-C"}
    assert not any(set(p0.STAMP_KEYS) & set(entry) for entry in rules.values())


def test_carry_for_clone_does_not_modify_its_input_and_passes_other_shapes_through():
    source = {
        "definition_version": 1,
        "outcome_rules": {CODE: {"status": "COUNTS", "decision_ref": "S", **p0.SYNTHETIC_STAMP}},
    }
    before = copy.deepcopy(source)
    mp.carry_for_clone(source)
    assert source == before
    assert mp.carry_for_clone({}) == {} and mp.carry_for_clone("x") == "x"
    odd = {"definition_version": 1, "outcome_rules": {CODE: "x"}}
    assert mp.carry_for_clone(odd) == odd


# --- recorder_ids -----------------------------------------------------------------------------


def test_recorder_ids_collects_every_integer_stamp_across_lines():
    codes = p0.outcome_codes()
    one = {"outcome_rules": {codes[0]: {"recorded_by_user_id": 3}, codes[1]: {"status": "X"}}}
    two = {
        "outcome_rules": {
            codes[0]: {"recorded_by_user_id": 4},
            codes[1]: {"recorded_by_user_id": 3},
        }
    }
    assert mp.recorder_ids([one, two, {}]) == {3, 4}


def test_recorder_ids_ignores_booleans_strings_floats_and_malformed_values():
    values = [
        None,
        [],
        "x",
        5,
        {"outcome_rules": []},
        {"outcome_rules": "x"},
        {"outcome_rules": {"a": None, "b": "x", "c": [], "d": {}}},
        {
            "outcome_rules": {
                "a": {"recorded_by_user_id": True},
                "b": {"recorded_by_user_id": "5"},
                "c": {"recorded_by_user_id": 5.0},
                "d": {"recorded_by_user_id": None},
                "e": {"recorded_by_user_id": [5]},
            }
        },
    ]
    assert mp.recorder_ids(values) == set()
    assert mp.recorder_ids([]) == set()
    assert mp.recorder_ids(iter([{"outcome_rules": {"a": {"recorded_by_user_id": 11}}}])) == {11}
