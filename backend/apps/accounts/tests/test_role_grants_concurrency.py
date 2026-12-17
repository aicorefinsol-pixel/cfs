"""Insurance Manager role-grant requests under real concurrency (transaction=True: real commits,
separate connections) and the audit that must survive a refusal's rollback. pytest-django runs
transactional tests after the others and a flush removes migration-seeded rows, so every test
recreates the role groups it needs."""

import threading

import pytest
from django.db import connection

from apps.accounts import role_grants, roles
from apps.accounts.models import RoleGrantRequest, User
from apps.accounts.tests.role_grant_support import (
    MANAGER,
    audit,
    ensure_groups,
    make_admin,
    make_candidate,
)
from apps.audit import actions
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db(transaction=True)

REASON = "Takes over renewals management for the Insurance team."


def _run_together(calls):
    """Run every callable at the same moment on its own connection; return their outcomes."""
    barrier = threading.Barrier(len(calls))
    outcomes = [None] * len(calls)

    def go(index, call):
        try:
            barrier.wait(timeout=10)
            outcomes[index] = ("ok", call())
        except Exception as exc:  # noqa: BLE001 - surfaced in the assertions
            outcomes[index] = ("error", exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=go, args=(i, c)) for i, c in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert all(o is not None for o in outcomes), "a thread did not finish"
    return outcomes


def _world():
    ensure_groups()
    admins = [make_admin(f"zz-admin{n}@example.com") for n in range(3)]
    target = make_candidate("zz-target@example.com")
    return admins, target


def _manager_count(user):
    return User.objects.get(pk=user.pk).groups.filter(name=MANAGER).count()


def test_two_simultaneous_approvals_produce_one_decision():
    (a, b, c), target = _world()
    row = role_grants.create_request(actor=a, target_user_id=target.pk, reason=REASON)
    outcomes = _run_together(
        [
            lambda: role_grants.approve(actor=b, request_id=row.pk, note="b"),
            lambda: role_grants.approve(actor=c, request_id=row.pk, note="c"),
        ]
    )
    kinds = sorted(kind for kind, _ in outcomes)
    assert kinds == ["error", "ok"]
    error = next(value for kind, value in outcomes if kind == "error")
    assert isinstance(error, role_grants.RequestNotPending)
    row.refresh_from_db()
    winner = next(value for kind, value in outcomes if kind == "ok")
    assert row.status == "APPROVED" and row.decided_by_id == winner.decided_by_id
    assert row.version == 2
    assert audit("role_grant_request.approved").count() == 1
    assert (
        audit("role_grant_request.refused").filter(new_value__code="request_not_pending").count()
        == 1
    )


def test_an_approval_racing_a_rejection_leaves_one_final_decision():
    (a, b, c), target = _world()
    row = role_grants.create_request(actor=a, target_user_id=target.pk, reason=REASON)
    outcomes = _run_together(
        [
            lambda: role_grants.approve(actor=b, request_id=row.pk),
            lambda: role_grants.reject(actor=c, request_id=row.pk, reason="No."),
        ]
    )
    assert sorted(kind for kind, _ in outcomes) == ["error", "ok"]
    row.refresh_from_db()
    assert row.status in ("APPROVED", "REJECTED") and row.decided_by_id in (b.pk, c.pk)
    assert (
        audit("role_grant_request.approved").count() + audit("role_grant_request.rejected").count()
        == 1
    )


def test_two_simultaneous_executions_grant_once_and_audit_once():
    (a, b, c), target = _world()
    row = role_grants.create_request(actor=a, target_user_id=target.pk, reason=REASON)
    role_grants.approve(actor=b, request_id=row.pk)
    outcomes = _run_together(
        [
            lambda: role_grants.execute(actor=a, request_id=row.pk),
            lambda: role_grants.execute(actor=c, request_id=row.pk),
        ]
    )
    assert [kind for kind, _ in outcomes] == ["ok", "ok"]  # the loser gets the no-op result
    assert {value.pk for _, value in outcomes} == {row.pk}
    assert _manager_count(target) == 1
    row.refresh_from_db()
    assert row.status == "EXECUTED" and row.version == 3
    assert audit("role_grant_request.executed").count() == 1
    assert (
        AuditLog.objects.filter(
            action=actions.USER_ROLE_CHANGED, entity_type="user", entity_id=str(target.pk)
        ).count()
        == 1
    )


