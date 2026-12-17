"""The two Portfolio flags: OFF by default and fail closed. Only the boolean True switches on."""

import pytest
from django.conf import settings as django_settings

from apps.portfolio_changes import flags

NOT_TRUE = [False, None, "", "true", "True", "1", 1, "yes", "on", [], {}, object()]


def test_both_flags_are_off_in_the_shipped_settings():
    assert django_settings.PORTFOLIO_BASELINE_ENABLED is False
    assert django_settings.PORTFOLIO_CHANGES_ENABLED is False
    assert not flags.baseline_enabled() and not flags.changes_enabled()
    assert not flags.switching_enabled() and not flags.unsupported_combination()


@pytest.mark.parametrize("value", NOT_TRUE, ids=repr)
def test_anything_but_the_boolean_true_is_off(settings, value):
    settings.PORTFOLIO_BASELINE_ENABLED = value
    settings.PORTFOLIO_CHANGES_ENABLED = value
    assert flags.baseline_enabled() is False
    assert flags.changes_enabled() is False
    assert flags.switching_enabled() is False


def test_a_missing_setting_is_off(settings):
    del settings.PORTFOLIO_BASELINE_ENABLED
    del settings.PORTFOLIO_CHANGES_ENABLED
    assert flags.baseline_enabled() is False
    assert flags.changes_enabled() is False


@pytest.mark.parametrize(
    ("baseline", "changes", "switching", "unsupported"),
    [
        (False, False, False, False),
        (True, False, False, False),  # baseline-only mode: no switching
        (False, True, False, True),  # unsupported: changes without the baseline
        (True, True, True, False),
    ],
)
def test_switching_needs_both_flags_and_the_unsupported_combination_is_detected(
    settings, baseline, changes, switching, unsupported
):
    settings.PORTFOLIO_BASELINE_ENABLED = baseline
    settings.PORTFOLIO_CHANGES_ENABLED = changes
    assert flags.switching_enabled() is switching
    assert flags.unsupported_combination() is unsupported


def test_the_flags_are_read_at_call_time(settings):
    settings.PORTFOLIO_BASELINE_ENABLED = True
    assert flags.baseline_enabled()
    settings.PORTFOLIO_BASELINE_ENABLED = False
    assert not flags.baseline_enabled()
