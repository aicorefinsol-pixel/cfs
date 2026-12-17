"""Portfolio redesign (Nov 2026): the PORTFOLIO verification category.

Eligibility follows the department-based framework (protected department OPS, DEPARTMENT mode =
every eligible OPS employee). Admin and Boss manage the rule but can NEVER verify it: an explicit,
PORTFOLIO-only exclusion that does not depend on the separated permissions. Eligibility tests use
a linked, active OPS employee record and effective permissions - not job titles."""

import importlib

import pytest
from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission

from apps.accounts import roles
from apps.core.errors import FieldValidationError
from apps.org.department_access import ORIGINATOR_PERMISSIONS, SEPARATED_PERMISSIONS
from apps.org.models import Department, Employee
from apps.org.tests.factories import EmployeeFactory
from apps.verification import rules, services
from apps.verification.models import (
    TRANSACTION_CATEGORIES,
    RuleMode,
    VerificationCategory,
    VerificationRule,
    VerifierAssignment,
)
from apps.verification.services import WouldLeaveNoVerifier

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


def _employee(user):
    return Employee.objects.get(user_id=user.pk)  # fresh: no cached permissions on the login


def _permission(code):
    app_label, codename = code.split(".")
    return Permission.objects.get(content_type__app_label=app_label, codename=codename)


# --- the category itself ----------------------------------------------------------------------


def test_portfolio_is_a_category_of_its_own_and_fits_the_columns():
    assert VerificationCategory.PORTFOLIO.value == "PORTFOLIO"
    assert VerificationCategory.PORTFOLIO.label == "Portfolio Change Verification"
    assert "PORTFOLIO" in VerificationCategory.values
    assert "PORTFOLIO" not in TRANSACTION_CATEGORIES
    for model in (VerificationRule, VerifierAssignment):
        assert len("PORTFOLIO") <= model._meta.get_field("category").max_length


def test_the_protected_department_is_operations_and_follows_its_own_setting(settings):
    assert rules.protected_departments("PORTFOLIO") == frozenset({"OPS"})
    settings.DEPARTMENT_PORTFOLIO_VERIFIERS = ["INS"]
    assert rules.protected_departments("PORTFOLIO") == frozenset({"INS"})
    # the other categories do not read that setting
    assert rules.protected_departments("REDEMPTION") == frozenset({"OPS"})
    assert rules.protected_departments("KYC") == frozenset({"OPS"})
    assert rules.protected_departments("INSURANCE") == frozenset({"INS"})


def test_the_rule_is_seeded_in_department_mode_and_the_others_are_untouched():
    seeded = {r.category: (r.mode, r.version) for r in VerificationRule.objects.all()}
    assert seeded["PORTFOLIO"] == (RuleMode.DEPARTMENT, 1)
    assert all(seeded[c] == (RuleMode.DEPARTMENT, 1) for c in [*ORIGINAL_SIX, "REDEMPTION"])


def test_the_migration_reverse_removes_only_an_unconfigured_rule(member, make_user):
    migration = importlib.import_module("apps.verification.migrations.0003_portfolio_category")
    migration.remove_unconfigured_rule(django_apps, None)  # the seeded default only: allowed
    assert not VerificationRule.objects.filter(category="PORTFOLIO").exists()
    assert VerificationRule.objects.count() == 7  # the six + REDEMPTION
    migration.seed_rule(django_apps, None)
    migration.seed_rule(django_apps, None)  # idempotent
    assert VerificationRule.objects.filter(category="PORTFOLIO").count() == 1
    VerificationRule.objects.filter(category="PORTFOLIO").update(version=2)
    with pytest.raises(RuntimeError, match="PORTFOLIO verification rule was configured"):
        migration.remove_unconfigured_rule(django_apps, None)
    VerificationRule.objects.filter(category="PORTFOLIO").update(version=1)
    alice = member("OPS", "alice-pf@example.com")
    admin = make_user(roles.ADMIN, email="admin-pf@example.com")
    VerifierAssignment.objects.create(
        category="PORTFOLIO", employee=alice.employee, added_by=admin, added_reason="Named"
    )
    with pytest.raises(RuntimeError, match="PORTFOLIO verification rule was configured"):
        migration.remove_unconfigured_rule(django_apps, None)


