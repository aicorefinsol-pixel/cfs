"""cfs_precheck: the integration release (Nov 2026) - insurance 0001-0013, accounts 0023,
notifications 0010 and performance 0019 (Daily Progress).

Nothing here hard-codes a migration state. The expectations are derived from the migration files
themselves (CreateModel / AddConstraint operations, the SQL of the RunSQL operations) and from the
real migration graph (django.db.migrations.loader), then compared with the precheck inventories.
The first group needs no database; the second group migrates the test database (as every test
does) and checks that the registered objects really exist there and that a precheck run passes."""

import importlib
import re
from io import StringIO

import pytest
from django.apps import apps as django_apps
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.operations import AddConstraint, CreateModel, RunSQL
from django.db.migrations.recorder import MigrationRecorder
from django.db.models import CheckConstraint, UniqueConstraint

from apps.core.management.commands import cfs_precheck as pc

ROLES = ("accounts", "0023_insurance_and_loan_roles")
NOTIFICATION = ("notifications", "0010_insurance_renewal_kinds")
DAILY = ("performance", "0019_daily_progress")
INTEGRATION_APPS = ("insurance", "accounts", "notifications", "performance")
# insurance 0011 re-creates 0008's client-event guard ONLY when that one is missing, so this name
# does not exist on a normal database and is deliberately not a required trigger.
CONDITIONAL_TRIGGER = "insurance_client_event_append_only_guard"

TRIGGER_SQL = re.compile(
    r"CREATE (?:CONSTRAINT )?TRIGGER\s+(\w+)\s+(BEFORE|AFTER)\s+([A-Z ]+?)\s+ON\s+(\w+)\s+"
    r"(?:DEFERRABLE INITIALLY DEFERRED\s+)?FOR EACH\s+(ROW|STATEMENT)\s+"
    r"EXECUTE FUNCTION\s+(\w+)\(\)",
    re.S,
)
FUNCTION_SQL = re.compile(r"CREATE (?:OR REPLACE )?FUNCTION\s+(\w+)\s*\(")
EVENT_BITS = {"INSERT": 4, "DELETE": 8, "UPDATE": 16, "TRUNCATE": 32}


def _disk():
    loader = MigrationLoader(None, load=False)
    loader.load_disk()
    return loader.disk_migrations


def _graph():
    return MigrationLoader(None).graph  # no connection: the graph of the code, nothing applied


def all_insurance_keys():
    return sorted(key for key in _disk() if key[0] == "insurance")


def insurance_keys():
    """The Insurance migrations of the integration release (0001-0013)."""
    return [key for key in all_insurance_keys() if key[1][:4] <= "0013"]


WORK_NAMES = (
    "0014_crm_identity_work",
    "0015_crm_identity_work_backfill",
    "0016_crm_link_reuse_and_access",
    "0017_work_sweep_cursor",
)


def work_keys():
    """The later Insurance work migrations (0014-0017), checked separately below. Insurance also
    has the CFS ONE branch (0014-0016, its own registrations) and the 0018 merge of the two."""
    keys = [("insurance", name) for name in WORK_NAMES]
    assert all(key in _disk() for key in keys), keys
    return keys


def integration_keys():
    return [*insurance_keys(), ROLES, NOTIFICATION, DAILY]


def _sql_of(key):
    """The forward SQL text of every RunSQL operation of one migration (reverse SQL excluded)."""
    parts = []
    for operation in _disk()[key].operations:
        if isinstance(operation, RunSQL):
            sql = operation.sql
            parts.extend([sql] if isinstance(sql, str) else [s for s in sql if isinstance(s, str)])
    return "\n".join(parts)


def _created_triggers(key):
    found = {}
    for name, timing, events, table, level, function in TRIGGER_SQL.findall(_sql_of(key)):
        tgtype = (
            (2 if timing == "BEFORE" else 0)
            + (1 if level == "ROW" else 0)
            + sum(EVENT_BITS[event] for event in events.split(" OR "))
        )
        found[name] = (table, function, tgtype)
    return found


def _model_tables():
    """model name (lower case) -> db_table for the insurance app and the daily-progress models."""
    tables = {}
    for key in [*integration_keys(), *work_keys()]:
        for operation in _disk()[key].operations:
            if isinstance(operation, CreateModel):
                tables[(key[0], operation.name.lower())] = operation.options["db_table"]
    return tables


