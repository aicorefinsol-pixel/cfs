"""K1 + K2 (owner approval, 28 Oct 2026).

K1 - KYC authority: ONLY the server-side department verification rule (the Operations Team; an MIS
Executive filed under Operations included) records KYC. The clients.update_kyc permission -
held by a role or granted directly - authorizes nothing; Admin and Boss manage the verification
rules but never record KYC; nobody records the KYC of a client assigned to them.

K2 - KYC business-submission gate: new business is refused (409 kyc_not_verified) for every
product category until the client's KYC is COMPLETED; nothing is stored or audited for a refused
submission; the verification-stage gate stays."""

import importlib

import pytest
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.utils import timezone

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.clients.models import Client, ClientEvent
from apps.crm.models import BusinessTransaction, ProductCategory
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.verification import services as rules_services
from apps.verification.models import VerificationRule
from apps.verification.tests.support import complete_kyc

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()
TXNS = "/api/v1/crm/transactions/"
KYC_MESSAGE = "This client's KYC is not verified yet, so new business cannot be submitted."


def _update_kyc():
    return Permission.objects.get(content_type__app_label="clients", codename="update_kyc")


def _employee(make_user, code, *role_names, email, **emp):
    user = make_user(*role_names, email=email)
    EmployeeFactory(user=user, email=email, department=Department.objects.get(code=code), **emp)
    return user


def _record(api, client, status="COMPLETED", version=None):
    current = Client.objects.get(pk=client.pk)
    return api.post(
        f"/api/v1/clients/{client.pk}/kyc/",
        {
            "version": version or current.version,
            "status": status,
            "completed_on": TODAY.isoformat() if status == "COMPLETED" else None,
            "note": "KYC documents checked",
        },
        format="json",
    )


def _actions(api, client):
    response = api.get(f"/api/v1/clients/{client.pk}/")
    return response.json().get("allowed_actions", []) if response.status_code == 200 else None


# --- K1: who may record KYC -------------------------------------------------------------------


def _actor(case, make_user):  # noqa: C901 - one branch per case keeps the matrix readable
    if case == "OPS":
        return _employee(make_user, "OPS", roles.EMPLOYEE, email="ops@example.com")
    if case == "MIS_OPS":
        return _employee(make_user, "OPS", roles.MIS_EXECUTIVE, email="mis-ops@example.com")
    if case == "ADMIN":
        return make_user(roles.ADMIN, email="admin-k1@example.com")
    if case == "ADMIN_FILED_UNDER_OPS":
        return _employee(make_user, "OPS", roles.ADMIN, email="admin-ops@example.com")
    if case == "BOSS":
        return make_user(roles.BOSS, email="boss-k1@example.com")
    if case == "BOSS_AND_ADMIN":
        return make_user(roles.ADMIN, roles.BOSS, email="boss-admin@example.com")
    if case in ("INS", "LOAN"):
        return _employee(make_user, case, roles.EMPLOYEE, email=f"{case.lower()}@example.com")
    if case == "HR_FILED_UNDER_OPS":
        return _employee(make_user, "OPS", roles.HR, email="hr-ops@example.com")
    if case == "INACTIVE_OPS_EMPLOYEE":
        return _employee(
            make_user, "OPS", roles.EMPLOYEE, email="ops-left@example.com", is_active=False
        )
    if case == "MIS_NO_DEPARTMENT_WITH_DIRECT_GRANT":
        user = make_user(roles.MIS_EXECUTIVE, email="mis-grant@example.com")
        user.user_permissions.add(_update_kyc())
        return user
    if case == "BOSS_WITH_DIRECT_GRANT":
        user = make_user(roles.BOSS, email="boss-grant@example.com")
        user.user_permissions.add(_update_kyc())
        return user
    if case == "INS_WITH_DIRECT_GRANT":
        user = _employee(make_user, "INS", roles.EMPLOYEE, email="ins-grant@example.com")
        user.user_permissions.add(_update_kyc())
        return user
    raise AssertionError(case)


@pytest.mark.parametrize(
    "case, allowed",
    [
        ("OPS", True),
        ("MIS_OPS", True),  # D-05: department-bound MIS
        ("ADMIN", False),
        ("ADMIN_FILED_UNDER_OPS", False),  # a KRA reviewer role is never a department verifier
        ("BOSS", False),
        ("BOSS_AND_ADMIN", False),
        ("INS", False),
        ("LOAN", False),
        ("HR_FILED_UNDER_OPS", False),
        ("INACTIVE_OPS_EMPLOYEE", False),
        ("MIS_NO_DEPARTMENT_WITH_DIRECT_GRANT", False),
        ("BOSS_WITH_DIRECT_GRANT", False),
        ("INS_WITH_DIRECT_GRANT", False),
    ],
)
def test_only_the_operations_rule_records_kyc(case, allowed, make_user, client_for, client_obj):
    api = client_for(_actor(case, make_user))
    actions = _actions(api, client_obj)
    assert ("record_kyc" in (actions or [])) is allowed, (case, actions)
    response = _record(api, client_obj)
    assert (response.status_code == 200) is allowed, (case, response.status_code)
    if not allowed:
        assert response.status_code in (403, 404), case
    assert (Client.objects.get(pk=client_obj.pk).kyc_status == "COMPLETED") is allowed


