"""Unit tests of apps/insurance/approval.py (two-person approval of Insurance access grants).

The module is deliberately NOT wired into any view or service (kept as a documented contract),
so its functions are called directly against real database rows.
"""

from datetime import timedelta

import pytest
from django.contrib.auth.models import AnonymousUser
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.insurance import approval
from apps.insurance.errors import InsuranceGrantAuthorityRequired
from apps.insurance.models import InsuranceSecurityApproval

pytestmark = pytest.mark.django_db

GRANT = InsuranceSecurityApproval.Action.GRANT_ROLE
RESET = InsuranceSecurityApproval.Action.RESET_PASSWORD
Status = InsuranceSecurityApproval.Status

REASON = "Needed for the renewals desk"


@pytest.fixture
def requester(make_user):
    return make_user(roles.ADMIN, email="req.admin@example.com")


@pytest.fixture
def approver(make_user):
    return make_user(roles.ADMIN, email="app.admin@example.com")


@pytest.fixture
def third_admin(make_user):
    return make_user(roles.ADMIN, email="third.admin@example.com")


@pytest.fixture
def hr_user(make_user):
    return make_user(roles.HR, email="hr.person@example.com")


@pytest.fixture
def target(make_user):
    return make_user(roles.EMPLOYEE, email="Target.Person@Example.com")


def _request(actor, target, *, action=GRANT, reason=REASON, **extra):
    return approval.request_approval(
        actor=actor, action=action, target=target, reason=reason, **extra
    )


def _approved(requester, approver, target, *, action=GRANT, **extra):
    row = _request(requester, target, action=action, **extra)
    return approval.decide_approval(actor=approver, approval_id=row.pk, approve=True)


# --- require_manage_users ---------------------------------------------------------------------


@pytest.mark.parametrize("who", ["none", "anonymous", "hr", "boss", "plain"])
def test_only_user_management_permission_passes(who, make_user, hr_user):
    actor = {
        "none": None,
        "anonymous": AnonymousUser(),
        "hr": hr_user,
        "boss": make_user(roles.BOSS, email="the.boss@example.com"),
        "plain": make_user(roles.EMPLOYEE, email="plain.emp@example.com"),
    }[who]

    with pytest.raises(PermissionDenied):
        approval.require_manage_users(actor)


def test_admin_passes_user_management_check(requester):
    assert approval.require_manage_users(requester) is None


# --- request_approval -------------------------------------------------------------------------


def test_request_for_an_existing_user_is_stored_pending_and_audited(requester, target):
    row = _request(requester, target, action=RESET, reason="  Forgot the password again  ")

    row.refresh_from_db()
    assert row.status == Status.PENDING
    assert row.action == RESET
    assert row.requester == requester
    assert row.target_user == target
    assert row.target_email == "target.person@example.com"
    assert row.reason == "Forgot the password again"
    assert row.approver is None
    assert row.decided_at is None
    assert row.consumed_at is None

    audit = AuditLog.objects.get(action="insurance.security_approval_requested")
    assert audit.actor_user == requester
    assert audit.entity_id == str(row.pk)
    assert audit.new_value == {
        "action": RESET,
        "target_user_id": target.pk,
        "target_email": "target.person@example.com",
        "reason": "Forgot the password again",
    }


def test_new_user_grant_request_keeps_a_normalised_email_and_no_target(requester):
    row = _request(requester, None, target_email="  New.Hire@Example.COM ")

    assert row.target_user is None
    assert row.target_email == "new.hire@example.com"
    audit = AuditLog.objects.get(action="insurance.security_approval_requested")
    assert audit.new_value["target_user_id"] is None


def test_request_may_repeat_the_target_email_in_another_case(requester, target):
    row = _request(requester, target, target_email="TARGET.PERSON@example.com")

    assert row.target_email == "target.person@example.com"


@pytest.mark.parametrize("who", ["none", "anonymous", "hr"])
def test_request_refused_without_user_management_permission(who, hr_user, target):
    actor = {"none": None, "anonymous": AnonymousUser(), "hr": hr_user}[who]

    with pytest.raises(PermissionDenied):
        _request(actor, target)

    assert not InsuranceSecurityApproval.objects.exists()


def test_request_refuses_an_unsupported_action(requester, target):
    with pytest.raises(ValidationError) as caught:
        _request(requester, target, action="DELETE_USER")

    assert "action" in caught.value.detail


