"""Insurance Manager role-grant maker-checker: the services (apps.accounts.role_grants), the
closed bypass in create_user / update_user, and the audit trail. Database tests."""

import pytest
from django.contrib.auth.models import Group, Permission

from apps.accounts import role_grants, roles, services
from apps.accounts.models import RoleGrantRequest, User
from apps.accounts.tests.role_grant_support import (
    MANAGER,
    audit,
    group_snapshot,
    make_admin,
    make_candidate,
    make_person,
)
from apps.audit import actions
from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError

pytestmark = pytest.mark.django_db

REASON = "Takes over renewals management for the Insurance team."


@pytest.fixture
def admin_a():
    return make_admin("admin.a@example.com")


@pytest.fixture
def admin_b():
    return make_admin("admin.b@example.com")


@pytest.fixture
def admin_c():
    return make_admin("admin.c@example.com")


@pytest.fixture
def target():
    return make_candidate("target@example.com")


def _request(admin, target, reason=REASON):
    return role_grants.create_request(actor=admin, target_user_id=target.pk, reason=reason)


def _approved(admin_a, admin_b, target):
    row = _request(admin_a, target)
    return role_grants.approve(actor=admin_b, request_id=row.pk, note="ok")


def _roles(user):
    return set(User.objects.get(pk=user.pk).groups.values_list("name", flat=True))


# --- 1, 2: submit -------------------------------------------------------------------------------


def test_an_authorized_admin_can_submit_and_the_row_records_everything(admin_a, target):
    row = _request(admin_a, target, reason="  " + REASON + "  ")
    row.refresh_from_db()
    assert row.status == RoleGrantRequest.Status.PENDING
    assert row.requested_by_id == admin_a.pk
    assert row.target_user_id == target.pk
    assert row.target_employee_id == target.employee.pk
    assert row.requested_role == MANAGER
    assert row.reason == REASON
    assert row.created_at is not None and row.decided_by_id is None and row.executed_by_id is None
    assert row.version == 1


def test_submission_grants_nothing(admin_a, target):
    before = _roles(target)
    _request(admin_a, target)
    assert _roles(target) == before and MANAGER not in _roles(target)


def test_a_blank_reason_is_refused(admin_a, target):
    for reason in ("", "   ", None):
        with pytest.raises(role_grants.ReasonRequired):
            _request(admin_a, target, reason=reason)
    assert RoleGrantRequest.objects.count() == 0


def test_nobody_requests_the_role_for_their_own_account(admin_a):
    with pytest.raises(role_grants.SelfRequestRefused):
        role_grants.create_request(actor=admin_a, target_user_id=admin_a.pk, reason=REASON)


# --- eligibility ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "build"),
    [
        ("target_inactive", lambda: make_candidate("e1@example.com", active=False)),
        ("target_has_no_employee", lambda: make_candidate("e2@example.com", employee=None)),
        (
            "target_employee_inactive",
            lambda: make_candidate("e3@example.com", employee_active=False),
        ),
        (
            "target_lacks_insurance_role",
            lambda: make_person("e4@example.com", roles.EMPLOYEE, employee="INS"),
        ),
        (
            "target_already_manager",
            lambda: make_person("e5@example.com", roles.EMPLOYEE, roles.INSURANCE, MANAGER),
        ),
        (
            "target_is_admin_or_boss",
            lambda: make_person("e6@example.com", roles.EMPLOYEE, roles.INSURANCE, roles.ADMIN),
        ),
        (
            "target_is_admin_or_boss",
            lambda: make_person("e7@example.com", roles.EMPLOYEE, roles.INSURANCE, roles.BOSS),
        ),
    ],
)
def test_an_ineligible_target_is_refused_at_request_time(admin_a, code, build):
    bad = build()
    with pytest.raises(role_grants.TargetNotEligible) as exc:
        _request(admin_a, bad)
    assert exc.value.code == code and exc.value.status_code == 400
    assert RoleGrantRequest.objects.count() == 0
    refusal = audit("role_grant_request.refused").get()
    assert refusal.new_value["code"] == code and refusal.actor_user_id == admin_a.pk


