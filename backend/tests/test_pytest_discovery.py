"""Pytest must collect the real test directories and never import a settings module as a test.

config/settings/test_local.py matches ``python_files``. When pytest imports it, the module pins the
shared test database name to ``cfs_ops_test`` for the whole run, which is how CI came to use the
protected name and fail the database isolation guard. ``testpaths`` in pyproject.toml keeps
discovery to the real test roots. The settings module is still used when it is asked for with
``--ds=config.settings.test_local``."""

import fnmatch
import os
import sys
import tomllib
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
CONFIG = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pytest"][
    "ini_options"
]
EXPLICIT_LOCAL = os.environ.get("DJANGO_SETTINGS_MODULE", "") == "config.settings.test_local"


def _test_files_outside_the_test_roots():
    roots = [BACKEND / p for p in CONFIG["testpaths"]]
    found = []
    for path in BACKEND.rglob("*.py"):
        parts = path.relative_to(BACKEND).parts
        if any(part in {"__pycache__", "node_modules", ".venv", "venv"} for part in parts):
            continue
        if not any(fnmatch.fnmatch(path.name, pattern) for pattern in CONFIG["python_files"]):
            continue
        if not any(root in path.parents for root in roots):
            found.append(path.relative_to(BACKEND).as_posix())
    return sorted(found)


def test_the_test_roots_are_configured_and_exist():
    assert CONFIG["testpaths"] == ["apps", "tests"]
    for root in CONFIG["testpaths"]:
        assert (BACKEND / root).is_dir(), root


def test_the_only_test_named_file_outside_the_test_roots_is_the_local_settings_module():
    # A new test directory must be added to testpaths, or it would silently stop running.
    assert _test_files_outside_the_test_roots() == ["config/settings/test_local.py"]


@pytest.mark.skipif(EXPLICIT_LOCAL, reason="the local settings module is the settings in use")
def test_the_local_settings_module_is_not_imported_by_collection():
    assert "config.settings.test_local" not in sys.modules


@pytest.mark.skipif(EXPLICIT_LOCAL, reason="the local settings module is the settings in use")
def test_the_protected_local_database_name_is_not_pinned_for_the_run():
    from django.conf import settings

    assert (settings.DATABASES["default"].get("TEST") or {}).get("NAME") != "cfs_ops_test"
