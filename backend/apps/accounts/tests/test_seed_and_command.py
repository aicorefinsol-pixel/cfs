import importlib

import pytest
from django.contrib.auth.models import Group
from django.core.management import CommandError, call_command
from django.db import connection
from django.db.migrations.loader import MigrationLoader

from apps.accounts import roles
from apps.accounts.models import User
from apps.audit import actions
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db


def _group_perms(only=None):
    """Every group's permissions; `only` limits it to the groups an older seed knew (the Boss and
    MIS Executive groups exist from 0014 on)."""
    return {
        g.name: sorted(f"{p.content_type.app_label}.{p.codename}" for p in g.permissions.all())
        for g in Group.objects.all()
        if only is None or g.name in only
    }


def test_phase1_seed_migration_is_unchanged():
    """Migration 0002 keeps its original Phase 1 grants; 0003 builds on them."""
    migration = importlib.import_module("apps.accounts.migrations.0002_seed_roles")
    assert migration.ROLE_PERMISSIONS == {
        "Employee": [],
        "Operations Manager": [],
        "HR": ["audit.view_audit_log"],
        "Admin": ["accounts.manage_users", "audit.view_audit_log"],
    }


def test_phase2_seed_migration_is_unchanged():
    """Migration 0003 keeps its Phase 2 grants; 0004 builds on them."""
    migration = importlib.import_module("apps.accounts.migrations.0003_org_role_permissions")
    assert migration.ROLE_PERMISSIONS["Employee"] == []
    assert migration.ROLE_PERMISSIONS["Operations Manager"] == ["org.view_team_employees"]
    assert "tasks.view_all_tasks" not in migration.ROLE_PERMISSIONS["HR"]


def test_phase3_seed_migration_is_unchanged():
    """Migration 0004 keeps its Phase 3 grants; 0005 only adds the SLA permission."""
    migration = importlib.import_module("apps.accounts.migrations.0004_task_role_permissions")
    assert "sla.manage_sla_rules" not in migration.ROLE_PERMISSIONS["Admin"]
    assert migration.ROLE_PERMISSIONS["Employee"] == ["tasks.create_task"]


def test_sla_seed_migration_is_unchanged():
    """Migration 0005 keeps its grants; 0006 adds the Phase 4 task authority."""
    migration = importlib.import_module("apps.accounts.migrations.0005_sla_role_permissions")
    assert migration.ROLE_PERMISSIONS["Employee"] == ["tasks.create_task"]
    assert "tasks.delete_task" not in migration.ROLE_PERMISSIONS["Admin"]


def test_phase4_seed_migration_is_unchanged():
    """Migration 0006 keeps its Phase 4 grants; 0007 adds the Phase 5 authority."""
    migration = importlib.import_module(
        "apps.accounts.migrations.0006_phase4_task_role_permissions"
    )
    assert "recurring.manage_all_responsibilities" not in migration.ROLE_PERMISSIONS["Admin"]
    assert "recurring.view_all_responsibilities" not in migration.ROLE_PERMISSIONS["HR"]


def test_phase5_seed_migration_is_unchanged():
    """Migration 0007 keeps its Phase 5 grants; 0008 adds the Phase 9 overdue authority."""
    migration = importlib.import_module("apps.accounts.migrations.0007_phase5_role_permissions")
    assert "overdue.review_all_cases" not in migration.ROLE_PERMISSIONS["Admin"]
    assert "overdue.review_team_cases" not in migration.ROLE_PERMISSIONS["Operations Manager"]


def test_phase9_seed_migration_is_unchanged():
    """Migration 0008 keeps its Phase 9 grants; 0009 adds HR's responsibility management."""
    migration = importlib.import_module("apps.accounts.migrations.0008_phase9_overdue_permissions")
    assert "recurring.manage_all_responsibilities" not in migration.ROLE_PERMISSIONS["HR"]


def test_phase_a_seed_migration_is_unchanged():
    """Migration 0009 keeps its Phase A grants; 0010 adds the Phase 7.1 performance authority."""
    migration = importlib.import_module(
        "apps.accounts.migrations.0009_phase_a_responsibility_permissions"
    )
    for role in ("HR", "Admin"):
        assert not [p for p in migration.ROLE_PERMISSIONS[role] if p.startswith("performance.")]


