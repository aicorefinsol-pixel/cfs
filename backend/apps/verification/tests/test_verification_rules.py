"""P2 (27 Oct 2026): Admin-configurable verification rules - persisted, audited, enforced on every
verification action, never wider than the protected department, never leaving a category with
nobody able to verify it."""

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.crm.models import BusinessTransaction, ProductCategory
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.verification.models import VerificationRule, VerifierAssignment
from apps.verification.tests.support import complete_kyc

pytestmark = pytest.mark.django_db
RULES = "/api/v1/verification-rules/"
TXNS = "/api/v1/crm/transactions/"
TODAY = timezone.localdate()


@pytest.fixture
def member(make_user):
    def _make(code, email, *roles_):
        user = make_user(*(roles_ or (roles.EMPLOYEE,)), email=email)
        EmployeeFactory(user=user, email=email, department=Department.objects.get(code=code))
        return user

    return _make


@pytest.fixture
def sip(client_obj, rm_emp):
    complete_kyc(client_obj)

    def _make(ref="S-1", code="SIP"):
        return BusinessTransaction.objects.create(
            client=client_obj,
            rm=rm_emp,
            submitted_by=rm_emp.user,
            product_category=ProductCategory.objects.get(code=code),
            transaction_date=TODAY,
            amount=1000,
            annualized_amount=1000,
            frequency="ONE_TIME",
            external_ref=ref,
        )

    return _make


def _verify(api, txn):
    return api.post(
        f"{TXNS}{txn.pk}/decide/",
        {"version": txn.version, "decision": "VERIFIED", "evidence_ref": "Statement"},
        format="json",
    )


def _rule(api, category):
    return next(r for r in api.get(RULES).json() if r["category"] == category)


def test_seeded_rules_are_the_department_defaults(admin_client):
    rows = admin_client.get(RULES).json()
    assert [
        (r["category"], r["mode"], [d["code"] for d in r["protected_departments"]]) for r in rows
    ] == [
        ("SIP", "DEPARTMENT", ["OPS"]),
        ("LUMPSUM", "DEPARTMENT", ["OPS"]),
        ("NONE", "DEPARTMENT", ["OPS"]),
        ("INSURANCE", "DEPARTMENT", ["INS"]),
        ("LOAN", "DEPARTMENT", ["LOAN"]),
        ("KYC", "DEPARTMENT", ["OPS"]),
    ]


@pytest.mark.parametrize(
    "role",
    [
        roles.HR,
        roles.BOSS,
        roles.MIS_EXECUTIVE,
        roles.RELATIONSHIP_MANAGER,
        roles.EMPLOYEE,
        roles.DIGITAL_MARKETING_EXECUTIVE,
    ],
)
def test_only_the_admin_reads_or_changes_the_rules(role, make_user, client_for):
    api = client_for(make_user(role, email="not-admin@example.com"))
    assert api.get(RULES).status_code == 403
    assert (
        api.patch(
            f"{RULES}SIP/", {"mode": "ASSIGNED", "version": 1, "reason": "Tighten"}, format="json"
        ).status_code
        == 403
    )
    assert api.get(f"{RULES}history/").status_code == 403


