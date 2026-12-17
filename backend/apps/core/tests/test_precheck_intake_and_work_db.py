"""cfs_precheck against the migrated test database, for RM Add Client (clients 0009), the CRM
deferred-check intake (crm 0006) and Insurance work (insurance 0014-0017): each required trigger,
function, constraint, index, column and migration record, when missing, disabled or altered, makes
the precheck NOT READY with a message that names it. PostgreSQL DDL is transactional, so each
change is rolled back with its test (same approach as test_precheck_integration_release.py).

Not covered by design: the precheck compares the BODY of the Portfolio functions only; for these
three groups it checks that the function exists, the trigger exists, is enabled and is the
trigger the migration created."""

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder

from apps.core.management.commands import cfs_precheck as pc

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("required_guards_enabled")]

GROUPS = (pc.CI_INTAKE, pc.CRM_INTAKE, pc.IW_SCHEMA)
TRIGGERS = [(key, name, spec) for key in GROUPS for name, spec in pc.REQUIRED_TRIGGERS[key].items()]
IDS = [name for _, name, _ in TRIGGERS]


def _label(key):
    return f"{key[0]}.{key[1]}"


def _sql(statement):
    with connection.cursor() as cursor:
        cursor.execute(statement)


def _run_not_ready():
    out = StringIO()
    with pytest.raises(CommandError, match="NOT READY"):
        call_command("cfs_precheck", stdout=out)
    return out.getvalue()


def test_the_migrated_database_is_ready_for_these_groups():
    out = StringIO()
    call_command("cfs_precheck", stdout=out)  # no CommandError
    assert "NOT READY" not in out.getvalue()


def test_the_three_groups_register_what_the_migrations_created():
    assert len(pc.REQUIRED_TRIGGERS[pc.CI_INTAKE]) == 13
    assert len(pc.REQUIRED_TRIGGERS[pc.CRM_INTAKE]) == 2
    assert len(pc.REQUIRED_TRIGGERS[pc.IW_SCHEMA]) == 3
    for key in (*GROUPS, pc.IW_REUSE, pc.IW_CURSOR, pc.IW_BACKFILL, pc.IW_NOTICE, pc.CI_SOURCE):
        assert key in pc.REQUIRED_MIGRATIONS


@pytest.mark.parametrize("key, name, spec", TRIGGERS, ids=IDS)
def test_a_missing_trigger_is_reported(key, name, spec):
    _sql(f"DROP TRIGGER {name} ON {spec[0]}")
    text = _run_not_ready()
    assert f"NOT READY - TRIGGER: {_label(key)}: trigger {name} on {spec[0]} is missing" in text


@pytest.mark.parametrize("key, name, spec", TRIGGERS, ids=IDS)
def test_a_disabled_trigger_is_reported(key, name, spec):
    _sql(f"ALTER TABLE {spec[0]} DISABLE TRIGGER {name}")
    text = _run_not_ready()
    assert "TRIGGER-DISABLED" in text and name in text and "DISABLED" in text


@pytest.mark.parametrize(
    "drop, create, expected",
    [
        (
            "DROP TRIGGER crm_transaction_intake_guard ON crm_transaction_intake",
            "CREATE TRIGGER crm_transaction_intake_guard BEFORE UPDATE OR DELETE "
            "ON crm_transaction_intake FOR EACH ROW "
            "EXECUTE FUNCTION crm_transaction_intake_guard()",
            "has trigger type 27 instead of 31",
        ),
        (
            "DROP TRIGGER insurance_work_event_append_only ON insurance_work_event",
            "CREATE TRIGGER insurance_work_event_append_only BEFORE INSERT OR UPDATE OR DELETE "
            "ON insurance_work_event FOR EACH ROW EXECUTE FUNCTION insurance_block_mutation()",
            "has trigger type 31 instead of 27",
        ),
        (
            "DROP TRIGGER crm_transaction_intake_no_truncate ON crm_transaction_intake",
            "CREATE TRIGGER crm_transaction_intake_no_truncate BEFORE TRUNCATE "
            "ON crm_transaction_intake FOR EACH STATEMENT "
            "EXECUTE FUNCTION crm_transaction_intake_guard()",
            "runs crm_transaction_intake_guard() instead of crm_transaction_intake_no_truncate()",
        ),
    ],
    ids=["event-type", "append-only-type", "wrong-function"],
)
def test_an_altered_trigger_is_reported(drop, create, expected):
    _sql(drop)
    _sql(create)
    text = _run_not_ready()
    assert "NOT READY - TRIGGER-DEFINITION" in text and expected in text


@pytest.mark.parametrize(
    "function",
    ["insurance_crm_link_guard", "insurance_work_item_guard", "crm_transaction_intake_guard"],
)
def test_a_missing_guard_function_is_reported(function):
    _sql(f"DROP FUNCTION {function}() CASCADE")  # its triggers go with it
    text = _run_not_ready()
    assert f"function {function}() is missing" in text
    assert "NOT READY - TRIGGER" in text


def test_a_missing_constraint_index_and_column_are_each_reported():
    _sql("ALTER TABLE insurance_crm_link DROP CONSTRAINT ins_crmlink_source_chk")
    _sql("DROP INDEX ins_crmlink_one_active_txn")
    _sql("ALTER TABLE insurance_work_item DROP COLUMN last_swept_at")
    text = _run_not_ready()
    assert "constraint ins_crmlink_source_chk on insurance_crm_link is missing" in text
    assert "index ins_crmlink_one_active_txn is missing" in text
    assert "column insurance_work_item.last_swept_at is missing" in text


def test_a_missing_intake_constraint_and_permission_are_reported():
    _sql("ALTER TABLE crm_transaction_intake DROP CONSTRAINT crm_intake_independent_chk")
    _sql(
        "DELETE FROM auth_group_permissions WHERE permission_id IN "
        "(SELECT id FROM auth_permission WHERE codename = 'add_own_client')"
    )
    _sql("DELETE FROM auth_permission WHERE codename = 'add_own_client'")
    text = _run_not_ready()
    assert "constraint crm_intake_independent_chk on crm_transaction_intake is missing" in text
    assert "add_own_client" in text


@pytest.mark.parametrize("key", [*GROUPS, pc.IW_BACKFILL, pc.IW_REUSE, pc.IW_CURSOR, pc.IW_NOTICE])
def test_a_missing_migration_record_is_reported(key):
    MigrationRecorder.Migration.objects.filter(app=key[0], name=key[1]).delete()
    text = _run_not_ready()
    assert f"NOT READY - MIGRATION: {_label(key)} is not applied" in text