def test_two_simultaneous_submissions_for_one_target_create_one_request():
    (a, b, c), target = _world()
    outcomes = _run_together(
        [
            lambda: role_grants.create_request(actor=a, target_user_id=target.pk, reason=REASON),
            lambda: role_grants.create_request(actor=b, target_user_id=target.pk, reason=REASON),
        ]
    )
    assert sorted(kind for kind, _ in outcomes) == ["error", "ok"]
    error = next(value for kind, value in outcomes if kind == "error")
    assert isinstance(error, role_grants.DuplicateOpenRequest)
    assert RoleGrantRequest.objects.filter(target_user=target).count() == 1


def test_an_execution_racing_a_target_deactivation_never_grants_a_deactivated_user():
    (a, b, c), target = _world()
    row = role_grants.create_request(actor=a, target_user_id=target.pk, reason=REASON)
    role_grants.approve(actor=b, request_id=row.pk)

    def deactivate():
        from apps.accounts import services

        return services.update_user(actor=c, user=User.objects.get(pk=target.pk), is_active=False)

    outcomes = _run_together([lambda: role_grants.execute(actor=a, request_id=row.pk), deactivate])
    assert outcomes[1][0] == "ok"
    fresh = User.objects.get(pk=target.pk)
    row.refresh_from_db()
    assert not fresh.is_active
    # whichever won the target row lock, the result is consistent: granted before the
    # deactivation, or refused after it - never granted to a deactivated user afterwards
    if outcomes[0][0] == "ok":
        assert row.status == "EXECUTED" and _manager_count(target) == 1
    else:
        assert isinstance(outcomes[0][1], role_grants.TargetNoLongerEligible)
        assert row.status == "APPROVED" and _manager_count(target) == 0


def test_a_refusal_audit_row_is_committed_not_rolled_back_with_the_business_transaction():
    (a, b, c), target = _world()
    row = role_grants.create_request(actor=a, target_user_id=target.pk, reason=REASON)
    with pytest.raises(role_grants.SelfDecisionRefused):
        role_grants.approve(actor=a, request_id=row.pk)
    with pytest.raises(role_grants.RequestNotApproved):
        role_grants.execute(actor=b, request_id=row.pk)
    refusals = audit("role_grant_request.refused").filter(entity_id=str(row.pk))
    assert sorted(r.new_value["code"] for r in refusals) == [
        "request_not_approved",
        "requester_cannot_decide",
    ]
    assert {r.actor_user_id for r in refusals} == {a.pk, b.pk}
    row.refresh_from_db()
    assert row.status == "PENDING" and _manager_count(target) == 0


def test_a_failed_execution_rolls_the_grant_back_for_real(monkeypatch):
    (a, b, c), target = _world()
    row = role_grants.create_request(actor=a, target_user_id=target.pk, reason=REASON)
    role_grants.approve(actor=b, request_id=row.pk)
    real_record = role_grants.record

    def boom(**kwargs):
        if kwargs.get("action") == "role_grant_request.executed":
            raise RuntimeError("forced failure after the group was added")
        return real_record(**kwargs)

    monkeypatch.setattr(role_grants, "record", boom)
    with pytest.raises(RuntimeError):
        role_grants.execute(actor=a, request_id=row.pk)
    monkeypatch.undo()
    row.refresh_from_db()
    assert row.status == "APPROVED" and _manager_count(target) == 0
    assert audit("role_grant_request.execute_failed").count() == 1
    assert role_grants.execute(actor=a, request_id=row.pk).status == "EXECUTED"
    assert _manager_count(target) == 1
    assert User.objects.get(pk=target.pk).role_names == sorted(
        [roles.EMPLOYEE, roles.INSURANCE, MANAGER]
    )