def test_a_missing_role_group_mapping_is_refused(admin_a, target):
    Group.objects.filter(name=MANAGER).delete()
    with pytest.raises(role_grants.TargetNotEligible) as exc:
        _request(admin_a, target)
    assert exc.value.code == "role_mapping_missing"


def test_an_unknown_user_is_refused(admin_a):
    with pytest.raises(role_grants.TargetNotEligible) as exc:
        role_grants.create_request(actor=admin_a, target_user_id=999999, reason=REASON)
    assert exc.value.code == "unknown_user"


def test_only_one_open_request_per_target(admin_a, admin_b, target):
    first = _request(admin_a, target)
    with pytest.raises(role_grants.DuplicateOpenRequest):  # PENDING
        _request(admin_b, target)
    role_grants.approve(actor=admin_b, request_id=first.pk)
    with pytest.raises(role_grants.DuplicateOpenRequest):  # APPROVED is still open
        _request(admin_b, target)
    assert RoleGrantRequest.objects.count() == 1


def test_a_new_request_is_allowed_after_a_rejection(admin_a, admin_b, target):
    first = _request(admin_a, target)
    role_grants.reject(actor=admin_b, request_id=first.pk, reason="Not needed yet.")
    second = _request(admin_a, target)
    assert second.pk != first.pk and second.status == RoleGrantRequest.Status.PENDING


# --- 3, 4, 5: decision ---------------------------------------------------------------------------


def test_a_different_authorized_admin_approves(admin_a, admin_b, target):
    row = _request(admin_a, target)
    approved = role_grants.approve(actor=admin_b, request_id=row.pk, note="Agreed.")
    approved.refresh_from_db()
    assert approved.status == RoleGrantRequest.Status.APPROVED
    assert approved.decided_by_id == admin_b.pk and approved.decided_at is not None
    assert approved.decision_note == "Agreed."
    assert approved.approved_snapshot["roles"] == sorted(_roles(target))
    assert approved.approved_snapshot["employee_id"] == target.employee.pk
    assert approved.version == 2
    assert MANAGER not in _roles(target)  # approval grants nothing


def test_the_requester_cannot_approve_or_reject_their_own_request(admin_a, target):
    row = _request(admin_a, target)
    with pytest.raises(role_grants.SelfDecisionRefused):
        role_grants.approve(actor=admin_a, request_id=row.pk)
    with pytest.raises(role_grants.SelfDecisionRefused):
        role_grants.reject(actor=admin_a, request_id=row.pk, reason="No.")
    row.refresh_from_db()
    assert row.status == RoleGrantRequest.Status.PENDING and row.decided_by_id is None
    refusals = audit("role_grant_request.refused")
    assert (
        refusals.filter(entity_id=str(row.pk), new_value__code="requester_cannot_decide").count()
        == 2
    )


def test_the_target_cannot_decide_or_execute_their_own_grant_even_with_manage_users(
    admin_a, admin_b, target
):
    target.user_permissions.add(Permission.objects.get(codename="manage_users"))
    target = User.objects.get(pk=target.pk)  # a fresh permission cache
    assert target.has_perm(roles.PERM_MANAGE_USERS)
    row = _request(admin_a, target)
    with pytest.raises(role_grants.HiddenFromTarget):
        role_grants.approve(actor=target, request_id=row.pk)
    with pytest.raises(role_grants.HiddenFromTarget):
        role_grants.reject(actor=target, request_id=row.pk, reason="No.")
    role_grants.approve(actor=admin_b, request_id=row.pk)
    with pytest.raises(role_grants.HiddenFromTarget):
        role_grants.execute(actor=target, request_id=row.pk)
    row.refresh_from_db()
    assert row.status == RoleGrantRequest.Status.APPROVED and MANAGER not in _roles(target)
    assert audit("role_grant_request.refused").filter(new_value__code="not_found").count() == 3


