# ruff: noqa: F811  (the shared fixture is imported, then used by name as a test argument)
"""Leave Phase 4 requests under REAL concurrency on PostgreSQL: duplicate and overlapping
submissions, competing approvals for one balance, two reviewers deciding one request, approval
racing withdrawal, the day-end sweep racing itself and a revocation, and approval racing an edit of
the official leaving date.

Each worker runs in its own thread with its own database connection and committed transaction; a
barrier makes them start together; every wait has a timeout; the assertions are about the FINAL
state and the stable error each loser receives. Like the other *_concurrency tests this needs
committed data, so it uses transaction=True with serialized_rollback and starts from an empty
database. All values are TEST values."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.db import connection

from apps.core.timeutils import IST
from apps.leave import entitlement_services as ent_svc
from apps.leave import ledger_services as ledger_svc
from apps.leave import perms
from apps.leave import request_services as svc
from apps.leave import requests as rq
from apps.leave.errors import (
    LeaveStateError,
    RequestBalanceChanged,
    RequestBeyondLeavingDate,
    RequestNothingToRevoke,
    RequestOverlap,
)
from apps.leave.models import LeaveLedgerEntry, LeaveRequest, LeaveType
from apps.leave.tests.test_zz_entitlement_concurrency import Y2027, grant, world  # noqa: F401
from apps.leave.tests.test_zz_leave_concurrency import together
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

NOW = datetime(2027, 6, 1, 12, 0, tzinfo=IST)
MON, TUE, WED, THU, FRI = (date(2027, 6, d) for d in (14, 15, 16, 17, 18))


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


@pytest.fixture(autouse=True)
def module_on(settings):
    settings.LEAVE_REQUESTS_ENABLED = True


@pytest.fixture
def cast(world, make_user):
    c = SimpleNamespace(world=world)
    c.user = grant(make_user(email="rc-emp@example.com"), perms.SUBMIT_REQUEST)
    c.emp = EmployeeFactory(full_name="Race Asha", user=c.user, date_of_joining=date(2024, 1, 10))
    reviewer = (perms.REVIEW_REQUEST, perms.REVOKE_REQUEST)
    c.hr = grant(make_user(email="rc-hr@example.com"), *reviewer)
    c.hr2 = grant(make_user(email="rc-hr2@example.com"), *reviewer)
    # the flushed test database has lost the seeded system identity that authors the sweep
    from django.contrib.auth import get_user_model

    get_user_model().objects.get_or_create(
        email=svc.SYSTEM_ACTOR_EMAIL, defaults={"is_active": False}
    )
    return c


def fund(cast, code="CL", **kw):
    row = ent_svc.create_entitlement(
        actor=cast.world.hr,
        employee_id=cast.emp.pk,
        leave_type_code=code,
        year_start=Y2027,
        **kw,
    )
    ent_svc.verify_entitlement(
        actor=cast.world.admin, entitlement_id=row.pk, digest=row.facts_digest
    )


def full(*days):
    return [{"date": d, "slot": rq.FULL} for d in days]


def submit(cast, days, *, key=None, code="CL"):
    return svc.submit_request(
        actor=cast.user,
        leave_type_code=code,
        days=days,
        client_key=key or uuid.uuid4().hex,
        now=NOW,
    )


def balance(cast, code="CL"):
    return ledger_svc.balance_of(cast.emp.pk, LeaveType.objects.get(code=code).pk, Y2027)


def entries(**filters):
    return LeaveLedgerEntry.objects.filter(source_type="LEAVE_REQUEST", **filters)


def ok(results):
    return [r for r in results if not isinstance(r, Exception)]


def failed(results):
    return [r for r in results if isinstance(r, Exception)]


def test_two_pending_requests_competing_for_one_balance_never_overspend_it(cast):
    fund(cast)  # CL 7 days in this module's policy
    first = submit(cast, full(MON, TUE, WED, THU))
    second = submit(cast, full(*(date(2027, 6, d) for d in (21, 22, 23, 24))))  # 4 + 4 > 7
    results = together(
        [
            lambda: svc.approve_request(actor=cast.hr, request_id=first.pk, now=NOW),
            lambda: svc.approve_request(actor=cast.hr2, request_id=second.pk, now=NOW),
        ]
    )
    assert len(ok(results)) == 1 and len(failed(results)) == 1, results
    loser_error = failed(results)[0]
    assert isinstance(loser_error, RequestBalanceChanged) and loser_error.status_code == 409
    winner = ok(results)[0]
    loser = second if winner.pk == first.pk else first
    assert LeaveRequest.objects.get(pk=loser.pk).status == "SUBMITTED"
    assert not entries().filter(source_id=loser.pk).exists()  # nothing of the loser remains
    b = balance(cast)
    assert b.available == Decimal(3) and b.reserved == Decimal(4)


def test_two_reviewers_deciding_one_request_at_once_reserve_it_exactly_once(cast):
    fund(cast)
    row = submit(cast, full(MON, TUE))
    results = together(
        [
            lambda r=r: svc.approve_request(actor=r, request_id=row.pk, now=NOW)
            for r in (cast.hr, cast.hr2, cast.hr, cast.hr2)
        ]
    )
    assert len(ok(results)) == 1, results
    assert all(isinstance(e, LeaveStateError) for e in failed(results))
    assert entries(entry_type="RESERVE").count() == 2 and balance(cast).reserved == Decimal(2)


def test_the_same_submission_posted_at_once_creates_one_request(cast):
    fund(cast)
    results = together([lambda: submit(cast, full(MON), key="same-key") for _ in range(5)])
    assert not failed(results), results
    assert len({r.pk for r in results}) == 1 and LeaveRequest.objects.count() == 1


def test_overlapping_submissions_with_different_keys_have_one_winner(cast):
    fund(cast)
    results = together([lambda n=n: submit(cast, full(MON), key=f"k{n}") for n in range(4)])
    assert len(ok(results)) == 1 and len(failed(results)) == 3, results
    assert all(isinstance(e, RequestOverlap) and e.status_code == 409 for e in failed(results))
    assert LeaveRequest.objects.count() == 1


def test_approval_racing_a_withdrawal_ends_in_one_consistent_state(cast):
    fund(cast)
    row = submit(cast, full(MON, TUE))
    approve_result, withdraw_result = together(
        [
            lambda: svc.approve_request(actor=cast.hr, request_id=row.pk, now=NOW),
            lambda: svc.withdraw_request(actor=cast.user, request_id=row.pk, now=NOW),
        ]
    )
    final = LeaveRequest.objects.get(pk=row.pk)
    if isinstance(approve_result, Exception):  # the withdrawal came first
        assert final.status == "WITHDRAWN" and isinstance(approve_result, LeaveStateError)
        assert entries().count() == 0 and balance(cast).reserved == 0
    else:  # the approval came first; a withdrawal after it is refused
        assert final.status == "APPROVED" and isinstance(withdraw_result, LeaveStateError)
        assert entries(entry_type="RESERVE").count() == 2 and balance(cast).reserved == Decimal(2)


def test_the_day_end_sweep_running_several_times_at_once_consumes_each_day_once(cast):
    fund(cast)
    row = svc.approve_request(
        actor=cast.hr, request_id=submit(cast, full(MON, TUE, WED)).pk, now=NOW
    )
    later = datetime(2027, 6, 20, 1, 0, tzinfo=IST)
    results = together([lambda: svc.consume_ended_days(later) for _ in range(4)])
    assert not failed(results), results
    assert entries(entry_type="CONSUME").count() == 3
    b = balance(cast)
    assert (b.reserved, b.consumed) == (Decimal(0), Decimal(3))
    assert LeaveRequest.objects.get(pk=row.pk).status == "COMPLETED"


def test_a_revocation_racing_the_sweep_releases_or_consumes_a_day_never_both(cast):
    fund(cast)
    row = svc.approve_request(actor=cast.hr, request_id=submit(cast, full(MON)).pk, now=NOW)
    revoke_now = datetime(2027, 6, 14, 23, 0, tzinfo=IST)  # still the leave day
    sweep_now = datetime(2027, 6, 15, 0, 30, tzinfo=IST)  # the day has ended
    revoke_result, sweep_result = together(
        [
            lambda: svc.revoke_days(
                actor=cast.hr2, request_id=row.pk, reason="Need", evidence="R-1", now=revoke_now
            ),
            lambda: svc.consume_ended_days(sweep_now),
        ]
    )
    released = entries(entry_type="RELEASE").count()
    consumed = entries(entry_type="CONSUME").count()
    assert released + consumed == 1, (revoke_result, sweep_result)  # exactly one fate
    b = balance(cast)
    assert (b.reserved, b.available + b.consumed) == (Decimal(0), Decimal(7))
    final = LeaveRequest.objects.get(pk=row.pk)
    if released:
        assert final.status == "REVOKED"
    else:
        assert final.status == "COMPLETED"
        assert isinstance(revoke_result, (RequestNothingToRevoke, LeaveStateError))


def test_an_approval_racing_a_leaving_date_edit_never_leaves_a_half_approved_request(cast):
    fund(cast)
    row = submit(cast, full(MON, TUE, WED))

    def edit():
        from apps.org.models import Employee

        Employee.objects.filter(pk=cast.emp.pk).update(date_of_leaving=TUE)
        return True

    approve_result, _ = together(
        [lambda: svc.approve_request(actor=cast.hr, request_id=row.pk, now=NOW), edit]
    )
    final = LeaveRequest.objects.get(pk=row.pk)
    if isinstance(approve_result, Exception):
        assert isinstance(
            approve_result, RequestBeyondLeavingDate
        )  # the edit was seen: all or nothing
        assert final.status == "SUBMITTED" and entries().count() == 0
    else:
        assert final.status == "APPROVED" and entries(entry_type="RESERVE").count() == 3