# --- eligibility: DEPARTMENT mode = every eligible OPS employee -----------------------------------


def test_every_eligible_ops_employee_can_verify_not_only_operations_managers(member):
    plain = member("OPS", "plain-pf@example.com")  # the Employee role only
    manager = member("OPS", "ops-mgr-pf@example.com", roles.EMPLOYEE, roles.OPERATIONS_MANAGER)
    ins = member("INS", "ins-pf@example.com")
    loan = member("LOAN", "loan-pf@example.com")
    assert rules.can_verify(plain, "PORTFOLIO")
    assert rules.can_verify(manager, "PORTFOLIO")
    assert not rules.can_verify(ins, "PORTFOLIO")  # not the protected department
    assert not rules.can_verify(loan, "PORTFOLIO")
    assert {e.pk for e in rules.current_verifiers("PORTFOLIO")} == {
        plain.employee.pk,
        manager.employee.pk,
    }


def test_the_other_existing_categories_are_unaffected_by_the_new_one(member):
    ops = member("OPS", "ops-other-pf@example.com")
    assert rules.verifiable_categories(ops) == frozenset(
        {"SIP", "LUMPSUM", "NONE", "KYC", "REDEMPTION", "PORTFOLIO"}
    )
    assert rules.protected_departments("SIP") == frozenset({"OPS"})


@pytest.mark.parametrize(
    "code", [*ORIGINATOR_PERMISSIONS, *SEPARATED_PERMISSIONS], ids=lambda c: c.split(".")[1]
)
def test_one_originator_or_separated_permission_makes_an_ops_employee_ineligible(member, code):
    user = member("OPS", "one-perm-pf@example.com")
    assert rules.ineligibility(_employee(user), "PORTFOLIO") is None
    user.user_permissions.add(_permission(code))
    assert rules.ineligibility(_employee(user), "PORTFOLIO") is not None


@pytest.mark.parametrize(
    ("role", "eligible"),
    [
        (roles.EMPLOYEE, True),
        (roles.OPERATIONS_MANAGER, True),
        # MIS holds none of the excluded permissions, so can_verify does NOT exclude it
        (roles.MIS_EXECUTIVE, True),
        (roles.RELATIONSHIP_MANAGER, False),  # originator permissions
        (roles.HR, False),  # performance permissions
        (roles.DIGITAL_MARKETING_EXECUTIVE, False),  # create_lead / assign_lead
        (roles.ADMIN, False),  # explicit PORTFOLIO exclusion
        (roles.BOSS, False),  # explicit PORTFOLIO exclusion
    ],
)
def test_the_role_matrix_for_a_linked_active_ops_employee(member, role, eligible):
    user = member("OPS", f"matrix-{role[:3]}@example.com", role)
    assert (rules.ineligibility(_employee(user), "PORTFOLIO") is None) is eligible
    assert rules.can_verify(user, "PORTFOLIO") is eligible


# --- Admin and Boss never verify, whatever their permissions -----------------------------------


def test_an_admin_and_a_boss_linked_to_an_active_ops_employee_never_verify(member, make_user):
    admin = member("OPS", "admin-ops-pf@example.com", roles.ADMIN)
    boss = member("OPS", "boss-ops-pf@example.com", roles.ADMIN, roles.BOSS)
    reason = "Admin and Boss manage this rule but never verify it."
    for user in (admin, boss):
        assert rules.ineligibility(_employee(user), "PORTFOLIO") == reason
        assert not rules.can_verify(user, "PORTFOLIO")
    assert not {admin.employee.pk, boss.employee.pk} & {
        e.pk for e in rules.eligible_employees("PORTFOLIO")
    }
    assert not {admin.employee.pk, boss.employee.pk} & {
        e.pk for e in rules.current_verifiers("PORTFOLIO")
    }