def test_the_rm_never_records_kyc(rm_emp, client_for, client_obj):
    api = client_for(rm_emp.user)
    assert "record_kyc" not in _actions(api, client_obj)
    assert _record(api, client_obj).status_code == 403
    assert Client.objects.get(pk=client_obj.pk).kyc_status != "COMPLETED"


def test_an_rm_who_also_holds_admin_cannot_record_own_clients_kyc(rm_emp, client_for, client_obj):
    """The Phase A loophole: Admin + RM on one login recorded KYC on its own client (200)."""
    rm_emp.user.groups.add(Group.objects.get(name=roles.ADMIN))
    api = client_for(rm_emp.user)
    assert "record_kyc" not in _actions(api, client_obj)
    assert _record(api, client_obj).status_code == 403
    assert Client.objects.get(pk=client_obj.pk).kyc_status != "COMPLETED"


def test_nobody_records_the_kyc_of_a_client_assigned_to_them(make_user, client_for, client_obj):
    ops = _employee(make_user, "OPS", roles.EMPLOYEE, email="ops-owner@example.com")
    Client.objects.filter(pk=client_obj.pk).update(assigned_rm=ops.employee)  # test setup
    api = client_for(ops)
    assert "record_kyc" not in _actions(api, client_obj)
    response = _record(api, client_obj)
    assert response.status_code == 403
    assert response.json()["message"] == "You cannot record the KYC of a client assigned to you."


def test_assigned_mode_limits_kyc_to_the_assigned_members(make_user, client_for, client_obj):
    admin = make_user(roles.ADMIN, email="rules-admin@example.com")
    alice = _employee(make_user, "OPS", roles.EMPLOYEE, email="alice-ops@example.com")
    bob = _employee(make_user, "OPS", roles.EMPLOYEE, email="bob-ops@example.com")
    rules_services.add_assignment(
        actor=admin, category="KYC", employee_id=alice.employee.pk, reason="Senior KYC verifier"
    )
    rule = VerificationRule.objects.get(category="KYC")
    rules_services.set_mode(
        actor=admin,
        category="KYC",
        mode="ASSIGNED",
        version=rule.version,
        reason="Only the senior verifier",
    )
    assert _record(client_for(bob), client_obj).status_code == 403
    assert _record(client_for(alice), client_obj).status_code == 200
    # the Admin manages the rule but still cannot record KYC
    assert _record(client_for(admin), client_obj, status="PENDING").status_code == 403


def test_version_conflict_audit_and_client_event_are_kept(make_user, client_for, client_obj):
    ops = client_for(_employee(make_user, "OPS", roles.EMPLOYEE, email="ops-audit@example.com"))
    before = AuditLog.objects.filter(action="client.kyc_recorded").count()
    stale = _record(ops, client_obj, version=Client.objects.get(pk=client_obj.pk).version + 5)
    assert stale.status_code == 409
    assert Client.objects.get(pk=client_obj.pk).kyc_status != "COMPLETED"
    assert _record(ops, client_obj).status_code == 200
    log = AuditLog.objects.filter(action="client.kyc_recorded").order_by("-id").first()
    assert AuditLog.objects.filter(action="client.kyc_recorded").count() == before + 1
    assert log.actor_user.email == "ops-audit@example.com"
    assert log.new_value["kyc_status"]["new"] == "COMPLETED"
    assert ClientEvent.objects.filter(
        client_id=client_obj.pk, action="client.kyc_recorded"
    ).exists()


def test_0018_removes_only_the_admin_grant_and_keeps_direct_grants(make_user):
    """accounts 0018 touches the Admin GROUP only: a user's own (direct) grant and every other
    role stay as they are; the reverse gives the Admin group the grant back."""
    migration = importlib.import_module(
        "apps.accounts.migrations.0018_admin_kyc_by_operations_only"
    )
    direct = make_user(roles.EMPLOYEE, email="direct-grant@example.com")
    direct.user_permissions.add(_update_kyc())
    admin_group = Group.objects.get(name=roles.ADMIN)
    assert not admin_group.permissions.filter(codename="update_kyc").exists()  # migrated state
    state = MigrationLoader(connection).project_state(
        ("accounts", "0018_admin_kyc_by_operations_only")
    )
    migration.restore_grant(state.apps, None)
    assert admin_group.permissions.filter(codename="update_kyc").exists()
    migration.remove_grant(state.apps, None)
    assert not admin_group.permissions.filter(codename="update_kyc").exists()
    assert direct.user_permissions.filter(codename="update_kyc").exists()
    others = Group.objects.exclude(name=roles.ADMIN).filter(permissions__codename="update_kyc")
    assert not others.exists()


