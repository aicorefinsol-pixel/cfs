"""Phase 5, package 4: the outflow ledger under real concurrency. Executions verified, voided and
reported on at the same time are each counted exactly once, a report never fails or double-counts
while the writers run, and the final figures equal the committed state. Like the other concurrency
tests, committed data is needed (django_db(transaction=True)); a module fixture empties the
database first and restores the seeded data afterwards."""

import threading
from datetime import date
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

from apps.crm import flows
from apps.redemptions.tests.exec_helpers import rec, verify, void
from apps.redemptions.tests.pu_helpers import approved_request_for, verified_execution

pytestmark = [
    pytest.mark.django_db(transaction=True, serialized_rollback=True),
    pytest.mark.usefixtures("open_recording"),
]


@pytest.fixture(scope="module", autouse=True)
def _start_from_an_empty_database(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        call_command(
            "flush",
            interactive=False,
            inhibit_post_migrate=True,
            reset_sequences=False,
            verbosity=0,
        )
    yield
    with django_db_blocker.unblock():
        call_command(
            "flush",
            interactive=False,
            inhibit_post_migrate=True,
            reset_sequences=False,
            verbosity=0,
        )
        seeded = getattr(connection, "_test_serialized_contents", None)
        if seeded:
            connection.creation.deserialize_db_from_string(seeded)
        else:
            call_command("flush", interactive=False, reset_sequences=False, verbosity=0)


def _together(jobs):
    barrier = threading.Barrier(len(jobs), timeout=30)
    results = []

    def run(job):
        try:
            barrier.wait()
            results.append(job())
        except Exception as error:  # noqa: BLE001 - reported by the assertions
            results.append(error)
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(job,)) for job in jobs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(120)
    return results


def _errors(results):
    return [r for r in results if isinstance(r, Exception)]


def _report(user):
    return flows.report(user, start_date=date(2026, 1, 1), end_date=timezone.localdate())


def test_verifications_a_void_and_reports_together_count_each_execution_once(
    kyc_client, rm_emp, ops_a, ops_b, ops_c, admin_user, settings
):
    settings.REDEMPTIONS_ENABLED = True
    handlers = (ops_a, ops_b, ops_c)
    doomed = verified_execution(rm_emp, kyc_client, handlers, "UTR CO0", amount="5000")
    pending = []
    for n, amount in enumerate(("10000", "20000", "30000"), start=1):
        req = approved_request_for(rm_emp, kyc_client, ops_a)
        pending.append(rec(ops_b, req, amount, f"UTR CO{n}"))
    jobs = [lambda ex=ex: verify(ops_c, ex) for ex in pending]
    jobs += [lambda: void(ops_b, doomed), lambda: _report(admin_user), lambda: _report(admin_user)]
    results = _together(jobs)
    assert not _errors(results), results
    for result in results:  # a report taken mid-flight is a consistent snapshot
        if isinstance(result, dict) and "outflows" in result:
            out = result["outflows"]
            assert (
                out["count"]
                == len(out["transactions"])
                == len({t["id"] for t in out["transactions"]})
            )
    final = _report(admin_user)["outflows"]
    assert final["count"] == 3 and Decimal(final["total"]) == Decimal("60000")
    assert {t["reference"] for t in final["transactions"]} == {"UTR CO1", "UTR CO2", "UTR CO3"}
    assert doomed.pk not in {t["id"] for t in final["transactions"]}  # the void left the totals
