"""Policy-number reservation under real concurrency (2 Nov 2026; Q2 + safeguards 1-8).

Real PostgreSQL, transaction=True, every worker thread on its OWN database connection
(Django gives each thread a separate connection; closed in `finally`). Nothing is mocked: the
"hold" tests keep transaction A open after it has reserved and written a number, prove from
pg_locks that transaction B is WAITING on the policy-number advisory lock (namespace 7202), then
commit A and check that B gets the controlled 409 from the reservation check itself (with the
conflicting policy id), not a database error. The barrier tests start both writers together.

pytest-django runs transactional tests after the others and flushes migration-seeded rows, so
this module creates what it needs itself (as test_zz_concurrency.py does)."""

import threading
import time
from datetime import date

import pytest
from django.db import connection, transaction

from apps.insurance import client_policy_services as svc
from apps.insurance.errors import PolicyNumberInUse
from apps.insurance.models import (
    InsuranceOption,
    InsurancePolicy,
    InsurancePolicyTerm,
    OptionKind,
)

pytestmark = pytest.mark.django_db(transaction=True)

LOCK_NAMESPACE = 7202


def _qualified_user(email):
    from django.contrib.auth.models import Group, Permission

    from apps.accounts import roles
    from apps.accounts.tests.factories import UserFactory
    from apps.org.models import Department
    from apps.org.tests.factories import EmployeeFactory

    group, _ = Group.objects.get_or_create(name=roles.INSURANCE)
    group.permissions.add(
        Permission.objects.get(content_type__app_label="insurance", codename="access_prospects")
    )
    department, _ = Department.objects.get_or_create(code="INS", defaults={"name": "Insurance"})
    user = UserFactory(email=email)
    user.groups.add(group)
    EmployeeFactory(user=user, email=email, department=department)
    return user


@pytest.fixture
def world():
    first, second = _qualified_user("pn-1@example.com"), _qualified_user("pn-2@example.com")
    health = InsuranceOption.objects.create(
        kind=OptionKind.INSURANCE_TYPE, code="PN_HEALTH", label="Health"
    )
    company = svc.create_company(actor=first, data={"name": "Concurrency Insurer"})
    # Assigned-only model: each user may only write on their own client, so client i belongs to
    # user i (the policy NUMBER stays globally unique across users, which is what is raced).
    clients = [
        svc.create_client(actor=user, data={"name": f"Client {i}", "mobile": f"98000000{i:02d}"})
        for i, user in enumerate((first, second))
    ]
    return {"users": (first, second), "type": health, "company": company, "clients": clients}


def _policy_data(world, client_index, number, start=date(2026, 1, 1), expiry=date(2026, 12, 31)):
    return {
        "client": world["clients"][client_index].pk,
        "company": world["company"].pk,
        "insurance_type": world["type"].pk,
        "policy_number": number,
        "premium_amount": "10000",
        "premium_frequency": "ANNUAL",
        "start_date": start,
        "expiry_date": expiry,
    }


def _renew_data(number, start=date(2027, 1, 1), expiry=date(2027, 12, 31)):
    return {
        "policy_number": number,
        "premium_amount": "11000",
        "premium_frequency": "ANNUAL",
        "start_date": start,
        "expiry_date": expiry,
    }


def _run_together(*jobs):
    """Start every job at the same instant (barrier), each on its own connection."""
    barrier = threading.Barrier(len(jobs))
    outcomes = [None] * len(jobs)

    def runner(index, job):
        try:
            barrier.wait(timeout=10)
            outcomes[index] = ("ok", job())
        except PolicyNumberInUse as exc:
            outcomes[index] = ("conflict", exc.fields)
        except Exception as exc:  # noqa: BLE001 - surfaced in the assertion message
            outcomes[index] = ("error", repr(exc))
        finally:
            connection.close()

    threads = [threading.Thread(target=runner, args=(i, j)) for i, j in enumerate(jobs)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert all(not t.is_alive() for t in threads), "a worker hung (possible deadlock)"
    return outcomes


def _waiting_on_number_lock():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = %s "
            "AND NOT granted",
            [LOCK_NAMESPACE],
        )
        return cursor.fetchone()[0]


