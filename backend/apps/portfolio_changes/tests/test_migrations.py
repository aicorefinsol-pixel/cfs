"""The four Portfolio phase 1 migrations: the permission and its grant, the reverse guards, and the
schema objects the precheck registers."""

import importlib

import pytest
from django.apps import apps as django_apps
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.db.migrations.loader import MigrationLoader

from apps.accounts import roles
from apps.core.management.commands import cfs_precheck
from apps.portfolio_changes.models import InvestmentProduct, InvestmentProductEvent

pytestmark = pytest.mark.django_db
CODE = "portfolio_changes.manage_products"


def _holders():
    app_label, codename = CODE.split(".")
    permission = Permission.objects.get(content_type__app_label=app_label, codename=codename)
    return sorted(Group.objects.filter(permissions=permission).values_list("name", flat=True))


def test_the_permission_exists_and_only_the_admin_group_holds_it():
    assert _holders() == ["Admin"]
    assert CODE in roles.ROLE_PERMISSIONS[roles.ADMIN]
    others = {name: perms for name, perms in roles.ROLE_PERMISSIONS.items() if name != "Admin"}
    assert all(CODE not in perms for perms in others.values())


def test_a_boss_holds_the_permission_only_through_the_admin_role(make_user):
    boss_only = make_user(roles.BOSS, email="boss-only-pm@example.com")
    assert not boss_only.has_perm(CODE)
    with_admin = make_user(roles.ADMIN, roles.BOSS, email="boss-admin-pm@example.com")
    assert with_admin.has_perm(CODE)  # inherited: the reason every check also excludes the Boss


def test_the_grant_migration_adds_and_removes_exactly_that_grant():
    migration = importlib.import_module("apps.accounts.migrations.0021_manage_products_permission")
    assert migration.ADDED == {"Admin": [CODE]}
    # Re-run against migration-state models, not the live app registry (the permission helper of
    # the role migrations rebuilds permissions through the registry it is given).
    state = MigrationLoader(connection).project_state(
        ("accounts", "0021_manage_products_permission")
    )

    def groups():
        return {
            g.name: sorted(p.codename for p in g.permissions.all()) for g in Group.objects.all()
        }

    before = groups()
    migration.remove_grant(state.apps, None)
    assert _holders() == []
    after = groups()
    assert after["Admin"] == sorted(set(before["Admin"]) - {"manage_products"})
    assert {k: v for k, v in after.items() if k != "Admin"} == {
        k: v for k, v in before.items() if k != "Admin"
    }
    migration.add_grant(state.apps, None)
    migration.add_grant(state.apps, None)  # idempotent
    assert _holders() == ["Admin"]
    assert groups() == before


def test_the_initial_migration_reverse_refuses_while_products_exist(new_product):
    migration = importlib.import_module("apps.portfolio_changes.migrations.0001_initial")
    migration.refuse_reverse_with_data(django_apps, None)  # nothing yet: allowed
    new_product()
    with pytest.raises(RuntimeError, match="cannot be reversed"):
        migration.refuse_reverse_with_data(django_apps, None)
    assert InvestmentProduct.objects.count() == 1


def _names(sql):
    with connection.cursor() as cursor:
        cursor.execute(sql)
        return {row[0] for row in cursor.fetchall()}


def test_the_guards_and_constraints_exist_in_the_database():
    triggers = _names("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")
    assert {
        "portfolio_changes_product_guard",
        "portfolio_changes_product_event_writer",
        "portfolio_changes_product_event_guard",
        "portfolio_changes_product_no_truncate",
        "portfolio_changes_product_event_no_truncate",
    } <= triggers
    constraints = _names("SELECT conname FROM pg_constraint")
    assert {
        "portfolio_product_code_chk",
        "portfolio_product_type_chk",
        "portfolio_product_name_chk",
        "portfolio_product_provider_chk",
        "portfolio_product_plan_chk",
        "portfolio_product_option_chk",
        "portfolio_product_reason_chk",
        "portfolio_product_version_chk",
        "portfolio_product_event_reason_chk",
        "portfolio_product_event_version_chk",
        "portfolio_product_event_action_chk",
    } <= constraints
    assert "portfolio_product_event_version_uniq" in _names("SELECT indexname FROM pg_indexes")