def test_the_target_does_not_see_their_own_request(admin_a, target):
    target.user_permissions.add(Permission.objects.get(codename="manage_users"))
    target = User.objects.get(pk=target.pk)
    row = _request(admin_a, target)
    with pytest.raises(role_grants.RoleGrantNotFound):
        role_grants.get_request(actor=target, request_id=row.pk)
    assert list(role_grants.list_requests(actor=target)) == []
    assert list(role_grants.list_requests(actor=admin_a)) == [row]


# --- 6, 7: authority -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "build",
    [
        lambda: make_person("p1@example.com", roles.EMPLOYEE),
        lambda: make_person("p2@example.com", roles.EMPLOYEE, roles.HR),
        lambda: make_person("p3@example.com", roles.EMPLOYEE, roles.INSURANCE, MANAGER),
        lambda: make_person("p4@example.com", roles.EMPLOYEE, roles.OPERATIONS_MANAGER),
        lambda: make_person("p5@example.com", roles.EMPLOYEE, roles.ADMIN, active=False),
    ],
)
def test_users_without_authority_cannot_request_approve_reject_execute_or_list(
    admin_a, admin_b, target, build
):
    outsider = build()
    row = _request(admin_a, target)
    with pytest.raises(role_grants.RoleGrantPermissionDenied):
        _request(outsider, target)
    with pytest.raises(role_grants.RoleGrantPermissionDenied):
        role_grants.approve(actor=outsider, request_id=row.pk)
    with pytest.raises(role_grants.RoleGrantPermissionDenied):
        role_grants.reject(actor=outsider, request_id=row.pk, reason="No.")
    with pytest.raises(role_grants.RoleGrantPermissionDenied):
        role_grants.list_requests(actor=outsider)
    role_grants.approve(actor=admin_b, request_id=row.pk)
    with pytest.raises(role_grants.RoleGrantPermissionDenied):
        role_grants.execute(actor=outsider, request_id=row.pk)
    row.refresh_from_db()
    assert row.status == RoleGrantRequest.Status.APPROVED and MANAGER not in _roles(target)
    assert audit("role_grant_request.refused").filter(actor_user=outsider).count() == 4


def test_boss_gets_no_new_authority_the_permission_stays_with_admin(admin_a, target):
    holders = [
        name for name, perms in roles.ROLE_PERMISSIONS.items() if roles.PERM_MANAGE_USERS in perms
    ]
    assert holders == [roles.ADMIN]  # the existing policy: only Admin holds accounts.manage_users
    assert roles.BOSS not in roles.ROLE_PERMISSIONS  # retired: no default grants at all
    boss = make_person("boss.only@example.com", roles.EMPLOYEE, roles.BOSS, employee="OPS")
    row = _request(admin_a, target)
    with pytest.raises(role_grants.RoleGrantPermissionDenied):
        _request(boss, target)
    with pytest.raises(role_grants.RoleGrantPermissionDenied):
        role_grants.approve(actor=boss, request_id=row.pk)
    with pytest.raises(role_grants.RoleGrantPermissionDenied):
        role_grants.list_requests(actor=boss)


def test_a_login_holding_admin_and_boss_acts_through_admin_exactly_as_before(admin_a, target):
    both = make_person("both@example.com", roles.EMPLOYEE, roles.ADMIN, roles.BOSS, employee="OPS")
    row = _request(admin_a, target)
    assert role_grants.approve(actor=both, request_id=row.pk).decided_by_id == both.pk


def test_authority_is_re_read_at_decision_time(admin_a, admin_b, target):
    row = _request(admin_a, target)
    stale_actor = admin_b  # the instance still carries the Admin role in its permission cache
    assert stale_actor.has_perm(roles.PERM_MANAGE_USERS)
    User.objects.get(pk=admin_b.pk).groups.clear()  # the role is removed meanwhile
    with pytest.raises(role_grants.RoleGrantPermissionDenied):
        role_grants.approve(actor=stale_actor, request_id=row.pk)
    admin_b = User.objects.get(pk=admin_b.pk)
    admin_b.groups.set(Group.objects.filter(name=roles.ADMIN))
    User.objects.filter(pk=admin_b.pk).update(is_active=False)  # or the login is deactivated
    with pytest.raises(role_grants.RoleGrantPermissionDenied):
        role_grants.approve(actor=User.objects.get(pk=admin_b.pk), request_id=row.pk)


