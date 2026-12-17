"""Insurance two-person approval: refusal audit rows survive the refusal, a failed attempt leaves no
partial change, and a Boss target is handled only by a holder of Boss authority (the existing
policy in accounts.services: Boss is held on top of Admin; a plain Admin never manages a Boss).

The module apps/insurance/approval.py stays unwired; its functions are called directly."""

import pytest
from rest_framework.exceptions import PermissionDenied

from apps.accounts import roles
from apps.accounts.services import BossAuthorityRequired
from apps.audit.models import AuditLog
from apps.insurance import approval
from apps.insurance.errors import InsuranceGrantAuthorityRequired
from apps.insurance.models import InsuranceSecurityApproval

pytestmark = pytest.mark.django_db

GRANT = InsuranceSecurityApproval.Action.GRANT_ROLE
REASON = "Needed for the renewals desk"


@pytest.fixture
def requester(make_user):
    return make_user(roles.ADMIN, email="req.admin@example.com")


@pytest.fixture
def approver(make_user):
    return make_user(roles.ADMIN, email="app.admin@example.com")


@pytest.fixture
def employee(make_user):
    return make_user(roles.EMPLOYEE, email="plain.person@example.com")


@pytest.fixture
def boss_target(make_user):
    return make_user(roles.BOSS, email="the.boss@example.com")


@pytest.fixture
def boss_admin(make_user):
    """A Boss holds the Boss role on top of Admin (accounts.roles): the only Boss authority."""
    return make_user(roles.ADMIN, roles.BOSS, email="boss.admin@example.com")


@pytest.fixture
def boss_admin_2(make_user):
    return make_user(roles.ADMIN, roles.BOSS, email="boss.admin2@example.com")


def _audit(action):
    return AuditLog.objects.filter(action=action)


def _approved(requester, approver, target):
    row = approval.request_approval(actor=requester, action=GRANT, target=target, reason=REASON)
    return approval.decide_approval(actor=approver, approval_id=row.pk, approve=True)


# --- the refusal audit row survives the refusal (consume) --------------------------------------


def test_a_refused_consume_keeps_its_audit_row_and_changes_nothing(approver, employee):
    before = InsuranceSecurityApproval.objects.count()
    with pytest.raises(InsuranceGrantAuthorityRequired):
        approval.consume_approval(actor=approver, target=employee, action=GRANT)
    rows = _audit("insurance.security_approval_required")
    assert rows.count() == 1  # was rolled back with the failed block before the fix
    new = rows.get().new_value
    assert new["refused"] is True and new["attempted"] == GRANT
    assert rows.get().actor_user_id == approver.pk
    assert InsuranceSecurityApproval.objects.count() == before  # no partial business change


def test_a_refused_consume_does_not_touch_an_approval_that_does_not_match(
    requester, approver, make_user, employee
):
    other = make_user(roles.EMPLOYEE, email="someone.else@example.com")
    row = _approved(requester, approver, employee)
    with pytest.raises(InsuranceGrantAuthorityRequired):
        approval.consume_approval(actor=approver, target=other, action=GRANT)
    row.refresh_from_db()
    assert row.consumed_at is None  # the approval for the other person is still unused
    assert _audit("insurance.security_approval_required").count() == 1
    assert _audit("insurance.security_approval_consumed").count() == 0


def test_a_successful_consume_still_works_and_writes_no_refusal_row(requester, approver, employee):
    row = _approved(requester, approver, employee)
    consumed = approval.consume_approval(actor=approver, target=employee, action=GRANT)
    assert consumed.pk == row.pk and consumed.consumed_at is not None
    assert _audit("insurance.security_approval_consumed").count() == 1
    assert _audit("insurance.security_approval_required").count() == 0
    with pytest.raises(InsuranceGrantAuthorityRequired):  # once only
        approval.consume_approval(actor=approver, target=employee, action=GRANT)
    assert _audit("insurance.security_approval_required").count() == 1