def test_phase7_performance_grants():
    """HR prepares and reviews; Admin approves. Lead roles gain no performance grants."""
    original_roles = (
        roles.EMPLOYEE,
        roles.OPERATIONS_MANAGER,
        roles.HR,
        roles.ADMIN,
    )
    grants = {name: set(roles.ROLE_PERMISSIONS[name]) for name in original_roles}
    performance = {
        name: {p for p in perms if p.startswith("performance.")} for name, perms in grants.items()
    }
    assert performance == {
        "Employee": set(),
        "Operations Manager": set(),
        "HR": {
            "performance.configure_kpis",
            "performance.manage_performance",
            "performance.finalize_performance",
            "performance.reopen_performance",
            # owner decision (accounts 0030): HR holds the HR KPI configuration and HR review
            "performance.configure_hr_kpis",
            "performance.review_hr_performance",
        },
        "Admin": {
            "performance.approve_kpi_config",
            "performance.configure_kpis",  # D-02 (18 Oct): Admin configures non-HR plans
            "performance.reopen_performance",
        },
    }
    assert not any(
        p.startswith("performance.")
        for role in (
            roles.DIGITAL_MARKETING_EXECUTIVE,
            roles.RELATIONSHIP_MANAGER,
        )
        for p in roles.ROLE_PERMISSIONS[role]
    )


