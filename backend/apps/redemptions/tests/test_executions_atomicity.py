"""Phase 4: the state change, its event rows and its audit rows commit or roll back together."""

import pytest

from apps.audit.models import AuditLog
from apps.redemptions import executions
from apps.redemptions.models import RedemptionExecution, RedemptionExecutionEvent
from apps.redemptions.tests.exec_helpers import (
    GOOD_EXCEPTION,
    make_approved,
    rec,
    reject,
    verify,
    void,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("open_recording")]


class Boom(RuntimeError):
    pass


def _boom(*args, **kwargs):
    raise Boom("simulated failure")


def _counts():
    return (
        RedemptionExecution.objects.count(),
        RedemptionExecutionEvent.objects.count(),
        AuditLog.objects.count(),
    )


@pytest.fixture
def approved(kyc_client, rm_emp, ops_a):
    return make_approved(rm_emp, kyc_client, ops_a)


def _state(ex):
    ex.refresh_from_db()
    return (ex.status, ex.version, ex.verified_by_id, ex.voided_by_id)


@pytest.mark.parametrize("patched", ["audit", "event"])
def test_a_failed_recording_leaves_nothing_behind(approved, ops_b, monkeypatch, patched):
    before = _counts()
    if patched == "audit":
        monkeypatch.setattr(executions.audit, "record", _boom)
    else:
        monkeypatch.setattr(RedemptionExecutionEvent.objects, "create", _boom)
    with pytest.raises(Boom):
        rec(ops_b, approved, "30000", "UTR T1")
    assert _counts() == before


@pytest.mark.parametrize("action", ["verify", "reject", "void"])
@pytest.mark.parametrize("patched", ["audit", "event"])
def test_a_failed_decision_changes_nothing(approved, ops_b, ops_c, monkeypatch, action, patched):
    ex = rec(ops_b, approved, "30000", "UTR T2")
    if action == "void":
        ex = verify(ops_c, ex)
    before, state = _counts(), _state(ex)
    if patched == "audit":
        monkeypatch.setattr(executions.audit, "record", _boom)
    else:
        monkeypatch.setattr(RedemptionExecutionEvent.objects, "create", _boom)
    call = {"verify": verify, "reject": reject, "void": void}[action]
    with pytest.raises(Boom):
        call(ops_b if action == "void" else ops_c, ex)
    assert _state(ex) == state
    assert _counts() == before


def test_a_failure_of_the_loud_audit_record_rolls_back_the_whole_decision(
    approved, ops_b, monkeypatch
):
    ex = rec(ops_b, approved, "30000", "UTR T3")
    before, state = _counts(), _state(ex)
    real, calls = executions.audit.record, []

    def fail_on_exception_record(**kwargs):
        calls.append(kwargs["action"])
        if kwargs["action"] == "redemption.same_person_exception":
            raise Boom("the loud audit row failed")
        return real(**kwargs)

    monkeypatch.setattr(executions.audit, "record", fail_on_exception_record)
    with pytest.raises(Boom):
        verify(ops_b, ex, **GOOD_EXCEPTION)  # the recorder verifies: one exception kind
    assert calls == ["redemption.execution_verified", "redemption.same_person_exception"]
    assert _state(ex) == state and _counts() == before


def test_a_failed_second_event_of_a_multi_kind_decision_rolls_back_the_first(
    approved, ops_a, monkeypatch
):
    ex = rec(ops_a, approved, "30000", "UTR T4")  # approver = recorder: two kinds on verify
    before, state = _counts(), _state(ex)
    real, seen = RedemptionExecutionEvent.objects.create, []

    def second_fails(**kwargs):
        seen.append(kwargs["action"])
        if kwargs["action"] == "redemption.exception_noted":
            raise Boom("second event failed")
        return real(**kwargs)

    monkeypatch.setattr(RedemptionExecutionEvent.objects, "create", second_fails)
    with pytest.raises(Boom):
        verify(ops_a, ex, **GOOD_EXCEPTION)
    assert seen == ["redemption.execution_verified", "redemption.exception_noted"]
    assert _state(ex) == state and _counts() == before