@pytest.mark.parametrize("reason", [None, "", "   ", "short", "  seven  "])
def test_request_refuses_a_reason_under_eight_characters(requester, target, reason):
    with pytest.raises(ValidationError) as caught:
        _request(requester, target, reason=reason)

    assert "reason" in caught.value.detail
    assert not InsuranceSecurityApproval.objects.exists()


def test_request_accepts_a_reason_of_exactly_eight_characters(requester, target):
    assert _request(requester, target, reason="12345678").reason == "12345678"


def test_password_reset_request_needs_a_target_user(requester):
    with pytest.raises(ValidationError) as caught:
        _request(requester, None, action=RESET, target_email="someone@example.com")

    assert "target_user_id" in caught.value.detail


def test_new_user_grant_request_needs_an_email(requester):
    with pytest.raises(ValidationError) as caught:
        _request(requester, None)

    assert "target_email" in caught.value.detail


def test_request_email_must_match_the_selected_user(requester, target):
    with pytest.raises(ValidationError) as caught:
        _request(requester, target, target_email="someone.else@example.com")

    assert "target_email" in caught.value.detail
    assert not InsuranceSecurityApproval.objects.exists()


# --- decide_approval --------------------------------------------------------------------------


def test_a_different_admin_can_approve_a_request(requester, approver, target):
    row = _request(requester, target)

    decided = approval.decide_approval(
        actor=approver, approval_id=row.pk, approve=True, reason="  Verified with HR  "
    )

    row.refresh_from_db()
    assert decided.pk == row.pk
    assert row.status == Status.APPROVED
    assert row.approver == approver
    assert row.decision_reason == "Verified with HR"
    assert row.decided_at is not None
    assert row.consumed_at is None

    audit = AuditLog.objects.get(action="insurance.security_approval_decided")
    assert audit.actor_user == approver
    assert audit.entity_id == str(row.pk)
    assert audit.new_value == {"status": "APPROVED", "decision_reason": "Verified with HR"}


def test_a_different_admin_can_reject_a_request(requester, approver, target):
    row = _request(requester, target)

    approval.decide_approval(actor=approver, approval_id=row.pk, approve=False)

    row.refresh_from_db()
    assert row.status == Status.REJECTED
    assert row.approver == approver
    assert row.decision_reason == ""
    assert row.decided_at is not None


def test_requester_cannot_decide_their_own_request(requester, target):
    row = _request(requester, target)

    for approve in (True, False):
        with pytest.raises(PermissionDenied):
            approval.decide_approval(actor=requester, approval_id=row.pk, approve=approve)

    row.refresh_from_db()
    assert row.status == Status.PENDING
    assert row.approver is None
    assert not AuditLog.objects.filter(action="insurance.security_approval_decided").exists()


def test_requester_is_refused_even_after_someone_else_decided(requester, approver, target):
    row = _approved(requester, approver, target)

    with pytest.raises(PermissionDenied):
        approval.decide_approval(actor=requester, approval_id=row.pk, approve=False)

    row.refresh_from_db()
    assert row.status == Status.APPROVED


@pytest.mark.parametrize("who", ["none", "anonymous", "hr"])
def test_decide_refused_without_user_management_permission(who, hr_user, requester, target):
    actor = {"none": None, "anonymous": AnonymousUser(), "hr": hr_user}[who]
    row = _request(requester, target)

    with pytest.raises(PermissionDenied):
        approval.decide_approval(actor=actor, approval_id=row.pk, approve=True)

    row.refresh_from_db()
    assert row.status == Status.PENDING


@pytest.mark.parametrize("approve", [None, "yes", 1, 0])
def test_decision_must_be_a_real_boolean(requester, approver, target, approve):
    row = _request(requester, target)

    with pytest.raises(ValidationError) as caught:
        approval.decide_approval(actor=approver, approval_id=row.pk, approve=approve)

    assert "approve" in caught.value.detail
    row.refresh_from_db()
    assert row.status == Status.PENDING


def test_deciding_an_unknown_request_is_a_validation_error(approver):
    with pytest.raises(ValidationError) as caught:
        approval.decide_approval(actor=approver, approval_id=987654, approve=True)

    assert "approval_id" in caught.value.detail


@pytest.mark.parametrize("first,second", [(True, False), (False, True), (True, True)])
def test_a_request_is_decided_only_once(requester, approver, third_admin, target, first, second):
    row = _request(requester, target)
    approval.decide_approval(actor=approver, approval_id=row.pk, approve=first)

    with pytest.raises(ValidationError) as caught:
        approval.decide_approval(actor=third_admin, approval_id=row.pk, approve=second)

    assert "status" in caught.value.detail
    row.refresh_from_db()
    assert row.approver == approver
    assert row.status == (Status.APPROVED if first else Status.REJECTED)
    assert AuditLog.objects.filter(action="insurance.security_approval_decided").count() == 1