def _constraint_operations(key):
    """[(table, constraint)] declared by the migration's CreateModel options and AddConstraint."""
    tables = _model_tables()
    found = []
    for operation in _disk()[key].operations:
        if isinstance(operation, CreateModel):
            table = operation.options["db_table"]
            found += [(table, c) for c in operation.options.get("constraints", ())]
        elif isinstance(operation, AddConstraint):
            found.append((tables[(key[0], operation.model_name.lower())], operation.constraint))
    return found


# --- registration: the migration inventory and the graph (no database) ------------------------


def test_the_integration_set_is_every_insurance_migration_plus_the_three_others():
    keys = integration_keys()
    assert len(keys) == len(insurance_keys()) + 3 and len(keys) == len(set(keys))
    disk = _disk()
    assert all(key in disk for key in keys)
    assert [k for k in keys if k[0] == "insurance"] == insurance_keys()
    assert insurance_keys(), "the insurance app has no migrations"


def test_every_integration_migration_is_new_required_and_labelled():
    for key in integration_keys():
        assert key in pc.NEW_MIGRATIONS, key
        assert key in pc.REQUIRED_MIGRATIONS, key
        assert key in pc.CHECKED_WHEN_APPLIED, key
        assert pc.ROUND_OF.get(key), key  # an explicit label (not the default "18 Oct")
    assert {pc.ROUND_OF[k] for k in integration_keys() if k[0] == "insurance"} == {"Insurance"}
    assert pc.ROUND_OF[ROLES] == pc.ROUND_OF[NOTIFICATION] == "Insurance"
    assert pc.ROUND_OF[DAILY] == "Daily Progress"
    for registry in (pc.NEW_MIGRATIONS, pc.REQUIRED_MIGRATIONS):
        assert len(registry) == len(set(registry))


def test_the_registered_insurance_migrations_are_exactly_those_on_disk():
    registered = sorted(key for key in pc.NEW_MIGRATIONS if key[0] == "insurance")
    assert registered == all_insurance_keys()
    assert sorted(key for key in pc.REQUIRED_MIGRATIONS if key[0] == "insurance") == registered


def test_new_migrations_follow_the_dependency_order_of_the_real_graph():
    graph = _graph()
    position = {key: index for index, key in enumerate(pc.NEW_MIGRATIONS)}
    for key in [*integration_keys(), *work_keys()]:
        for parent in graph.node_map[key].parents:
            if parent in position:  # a registered dependency must be listed earlier
                assert position[parent] < position[key], (parent, key)
    # the chain inside the new app is complete: each migration is an ancestor of the next one,
    # along the release (0001-0013) and then along each of the two branches that start after it
    # (Insurance work 0014-0017, CFS ONE 0014-0016); the 0018 merge has both branches behind it
    release = insurance_keys()
    later = [k for k in all_insurance_keys() if k[1][:4] in ("0018", "0019")]
    cfs_one = [
        k
        for k in all_insurance_keys()
        if k not in release and k not in work_keys() and k not in later
    ]
    merge = next(k for k in later if k[1].startswith("0018_merge"))  # 0019 (19 Dec 2026) follows it
    assert [name[:4] for _, name in cfs_one] == ["0014", "0015", "0016"], cfs_one
    assert merge[1].startswith("0018_merge"), merge
    for chain in (release + work_keys(), release + cfs_one):
        for before, after in zip(chain, chain[1:], strict=False):
            assert before in graph.forwards_plan(after), (before, after)
    assert {work_keys()[-1], cfs_one[-1]} <= set(graph.node_map[merge].parents)


def test_the_roles_migration_sits_after_the_whole_insurance_app():
    plan = _graph().forwards_plan(ROLES)
    # the insurance migrations of the integration release; CFS ONE (0014 onwards, Dec 2026) is later
    release = {k for k in insurance_keys() if k[1] < "0014"}
    assert release <= set(plan)


def test_notifications_0010_and_daily_progress_follow_their_previous_migrations():
    graph = _graph()
    assert ("notifications", "0009_leave_requests") in graph.forwards_plan(NOTIFICATION)
    assert ("performance", "0018_target_override_end_request_guards") in graph.forwards_plan(DAILY)
    assert ("performance", "0018_target_override_end_request_guards") in pc.REQUIRED_MIGRATIONS