def test_the_precheck_registry_matches_what_the_migrations_create():
    tables = {InvestmentProduct._meta.db_table, InvestmentProductEvent._meta.db_table}
    assert tables <= set(cfs_precheck.NEW_TABLES)
    guards = (
        "portfolio_changes",
        "0006_product_change_guards",
    )  # Package 3 has its own registry test
    cancel = ("portfolio_changes", "0010_cancellation_retry_and_positive_amounts")
    registered = {
        name: key
        for name, key in cfs_precheck.NEW_TRIGGERS.items()
        if name.startswith("portfolio_changes_") and key not in (guards, cancel)
    }
    key = ("portfolio_changes", "0002_integrity_triggers")
    category_key = ("portfolio_changes", "0004_product_category_active_guard")
    assert registered == {
        "portfolio_changes_product_guard": key,
        "portfolio_changes_product_event_writer": key,
        "portfolio_changes_product_event_guard": key,
        "portfolio_changes_product_no_truncate": key,
        "portfolio_changes_product_event_no_truncate": key,
        "portfolio_changes_product_category_active": category_key,  # D-09 (migration 0004)
    }
    triggers = _names("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")
    assert set(registered) <= triggers
    # the same protections are REQUIRED (enabled and the original definition), not just reported
    assert set(cfs_precheck.REQUIRED_TRIGGERS[key]) == {
        n for n, k in registered.items() if k == key
    }
    assert set(cfs_precheck.REQUIRED_TRIGGERS[category_key]) == {
        "portfolio_changes_product_category_active"
    }


def _function_body(sql, header):
    return sql.split(header)[1].split("END $$;")[0].strip()


def test_the_admin_only_guard_migration_chains_and_its_reverse_restores_the_0002_function():
    """D-16 (migration 0003): it replaces ONE function; the reverse puts back exactly the text that
    0002 installed. Static: reads the migration modules, no database."""
    new = importlib.import_module("apps.portfolio_changes.migrations.0003_product_admin_only_guard")
    old = importlib.import_module("apps.portfolio_changes.migrations.0002_integrity_triggers")
    loader = MigrationLoader(None, load=False)
    loader.load_disk()
    key = ("portfolio_changes", "0003_product_admin_only_guard")
    deps = loader.disk_migrations[key].dependencies
    assert ("portfolio_changes", "0002_integrity_triggers") in deps
    assert ("accounts", "0021_manage_products_permission") in deps
    restored = _function_body(
        new.REVERSE, "CREATE OR REPLACE FUNCTION portfolio_changes_product_guard()"
    )
    assert restored == _function_body(
        old.FORWARD, "CREATE FUNCTION portfolio_changes_product_guard()"
    )
    forward = _function_body(
        new.FORWARD, "CREATE OR REPLACE FUNCTION portfolio_changes_product_guard()"
    )
    for fragment in (
        "g.name = 'Boss'",  # still first
        "g.name = 'Admin'",
        "p.codename = 'manage_products'",
        "portfolio_changes.actor_id",
        "the identity columns of a product are immutable",
    ):
        assert fragment in forward, fragment
    assert forward.index("g.name = 'Boss'") < forward.index("g.name = 'Admin'")
    assert new.FORWARD.count("CREATE OR REPLACE FUNCTION") == 1  # one function, nothing else


@pytest.mark.parametrize("name", ["0002_integrity_triggers", "0003_product_admin_only_guard"])
def test_the_reverse_of_the_guard_migrations_refuses_while_product_master_data_exists(
    name, new_product
):
    """D-08 / the 0003 safeguard: data-based (rows, never a flag), refused before anything
    changes."""
    migration = importlib.import_module(f"apps.portfolio_changes.migrations.{name}")
    migration.refuse_reverse_with_data(django_apps, None)  # no data: allowed
    new_product()
    with pytest.raises(RuntimeError, match="cannot be reversed"):
        migration.refuse_reverse_with_data(django_apps, None)
    assert InvestmentProduct.objects.count() == 1 and InvestmentProductEvent.objects.count() == 1