# --- 8, 9, 10: rejection and the state machine ----------------------------------------------------


def test_rejection_requires_a_reason_and_records_it(admin_a, admin_b, target):
    row = _request(admin_a, target)
    for reason in ("", "   ", None):
        with pytest.raises(role_grants.ReasonRequired):
            role_grants.reject(actor=admin_b, request_id=row.pk, reason=reason)
    row.refresh_from_db()
    assert row.status == RoleGrantRequest.Status.PENDING
    rejected = role_grants.reject(actor=admin_b, request_id=row.pk, reason=" Not now. ")
    rejected.refresh_from_db()
    assert rejected.status == RoleGrantRequest.Status.REJECTED
    assert rejected.decision_note == "Not now." and rejected.decided_by_id == admin_b.pk
    assert rejected.approved_snapshot is None


def test_a_rejected_request_cannot_be_executed_approved_or_rejected_again(
    admin_a, admin_b, admin_c, target
):
    row = _request(admin_a, target)
    role_grants.reject(actor=admin_b, request_id=row.pk, reason="No.")
    with pytest.raises(role_grants.RequestNotApproved):
        role_grants.execute(actor=admin_c, request_id=row.pk)
    with pytest.raises(role_grants.RequestNotPending):
        role_grants.approve(actor=admin_c, request_id=row.pk)
    with pytest.raises(role_grants.RequestNotPending):
        role_grants.reject(actor=admin_c, request_id=row.pk, reason="Again.")
    row.refresh_from_db()
    assert row.status == RoleGrantRequest.Status.REJECTED and row.decided_by_id == admin_b.pk
    assert MANAGER not in _roles(target)


def test_a_pending_request_cannot_be_executed(admin_a, admin_b, target):
    row = _request(admin_a, target)
    for actor in (admin_a, admin_b):
        with pytest.raises(role_grants.RequestNotApproved):
            role_grants.execute(actor=actor, request_id=row.pk)
    assert MANAGER not in _roles(target)


def test_a_decision_cannot_be_overwritten(admin_a, admin_b, admin_c, target):
    row = _approved(admin_a, admin_b, target)
    with pytest.raises(role_grants.RequestNotPending):
        role_grants.reject(actor=admin_c, request_id=row.pk, reason="Changed my mind.")
    with pytest.raises(role_grants.RequestNotPending):
        role_grants.approve(actor=admin_c, request_id=row.pk)
    row.refresh_from_db()
    assert row.status == RoleGrantRequest.Status.APPROVED and row.decided_by_id == admin_b.pk


def test_an_unknown_request_is_not_found(admin_a):
    for call in (
        lambda: role_grants.approve(actor=admin_a, request_id=424242),
        lambda: role_grants.reject(actor=admin_a, request_id=424242, reason="x"),
        lambda: role_grants.execute(actor=admin_a, request_id=424242),
        lambda: role_grants.get_request(actor=admin_a, request_id=424242),
    ):
        with pytest.raises(role_grants.RoleGrantNotFound):
            call()


# --- 11, 12: execution ---------------------------------------------------------------------------


