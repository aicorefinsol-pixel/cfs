"""Redemption phase 1 (2 Nov 2026): the REDEMPTION verification category.

It is a category of its own (never NONE), it never enters TRANSACTION_CATEGORIES (those drive the
KPI-bucket filters of business transactions), it is hidden from the Admin screen until
REDEMPTIONS_ENABLED is on, the six existing rules are untouched, and linking a login takes the
verification-rule lock like every other change to a person."""

import importlib

import pytest
from django.apps import apps as django_apps

from apps.accounts import roles
from apps.crm import verifiers
from apps.org import department_access
from apps.org import services as org_services
from apps.org.models import Department, Employee
from apps.org.tests.factories import EmployeeFactory
from apps.verification import rules
from apps.verification.models import (
    REDEMPTION_CATEGORIES,
    TRANSACTION_CATEGORIES,
    RuleMode,
    VerificationCategory,
    VerificationRule,
    VerifierAssignment,
)

pytestmark = pytest.mark.django_db
RULES = "/api/v1/verification-rules/"
ORIGINAL_SIX = ["SIP", "LUMPSUM", "NONE", "INSURANCE", "LOAN", "KYC"]


@pytest.fixture
def member(make_user):
    def _make(code, email, *roles_):
        user = make_user(*(roles_ or (roles.EMPLOYEE,)), email=email)
        EmployeeFactory(user=user, email=email, department=Department.objects.get(code=code))
        return user

    return _make


def test_redemption_is_a_category_of_its_own_and_not_a_transaction_category():
    assert VerificationCategory.REDEMPTION.value == "REDEMPTION"
    assert VerificationCategory.REDEMPTION != VerificationCategory.NONE
    assert "REDEMPTION" in VerificationCategory.values
    assert "REDEMPTION" not in TRANSACTION_CATEGORIES
    assert TRANSACTION_CATEGORIES == ("SIP", "LUMPSUM", "NONE", "INSURANCE", "LOAN")
    assert REDEMPTION_CATEGORIES == ("REDEMPTION",)
    assert len("REDEMPTION") <= VerificationRule._meta.get_field("category").max_length


def test_the_protected_department_is_operations_and_follows_its_own_setting(settings):
    assert rules.protected_departments("REDEMPTION") == frozenset({"OPS"})
    settings.DEPARTMENT_REDEMPTION_VERIFIERS = ["INS"]
    assert rules.protected_departments("REDEMPTION") == frozenset({"INS"})
    # the other categories do not read that setting
    assert rules.protected_departments("SIP") == frozenset({"OPS"})
    assert rules.protected_departments("KYC") == frozenset({"OPS"})
    assert rules.protected_departments("INSURANCE") == frozenset({"INS"})


def test_the_rule_is_seeded_in_department_mode_and_the_six_others_are_untouched():
    seeded = {r.category: (r.mode, r.version) for r in VerificationRule.objects.all()}
    assert seeded["REDEMPTION"] == (RuleMode.DEPARTMENT, 1)
    # PORTFOLIO (verification 0003, Nov 2026) is seeded as well, in DEPARTMENT mode
    assert sorted(seeded) == sorted([*ORIGINAL_SIX, "REDEMPTION", "PORTFOLIO"])
    assert seeded["PORTFOLIO"] == (RuleMode.DEPARTMENT, 1)
    assert all(seeded[c] == (RuleMode.DEPARTMENT, 1) for c in ORIGINAL_SIX)


def test_only_eligible_operations_members_can_verify_redemptions(member, rm_emp, make_user):
    ops = member("OPS", "ops-r1@example.com")
    ins = member("INS", "ins-r1@example.com")
    loan = member("LOAN", "loan-r1@example.com")
    admin = make_user(roles.ADMIN, email="admin-r1@example.com")
    assert rules.can_verify(ops, "REDEMPTION")
    assert not rules.can_verify(ins, "REDEMPTION")
    assert not rules.can_verify(loan, "REDEMPTION")
    assert not rules.can_verify(admin, "REDEMPTION")  # Admin manages the rule, never verifies
    assert not rules.can_verify(rm_emp.user, "REDEMPTION")  # an RM originates, never verifies
    assert rules.verifiable_categories(ops) == frozenset(
        {"SIP", "LUMPSUM", "NONE", "KYC", "REDEMPTION", "PORTFOLIO"}
    )
    assert [e.pk for e in rules.current_verifiers("REDEMPTION")] == [ops.employee.pk]