def test_assigned_mode_limits_verification_to_the_named_members(
    admin_client, member, sip, client_for
):
    alice = member("OPS", "alice@example.com")
    bob = member("OPS", "bob@example.com")
    txn = sip()
    # cannot limit the category before someone is assigned (lockout guard)
    refused = admin_client.patch(
        f"{RULES}SIP/", {"mode": "ASSIGNED", "version": 1, "reason": "Only Alice"}, format="json"
    )
    assert refused.status_code == 409 and refused.json()["code"] == "would_leave_no_verifier"
    added = admin_client.post(
        f"{RULES}SIP/assignments/",
        {"employee": alice.employee.pk, "reason": "Senior verifier"},
        format="json",
    )
    assert added.status_code == 201, added.content
    version = added.json()["version"]
    limited = admin_client.patch(
        f"{RULES}SIP/",
        {"mode": "ASSIGNED", "version": version, "reason": "Only Alice"},
        format="json",
    )
    assert limited.status_code == 200, limited.content
    assert [v["name"] for v in limited.json()["current_verifiers"]] == [alice.employee.full_name]
    # takes effect on the next request; other OPS categories are unchanged
    assert _verify(client_for(bob), txn).status_code == 403
    assert client_for(bob).get("/api/v1/auth/me/").json()["transaction_verify_buckets"] == [
        "LUMPSUM",
        "NONE",
    ]
    assert _verify(client_for(alice), txn).status_code == 200
    assert _verify(client_for(bob), sip("L-1", "PMS")).status_code == 200  # LUMPSUM: department


def test_an_assignment_never_crosses_the_protected_department(admin_client, member):
    for code, role in (
        ("INS", roles.EMPLOYEE),
        ("OPS", roles.HR),
        ("OPS", roles.BOSS),
        ("OPS", roles.DIGITAL_MARKETING_EXECUTIVE),
        ("OPS", roles.RELATIONSHIP_MANAGER),
    ):
        user = member(code, f"{code.lower()}-{role.split()[0].lower()}@example.com", role)
        response = admin_client.post(
            f"{RULES}SIP/assignments/",
            {"employee": user.employee.pk, "reason": "Try this one"},
            format="json",
        )
        assert response.status_code == 400 and "employee" in response.json()["fields"], role
    assert not VerifierAssignment.objects.exists()


def test_inactive_or_unlinked_employees_and_the_admin_themselves_are_refused(
    admin_client, admin_user, member, make_user
):
    gone = member("OPS", "gone@example.com")
    gone.employee.is_active = False
    gone.employee.save(update_fields=["is_active"])
    locked = member("OPS", "locked@example.com")
    locked.is_active = False
    locked.save(update_fields=["is_active"])
    no_login = EmployeeFactory(department=Department.objects.get(code="OPS"))
    me = EmployeeFactory(
        user=admin_user, email=admin_user.email, department=Department.objects.get(code="OPS")
    )
    for employee in (gone.employee, locked.employee, no_login, me):
        response = admin_client.post(
            f"{RULES}SIP/assignments/",
            {"employee": employee.pk, "reason": "Try this one"},
            format="json",
        )
        assert response.status_code == 400, employee
    assert not VerifierAssignment.objects.exists()


def test_the_last_assigned_verifier_cannot_be_removed_or_moved_away(
    admin_client, member, client_for
):
    alice = member("OPS", "alice2@example.com")
    added = admin_client.post(
        f"{RULES}SIP/assignments/",
        {"employee": alice.employee.pk, "reason": "Senior verifier"},
        format="json",
    ).json()
    admin_client.patch(
        f"{RULES}SIP/",
        {"mode": "ASSIGNED", "version": added["version"], "reason": "Only Alice"},
        format="json",
    )
    assignment = VerifierAssignment.objects.get()
    removed = admin_client.post(
        f"{RULES}assignments/{assignment.pk}/remove/", {"reason": "Leaving"}, format="json"
    )
    assert removed.status_code == 409 and removed.json()["code"] == "would_leave_no_verifier"
    moved = admin_client.patch(
        f"/api/v1/users/{alice.pk}/",
        {"department": Department.objects.get(code="LOAN").pk},
        format="json",
    )
    assert moved.status_code == 409 and moved.json()["code"] == "would_leave_no_verifier"
    deactivated = admin_client.patch(
        f"/api/v1/users/{alice.pk}/", {"is_active": False}, format="json"
    )
    assert deactivated.status_code == 409
    alice.refresh_from_db()
    assert alice.is_active and alice.employee.department.code == "OPS"
    assert VerifierAssignment.objects.get().is_active
    # back to the whole department, then the removal is fine
    rule = _rule(admin_client, "SIP")
    back = admin_client.patch(
        f"{RULES}SIP/",
        {"mode": "DEPARTMENT", "version": rule["version"], "reason": "Whole team again"},
        format="json",
    )
    assert back.status_code == 200
    ok = admin_client.post(
        f"{RULES}assignments/{assignment.pk}/remove/", {"reason": "Not needed"}, format="json"
    )
    assert ok.status_code == 200
    row = VerifierAssignment.objects.get()
    assert not row.is_active and row.removed_reason == "Not needed"


