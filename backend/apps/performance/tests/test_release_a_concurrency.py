"""Release A: real concurrency for the overlap trigger and for end-request decisions.

Committed data is needed for real concurrent transactions, so these tests use
django_db(transaction=True) with a self-contained setup (like
test_concurrent_overlapping_target_overrides_only_one_wins): no migration-seeded department, plan
or role is required. The actors are superusers only so that the services' permission checks pass
without seeded role groups; the rules under test are the locks and the database trigger.
"""

import threading
from datetime import date
from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction

from apps.accounts.models import User
from apps.accounts.tests.factories import UserFactory
from apps.core.errors import ConflictError
from apps.org.models import Department, Employee
from apps.performance import config_services as svc
from apps.performance.models import (
    KPI,
    EmployeeTargetOverride,
    TargetOverrideEndRequest,
)

pytestmark = pytest.mark.django_db(transaction=True)

INSERT = (
    "INSERT INTO performance_target_override (employee_id, kpi_id, target_value, "
    "effective_from, effective_to, reason, created_by_id, created_at, status, decision_note, "
    "bound_target_basis) VALUES (%s, %s, 10, %s, %s, 'race', %s, now(), 'PROPOSED', '', '')"
)


def world(tag):
    department = Department.objects.create(code=f"TSTA{tag}", name=f"Release A race {tag}")
    employee = Employee.objects.create(
        full_name=f"Release A race employee {tag}",
        email=f"release-a-{tag}-employee@example.com",
        department=department,
    )
    kpi = KPI.objects.create(
        code=f"TEST_REL_A_{tag}",
        name=f"Release A race KPI {tag}",
        score_source="SYSTEM",
        metric_code=f"TEST_REL_A_{tag}",
        kra_only=True,
    )
    users = [
        UserFactory(email=f"release-a-{tag}-{n}@example.com", is_superuser=True) for n in range(4)
    ]
    return employee, kpi, users


def approved_override(employee, kpi, proposer, approver):
    row = EmployeeTargetOverride.objects.create(
        employee=employee,
        kpi=kpi,
        target_value=Decimal("10"),
        effective_from=date(2026, 12, 1),
        reason="Concurrency set-up",
        created_by=proposer,
        status="PROPOSED",
    )
    return svc.decide_target_override(
        actor=approver, override=row, decision="APPROVED", note="Concurrency set-up"
    )