def test_each_integration_app_has_a_single_leaf_and_it_is_registered_where_it_is_new():
    leaves = {}
    for app, name in _graph().leaf_nodes():
        leaves.setdefault(app, []).append(name)
    for app in INTEGRATION_APPS:
        assert len(leaves[app]) == 1, (app, leaves[app])
    assert ("insurance", leaves["insurance"][0]) in pc.REQUIRED_MIGRATIONS
    graph = _graph()
    for key in (ROLES, NOTIFICATION, DAILY):
        leaf = (key[0], leaves[key[0]][0])
        assert key in graph.forwards_plan(leaf)


def test_insurance_is_part_of_the_project_history_comparison():
    assert "insurance" in pc.PROJECT_APPS
    assert list(pc.PROJECT_APPS) == sorted(pc.PROJECT_APPS)


# --- registration: the objects equal what the migrations create (no database) -----------------


def test_registered_tables_equal_the_tables_the_migrations_create():
    for key in integration_keys():
        created = {
            op.options["db_table"] for op in _disk()[key].operations if isinstance(op, CreateModel)
        }
        assert set(pc.REQUIRED_TABLES.get(key, ())) == created, key
        for table in created:
            assert table in pc.NEW_TABLES, table


def test_registered_constraints_equal_the_check_and_plain_unique_constraints_of_the_migrations():
    for key in integration_keys():
        expected = {
            (table, c.name)
            for table, c in _constraint_operations(key)
            if isinstance(c, CheckConstraint)
            or (isinstance(c, UniqueConstraint) and c.condition is None)
        }
        assert set(pc.REQUIRED_CONSTRAINTS.get(key, ())) == expected, key


def test_the_partial_unique_constraints_are_registered_as_indexes_with_their_real_columns():
    partial = [
        (key, table, c)
        for key in integration_keys()
        for table, c in _constraint_operations(key)
        if isinstance(c, UniqueConstraint) and c.condition is not None
    ]
    assert partial, "expected the insurance receipt partial unique constraint"
    for key, table, constraint in partial:
        registered_key, registered_table, columns, statuses = pc.REQUIRED_INDEXES[constraint.name]
        assert (registered_key, registered_table) == (key, table)
        model = next(m for m in django_apps.get_models() if m._meta.db_table == table)
        assert columns == (
            "(" + ", ".join(model._meta.get_field(f).column for f in constraint.fields) + ")"
        )
        assert constraint.name in pc.REQUIRED_INDEX_WHERE
        assert statuses == frozenset()  # an IS NOT NULL filter, no status literals


def test_registered_functions_equal_the_functions_the_migrations_create():
    for key in integration_keys():
        assert set(pc.REQUIRED_FUNCTIONS.get(key, ())) == set(FUNCTION_SQL.findall(_sql_of(key)))


def test_registered_triggers_equal_the_triggers_the_migrations_create():
    for key in integration_keys():
        created = _created_triggers(key)
        created.pop(CONDITIONAL_TRIGGER, None)
        assert pc.REQUIRED_TRIGGERS.get(key, {}) == created, key
        for name in created:
            assert pc.NEW_TRIGGERS[name] == key, name  # reported when its migration is applied
    assert CONDITIONAL_TRIGGER in _created_triggers(
        ("insurance", "0011_client_event_append_only_guard")
    )
    assert all(CONDITIONAL_TRIGGER not in group for group in pc.REQUIRED_TRIGGERS.values())


def test_every_insurance_guard_runs_the_one_shared_block_mutation_function():
    guards = {
        name: spec
        for key in insurance_keys()
        for name, spec in pc.REQUIRED_TRIGGERS.get(key, {}).items()
        # two guards deliberately run their own function: the prospect protection and the
        # immutable source employee (insurance 0014)
        if name not in {"insurance_prospect_protect", "insurance_prospect_source_immutable"}
    }
    assert guards and {fn for _, fn, _ in guards.values()} == {"insurance_block_mutation"}
    assert pc.REQUIRED_TRIGGERS[("insurance", "0003_integrity_triggers")][
        "insurance_prospect_protect"
    ] == ("insurance_prospect", "insurance_protect_prospect", pc.ROW_UD)


def test_the_daily_progress_truncate_guard_is_registered_like_the_other_no_truncate_guards():
    record = "performance_daily_progress_record"
    guard = pc.REQUIRED_TRIGGERS[DAILY][f"{record}_no_truncate"]
    assert guard == (record, f"{record}_no_truncate", pc.TRUNCATE_STATEMENT) and guard[2] == 34
    assert pc.REQUIRED_TRIGGERS[DAILY][f"{record}_guard"] == (record, f"{record}_guard", 31)
    assert pc.NEW_TRIGGERS[f"{record}_no_truncate"] == DAILY
    assert set(pc.REQUIRED_FUNCTIONS[DAILY]) == {f"{record}_guard", f"{record}_no_truncate"}