def test_current_seed_matches_roles_module_and_is_idempotent():
    current = {name: sorted(perms) for name, perms in roles.ROLE_PERMISSIONS.items()}
    # Boss is retired: roles.py neither defines nor seeds it; only the applied history (0014)
    # created the legacy group, which the frozen state of every later migration still lists.
    assert roles.BOSS not in current and roles.BOSS not in roles.ROLE_NAMES
    final = importlib.import_module("apps.accounts.migrations.0030_role_governance_reconciliation")
    assert final.ADDED == {
        "HR": ["performance.configure_hr_kpis", "performance.review_hr_performance"],
        "Admin": ["incentives.configure_incentives"],
    }
    legacy_boss = sorted(final.ROLE_PERMISSIONS[roles.BOSS])
    # accounts 0025_hr_manages_company_calendar (a parallel branch from 0023, joined by the merge
    # 0032) moved the Company Calendar grant from Admin to HR. The 0025 RM Add Client -> 0030 ->
    # 0031 branch never saw that move, so its frozen states are compared without it.
    cal_code = "calendars.manage_company_calendar"

    def move_calendar(state):
        return {
            role: sorted(
                [c for c in codes if not (role == "Admin" and c == cal_code)]
                + ([cal_code] if role == "HR" and cal_code not in codes else [])
            )
            for role, codes in state.items()
        }

    assert cal_code in current["HR"] and cal_code not in current["Admin"]
    pre_move = {
        role: sorted(
            [c for c in codes if not (role == "HR" and c == cal_code)]
            + ([cal_code] if role == "Admin" else [])
        )
        for role, codes in current.items()
    }
    after_0030 = {**pre_move, roles.BOSS: legacy_boss}  # the frozen state after accounts 0030
    assert {k: sorted(v) for k, v in final.ROLE_PERMISSIONS.items()} == after_0030
    # accounts 0031 then empties the legacy Boss group (kept, never deleted): the head state
    retire = importlib.import_module("apps.accounts.migrations.0031_retire_boss_legacy_grants")
    assert sorted(retire.LEGACY_GRANTS) == legacy_boss
    head = {**current, roles.BOSS: []}
    assert _group_perms() == head
    # the state before accounts 0030 (every comparison below is made against that state)
    expected = {
        role: [c for c in codes if c not in final.ADDED.get(role, ())]
        for role, codes in after_0030.items()
    }

    # 0014 is the last restating role seed; 0015 (N5, 27 Oct 2026) adds one HR grant on top of
    # it, additively. Earlier role migrations remain historical.
    migration = importlib.import_module("apps.accounts.migrations.0014_boss_mis_roles_and_grants")
    additive = importlib.import_module("apps.accounts.migrations.0015_hr_iap_verification")
    assert additive.ADDED == {"HR": ["crm.verify_iap_session"]}
    # P1 (27 Oct 2026): 0016 removes MIS's role-wide verification and KYC grants.
    bounded = importlib.import_module(
        "apps.accounts.migrations.0016_mis_department_bound_verification"
    )
    assert bounded.REMOVED == {"MIS Executive": ["crm.verify_transaction", "clients.update_kyc"]}
    # P2 (27 Oct 2026): 0017 adds the Admin's verification-rules grant.
    rules_grant = importlib.import_module("apps.accounts.migrations.0017_admin_verification_rules")
    assert rules_grant.ADDED == {"Admin": ["verification.manage_verification_rules"]}
    # K1 (28 Oct 2026): 0018 removes the Admin's clients.update_kyc (KYC by Operations only).
    kyc_only_ops = importlib.import_module(
        "apps.accounts.migrations.0018_admin_kyc_by_operations_only"
    )
    assert kyc_only_ops.REMOVED == {"Admin": ["clients.update_kyc"]}
    # Release B (30 Oct 2026): 0019 - Boss recommends portfolio reviews, a non-Boss Admin
    # approves them (the Admin keeps the approval grant; the Boss group loses it).
    portfolio_authority = importlib.import_module(
        "apps.accounts.migrations.0019_portfolio_recommend_authority"
    )
    assert portfolio_authority.ADDED == {"Boss": ["clients.recommend_portfolio_review"]}
    assert portfolio_authority.REMOVED == {"Boss": ["clients.approve_portfolio_review"]}
    # 30 Oct 2026: 0020 - the portfolio review is Admin-only: the Admin gains the recommend
    # grant (it already holds the approval grant) and the Boss group loses it.
    admin_only = importlib.import_module(
        "apps.accounts.migrations.0020_admin_only_portfolio_review"
    )
    assert admin_only.ADDED == {"Admin": ["clients.recommend_portfolio_review"]}
    assert admin_only.REMOVED == {"Boss": ["clients.recommend_portfolio_review"]}
    # Portfolio redesign (Nov 2026): 0021 - the Admin gains portfolio_changes.manage_products and
    # nothing else changes; the Boss group gains nothing.
    manage_products = importlib.import_module(
        "apps.accounts.migrations.0021_manage_products_permission"
    )
    assert manage_products.ADDED == {"Admin": ["portfolio_changes.manage_products"]}
    assert "portfolio_changes.manage_products" not in expected["Boss"]
    assert "portfolio_changes.manage_products" in expected["Admin"]
    # Portfolio holdings baseline (Phase 2A): 0022 - the Admin gains the two pilot / escalation
    # grants and nothing else; the Boss group and every other role gain nothing.
    holdings = importlib.import_module(
        "apps.accounts.migrations.0022_portfolio_holdings_permissions"
    )
    new_codes = [
        "portfolio_holdings.approve_pilot_scope",
        "portfolio_holdings.resolve_baseline_escalations",
    ]
    assert holdings.ADDED == {"Admin": new_codes}
    # RM Add Client: 0025 is the latest frozen seed state; it adds one grant to the RM role only.
    rm_add = importlib.import_module("apps.accounts.migrations.0025_rm_add_client_permission")
    assert rm_add.ADDED == {"Relationship Manager": ["clients.add_own_client"]}
    assert {k: sorted(v) for k, v in rm_add.ROLE_PERMISSIONS.items()} == expected
    assert all(
        "clients.add_own_client" not in codes
        for role, codes in expected.items()
        if role != "Relationship Manager"
    )
    # Everything below describes the state before that grant.
    latest = expected
    expected = {
        role: [c for c in codes if c != "clients.add_own_client"]
        for role, codes in expected.items()
    }
    # HR Company Calendar (Dec 2026, the other 0025): 0023's state with only that grant moved.
    hr_calendar = importlib.import_module(
        "apps.accounts.migrations.0025_hr_manages_company_calendar"
    )
    assert {k: sorted(v) for k, v in hr_calendar.ROLE_PERMISSIONS.items()} == move_calendar(
        expected
    )
    # Insurance, Insurance Manager and Loan roles (Nov 2026): the 0023 frozen state.
    ins_loan = importlib.import_module("apps.accounts.migrations.0023_insurance_and_loan_roles")
    new_roles = {"Insurance", "Insurance Manager", "Loan"}
    before_calendar_move = expected  # 0023's state: before the calendar move
    assert {k: sorted(v) for k, v in ins_loan.ROLE_PERMISSIONS.items()} == before_calendar_move
    # 0022's frozen state is the same without the three new roles (nothing else moved).
    assert {k: sorted(v) for k, v in holdings.ROLE_PERMISSIONS.items()} == {
        role: codes for role, codes in before_calendar_move.items() if role not in new_roles
    }
    for code in new_codes:
        assert code in expected["Admin"]
        assert all(
            code not in codes for role, codes in before_calendar_move.items() if role != "Admin"
        )
    # 0021's frozen state is the same minus those two grants, and 0020's minus one more
    # (nothing else moved)
    assert {k: sorted(v) for k, v in manage_products.ROLE_PERMISSIONS.items()} == {
        role: [c for c in codes if c not in new_codes]
        for role, codes in before_calendar_move.items()
        if role not in new_roles
    }
    assert {k: sorted(v) for k, v in admin_only.ROLE_PERMISSIONS.items()} == {
        role: [c for c in codes if c not in new_codes + ["portfolio_changes.manage_products"]]
        for role, codes in before_calendar_move.items()
        if role not in new_roles
    }
    for codes in expected["Boss"]:
        assert "portfolio_review" not in codes
    assert {"clients.recommend_portfolio_review", "clients.approve_portfolio_review"} <= set(
        expected["Admin"]
    )

    # Re-run against migration-state models, not the live app registry.
    state = MigrationLoader(connection).project_state(
        ("accounts", "0014_boss_mis_roles_and_grants")
    )
    migration.grant(state.apps, None)
    state = MigrationLoader(connection).project_state(("accounts", "0015_hr_iap_verification"))
    additive.add_grant(state.apps, None)
    state = MigrationLoader(connection).project_state(
        ("accounts", "0016_mis_department_bound_verification")
    )
    bounded.remove_grants(state.apps, None)
    state = MigrationLoader(connection).project_state(("accounts", "0017_admin_verification_rules"))
    rules_grant.add_grant(state.apps, None)
    state = MigrationLoader(connection).project_state(
        ("accounts", "0018_admin_kyc_by_operations_only")
    )
    kyc_only_ops.remove_grant(state.apps, None)
    state = MigrationLoader(connection).project_state(
        ("accounts", "0019_portfolio_recommend_authority")
    )
    portfolio_authority.change_grants(state.apps, None)
    state = MigrationLoader(connection).project_state(
        ("accounts", "0020_admin_only_portfolio_review")
    )
    admin_only.change_grants(state.apps, None)
    state = MigrationLoader(connection).project_state(
        ("accounts", "0021_manage_products_permission")
    )
    manage_products.add_grant(state.apps, None)
    state = MigrationLoader(connection).project_state(
        ("accounts", "0022_portfolio_holdings_permissions")
    )
    holdings.add_grant(state.apps, None)
    state = MigrationLoader(connection).project_state(("accounts", "0023_insurance_and_loan_roles"))
    ins_loan.add_grants(state.apps, None)

    assert _group_perms() == expected
    state = MigrationLoader(connection).project_state(("accounts", "0025_rm_add_client_permission"))
    rm_add.add_grant(state.apps, None)
    assert _group_perms() == latest
    state = MigrationLoader(connection).project_state(
        ("accounts", "0030_role_governance_reconciliation")
    )
    final.add_grants(state.apps, None)
    assert _group_perms() == after_0030
    state = MigrationLoader(connection).project_state(
        ("accounts", "0031_retire_boss_legacy_grants")
    )
    retire.remove_legacy_grants(state.apps, None)
    assert _group_perms() == {**pre_move, roles.BOSS: []}
    state = MigrationLoader(connection).project_state(
        ("accounts", "0025_hr_manages_company_calendar")
    )
    hr_calendar.forward(state.apps, None)  # the parallel branch; the merge 0032 joins both
    assert _group_perms() == head
    # 6 + Boss + MIS Executive + Insurance + Insurance Manager + Loan
    assert Group.objects.count() == 11