def test_execution_grants_exactly_the_insurance_manager_role_and_nothing_else(
    admin_a, admin_b, target
):
    row = _approved(admin_a, admin_b, target)
    groups_before = _roles(target)
    other_before = {
        "is_active": target.is_active,
        "email": target.email,
        "perms": sorted(target.user_permissions.values_list("pk", flat=True)),
    }
    done = role_grants.execute(actor=admin_a, request_id=row.pk)  # the requester may execute
    done.refresh_from_db()
    assert done.status == RoleGrantRequest.Status.EXECUTED
    assert done.executed_by_id == admin_a.pk and done.executed_at is not None
    assert done.version == 3
    assert _roles(target) - groups_before == {MANAGER}
    assert groups_before - _roles(target) == set()
    fresh = User.objects.get(pk=target.pk)
    assert other_before == {
        "is_active": fresh.is_active,
        "email": fresh.email,
        "perms": sorted(fresh.user_permissions.values_list("pk", flat=True)),
    }
    # the role works: Insurance access plus manage_renewals
    assert fresh.has_perm(roles.PERM_MANAGE_INSURANCE_RENEWALS)


def test_the_approver_or_any_other_admin_may_also_execute(admin_a, admin_b, admin_c, target):
    row = _approved(admin_a, admin_b, target)
    assert role_grants.execute(actor=admin_c, request_id=row.pk).executed_by_id == admin_c.pk
    other = make_candidate("target2@example.com")
    second = _approved(admin_a, admin_c, other)
    assert role_grants.execute(actor=admin_b, request_id=second.pk).executed_by_id == admin_b.pk


def test_executing_twice_is_a_no_op_with_one_grant_and_one_audit_event(admin_a, admin_b, target):
    row = _approved(admin_a, admin_b, target)
    first = role_grants.execute(actor=admin_a, request_id=row.pk)
    second = role_grants.execute(actor=admin_b, request_id=row.pk)
    assert first.pk == second.pk and second.status == RoleGrantRequest.Status.EXECUTED
    assert second.executed_by_id == admin_a.pk and second.version == 3  # unchanged by the retry
    assert target.groups.filter(name=MANAGER).count() == 1
    assert audit("role_grant_request.executed").filter(entity_id=str(row.pk)).count() == 1
    role_changes = AuditLog.objects.filter(
        action=actions.USER_ROLE_CHANGED, entity_type="user", entity_id=str(target.pk)
    )
    assert role_changes.count() == 1
    assert role_changes.get().context["request_id"] == row.pk


# --- 14, 15: execution re-verification -----------------------------------------------------------


def test_a_deactivated_target_blocks_execution(admin_a, admin_b, target):
    row = _approved(admin_a, admin_b, target)
    User.objects.filter(pk=target.pk).update(is_active=False)
    with pytest.raises(role_grants.TargetNoLongerEligible) as exc:
        role_grants.execute(actor=admin_a, request_id=row.pk)
    assert exc.value.code == "target_inactive" and exc.value.status_code == 409
    row.refresh_from_db()
    assert row.status == RoleGrantRequest.Status.APPROVED and MANAGER not in _roles(target)


def test_an_inactive_employee_blocks_execution(admin_a, admin_b, target):
    row = _approved(admin_a, admin_b, target)
    employee = target.employee
    employee.is_active = False
    employee.save()
    with pytest.raises(role_grants.TargetNoLongerEligible) as exc:
        role_grants.execute(actor=admin_a, request_id=row.pk)
    assert exc.value.code == "target_employee_inactive"
    assert MANAGER not in _roles(target)


def test_an_unlinked_employee_blocks_execution(admin_a, admin_b, target):
    row = _approved(admin_a, admin_b, target)
    employee = target.employee
    employee.user = None
    employee.save()
    with pytest.raises(role_grants.TargetNoLongerEligible) as exc:
        role_grants.execute(actor=admin_a, request_id=row.pk)
    assert exc.value.code == "target_has_no_employee"


def test_removing_the_insurance_role_after_approval_blocks_execution(admin_a, admin_b, target):
    row = _approved(admin_a, admin_b, target)
    target.groups.remove(Group.objects.get(name=roles.INSURANCE))
    with pytest.raises(role_grants.TargetNoLongerEligible) as exc:
        role_grants.execute(actor=admin_a, request_id=row.pk)
    assert exc.value.code == "target_lacks_insurance_role"
    assert MANAGER not in _roles(target)