def _hold_then_contend(hold_job, contend_job):
    """A runs hold_job inside an outer transaction and keeps it OPEN; B then runs contend_job.
    Returns (B's outcome, whether B was seen waiting on the advisory lock while A was open)."""
    held, release = threading.Event(), threading.Event()
    result = {}

    def a():
        try:
            with transaction.atomic():
                result["a"] = hold_job()
                held.set()
                assert release.wait(timeout=30)
        except Exception as exc:  # noqa: BLE001
            result["a_error"] = repr(exc)
            held.set()
        finally:
            connection.close()

    def b():
        try:
            result["b"] = ("ok", contend_job())
        except PolicyNumberInUse as exc:
            result["b"] = ("conflict", exc.fields)
        except Exception as exc:  # noqa: BLE001
            result["b"] = ("error", repr(exc))
        finally:
            connection.close()

    ta = threading.Thread(target=a)
    ta.start()
    assert held.wait(timeout=30) and "a_error" not in result, result
    tb = threading.Thread(target=b)
    tb.start()
    waited = False
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if _waiting_on_number_lock():
            waited = True
            break
        time.sleep(0.05)
    still_blocked = tb.is_alive()
    release.set()
    ta.join(timeout=30)
    tb.join(timeout=30)
    assert not ta.is_alive() and not tb.is_alive()
    assert "a_error" not in result, result
    return result["b"], waited and still_blocked


# --- simultaneous creation --------------------------------------------------------------------


def test_two_simultaneous_creates_with_the_same_number_save_exactly_one(world):
    first, second = world["users"]
    outcomes = _run_together(
        lambda: svc.create_policy(actor=first, data=_policy_data(world, 0, "SIM-1")).pk,
        lambda: svc.create_policy(actor=second, data=_policy_data(world, 1, "SIM-1")).pk,
    )
    assert sorted(o[0] for o in outcomes) == ["conflict", "ok"], outcomes
    assert InsurancePolicy.objects.filter(policy_number_key="SIM1").count() == 1


def test_simultaneous_creates_with_differently_formatted_numbers_save_exactly_one(world):
    first, second = world["users"]
    outcomes = _run_together(
        lambda: svc.create_policy(actor=first, data=_policy_data(world, 0, "hd/77/a")).pk,
        lambda: svc.create_policy(actor=second, data=_policy_data(world, 1, "HD-77-A")).pk,
    )
    assert sorted(o[0] for o in outcomes) == ["conflict", "ok"], outcomes
    assert InsurancePolicy.objects.filter(policy_number_key="HD77A").count() == 1
    assert InsurancePolicyTerm.objects.count() == 1


def test_a_waiting_create_is_refused_by_the_reservation_check_not_the_database(world):
    first, second = world["users"]
    created = {}

    def hold():
        policy = svc.create_policy(actor=first, data=_policy_data(world, 0, "Hold 9"))
        created["id"] = policy.pk
        return policy.pk

    outcome, waited = _hold_then_contend(
        hold,
        lambda: svc.create_policy(actor=second, data=_policy_data(world, 1, "HOLD-9")).pk,
    )
    assert waited, "B did not wait on the policy-number advisory lock"
    assert outcome[0] == "conflict", outcome
    # The holder's policy belongs to another user's client, so its identity is NOT revealed
    # (assigned-only model); the refusal still comes from reserve_policy_numbers.
    assert "conflicting_policy" not in outcome[1]
    assert str(created["id"]) not in str(outcome[1])
    assert "already used" in outcome[1]["policy_number"][0]
    assert InsurancePolicy.objects.count() == 1


# --- historical numbers -------------------------------------------------------------------


def test_a_number_made_historical_by_a_concurrent_renewal_stays_reserved(world):
    first, second = world["users"]
    p1 = svc.create_policy(actor=first, data=_policy_data(world, 0, "HIST-1"))

    def hold():  # P1: HIST-1 -> HIST-2; HIST-1 survives only as a historical term
        return svc.renew_policy(
            actor=first, policy_id=p1.pk, version=1, data=_renew_data("HIST-2")
        ).pk

    outcome, waited = _hold_then_contend(
        hold,
        lambda: svc.create_policy(actor=second, data=_policy_data(world, 1, "hist/1")).pk,
    )
    assert waited and outcome[0] == "conflict", outcome
    assert "conflicting_policy" not in outcome[1]  # p1 is not in the contender's scope
    assert str(p1.pk) not in str(outcome[1])
    assert InsurancePolicy.objects.get(pk=p1.pk).policy_number_key == "HIST2"
    assert InsurancePolicy.objects.count() == 1


def test_own_historical_reuse_racing_another_policy_for_that_number(world):
    first, second = world["users"]
    p1 = svc.create_policy(actor=first, data=_policy_data(world, 0, "OWN-1"))
    svc.renew_policy(actor=first, policy_id=p1.pk, version=1, data=_renew_data("OWN-2"))
    p2 = svc.create_policy(actor=second, data=_policy_data(world, 1, "OTHER-1"))
    outcomes = _run_together(
        lambda: (
            svc.renew_policy(
                actor=first,
                policy_id=p1.pk,
                version=2,
                data=_renew_data("own 1", date(2028, 1, 1), date(2028, 12, 31)),
            ).pk
        ),
        lambda: (
            svc.renew_policy(actor=second, policy_id=p2.pk, version=1, data=_renew_data("OWN/1")).pk
        ),
    )
    assert outcomes[0][0] == "ok", outcomes  # its own history: always allowed
    assert outcomes[1][0] == "conflict", outcomes
    assert InsurancePolicy.objects.get(pk=p1.pk).policy_number_key == "OWN1"
    assert InsurancePolicy.objects.get(pk=p2.pk).policy_number_key == "OTHER1"