OWN_ACCESS = {"tasks.view_own_tasks", "recurring.view_own_responsibilities"}


def test_0012_only_adds_own_access_to_the_two_lead_roles():
    """0011 stays frozen; 0012 restates it and adds exactly the two own-access permissions to
    Digital Marketing Executive and Relationship Manager. No other role changes."""
    old = importlib.import_module("apps.accounts.migrations.0011_lead_roles_permissions")
    new = importlib.import_module("apps.accounts.migrations.0012_own_responsibility_permission")
    assert set(new.ROLE_PERMISSIONS) == set(old.ROLE_PERMISSIONS)
    for role in ("Employee", "Operations Manager", "HR", "Admin"):
        assert sorted(new.ROLE_PERMISSIONS[role]) == sorted(old.ROLE_PERMISSIONS[role])
    for role in ("Digital Marketing Executive", "Relationship Manager"):
        extra = set(new.ROLE_PERMISSIONS[role]) - set(old.ROLE_PERMISSIONS[role])
        assert extra == OWN_ACCESS
        assert set(old.ROLE_PERMISSIONS[role]) <= set(new.ROLE_PERMISSIONS[role])
    # 0011 itself must not have been edited to include the new permissions.
    for codes in old.ROLE_PERMISSIONS.values():
        assert not (set(codes) & OWN_ACCESS)


