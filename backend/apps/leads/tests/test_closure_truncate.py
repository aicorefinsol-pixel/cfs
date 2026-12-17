"""TRUNCATE protection of leads_closure_request (migration 0004).

backend/conftest.py DISABLES this trigger for the whole test session (exactly like the audit_log
TRUNCATE trigger) because transaction=True tests flush every table with TRUNCATE at teardown. These
tests therefore re-enable it inside a rolled-back savepoint and prove that it really blocks."""

import pytest
from django.db import DatabaseError, connection, transaction

from apps.leads.models import LeadClosureRequest

from .test_closure import ask, assign, mine  # noqa: F401  (fixtures)

pytestmark = pytest.mark.django_db

TRIGGER = "leads_closure_request_no_truncate"


def _enable_trigger():
    with connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")  # flush pending deferred FK checks first
        cur.execute(f"ALTER TABLE leads_closure_request ENABLE TRIGGER {TRIGGER}")


def test_truncate_trigger_exists_and_is_a_statement_level_truncate_trigger():
    with connection.cursor() as cur:
        cur.execute(
            "SELECT tgtype FROM pg_trigger WHERE tgname = %s "
            "AND tgrelid = 'leads_closure_request'::regclass",
            [TRIGGER],
        )
        rows = cur.fetchall()
    assert len(rows) == 1
    tgtype = rows[0][0]
    assert tgtype & 32  # TRUNCATE event
    assert tgtype & 2  # BEFORE
    assert not tgtype & 1  # statement level, not row level


@pytest.mark.parametrize(
    "sql",
    [
        "TRUNCATE leads_closure_request",
        "TRUNCATE leads_closure_request RESTART IDENTITY CASCADE",
        "TRUNCATE leads_lead CASCADE",  # cascaded truncate of the parent must be blocked too
    ],
)
def test_enabled_trigger_blocks_truncate_and_keeps_the_rows(  # noqa: F811 (shared fixture)
    client_for,
    rm_emp,
    mine,
    sql,
):
    assert ask(client_for(rm_emp.user), mine).status_code == 201
    assert LeadClosureRequest.objects.count() == 1
    sp = transaction.atomic()
    sp.__enter__()
    try:
        _enable_trigger()
        with pytest.raises(DatabaseError) as exc, transaction.atomic(), connection.cursor() as cur:
            cur.execute(sql)
        # Since 18 Oct clients_conversion references leads_closure_request, so PostgreSQL itself
        # refuses a non-cascading TRUNCATE before the trigger runs; either way nothing is lost,
        # and the cascading forms below still reach (and are stopped by) the trigger.
        assert "cannot be truncated" in str(exc.value) or (
            sql == "TRUNCATE leads_closure_request"
            and "referenced in a foreign key constraint" in str(exc.value)
        )
    finally:
        transaction.set_rollback(True)  # undo the ENABLE (DDL is transactional)
        sp.__exit__(None, None, None)
    assert LeadClosureRequest.objects.count() == 1


def test_trigger_is_disabled_for_the_test_session_only(  # noqa: F811 (shared fixture)
    client_for,
    rm_emp,
    mine,
):
    """Documents the test-only exception: outside the savepoint above the trigger is switched
    off."""
    with connection.cursor() as cur:
        cur.execute("SELECT tgenabled FROM pg_trigger WHERE tgname = %s", [TRIGGER])
        assert cur.fetchone()[0] == "D"