# --- consume_approval -------------------------------------------------------------------------


def test_the_approving_admin_consumes_an_approval_exactly_once(requester, approver, target):
    row = _approved(requester, approver, target)

    consumed = approval.consume_approval(actor=approver, target=target, action=GRANT)

    row.refresh_from_db()
    assert consumed.pk == row.pk
    assert row.consumed_at is not None
    audit = AuditLog.objects.get(action="insurance.security_approval_consumed")
    assert audit.actor_user == approver
    assert audit.entity_id == str(row.pk)
    assert audit.new_value == {
        "action": GRANT,
        "target_user_id": target.pk,
        "target_email": "target.person@example.com",
    }

    with pytest.raises(InsuranceGrantAuthorityRequired):
        approval.consume_approval(actor=approver, target=target, action=GRANT)


def test_new_user_grant_approval_is_consumed_by_email(requester, approver):
    _approved(requester, approver, None, target_email="fresh.hire@example.com")

    row = approval.consume_approval(
        actor=approver, target=None, action=GRANT, target_email="Fresh.Hire@Example.com"
    )

    assert row.target_user is None
    assert row.consumed_at is not None
    audit = AuditLog.objects.get(action="insurance.security_approval_consumed")
    assert audit.new_value["target_user_id"] is None


def test_consumption_refused_without_user_management_permission(hr_user, target):
    with pytest.raises(PermissionDenied):
        approval.consume_approval(actor=hr_user, target=target, action=GRANT)


def test_consumption_refuses_an_unsupported_action(approver, target):
    with pytest.raises(ValidationError) as caught:
        approval.consume_approval(actor=approver, target=target, action="OTHER")

    assert "action" in caught.value.detail


def _refused_consumption(actor, target, action=GRANT, **extra):
    with pytest.raises(InsuranceGrantAuthorityRequired) as caught:
        approval.consume_approval(actor=actor, target=target, action=action, **extra)
    assert caught.value.status_code == 403
    assert caught.value.code == "insurance_grant_authority_required"


def test_nothing_to_consume_without_any_request(approver, target):
    _refused_consumption(approver, target)


def test_a_pending_or_rejected_request_cannot_be_consumed(requester, approver, target):
    pending = _request(requester, target)
    _refused_consumption(approver, target)

    approval.decide_approval(actor=approver, approval_id=pending.pk, approve=False)
    _refused_consumption(approver, target)

    pending.refresh_from_db()
    assert pending.consumed_at is None


def test_only_the_approving_admin_may_consume(requester, approver, third_admin, target):
    row = _approved(requester, approver, target)

    _refused_consumption(third_admin, target)
    _refused_consumption(requester, target)

    row.refresh_from_db()
    assert row.consumed_at is None


def test_an_approval_for_one_target_or_action_does_not_cover_another(
    requester, approver, target, make_user
):
    _approved(requester, approver, target)
    other = make_user(roles.EMPLOYEE, email="other.person@example.com")

    _refused_consumption(approver, other)
    _refused_consumption(approver, target, action=RESET)
    _refused_consumption(approver, target, target_email="mismatch@example.com")
    _refused_consumption(approver, None, target_email="target.person@example.com")


def test_a_new_user_approval_does_not_cover_an_existing_user(requester, approver, target):
    _approved(requester, approver, None, target_email="target.person@example.com")

    _refused_consumption(approver, target)


def test_an_approval_expires_after_thirty_minutes(requester, approver, target):
    row = _approved(requester, approver, target)

    InsuranceSecurityApproval.objects.filter(pk=row.pk).update(
        decided_at=timezone.now() - timedelta(minutes=31)
    )
    _refused_consumption(approver, target)

    InsuranceSecurityApproval.objects.filter(pk=row.pk).update(
        decided_at=timezone.now() - timedelta(minutes=29)
    )
    assert approval.consume_approval(actor=approver, target=target, action=GRANT).pk == row.pk


def test_the_oldest_approved_request_is_consumed_first(requester, approver, target):
    first = _approved(requester, approver, target)
    second = _approved(requester, approver, target)

    assert approval.consume_approval(actor=approver, target=target, action=GRANT).pk == first.pk
    assert approval.consume_approval(actor=approver, target=target, action=GRANT).pk == second.pk
    _refused_consumption(approver, target)