def test_the_exclusion_holds_when_the_separated_permissions_are_removed_from_the_roles(member):
    """A future permission migration that changes what Admin and Boss hold must not make either
    eligible for PORTFOLIO: the exclusion is by role, not by those permissions."""
    admin = member("OPS", "admin-future-pf@example.com", roles.ADMIN)
    boss = member("OPS", "boss-future-pf@example.com", roles.ADMIN, roles.BOSS)
    for name in (roles.ADMIN, roles.BOSS):
        group = Group.objects.get(name=name)
        group.permissions.remove(
            *Permission.objects.filter(
                codename__in=[code.split(".")[1] for code in SEPARATED_PERMISSIONS]
            )
        )
    for user in (admin, boss):
        employee = _employee(user)
        assert not any(employee.user.has_perm(code) for code in SEPARATED_PERMISSIONS)
        assert rules.ineligibility(employee, "PORTFOLIO") is not None
        assert not rules.can_verify(user, "PORTFOLIO")


def test_an_admin_or_boss_cannot_be_assigned_as_a_portfolio_verifier(member, make_user):
    actor = make_user(roles.ADMIN, email="actor-pf@example.com")
    admin = member("OPS", "admin-assign-pf@example.com", roles.ADMIN)
    boss = member("OPS", "boss-assign-pf@example.com", roles.ADMIN, roles.BOSS)
    for user in (admin, boss):
        with pytest.raises(FieldValidationError) as caught:
            services.add_assignment(
                actor=actor, category="PORTFOLIO", employee_id=user.employee.pk, reason="Named"
            )
        assert "never verify" in caught.value.fields["employee"][0]
    assert not VerifierAssignment.objects.exists()


def test_the_exclusion_is_portfolio_only(member):
    """The explicit exclusion is not added to any other category (shared behaviour is unchanged)."""
    admin = member("OPS", "admin-only-pf@example.com", roles.ADMIN)
    reason = rules.ineligibility(_employee(admin), "KYC")
    assert reason != "Admin and Boss manage this rule but never verify it."


# --- the Admin screen -----------------------------------------------------------------------------


def test_the_admin_screen_hides_the_category_while_the_baseline_flag_is_off(admin_client):
    rows = admin_client.get(RULES).json()
    assert "PORTFOLIO" not in [r["category"] for r in rows]
    for suffix in ("", "candidates/"):
        assert admin_client.get(f"{RULES}PORTFOLIO/{suffix}").status_code == 404
    assert (
        admin_client.post(
            f"{RULES}PORTFOLIO/assignments/", {"employee": 1, "reason": "Named"}, format="json"
        ).status_code
        == 404
    )
    assert (
        admin_client.patch(
            f"{RULES}PORTFOLIO/",
            {"mode": "ASSIGNED", "version": 1, "reason": "Named people"},
            format="json",
        ).status_code
        == 404
    )


def test_the_changes_flag_alone_does_not_show_the_category(settings, admin_client):
    settings.PORTFOLIO_CHANGES_ENABLED = True
    assert "PORTFOLIO" not in [r["category"] for r in admin_client.get(RULES).json()]


def test_the_admin_screen_lists_the_category_last_once_the_baseline_is_on(
    settings, admin_client, member
):
    settings.PORTFOLIO_BASELINE_ENABLED = True
    rows = admin_client.get(RULES).json()
    assert [r["category"] for r in rows][-1] == "PORTFOLIO"
    row = rows[-1]
    assert row["label"] == "Portfolio Change Verification" and row["mode"] == "DEPARTMENT"
    assert [d["code"] for d in row["protected_departments"]] == ["OPS"]
    assert "never verify" in row["role_note"] and "no single-person exception" in row["role_note"]
    member("OPS", "cand-pf@example.com")
    candidates = admin_client.get(f"{RULES}PORTFOLIO/candidates/").json()
    assert [c["department"] for c in candidates] == ["OPS"]