def test_changed_roles_after_approval_make_the_approval_stale(admin_a, admin_b, target):
    row = _approved(admin_a, admin_b, target)
    target.groups.add(Group.objects.get(name=roles.LOAN))  # any change to the roles tuple
    with pytest.raises(role_grants.StaleApproval) as exc:
        role_grants.execute(actor=admin_a, request_id=row.pk)
    assert exc.value.code == "approval_stale" and exc.value.status_code == 409
    row.refresh_from_db()
    assert row.status == RoleGrantRequest.Status.APPROVED and MANAGER not in _roles(target)


def test_a_target_that_became_admin_or_boss_after_approval_is_refused(admin_a, admin_b, target):
    row = _approved(admin_a, admin_b, target)
    target.groups.add(Group.objects.get(name=roles.BOSS))
    with pytest.raises(role_grants.TargetNoLongerEligible) as exc:
        role_grants.execute(actor=admin_a, request_id=row.pk)
    assert exc.value.code == "target_is_admin_or_boss"


def test_a_target_that_became_a_manager_by_other_means_is_refused(admin_a, admin_b, target):
    row = _approved(admin_a, admin_b, target)
    target.groups.add(Group.objects.get(name=MANAGER))  # e.g. a restored backup or a data fix
    with pytest.raises(role_grants.TargetNoLongerEligible) as exc:
        role_grants.execute(actor=admin_a, request_id=row.pk)
    assert exc.value.code == "target_already_manager"


def test_the_target_changing_before_approval_blocks_the_approval(admin_a, admin_b, target):
    row = _request(admin_a, target)
    User.objects.filter(pk=target.pk).update(is_active=False)
    with pytest.raises(role_grants.TargetNoLongerEligible):
        role_grants.approve(actor=admin_b, request_id=row.pk)
    row.refresh_from_db()
    assert row.status == RoleGrantRequest.Status.PENDING


# --- 16: audit -----------------------------------------------------------------------------------


def test_every_step_is_audited_with_the_actor(admin_a, admin_b, admin_c, target):
    row = _request(admin_a, target)
    second = _request(admin_a, make_candidate("target3@example.com"))
    role_grants.approve(actor=admin_b, request_id=row.pk, note="fine")
    role_grants.reject(actor=admin_c, request_id=second.pk, reason="Later.")
    role_grants.execute(actor=admin_c, request_id=row.pk)
    for action, request_id, actor in (
        ("role_grant_request.requested", row.pk, admin_a),
        ("role_grant_request.approved", row.pk, admin_b),
        ("role_grant_request.rejected", second.pk, admin_c),
        ("role_grant_request.executed", row.pk, admin_c),
    ):
        entry = audit(action).get(entity_id=str(request_id))
        assert entry.actor_user_id == actor.pk, action
    assert audit("role_grant_request.requested").get(entity_id=str(row.pk)).new_value["reason"]
    assert audit("role_grant_request.rejected").get().new_value["reason"] == "Later."
    executed = audit("role_grant_request.executed").get()
    assert executed.new_value["roles_after"] == sorted(
        {*executed.new_value["roles_before"], MANAGER}
    )


# --- 17: failed execution leaves nothing ---


def test_a_failed_execution_leaves_no_partial_grant_and_the_request_stays_approved(
    admin_a, admin_b, target, monkeypatch
):
    row = _approved(admin_a, admin_b, target)
    real_record = role_grants.record

    def boom(**kwargs):
        if kwargs.get("action") == "role_grant_request.executed":
            raise RuntimeError("forced failure after the group was added")
        return real_record(**kwargs)

    monkeypatch.setattr(role_grants, "record", boom)
    with pytest.raises(RuntimeError):
        role_grants.execute(actor=admin_a, request_id=row.pk)
    monkeypatch.undo()
    row.refresh_from_db()
    assert row.status == RoleGrantRequest.Status.APPROVED
    assert row.executed_by_id is None and row.executed_at is None and row.version == 2
    assert MANAGER not in _roles(target)  # the group add was rolled back with the rest
    assert not AuditLog.objects.filter(
        action=actions.USER_ROLE_CHANGED, entity_type="user", entity_id=str(target.pk)
    ).exists()
    assert not audit("role_grant_request.executed").exists()
    assert audit("role_grant_request.execute_failed").filter(entity_id=str(row.pk)).count() == 1
    # the retry succeeds once the cause is gone
    assert role_grants.execute(actor=admin_a, request_id=row.pk).status == "EXECUTED"
    assert MANAGER in _roles(target)


