"""The isolation guard itself: safe names pass, every unsafe shape is refused. No database is
touched; the names are plain strings."""

import pytest

from tests.db_isolation import isolation_problems

SAFE = [
    ("test_cfs_ops", "cfs_ops", None),  # CI: Django's generated name
    ("test_cfs_ops", "cfs_ops", "test_cfs_ops"),  # the same, pinned
    (
        "test_cfs_int_gp_final_20261120",
        "cfs_int_gp_final_20261120",
        "test_cfs_int_gp_final_20261120",
    ),
    ("test_cfs_fix_mc2_20261119", "cfs_fix_mc2_20261119", None),
]

UNSAFE = [
    ("cfs_ops_test", "cfs_ops", "cfs_ops_test", "protected"),  # the shared local regression DB
    ("cfs_ops_test", "cfs_ops_test", None, "protected"),
    ("test_local", "local", None, "protected"),
    ("test_cfs_ops", "cfs_ops_test", None, "protected"),  # primary is a protected name
    ("cfs_ops", "cfs_ops", None, "primary database"),  # tests on the primary itself
    ("test_cfs_ops", "cfs_ops", "test_other", "configured test name"),
    ("test_production_copy", "cfs_ops", None, "not the test database derived"),  # only a prefix
    ("test_anything", "cfs_ops", None, "not the test database derived"),
    ("cfs_ops_e2e", "cfs_ops", None, "not the test database derived"),  # a normal app database
    ("test_cfs_prod", "cfs_prod", None, "marker"),
    ("test_cfs_staging_db", "cfs_staging_db", None, "marker"),
    ("test_cfs_ops", "", None, "empty"),
    ("", "cfs_ops", None, "empty"),
]


@pytest.mark.parametrize(("effective", "primary", "configured"), SAFE)
def test_the_disposable_test_database_derived_from_the_primary_passes(
    effective, primary, configured
):
    assert isolation_problems(effective, primary, configured) == []


@pytest.mark.parametrize(("effective", "primary", "configured", "reason"), UNSAFE)
def test_every_unsafe_database_is_refused_with_its_reason(effective, primary, configured, reason):
    problems = isolation_problems(effective, primary, configured)
    assert problems and any(reason in p for p in problems), problems