def test_the_admin_and_the_boss_can_each_manage_the_portfolio_rule(
    settings, client_for, make_user, member
):
    settings.PORTFOLIO_BASELINE_ENABLED = True
    admin = make_user(roles.ADMIN, email="rule-admin-pf@example.com")
    boss = make_user(roles.ADMIN, roles.BOSS, email="rule-boss-pf@example.com")
    alice = member("OPS", "alice-rule-pf@example.com")
    bob = member("OPS", "bob-rule-pf@example.com")
    for manager, verifier in ((admin, alice), (boss, bob)):
        client = client_for(manager)
        added = client.post(
            f"{RULES}PORTFOLIO/assignments/",
            {"employee": verifier.employee.pk, "reason": "Named verifier"},
            format="json",
        )
        assert added.status_code == 201, added.content
    version = client_for(admin).get(f"{RULES}PORTFOLIO/").json()["version"]
    limited = client_for(boss).patch(
        f"{RULES}PORTFOLIO/",
        {"mode": "ASSIGNED", "version": version, "reason": "Named people only"},
        format="json",
    )
    assert limited.status_code == 200, limited.content
    assert rules.can_verify(alice, "PORTFOLIO") and rules.can_verify(bob, "PORTFOLIO")
    # neither the Admin nor the Boss became a verifier by managing the rule
    assert not rules.can_verify(admin, "PORTFOLIO") and not rules.can_verify(boss, "PORTFOLIO")


# --- the existing lockout guards cover the new category (nothing changed in them) --------------


def test_assigned_mode_cannot_be_chosen_without_an_eligible_assignment(make_user):
    actor = make_user(roles.ADMIN, email="lock-actor-pf@example.com")
    with pytest.raises(WouldLeaveNoVerifier):
        services.set_mode(
            actor=actor, category="PORTFOLIO", mode="ASSIGNED", version=1, reason="Named people"
        )
    assert VerificationRule.objects.get(category="PORTFOLIO").mode == "DEPARTMENT"


def test_the_last_assignment_of_an_assigned_category_cannot_be_removed(make_user, member):
    actor = make_user(roles.ADMIN, email="lock-actor2-pf@example.com")
    alice = member("OPS", "alice-lock-pf@example.com")
    assignment = services.add_assignment(
        actor=actor, category="PORTFOLIO", employee_id=alice.employee.pk, reason="Named"
    )
    version = VerificationRule.objects.get(category="PORTFOLIO").version
    services.set_mode(
        actor=actor, category="PORTFOLIO", mode="ASSIGNED", version=version, reason="Named people"
    )
    with pytest.raises(WouldLeaveNoVerifier):
        services.remove_assignment(actor=actor, assignment_id=assignment.pk, reason="Leaving")
    # in DEPARTMENT mode the same removal is allowed
    version = VerificationRule.objects.get(category="PORTFOLIO").version
    services.set_mode(
        actor=actor, category="PORTFOLIO", mode="DEPARTMENT", version=version, reason="Everyone"
    )
    services.remove_assignment(actor=actor, assignment_id=assignment.pk, reason="No longer named")


def test_a_person_change_that_leaves_an_assigned_category_unstaffed_is_refused(make_user, member):
    from apps.accounts import services as account_services

    actor = make_user(roles.ADMIN, email="lock-actor3-pf@example.com")
    alice = member("OPS", "alice-person-pf@example.com")
    services.add_assignment(
        actor=actor, category="PORTFOLIO", employee_id=alice.employee.pk, reason="Named"
    )
    version = VerificationRule.objects.get(category="PORTFOLIO").version
    services.set_mode(
        actor=actor, category="PORTFOLIO", mode="ASSIGNED", version=version, reason="Named people"
    )
    with pytest.raises(WouldLeaveNoVerifier):
        account_services.update_user(actor=actor, user=alice, is_active=False)
    assert get_user_model().objects.get(pk=alice.pk).is_active is True
    assert rules.can_verify(get_user_model().objects.get(pk=alice.pk), "PORTFOLIO")
