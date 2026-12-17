"""Execution reference rule (accepted defaults of 2 Nov 2026): ASCII allowlist, trimmed, single
spaces, 1-60 characters, case-insensitive key. No database needed."""

import pytest

from apps.redemptions.references import InvalidReference, clean_reference, reference_key


@pytest.mark.parametrize(
    "raw, cleaned",
    [
        ("UTR123", "UTR123"),
        ("  utr   123 ", "utr 123"),
        ("NEFT/2026-11-06/A#1", "NEFT/2026-11-06/A#1"),
        ("ref_1.2:3", "ref_1.2:3"),
        ("A" * 60, "A" * 60),
    ],
)
def test_allowed_references_are_trimmed_and_collapsed(raw, cleaned):
    assert clean_reference(raw) == cleaned


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "AB;C",
        "AB,C",
        "AB(C)",
        "ABC\tD",
        "ABC\nD",
        "ABC\n",
        "AB\u00a0C",
        "राम123",
        "caf\u00e9",
        "A" * 61,
        "AB\u200bC",
    ],
)
def test_everything_else_is_refused_before_any_normalisation(raw):
    with pytest.raises(InvalidReference):
        clean_reference(raw)


@pytest.mark.parametrize("raw", [None, 123, b"abc", ["a"]])
def test_non_text_is_refused(raw):
    with pytest.raises(InvalidReference):
        clean_reference(raw)


def test_the_key_ignores_case_and_spacing_variants():
    keys = {reference_key(clean_reference(v)) for v in ("UTR 1", "utr  1", " Utr 1 ", "UTR 1")}
    assert keys == {"utr 1"}
    assert reference_key(clean_reference("UTR1")) != reference_key(clean_reference("UTR 1"))


def test_the_message_names_the_offending_characters_only():
    with pytest.raises(InvalidReference) as error:
        clean_reference("AB;C,D")
    assert "';'" in str(error.value) and "','" in str(error.value)
