"""The two Portfolio feature flags (Phase 1). Both are OFF unless the setting is exactly True: a
missing, empty, mistyped or non-boolean value is OFF (the pattern of LEAVE_REQUESTS_ENABLED).

- PORTFOLIO_BASELINE_ENABLED gates only baseline management: the Product Master, and later the
  baseline snapshots, their independent verification and reconciliation.
- PORTFOLIO_CHANGES_ENABLED gates RM proposals, Admin decisions, Operations instructions and
  execution - but only together with the baseline flag (see switching_enabled).

Nothing is activated by merging code; every flag is read at call time, so a test can set it."""

from django.conf import settings


def _on(name: str) -> bool:
    return getattr(settings, name, False) is True


def baseline_enabled() -> bool:
    return _on("PORTFOLIO_BASELINE_ENABLED")


def changes_enabled() -> bool:
    return _on("PORTFOLIO_CHANGES_ENABLED")


def switching_enabled() -> bool:
    """New switching workflows need BOTH flags: they act on verified holdings, which exist only
    through baseline management."""
    return baseline_enabled() and changes_enabled()


def unsupported_combination() -> bool:
    """Changes on while the baseline is off: switching stays closed (switching_enabled is False)
    and cfs_precheck reports the configuration."""
    return changes_enabled() and not baseline_enabled()