# --- simultaneous renewals ------------------------------------------------------------------


def test_two_simultaneous_renewals_to_the_same_new_number_save_exactly_one(world):
    first, second = world["users"]
    p1 = svc.create_policy(actor=first, data=_policy_data(world, 0, "REN-A"))
    p2 = svc.create_policy(actor=second, data=_policy_data(world, 1, "REN-B"))
    outcomes = _run_together(
        lambda: (
            svc.renew_policy(
                actor=first, policy_id=p1.pk, version=1, data=_renew_data("REN-NEW")
            ).pk
        ),
        lambda: (
            svc.renew_policy(
                actor=second, policy_id=p2.pk, version=1, data=_renew_data("ren new")
            ).pk
        ),
    )
    assert sorted(o[0] for o in outcomes) == ["conflict", "ok"], outcomes
    assert InsurancePolicy.objects.filter(policy_number_key="RENNEW").count() == 1
    assert InsurancePolicyTerm.objects.count() == 3  # 2 first terms + exactly one renewal


def test_crossed_renewals_take_locks_in_sorted_order_and_never_deadlock(world):
    """P1 (ZZ-1) renews to AA-1 while P2 (AA-1) renews to ZZ-1: both need {AA1, ZZ1}. Sorted
    locking makes the second wait instead of deadlocking; both are then refused (each number
    belongs to the other policy), and nothing changes."""
    first, second = world["users"]
    p1 = svc.create_policy(actor=first, data=_policy_data(world, 0, "ZZ-1"))
    p2 = svc.create_policy(actor=second, data=_policy_data(world, 1, "AA-1"))
    for _ in range(5):  # repeat: an unsorted implementation deadlocks some of the time
        outcomes = _run_together(
            lambda: (
                svc.renew_policy(
                    actor=first, policy_id=p1.pk, version=1, data=_renew_data("AA-1")
                ).pk
            ),
            lambda: (
                svc.renew_policy(
                    actor=second, policy_id=p2.pk, version=1, data=_renew_data("ZZ-1")
                ).pk
            ),
        )
        assert [o[0] for o in outcomes] == ["conflict", "conflict"], outcomes
    assert InsurancePolicy.objects.get(pk=p1.pk).policy_number_key == "ZZ1"
    assert InsurancePolicy.objects.get(pk=p2.pk).policy_number_key == "AA1"
    assert InsurancePolicyTerm.objects.count() == 2


def test_reservation_locks_every_key_in_sorted_order(world, monkeypatch):
    """A spy around the real lock function (it still takes the real advisory lock)."""
    first, _ = world["users"]
    p1 = svc.create_policy(actor=first, data=_policy_data(world, 0, "M-500"))
    taken = []
    real = svc._lock_policy_number

    def spy(key):
        taken.append(key)
        real(key)

    monkeypatch.setattr(svc, "_lock_policy_number", spy)
    svc.renew_policy(actor=first, policy_id=p1.pk, version=1, data=_renew_data("B-100"))
    assert taken == ["B100", "M500"]
    taken.clear()
    with transaction.atomic():
        svc.reserve_policy_numbers(keys=["ZZ9", "AA1", "MM5", "AA1"])
    assert taken == ["AA1", "MM5", "ZZ9"]


def test_reservation_refuses_to_run_outside_a_transaction(world):
    with pytest.raises(RuntimeError):
        svc.reserve_policy_numbers(keys=["X1"])


def test_the_conflicting_policy_is_named_only_to_someone_who_may_see_it(world):
    first, second = world["users"]
    mine = svc.create_policy(actor=first, data=_policy_data(world, 0, "SEE-1"))
    with pytest.raises(PolicyNumberInUse) as own:
        svc.create_policy(actor=first, data=_policy_data(world, 0, "see/1"))
    assert own.value.fields["conflicting_policy"] == [str(mine.pk)]
    with pytest.raises(PolicyNumberInUse) as other:
        svc.create_policy(actor=second, data=_policy_data(world, 1, "SEE-1"))
    assert "conflicting_policy" not in other.value.fields
    assert str(mine.pk) not in str(other.value.fields)