def test_the_reverse_refusal_is_the_last_operation_so_it_runs_first_on_reversal():
    for name in ("0002_integrity_triggers", "0003_product_admin_only_guard"):
        migration = importlib.import_module(f"apps.portfolio_changes.migrations.{name}")
        last = migration.Migration.operations[-1]
        assert last.reverse_code is migration.refuse_reverse_with_data, name


def test_the_category_guard_migration_chains_and_adds_one_insert_trigger():
    new = importlib.import_module(
        "apps.portfolio_changes.migrations.0004_product_category_active_guard"
    )
    loader = MigrationLoader(None, load=False)
    loader.load_disk()
    key = ("portfolio_changes", "0004_product_category_active_guard")
    assert ("portfolio_changes", "0003_product_admin_only_guard") in loader.disk_migrations[
        key
    ].dependencies
    assert "BEFORE INSERT" in new.FORWARD and "UPDATE" not in new.FORWARD
    assert new.FORWARD.count("CREATE FUNCTION") == 1 and new.FORWARD.count("CREATE TRIGGER") == 1
    assert "portfolio_changes_product_category_active" in _names("SELECT tgname FROM pg_trigger")


def test_the_database_holds_the_admin_only_version_of_the_guard():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT prosrc FROM pg_proc WHERE proname = 'portfolio_changes_product_guard'"
        )
        (source,) = [row[0] for row in cursor.fetchall()]
    assert "a product change needs an Admin actor" in source
    assert "a product change needs the manage_products permission" in source


def test_the_module_does_not_touch_other_apps_models():
    """No product of this app is referenced by a model of another app (the redesign adds no link
    to Redemption, Leave, KRA, CRM transactions or the official portfolio metrics) - with ONE
    approved exception: the baseline snapshot lines, SIP mandate lines, positions and SIP mandates
    of
    portfolio_holdings (Phase 2A, Package 2) point at the Product Master record that identifies
    their position."""
    own = {InvestmentProduct, InvestmentProductEvent}
    approved = {
        ("portfolio_holdings", "SnapshotLine", "product"),
        ("portfolio_holdings", "SnapshotMandateLine", "product"),
        # Package 2: the verified position and the SIP mandate master keep the same
        # Product Master identity as the baseline line / mandate line they come from
        ("portfolio_holdings", "HoldingPosition", "product"),
        ("portfolio_holdings", "SipMandate", "product"),
    }
    seen = set()
    for model in django_apps.get_models():
        if model in own or model._meta.app_label == "portfolio_changes":
            continue
        for field in model._meta.get_fields():
            if getattr(field, "related_model", None) in own:
                seen.add((model._meta.app_label, model.__name__, field.name))
    assert seen == approved, seen


# --- 0004 rollback safeguard (owner-approved, data-based)
# ----------------------------------------------------


def test_the_category_guard_reversal_refuses_while_any_product_exists_and_allows_an_empty_table(
    new_product,
):
    migration = importlib.import_module(
        "apps.portfolio_changes.migrations.0004_product_category_active_guard"
    )
    last = migration.Migration.operations[-1]
    assert last.code is migration.migrations.RunPython.noop  # forward behaviour unchanged
    assert last.reverse_code is migration.refuse_reverse_with_data  # runs first on a reversal
    migration.refuse_reverse_with_data(django_apps, None)  # no product yet: allowed
    new_product()
    with pytest.raises(RuntimeError, match="cannot be reversed.*inactive-category"):
        migration.refuse_reverse_with_data(django_apps, None)
    assert InvestmentProduct.objects.count() == 1  # nothing was changed


def test_the_category_guard_safeguard_reads_no_setting_or_flag():
    import inspect

    migration = importlib.import_module(
        "apps.portfolio_changes.migrations.0004_product_category_active_guard"
    )
    source = inspect.getsource(migration.refuse_reverse_with_data)
    assert "settings" not in source and "flags" not in source and "PORTFOLIO_" not in source
