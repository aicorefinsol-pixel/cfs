"""The database-isolation contract for tests that run DDL (reverse and re-apply a migration).

The database a test is connected to must be the DISPOSABLE test database that Django derives from
the configured primary one: exactly ``"test_" + primary``. Accepting any name that merely starts
with ``test_`` is not enough (``test_production_copy`` would pass), so the name is compared with
the primary name read from the same ``DATABASE_URL`` the settings use, never guessed.

Two names belong to people, not to the test run, and are refused in every position: the shared
local regression database and the settings-module name."""

from django.db import connection

PROTECTED_NAMES = frozenset({"cfs_ops_test", "test_local"})
PRODUCTION_MARKERS = ("prod", "production", "staging", "live")


def _has_marker(name: str) -> bool:
    return any(part in PRODUCTION_MARKERS for part in name.lower().split("_"))


def isolation_problems(
    effective: str, primary: str, configured_test: str | None = None
) -> list[str]:
    """Everything wrong with running DDL on ``effective``; an empty list means it is a disposable
    test database derived from ``primary``."""
    problems = []
    for label, name in (("effective", effective), ("primary", primary)):
        if not name:
            problems.append(f"the {label} database name is empty")
        elif name in PROTECTED_NAMES:
            problems.append(f"the {label} database {name!r} is protected")
    if not effective or not primary:
        return problems
    if effective == primary:
        problems.append("the effective database is the configured primary database")
    if _has_marker(effective) or _has_marker(primary):
        problems.append("a production or staging marker is part of a database name")
    if effective != f"test_{primary}":
        problems.append(f"{effective!r} is not the test database derived from {primary!r}")
    if configured_test and configured_test != effective:
        problems.append(f"{effective!r} differs from the configured test name {configured_test!r}")
    return problems


def primary_database_name() -> str:
    from config.settings.base import env

    return env.db("DATABASE_URL")["NAME"]


def assert_isolated_test_database() -> None:
    """Fail unless the current connection is the disposable test database (see the module)."""
    settings_dict = connection.settings_dict
    configured = (settings_dict.get("TEST") or {}).get("NAME")
    problems = isolation_problems(settings_dict["NAME"], primary_database_name(), configured)
    assert not problems, "; ".join(problems)