def test_changes_need_a_reason_and_are_audited_with_old_and_new(admin_client, member):
    alice = member("OPS", "alice3@example.com")
    missing = admin_client.post(
        f"{RULES}KYC/assignments/", {"employee": alice.employee.pk, "reason": " "}, format="json"
    )
    assert missing.status_code == 400 and "reason" in missing.json()["fields"]
    added = admin_client.post(
        f"{RULES}KYC/assignments/",
        {"employee": alice.employee.pk, "reason": "KYC lead"},
        format="json",
    ).json()
    admin_client.patch(
        f"{RULES}KYC/",
        {"mode": "ASSIGNED", "version": added["version"], "reason": "Only the KYC lead"},
        format="json",
    )
    changed = AuditLog.objects.get(action="verification.rule_mode_changed")
    assert (changed.old_value, changed.new_value) == ({"mode": "DEPARTMENT"}, {"mode": "ASSIGNED"})
    assert changed.context["reason"] == "Only the KYC lead"
    history = admin_client.get(f"{RULES}history/").json()
    assert [h["action"] for h in history] == [
        "verification.rule_mode_changed",
        "verification.assignment_added",
    ]
    stale = admin_client.patch(
        f"{RULES}KYC/",
        {"mode": "DEPARTMENT", "version": 1, "reason": "Stale screen"},
        format="json",
    )
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"


def test_assignments_are_never_deleted(admin_client, member):
    alice = member("OPS", "alice4@example.com")
    admin_client.post(
        f"{RULES}SIP/assignments/",
        {"employee": alice.employee.pk, "reason": "Senior verifier"},
        format="json",
    )
    with pytest.raises(DatabaseError), transaction.atomic():
        VerifierAssignment.objects.all().delete()


def test_completed_verifications_are_not_touched_by_a_rule_change(
    admin_client, member, sip, client_for
):
    bob = member("OPS", "bob5@example.com")
    alice = member("OPS", "alice5@example.com")
    txn = sip()
    assert _verify(client_for(bob), txn).status_code == 200
    before = BusinessTransaction.objects.get(pk=txn.pk)
    added = admin_client.post(
        f"{RULES}SIP/assignments/",
        {"employee": alice.employee.pk, "reason": "Senior verifier"},
        format="json",
    ).json()
    admin_client.patch(
        f"{RULES}SIP/",
        {"mode": "ASSIGNED", "version": added["version"], "reason": "Only Alice"},
        format="json",
    )
    after = BusinessTransaction.objects.get(pk=txn.pk)
    assert (after.status, after.verified_by_id, after.verified_at, after.version) == (
        before.status,
        before.verified_by_id,
        before.verified_at,
        before.version,
    )
    # but bob can no longer reverse it: the rule applies to every verification action
    response = client_for(bob).post(
        f"{TXNS}{txn.pk}/reversal/", {"version": after.version, "reason": "Bounced"}, format="json"
    )
    assert response.status_code == 403


def test_a_hand_granted_role_permission_gives_no_verification_power(make_user, sip, client_for):
    from django.contrib.auth.models import Permission

    user = make_user(roles.EMPLOYEE, email="granted@example.com")
    user.user_permissions.add(Permission.objects.get(codename="verify_transaction"))
    assert _verify(client_for(user), sip()).status_code == 403