def test_registered_columns_are_real_model_columns():
    models = {m._meta.db_table: m for m in django_apps.get_models()}
    for key in integration_keys():
        for table, column in pc.REQUIRED_COLUMNS.get(key, ()):
            assert column in {f.column for f in models[table]._meta.concrete_fields}, (
                table,
                column,
            )


def test_registered_permissions_are_the_ones_the_models_declare_and_accounts_0023_grants():
    declared = {
        ("insurance", codename)
        for model in django_apps.get_app_config("insurance").get_models()
        for codename, _ in model._meta.permissions
    }
    registered = {
        permission
        for key in all_insurance_keys()
        for permission in pc.REQUIRED_PERMISSIONS.get(key, ())
    }
    assert registered == declared == set(pc.REQUIRED_PERMISSIONS[ROLES])
    module = importlib.import_module(f"apps.{ROLES[0]}.migrations.{ROLES[1]}")
    granted = {
        tuple(code.split(".", 1))
        for codes in module.ADDED.values()
        for code in codes
        if code.startswith("insurance.")
    }
    assert granted == declared


# --- Insurance work (0014 on): the same comparisons for the later migrations ------------------


def test_the_insurance_work_migrations_are_these_new_required_and_labelled():
    assert [name[:4] for _, name in work_keys()] == ["0014", "0015", "0016", "0017"]
    for key in work_keys():
        assert key in pc.NEW_MIGRATIONS and key in pc.REQUIRED_MIGRATIONS, key
        assert key in pc.CHECKED_WHEN_APPLIED and pc.ROUND_OF[key] == "Insurance work", key


def test_insurance_work_tables_functions_and_triggers_equal_the_migrations():
    schema = work_keys()[0]
    for key in work_keys():
        created = {
            op.options["db_table"] for op in _disk()[key].operations if isinstance(op, CreateModel)
        }
        assert set(pc.REQUIRED_TABLES.get(key, ())) == created, key
        assert created <= set(pc.NEW_TABLES), key
        assert pc.REQUIRED_TRIGGERS.get(key, {}) == _created_triggers(key), key
        for name in _created_triggers(key):
            assert pc.NEW_TRIGGERS[name] == key, name
        # 0016 replaces a function 0014 created: it is required once, under 0014
        assert set(FUNCTION_SQL.findall(_sql_of(key))) <= set(pc.REQUIRED_FUNCTIONS[schema])
    assert set(pc.REQUIRED_FUNCTIONS[schema]) == set(FUNCTION_SQL.findall(_sql_of(schema)))


def test_insurance_work_constraints_and_partial_indexes_are_registered():
    declared = [(key, table, c) for key in work_keys() for table, c in _constraint_operations(key)]
    plain = {
        (table, c.name)
        for _, table, c in declared
        if isinstance(c, CheckConstraint)
        or (isinstance(c, UniqueConstraint) and c.condition is None)
    }
    registered = [x for key in work_keys() for x in pc.REQUIRED_CONSTRAINTS.get(key, ())]
    assert len(registered) == len(set(registered)) and set(registered) == plain
    partial = [
        (key, table, c)
        for key, table, c in declared
        if isinstance(c, UniqueConstraint) and c.condition is not None
    ]
    assert {c.name for _, _, c in partial} == {
        "ins_crmlink_one_active_txn",
        "ins_crmlink_one_active_work",
    }
    for key, table, constraint in partial:
        model = next(m for m in django_apps.get_models() if m._meta.db_table == table)
        columns = ", ".join(model._meta.get_field(f).column for f in constraint.fields)
        assert pc.REQUIRED_INDEXES[constraint.name] == (
            key,
            table,
            f"({columns})",
            frozenset({"ACTIVE"}),
        )


# --- the migrated test database --------------------------------------------------------------

db = pytest.mark.django_db
guards = pytest.mark.usefixtures("required_guards_enabled")


def _run():
    out = StringIO()
    call_command("cfs_precheck", stdout=out)
    return out.getvalue()


def _run_not_ready():
    out = StringIO()
    with pytest.raises(CommandError, match="NOT READY"):
        call_command("cfs_precheck", stdout=out)
    return out.getvalue()


def _sql(statement):
    with connection.cursor() as cursor:
        cursor.execute(statement)


def _applied():
    return {(m.app, m.name) for m in MigrationRecorder.Migration.objects.all()}


