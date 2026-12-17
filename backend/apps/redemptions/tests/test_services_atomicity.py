"""Phase 3: the state change, its event and its audit row commit or roll back together."""

import pytest

from apps.audit.models import AuditLog
from apps.redemptions import services
from apps.redemptions.models import RedemptionRequest, RedemptionRequestEvent

pytestmark = pytest.mark.django_db
BASE = {"product_category": "LUMPSUM_MF", "requested_amount": "100000"}


class Boom(RuntimeError):
    pass


def _boom(*args, **kwargs):
    raise Boom("simulated failure")


def _counts():
    return (
        RedemptionRequest.objects.count(),
        RedemptionRequestEvent.objects.count(),
        AuditLog.objects.count(),
    )


def test_a_failing_audit_write_leaves_no_request_and_no_event(kyc_client, rm_emp, monkeypatch):
    before = _counts()
    monkeypatch.setattr(services.audit, "record", _boom)
    with pytest.raises(Boom):
        services.create_request(actor=rm_emp.user, client_id=kyc_client.pk, **BASE)
    assert _counts() == before


def test_a_failing_event_write_leaves_no_request_and_no_audit_row(kyc_client, rm_emp, monkeypatch):
    before = _counts()
    monkeypatch.setattr(RedemptionRequestEvent.objects, "create", _boom)
    with pytest.raises(Boom):
        services.create_request(actor=rm_emp.user, client_id=kyc_client.pk, **BASE)
    assert _counts() == before


@pytest.mark.parametrize("patched", ["audit", "event"])
def test_a_failed_approval_changes_nothing(kyc_client, rm_emp, ops_a, monkeypatch, patched):
    req = services.create_request(actor=rm_emp.user, client_id=kyc_client.pk, **BASE)
    before = _counts()
    if patched == "audit":
        monkeypatch.setattr(services.audit, "record", _boom)
    else:
        monkeypatch.setattr(RedemptionRequestEvent.objects, "create", _boom)
    with pytest.raises(Boom):
        services.approve(
            actor=ops_a, request_id=req.pk, version=req.version, approved_amount="50000"
        )
    after = RedemptionRequest.objects.get(pk=req.pk)
    assert (after.status, after.approved_amount, after.version, after.decided_by_id) == (
        "SUBMITTED",
        None,
        1,
        None,
    )
    assert _counts() == before


def test_a_failed_same_person_exception_writes_no_partial_audit(kyc_client, ops_a, monkeypatch):
    req = services.create_request(actor=ops_a, client_id=kyc_client.pk, **BASE)
    before = _counts()
    calls = []
    real = services.audit.record

    def second_call_fails(**kwargs):
        calls.append(kwargs["action"])
        if kwargs["action"] == "redemption.same_person_exception":
            raise Boom("the loud audit row failed")
        return real(**kwargs)

    monkeypatch.setattr(services.audit, "record", second_call_fails)
    with pytest.raises(Boom):
        services.approve(
            actor=ops_a,
            request_id=req.pk,
            version=req.version,
            approved_amount="50000",
            exception_reason="Only handler on duty today",
            exception_reference="Leave note 14",
        )
    assert calls == ["redemption.approved", "redemption.same_person_exception"]
    assert RedemptionRequest.objects.get(pk=req.pk).status == "SUBMITTED"
    assert _counts() == before  # the approved audit row written first was rolled back as well


@pytest.mark.parametrize("action", ["cancel", "close"])
def test_failed_cancel_and_close_change_nothing(kyc_client, rm_emp, ops_a, monkeypatch, action):
    req = services.create_request(actor=rm_emp.user, client_id=kyc_client.pk, **BASE)
    if action == "close":
        req = services.approve(
            actor=ops_a, request_id=req.pk, version=req.version, approved_amount="50000"
        )
    before, status = _counts(), req.status
    monkeypatch.setattr(services.audit, "record", _boom)
    with pytest.raises(Boom):
        getattr(services, action)(
            actor=ops_a, request_id=req.pk, version=req.version, reason="Rolled back please"
        )
    after = RedemptionRequest.objects.get(pk=req.pk)
    assert (after.status, after.closed_by_id, after.close_reason, after.version) == (
        status,
        None,
        "",
        req.version,
    )
    assert _counts() == before