# --- 18: nothing else moves ----------------------------------------------------------------------


def test_existing_role_permissions_are_untouched_by_the_whole_workflow(admin_a, admin_b, target):
    before = group_snapshot()
    admin_before = sorted(User.objects.get(pk=admin_a.pk).get_all_permissions())
    row = _approved(admin_a, admin_b, target)
    role_grants.execute(actor=admin_b, request_id=row.pk)
    assert group_snapshot() == before
    assert before[MANAGER] == [roles.PERM_MANAGE_INSURANCE_RENEWALS]
    assert roles.PERM_MANAGE_INSURANCE_RENEWALS not in before[roles.ADMIN]
    assert roles.PERM_MANAGE_INSURANCE_RENEWALS not in before[roles.BOSS]
    assert sorted(User.objects.get(pk=admin_a.pk).get_all_permissions()) == admin_before
    assert MANAGER not in _roles(admin_a) and MANAGER not in _roles(admin_b)


# --- the bypass is closed ----------------------------------------------------------------------


def _refusal_count():
    return audit("user.insurance_manager_direct_grant_refused", entity_type="user").count()


def test_create_user_refuses_the_insurance_manager_role(admin_a):
    with pytest.raises(FieldValidationError) as exc:
        services.create_user(
            actor=admin_a,
            email="new.mgr@example.com",
            roles=[roles.EMPLOYEE, roles.INSURANCE, MANAGER],
            password="Ledger-Sandstone-2026",
        )
    assert exc.value.code == "insurance_manager_requires_approval"
    assert "role-grant-requests" in exc.value.message and "roles" in exc.value.fields
    assert not User.objects.filter(email="new.mgr@example.com").exists()
    assert _refusal_count() == 1  # audited and kept


def test_update_user_refuses_to_add_the_insurance_manager_role(admin_a, target):
    with pytest.raises(FieldValidationError) as exc:
        services.update_user(
            actor=admin_a, user=target, roles=[roles.EMPLOYEE, roles.INSURANCE, MANAGER]
        )
    assert exc.value.code == "insurance_manager_requires_approval"
    assert MANAGER not in _roles(target) and _refusal_count() == 1


def test_update_user_still_changes_other_roles_and_keeps_or_removes_a_held_manager(admin_a, target):
    out = services.update_user(
        actor=admin_a, user=target, roles=[roles.EMPLOYEE, roles.INSURANCE, roles.LOAN]
    )
    assert _roles(out) == {roles.EMPLOYEE, roles.INSURANCE, roles.LOAN}  # Insurance: as before
    holder = make_person("holder@example.com", roles.EMPLOYEE, roles.INSURANCE, MANAGER)
    kept = services.update_user(
        actor=admin_a, user=holder, roles=[roles.EMPLOYEE, roles.INSURANCE, MANAGER, roles.LOAN]
    )
    assert _roles(kept) == {roles.EMPLOYEE, roles.INSURANCE, MANAGER, roles.LOAN}
    removed = services.update_user(
        actor=admin_a, user=holder, roles=[roles.EMPLOYEE, roles.INSURANCE]
    )  # removing stays a single-actor change
    assert _roles(removed) == {roles.EMPLOYEE, roles.INSURANCE}
    assert _refusal_count() == 0


def test_the_execution_service_is_the_only_path_that_adds_the_role(admin_a, admin_b, target):
    row = _approved(admin_a, admin_b, target)
    role_grants.execute(actor=admin_a, request_id=row.pk)
    assert MANAGER in _roles(target)
    assert _refusal_count() == 0