def test_a_refusal_after_a_failed_attempt_keeps_the_state_of_the_approval(
    requester, approver, employee
):
    row = _approved(requester, approver, employee)
    with pytest.raises(InsuranceGrantAuthorityRequired):
        approval.consume_approval(actor=requester, target=employee, action=GRANT)  # not approver
    row.refresh_from_db()
    assert row.consumed_at is None and row.status == InsuranceSecurityApproval.Status.APPROVED
    assert _audit("insurance.security_approval_required").count() == 1


# --- Boss target: the authoritative policy of accounts.services ---------------------------------


def test_an_admin_cannot_request_an_approval_for_a_boss(requester, boss_target):
    with pytest.raises(BossAuthorityRequired):
        approval.request_approval(actor=requester, action=GRANT, target=boss_target, reason=REASON)
    assert not InsuranceSecurityApproval.objects.exists()
    refusal = _audit("user.boss_authority_refused").get()
    assert refusal.actor_user_id == requester.pk
    assert refusal.new_value["attempted"] == "insurance_approval_request"
    assert _audit("insurance.security_approval_requested").count() == 0


def test_a_holder_of_boss_authority_may_request_and_a_different_one_decide(
    boss_admin, boss_admin_2, boss_target
):
    row = approval.request_approval(
        actor=boss_admin, action=GRANT, target=boss_target, reason=REASON
    )
    assert row.status == InsuranceSecurityApproval.Status.PENDING
    decided = approval.decide_approval(actor=boss_admin_2, approval_id=row.pk, approve=True)
    assert decided.status == InsuranceSecurityApproval.Status.APPROVED
    consumed = approval.consume_approval(actor=boss_admin_2, target=boss_target, action=GRANT)
    assert consumed.pk == row.pk and consumed.consumed_at is not None
    assert _audit("user.boss_authority_refused").count() == 0


def test_an_admin_cannot_decide_an_approval_that_targets_a_boss(boss_admin, approver, boss_target):
    row = approval.request_approval(
        actor=boss_admin, action=GRANT, target=boss_target, reason=REASON
    )
    with pytest.raises(BossAuthorityRequired):
        approval.decide_approval(actor=approver, approval_id=row.pk, approve=True)
    row.refresh_from_db()
    assert row.status == InsuranceSecurityApproval.Status.PENDING and row.approver_id is None
    refusal = _audit("user.boss_authority_refused").get()
    assert refusal.actor_user_id == approver.pk
    assert refusal.new_value["attempted"] == "insurance_approval_decide"
    assert _audit("insurance.security_approval_decided").count() == 0


def test_an_admin_cannot_consume_an_approval_for_a_boss(
    boss_admin, boss_admin_2, boss_target, approver
):
    _approved(boss_admin, boss_admin_2, boss_target)
    with pytest.raises(BossAuthorityRequired):
        approval.consume_approval(actor=approver, target=boss_target, action=GRANT)
    refusal = _audit("user.boss_authority_refused").get()
    assert refusal.new_value["attempted"] == "insurance_approval_consume"
    assert InsuranceSecurityApproval.objects.get().consumed_at is None


def test_a_non_boss_target_is_not_affected_by_the_boss_rule(requester, approver, employee):
    row = _approved(requester, approver, employee)
    assert row.status == InsuranceSecurityApproval.Status.APPROVED
    assert _audit("user.boss_authority_refused").count() == 0


# --- the existing separation of duties is intact -----------------------------------------------


def test_a_boss_requester_cannot_decide_their_own_request(boss_admin, boss_target):
    row = approval.request_approval(
        actor=boss_admin, action=GRANT, target=boss_target, reason=REASON
    )
    with pytest.raises(PermissionDenied):
        approval.decide_approval(actor=boss_admin, approval_id=row.pk, approve=True)
    assert InsuranceSecurityApproval.objects.get().status == (
        InsuranceSecurityApproval.Status.PENDING
    )


def test_the_boss_permission_alone_does_not_grant_user_management(make_user, employee):
    only_boss = make_user(roles.BOSS, email="only.boss@example.com")
    with pytest.raises(PermissionDenied):
        approval.request_approval(actor=only_boss, action=GRANT, target=employee, reason=REASON)
    assert not InsuranceSecurityApproval.objects.exists()