def test_transaction_buckets_do_not_change_with_the_new_category(member):
    ops = member("OPS", "ops-r2@example.com")
    ins = member("INS", "ins-r2@example.com")
    assert department_access.transaction_buckets(ops) == frozenset({"SIP", "LUMPSUM", "NONE"})
    assert department_access.transaction_buckets(ins) == frozenset({"INSURANCE"})
    assert verifiers.verify_buckets(ops) == frozenset({"SIP", "LUMPSUM", "NONE"})
    assert "REDEMPTION" not in department_access.transaction_buckets(ops)
    assert department_access.capabilities(ops) == [
        department_access.CAP_VERIFY_TRANSACTIONS,
        department_access.CAP_VERIFY_KYC,
    ]


def test_assigned_mode_limits_redemption_to_the_named_members(admin_client, member, settings):
    settings.REDEMPTIONS_ENABLED = True
    alice = member("OPS", "alice-r3@example.com")
    bob = member("OPS", "bob-r3@example.com")
    version = admin_client.post(
        f"{RULES}REDEMPTION/assignments/",
        {"employee": alice.employee.pk, "reason": "Named verifier"},
        format="json",
    ).json()["version"]
    response = admin_client.patch(
        f"{RULES}REDEMPTION/",
        {"mode": "ASSIGNED", "version": version, "reason": "Named people only"},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert rules.can_verify(alice, "REDEMPTION") and not rules.can_verify(bob, "REDEMPTION")
    assert rules.can_verify(bob, "SIP")  # the other categories are not affected


def test_the_admin_screen_hides_the_category_while_the_module_is_off(admin_client, settings):
    settings.REDEMPTIONS_ENABLED = False
    rows = admin_client.get(RULES).json()
    assert [r["category"] for r in rows] == ORIGINAL_SIX
    for suffix in ("", "candidates/"):
        assert admin_client.get(f"{RULES}REDEMPTION/{suffix}").status_code == 404
    assert (
        admin_client.post(
            f"{RULES}REDEMPTION/assignments/",
            {"employee": 1, "reason": "Named verifier"},
            format="json",
        ).status_code
        == 404
    )


def test_the_admin_screen_lists_the_category_last_once_the_module_is_on(admin_client, settings):
    settings.REDEMPTIONS_ENABLED = True
    rows = admin_client.get(RULES).json()
    assert [r["category"] for r in rows] == [*ORIGINAL_SIX, "REDEMPTION"]
    row = rows[-1]
    assert row["mode"] == "DEPARTMENT"
    assert [d["code"] for d in row["protected_departments"]] == ["OPS"]
    assert row["role_note"]
    assert admin_client.get(f"{RULES}REDEMPTION/").status_code == 200


def test_the_migration_reverse_removes_only_an_unconfigured_rule(member, make_user):
    migration = importlib.import_module("apps.verification.migrations.0002_redemption_category")
    migration.remove_unconfigured_rule(django_apps, None)  # seeded default only: allowed
    assert not VerificationRule.objects.filter(category="REDEMPTION").exists()
    assert VerificationRule.objects.count() == 7  # the six + PORTFOLIO (verification 0003)
    migration.seed_rule(django_apps, None)
    migration.seed_rule(django_apps, None)  # idempotent
    assert VerificationRule.objects.filter(category="REDEMPTION").count() == 1
    # a rule that was changed is never dropped silently
    VerificationRule.objects.filter(category="REDEMPTION").update(version=2)
    with pytest.raises(RuntimeError, match="REDEMPTION verification rule was configured"):
        migration.remove_unconfigured_rule(django_apps, None)
    VerificationRule.objects.filter(category="REDEMPTION").update(version=1)
    # ... and neither is one with a named verifier
    alice = member("OPS", "alice-r4@example.com")
    admin = make_user(roles.ADMIN, email="admin-r4@example.com")
    VerifierAssignment.objects.create(
        category="REDEMPTION",
        employee=alice.employee,
        added_by=admin,
        added_reason="Named verifier",
    )
    with pytest.raises(RuntimeError, match="REDEMPTION verification rule was configured"):
        migration.remove_unconfigured_rule(django_apps, None)


def test_linking_a_login_takes_the_verification_rule_lock(monkeypatch, make_user):
    from apps.verification import services as verification_services

    calls = []
    real = verification_services.lock_rules
    monkeypatch.setattr(
        verification_services, "lock_rules", lambda: calls.append("locked") or real()
    )
    admin = make_user(roles.ADMIN, email="admin-r5@example.com")
    user = make_user(roles.EMPLOYEE, email="newops-r5@example.com")
    employee = EmployeeFactory(
        email="newops-r5@example.com", department=Department.objects.get(code="OPS"), user=None
    )
    assert rules.current_verifiers("REDEMPTION") == []
    org_services.link_login(actor=admin, employee=employee, user=user, version=employee.version)
    assert calls, "link_login must take the verification-rule lock first"
    employee = Employee.objects.get(pk=employee.pk)
    assert employee.user_id == user.pk
    assert [e.pk for e in rules.current_verifiers("REDEMPTION")] == [employee.pk]