# --- K2: business submission waits for a completed KYC ------------------------------------------


def _submit(api, client, code):
    return api.post(
        TXNS,
        {
            "client": client.pk,
            "product_category": code,
            "transaction_date": TODAY.isoformat(),
            "amount": "5000",
            "frequency": "MONTHLY",
            "external_ref": f"K2-{code}",
        },
        format="json",
    )


ALL_CATEGORIES = [
    "SIP",
    "LUMPSUM_MF",
    "PMS",
    "AIF",
    "BONDS",
    "HEALTH_INS",
    "LIFE_INS",
    "LOAN",
    "OTHER",
]


def test_every_seeded_product_category_is_covered():
    assert sorted(ProductCategory.objects.values_list("code", flat=True)) == sorted(ALL_CATEGORIES)


@pytest.mark.parametrize("kyc", ["UNKNOWN", "PENDING"])
@pytest.mark.parametrize("code", ALL_CATEGORIES)
def test_business_is_refused_until_kyc_is_completed(code, kyc, rm_emp, client_for, client_obj):
    Client.objects.filter(pk=client_obj.pk).update(kyc_status=kyc, kyc_completed_on=None)
    audit_before = AuditLog.objects.filter(action="crm.transaction_submitted").count()
    response = _submit(client_for(rm_emp.user), client_obj, code)
    assert response.status_code == 409, response.content
    assert response.json()["code"] == "kyc_not_verified"
    assert response.json()["message"].startswith(KYC_MESSAGE)
    assert not BusinessTransaction.objects.exists()  # nothing stored ...
    assert AuditLog.objects.filter(action="crm.transaction_submitted").count() == audit_before


@pytest.mark.parametrize("code", ALL_CATEGORIES)
def test_business_is_accepted_once_kyc_is_completed(code, rm_emp, client_for, client_obj):
    complete_kyc(client_obj)
    response = _submit(client_for(rm_emp.user), client_obj, code)
    assert response.status_code == 201, response.content
    assert response.json()["status"] == "SUBMITTED"
    assert AuditLog.objects.filter(action="crm.transaction_submitted").count() == 1


def test_the_client_screen_says_why_submission_is_blocked(rm_emp, client_for, client_obj):
    api = client_for(rm_emp.user)
    Client.objects.filter(pk=client_obj.pk).update(kyc_status="PENDING", kyc_completed_on=None)
    assert (
        api.get(f"/api/v1/clients/{client_obj.pk}/")
        .json()["submit_blocked_reason"]
        .startswith(KYC_MESSAGE)
    )
    complete_kyc(client_obj)
    assert api.get(f"/api/v1/clients/{client_obj.pk}/").json()["submit_blocked_reason"] is None


def test_kyc_downgraded_after_submission_still_blocks_verification(
    rm_emp, make_user, client_for, client_obj
):
    """The P1 verification gate stays: business submitted while KYC was COMPLETED cannot be
    verified once KYC is pending again; a rejection stays possible."""
    complete_kyc(client_obj)
    txn_id = _submit(client_for(rm_emp.user), client_obj, "SIP").json()["id"]
    ops_user = _employee(make_user, "OPS", roles.EMPLOYEE, email="ops-verify@example.com")
    ops = client_for(ops_user)
    assert _record(ops, client_obj, status="PENDING").status_code == 200
    txn = BusinessTransaction.objects.get(pk=txn_id)
    verify = ops.post(
        f"{TXNS}{txn_id}/decide/",
        {"version": txn.version, "decision": "VERIFIED", "evidence_ref": "RTA statement"},
        format="json",
    )
    assert verify.status_code == 409 and verify.json()["code"] == "kyc_not_verified"
    reject = ops.post(
        f"{TXNS}{txn_id}/decide/",
        {"version": txn.version, "decision": "REJECTED", "note": "KYC pending again"},
        format="json",
    )
    assert reject.status_code == 200 and reject.json()["status"] == "REJECTED"


def test_portfolio_review_submission_and_crm_activity_are_not_gated(rm_emp, client_for, client_obj):
    """Only business submission was approved for gating (D-K4 / D-K5 not approved)."""
    from apps.clients import kyc_gate

    assert kyc_gate.gated_stages() == frozenset({"TRANSACTION_SUBMIT", "TRANSACTION_VERIFY"})
    api = client_for(rm_emp.user)
    review = api.post(
        f"/api/v1/clients/{client_obj.pk}/reviews/",
        {"review_date": TODAY.isoformat(), "notes": ""},
        format="json",
    )
    assert review.status_code == 201, review.content
    submitted = api.post(
        f"/api/v1/clients/reviews/{review.json()['id']}/submit/",
        {"version": review.json()["version"], "confirms_no_change": True},
        format="json",
    )  # Release B: an unchanged review is confirmed
    assert submitted.status_code == 200, submitted.content