def test_0012_reverse_restores_0011_grants_and_deletes_nothing():
    from django.contrib.auth.models import Permission

    new = importlib.import_module("apps.accounts.migrations.0012_own_responsibility_permission")
    old = importlib.import_module("apps.accounts.migrations.0011_lead_roles_permissions")
    state = MigrationLoader(connection).project_state(
        ("accounts", "0012_own_responsibility_permission")
    )
    groups_before = Group.objects.count()
    permissions_before = Permission.objects.count()

    new.restore_lead_permissions(state.apps, None)
    assert _group_perms(old.ROLE_PERMISSIONS) == {
        k: sorted(v) for k, v in old.ROLE_PERMISSIONS.items()
    }
    assert Group.objects.count() == groups_before
    assert Permission.objects.count() == permissions_before  # permission rows are kept

    new.grant_own_access_permissions(state.apps, None)  # and forward again is idempotent
    assert _group_perms(new.ROLE_PERMISSIONS) == {
        k: sorted(v) for k, v in new.ROLE_PERMISSIONS.items()
    }
    assert Permission.objects.count() == permissions_before


def test_create_initial_admin(monkeypatch):
    monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", "Initial-Admin-Pass-2026")
    call_command("create_initial_admin", "--email", "Owner@Example.com", "--no-input")
    user = User.objects.get(email="owner@example.com")
    assert user.role_names == ["Admin"] and not user.is_superuser
    row = AuditLog.objects.get(action=actions.SYSTEM_INITIAL_ADMIN_CREATED)
    assert row.actor_user is None and row.new_value["roles"] == ["Admin"]

    with pytest.raises(CommandError):
        call_command("create_initial_admin", "--email", "owner@example.com", "--no-input")


def test_create_initial_admin_needs_password_without_prompt(monkeypatch):
    monkeypatch.delenv("INITIAL_ADMIN_PASSWORD", raising=False)
    with pytest.raises(CommandError):
        call_command("create_initial_admin", "--email", "x@example.com", "--no-input")


def test_create_superuser_is_disabled():
    with pytest.raises(NotImplementedError):
        User.objects.create_superuser("x@example.com", "whatever")


TASK_CREATION_ASSIGNMENT = {"tasks.create_task", "tasks.assign"}


def test_0013_adds_only_task_creation_and_assignment_to_rm_and_dme():
    """0012 stays frozen; 0013 adds exactly two task grants to the two lead roles."""
    old = importlib.import_module("apps.accounts.migrations.0012_own_responsibility_permission")
    new = importlib.import_module("apps.accounts.migrations.0013_rm_dme_task_permissions")

    assert set(new.ROLE_PERMISSIONS) == set(old.ROLE_PERMISSIONS)
    for role in ("Employee", "Operations Manager", "HR", "Admin"):
        assert sorted(new.ROLE_PERMISSIONS[role]) == sorted(old.ROLE_PERMISSIONS[role])
    for role in ("Digital Marketing Executive", "Relationship Manager"):
        extra = set(new.ROLE_PERMISSIONS[role]) - set(old.ROLE_PERMISSIONS[role])
        assert extra == TASK_CREATION_ASSIGNMENT
        assert set(old.ROLE_PERMISSIONS[role]) <= set(new.ROLE_PERMISSIONS[role])


