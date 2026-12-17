"""TEST-ONLY helper (Round 3). A few older tests simulate data the application can no longer
produce - e.g. a month finalized before the 50% cap rule existed, or deductions that point at
another plan version. performance 0010 makes the database refuse such edits, so those tests
switch the specific guard trigger off for the simulation step only, inside the test's own
transaction (rolled back afterwards). Production code never does this."""

from contextlib import contextmanager

from django.db import connection

MONTHLY = ("performance_monthly", "performance_monthly_finalized_guard")
KPI_SCORE = ("performance_monthly_kpi_score", "performance_monthly_kpi_score_finalized_guard")
DEDUCTIONS = (
    "performance_deduction_application",
    "performance_deduction_application_r3_append_only",
)


@contextmanager
def guards_off(*guards):
    # ALTER TABLE is refused while deferred constraint checks are pending: run them first.
    with connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
        for table, trigger in guards:
            cur.execute(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}")
        cur.execute("SET CONSTRAINTS ALL DEFERRED")
    try:
        yield
    finally:
        with connection.cursor() as cur:
            cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
            for table, trigger in guards:
                cur.execute(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}")
            cur.execute("SET CONSTRAINTS ALL DEFERRED")