def test_self_verification_stays_forbidden_in_assigned_mode(
    admin_client, member, client_obj, rm_emp, client_for
):
    alice = member("OPS", "alice6@example.com")
    added = admin_client.post(
        f"{RULES}SIP/assignments/",
        {"employee": alice.employee.pk, "reason": "Senior verifier"},
        format="json",
    ).json()
    admin_client.patch(
        f"{RULES}SIP/",
        {"mode": "ASSIGNED", "version": added["version"], "reason": "Only Alice"},
        format="json",
    )
    complete_kyc(client_obj)
    own = BusinessTransaction.objects.create(
        client=client_obj,
        rm=rm_emp,
        submitted_by=alice,
        product_category=ProductCategory.objects.get(code="SIP"),
        transaction_date=TODAY,
        amount=1000,
        annualized_amount=1000,
        frequency="ONE_TIME",
        external_ref="S-OWN",
    )
    assert _verify(client_for(alice), own).status_code == 403
    assert VerificationRule.objects.get(category="SIP").mode == "ASSIGNED"


def test_the_migration_reverse_refuses_once_rules_were_configured(admin_client, member):
    import importlib

    from django.apps import apps as django_apps

    refuse = importlib.import_module(
        "apps.verification.migrations.0001_initial"
    ).refuse_reverse_with_configuration
    refuse(django_apps, None)  # seeded defaults only: the reverse may run
    alice = member("OPS", "alice7@example.com")
    admin_client.post(
        f"{RULES}SIP/assignments/",
        {"employee": alice.employee.pk, "reason": "Senior verifier"},
        format="json",
    )
    with pytest.raises(RuntimeError, match="verification rules were configured"):
        refuse(django_apps, None)


def _assigned_only(admin_client, category, *users):
    version = None
    for user in users:
        version = admin_client.post(
            f"{RULES}{category}/assignments/",
            {"employee": user.employee.pk, "reason": "Named verifier"},
            format="json",
        ).json()["version"]
    response = admin_client.patch(
        f"{RULES}{category}/",
        {"mode": "ASSIGNED", "version": version, "reason": "Named people only"},
        format="json",
    )
    assert response.status_code == 200, response.content


def test_unlinking_the_last_assigned_verifiers_login_is_refused(admin_client, member):
    """Review H1: every person change that can remove a verifier is guarded."""
    alice = member("OPS", "alice8@example.com")
    _assigned_only(admin_client, "SIP", alice)
    employee = alice.employee
    response = admin_client.post(
        f"/api/v1/employees/{employee.pk}/unlink-login/",
        {"version": employee.version},
        format="json",
    )
    assert response.status_code == 409 and response.json()["code"] == "would_leave_no_verifier"
    employee.refresh_from_db()
    assert employee.user_id == alice.pk


def test_an_assignment_ends_when_its_person_stops_being_eligible(admin_client, member):
    """Review L2: no silent come-back - the assignment is ended and audited."""
    alice = member("OPS", "alice9@example.com")
    bob = member("OPS", "bob9@example.com")
    _assigned_only(admin_client, "SIP", alice, bob)
    moved = admin_client.patch(
        f"/api/v1/users/{bob.pk}/",
        {"department": Department.objects.get(code="LOAN").pk},
        format="json",
    )
    assert moved.status_code == 200, moved.content
    row = VerifierAssignment.objects.get(employee=bob.employee)
    assert not row.is_active and row.removed_reason.startswith("Ended automatically")
    assert AuditLog.objects.filter(
        action="verification.assignment_removed", old_value__employee=bob.employee.pk
    ).exists()
    back = admin_client.patch(
        f"/api/v1/users/{bob.pk}/",
        {"department": Department.objects.get(code="OPS").pk},
        format="json",
    )
    assert back.status_code == 200
    assert not VerifierAssignment.objects.filter(employee=bob.employee, is_active=True).exists()