def run_together(workers):
    """Run each callable in its own thread (and its own database connection) at the same
    moment; return their outcomes."""
    barrier = threading.Barrier(len(workers))
    outcomes, lock = [], threading.Lock()

    def wrap(work):
        outcome = "unexpected"
        try:
            outcome = work(barrier)
        except ConflictError:
            outcome = "conflict"
        except IntegrityError:
            outcome = "integrity"
        except Exception as exc:  # noqa: BLE001
            outcome = f"error:{type(exc).__name__}: {exc}"
        finally:
            try:
                connection.close()
            finally:
                with lock:
                    outcomes.append(outcome)

    threads = [threading.Thread(target=wrap, args=(work,)) for work in workers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert all(not thread.is_alive() for thread in threads), "A worker thread did not finish"
    return outcomes


def test_two_concurrent_overlapping_inserts_only_one_wins_in_the_database():
    employee, kpi, users = world("OVL")

    def insert(start, end):
        def work(barrier):
            with transaction.atomic():
                barrier.wait(timeout=10)  # both are inside their transaction before inserting
                with connection.cursor() as cursor:
                    cursor.execute(INSERT, [employee.pk, kpi.pk, start, end, users[0].pk])
            return "ok"

        return work

    outcomes = run_together(
        [
            insert(date(2031, 1, 1), date(2031, 1, 20)),
            insert(date(2031, 1, 15), date(2031, 1, 31)),
        ]
    )
    assert sorted(outcomes) == ["integrity", "ok"], outcomes
    assert EmployeeTargetOverride.objects.filter(employee=employee, kpi=kpi).count() == 1


def test_two_concurrent_non_overlapping_inserts_both_succeed():
    employee, kpi, users = world("NOV")

    def insert(start, end):
        def work(barrier):
            with transaction.atomic():
                barrier.wait(timeout=10)
                with connection.cursor() as cursor:
                    cursor.execute(INSERT, [employee.pk, kpi.pk, start, end, users[0].pk])
            return "ok"

        return work

    outcomes = run_together(
        [
            insert(date(2031, 1, 1), date(2031, 1, 20)),
            insert(date(2031, 1, 21), date(2031, 1, 31)),
        ]
    )
    assert outcomes == ["ok", "ok"], outcomes
    assert EmployeeTargetOverride.objects.filter(employee=employee, kpi=kpi).count() == 2


def test_concurrent_decisions_on_one_end_request_only_one_wins():
    employee, kpi, (proposer, requester, approver_a, approver_b) = world("DEC")
    row = approved_override(employee, kpi, proposer, approver_a)
    request = svc.request_target_override_end(
        actor=requester, override=row, last_day=date(2026, 12, 15), reason="Done"
    )

    def decide(actor_pk, decision):
        def work(barrier):
            actor = User.objects.get(pk=actor_pk)
            end_request = TargetOverrideEndRequest.objects.select_related("override__employee").get(
                pk=request.pk
            )
            barrier.wait(timeout=10)
            svc.decide_target_override_end(
                actor=actor, end_request=end_request, decision=decision, note="Concurrent decision"
            )
            return "ok"

        return work

    outcomes = run_together([decide(approver_a.pk, "APPROVED"), decide(approver_b.pk, "REJECTED")])
    assert sorted(outcomes) == ["conflict", "ok"], outcomes
    final = TargetOverrideEndRequest.objects.get(pk=request.pk)
    override = EmployeeTargetOverride.objects.get(pk=row.pk)
    assert final.status in ("APPROVED", "REJECTED") and final.decided_by_id is not None
    if final.status == "APPROVED":
        assert override.effective_to == date(2026, 12, 15)
        assert override.ended_by_id == final.decided_by_id and override.ended_at == final.decided_at
    else:
        assert override.effective_to is None and override.ended_by_id is None


def test_two_concurrent_approvals_end_the_override_exactly_once():
    employee, kpi, (proposer, requester, approver_a, approver_b) = world("TWO")
    row = approved_override(employee, kpi, proposer, approver_a)
    request = svc.request_target_override_end(
        actor=requester, override=row, last_day=date(2026, 12, 15), reason="Done"
    )

    def approve(actor_pk):
        def work(barrier):
            actor = User.objects.get(pk=actor_pk)
            end_request = TargetOverrideEndRequest.objects.select_related("override__employee").get(
                pk=request.pk
            )
            barrier.wait(timeout=10)
            svc.decide_target_override_end(
                actor=actor,
                end_request=end_request,
                decision="APPROVED",
                note="Concurrent approval",
            )
            return "ok"

        return work

    outcomes = run_together([approve(approver_a.pk), approve(approver_b.pk)])
    assert sorted(outcomes) == ["conflict", "ok"], outcomes
    assert TargetOverrideEndRequest.objects.filter(pk=request.pk, status="APPROVED").count() == 1
    override = EmployeeTargetOverride.objects.get(pk=row.pk)
    assert override.effective_to == date(2026, 12, 15)
    assert override.ended_by_id in (approver_a.pk, approver_b.pk)


def test_two_concurrent_requests_for_one_override_leave_one_pending():
    employee, kpi, (proposer, requester, approver_a, _) = world("REQ")
    row = approved_override(employee, kpi, proposer, approver_a)

    def request(last_day):
        def work(barrier):
            actor = User.objects.get(pk=requester.pk)
            override = EmployeeTargetOverride.objects.select_related("employee").get(pk=row.pk)
            barrier.wait(timeout=10)
            svc.request_target_override_end(
                actor=actor, override=override, last_day=last_day, reason="Concurrent request"
            )
            return "ok"

        return work

    outcomes = run_together([request(date(2026, 12, 15)), request(date(2026, 12, 20))])
    assert sorted(outcomes) == ["conflict", "ok"], outcomes
    pending = TargetOverrideEndRequest.objects.filter(override_id=row.pk, status="PROPOSED")
    assert pending.count() == 1