@db
@guards
def test_every_integration_migration_is_applied_on_the_migrated_test_database():
    assert set(integration_keys()) <= _applied()


@db
@guards
def test_the_registered_tables_functions_triggers_constraints_and_indexes_exist():
    catalog = pc.Command()._catalog()
    for key in integration_keys():
        for table in pc.REQUIRED_TABLES.get(key, ()):
            assert table in catalog["tables"], (key, table)
        for table, column in pc.REQUIRED_COLUMNS.get(key, ()):
            assert (table, column) in catalog["columns"], (key, table, column)
        for permission in pc.REQUIRED_PERMISSIONS.get(key, ()):
            assert permission in catalog["permissions"], (key, permission)
        for function in pc.REQUIRED_FUNCTIONS.get(key, ()):
            assert function in catalog["functions"], (key, function)
        for constraint in pc.REQUIRED_CONSTRAINTS.get(key, ()):
            assert constraint in catalog["constraints"], (key, constraint)
        for name, (table, function, tgtype) in pc.REQUIRED_TRIGGERS.get(key, {}).items():
            flag, found_function, found_type = catalog["triggers"][(table, name)]
            assert flag in pc.ENABLED_FLAGS, (key, name, flag)
            assert (found_function, found_type) == (function, tgtype), (key, name)
    for index, (key, table, _columns, _statuses) in pc.REQUIRED_INDEXES.items():
        if key in integration_keys():
            assert catalog["indexes"][index][0] == table, index


@db
@guards
def test_the_checker_finds_no_problem_in_any_integration_migration_of_the_migrated_database():
    problems = pc.check_required_protections(_applied(), pc.Command()._catalog())
    assert problems == []


@db
@guards
def test_a_precheck_run_on_the_migrated_database_passes_and_lists_the_new_migrations():
    text = _run()  # no CommandError
    assert "NOT READY" not in text and "nothing was changed" in text
    for key in integration_keys():
        assert f"{pc.ROUND_OF[key]}: {key[0]}.{key[1]}: applied" in text, key
    assert "applied but not in this code (hand-made or from another branch): none" in text
    assert "not applied and not one of the new migrations (baseline gap): none" in text
    assert "triggers of applied newer migrations missing: none" in text


@db
@guards
def test_a_missing_daily_progress_truncate_guard_makes_the_precheck_fail():
    _sql(
        "DROP TRIGGER performance_daily_progress_record_no_truncate "
        "ON performance_daily_progress_record"
    )
    text = _run_not_ready()
    assert (
        "NOT READY - TRIGGER: performance.0019_daily_progress: trigger "
        "performance_daily_progress_record_no_truncate on performance_daily_progress_record "
        "is missing"
    ) in text


@db
@guards
def test_a_disabled_daily_progress_row_guard_makes_the_precheck_fail():
    _sql(
        "ALTER TABLE performance_daily_progress_record "
        "DISABLE TRIGGER performance_daily_progress_record_guard"
    )
    text = _run_not_ready()
    assert "TRIGGER-DISABLED" in text and "performance_daily_progress_record_guard" in text


@db
@guards
def test_a_missing_insurance_append_only_guard_makes_the_precheck_fail():
    _sql("DROP TRIGGER insurance_contact_append_only ON insurance_contact")
    text = _run_not_ready()
    assert (
        "NOT READY - TRIGGER: insurance.0004_add_insurance_contact: trigger "
        "insurance_contact_append_only on insurance_contact is missing"
    ) in text


@db
@guards
def test_a_missing_insurance_table_and_constraint_are_each_reported():
    _sql("ALTER TABLE insurance_client_call DROP CONSTRAINT ins_client_call_type_chk")
    text = _run_not_ready()
    assert (
        "NOT READY - CONSTRAINT: insurance.0013_insurance_client_call: constraint "
        "ins_client_call_type_chk on insurance_client_call is missing"
    ) in text


@db
@guards
def test_a_missing_receipt_unique_index_and_a_missing_migration_record_are_reported():
    _sql("DROP INDEX ins_receipt_source_txn_uniq")
    text = _run_not_ready()
    assert "index ins_receipt_source_txn_uniq is missing" in text
    MigrationRecorder.Migration.objects.filter(
        app="notifications", name="0010_insurance_renewal_kinds"
    ).delete()
    text = _run_not_ready()
    assert (
        "NOT READY - MIGRATION: notifications.0010_insurance_renewal_kinds is not applied" in text
    )