def test_0013_reverse_restores_0012_grants_and_keeps_groups_and_permissions():
    from django.contrib.auth.models import Permission

    new = importlib.import_module("apps.accounts.migrations.0013_rm_dme_task_permissions")
    old = importlib.import_module("apps.accounts.migrations.0012_own_responsibility_permission")
    state = MigrationLoader(connection).project_state(("accounts", "0013_rm_dme_task_permissions"))
    groups_before = Group.objects.count()
    permissions_before = Permission.objects.count()

    new.restore_own_access_permissions(state.apps, None)
    assert _group_perms(old.ROLE_PERMISSIONS) == {
        k: sorted(v) for k, v in old.ROLE_PERMISSIONS.items()
    }
    assert Group.objects.count() == groups_before
    assert Permission.objects.count() == permissions_before

    new.grant_task_creation_assignment_permissions(state.apps, None)
    assert _group_perms(new.ROLE_PERMISSIONS) == {
        k: sorted(v) for k, v in new.ROLE_PERMISSIONS.items()
    }
    assert Permission.objects.count() == permissions_before


def test_0014_adds_only_the_approved_grants_and_two_empty_new_roles():
    old = importlib.import_module("apps.accounts.migrations.0013_rm_dme_task_permissions")
    new = importlib.import_module("apps.accounts.migrations.0014_boss_mis_roles_and_grants")
    assert set(new.ROLE_PERMISSIONS) == set(old.ROLE_PERMISSIONS) | {"Boss", "MIS Executive"}
    for role in ("Employee", "Operations Manager", "HR"):
        assert sorted(new.ROLE_PERMISSIONS[role]) == sorted(old.ROLE_PERMISSIONS[role])
    added = {
        role: set(new.ROLE_PERMISSIONS[role]) - set(old.ROLE_PERMISSIONS[role])
        for role in ("Admin", "Digital Marketing Executive", "Relationship Manager")
    }
    assert added["Digital Marketing Executive"] == {"leads.import_leads"}
    assert added["Relationship Manager"] == {
        "clients.work_own_clients",
        "crm.work_own_activities",
        "incentives.view_own_incentives",
    }
    assert "accounts.manage_boss_role" not in added["Admin"]
    assert "incentives.configure_incentives" not in added["Admin"]
    assert "performance.configure_hr_kpis" not in added["Admin"]
    for role in old.ROLE_PERMISSIONS:  # nothing is ever removed
        assert set(old.ROLE_PERMISSIONS[role]) <= set(new.ROLE_PERMISSIONS[role])
    assert not Group.objects.get(name="Boss").user_set.exists()  # nobody is made Boss


def test_0014_reverse_restores_0013_and_empties_the_new_roles():
    from django.contrib.auth.models import Permission

    new = importlib.import_module("apps.accounts.migrations.0014_boss_mis_roles_and_grants")
    old = importlib.import_module("apps.accounts.migrations.0013_rm_dme_task_permissions")
    state = MigrationLoader(connection).project_state(
        ("accounts", "0014_boss_mis_roles_and_grants")
    )
    permissions_before = Permission.objects.count()
    new.restore_previous(state.apps, None)
    assert _group_perms(old.ROLE_PERMISSIONS) == {
        k: sorted(v) for k, v in old.ROLE_PERMISSIONS.items()
    }
    assert _group_perms(["Boss", "MIS Executive"]) == {"Boss": [], "MIS Executive": []}
    assert Group.objects.count() == 11 and Permission.objects.count() == permissions_before
    new.grant(state.apps, None)
    # the three roles added later (0023) are not part of 0014's state and are left alone
    assert _group_perms(new.ROLE_PERMISSIONS) == {
        k: sorted(v) for k, v in new.ROLE_PERMISSIONS.items()
    }
