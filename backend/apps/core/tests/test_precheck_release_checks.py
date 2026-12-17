"""cfs_precheck: the integration release is checked for what its objects MEAN, not only that they
exist (PC-1 guard functions, PC-2 roles / grants / seeds / notification kinds, PC-3 the PORTFOLIO
verification rule, PC-5 the opt-in strict priority SLA).

Every expectation is derived from the migrations, roles.py and configure_priority_sla (never typed a
second time here). The first group is pure (no database); the second group runs cfs_precheck on the
migrated test database and breaks one thing at a time inside the test's own transaction
(PostgreSQL DDL is transactional, so it is rolled back at the end of the test)."""

import importlib
import re
from io import StringIO
from pathlib import Path

import pytest
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection

from apps.accounts import roles
from apps.core.management.commands import cfs_precheck as pc

APPLIED = frozenset(pc.REQUIRED_MIGRATIONS)
FUNCTIONS = tuple(pc.INTEGRATION_FUNCTION_HISTORY)
ROLE_GROUPS = ("Insurance", "Insurance Manager", "Loan")


def good_sla():
    """The four priority mappings of the policy, built from configure_priority_sla itself."""
    policy = pc.expected_priority_sla()
    return {
        "tables": True,
        "mappings": {priority: (code, True) for priority, code, _ in policy},
        "rules": {code: (minutes, "DURATION") for _, code, minutes in policy},
    }


def good():
    """Facts of a correctly configured database, built from the approved sources."""
    grants = {role: set(codes) for role, codes in pc.expected_role_grants().items()}
    grants[pc.ADMIN_GROUP] = {pc.MANAGE_VERIFICATION_RULES}
    return {
        "function_sources": {
            function: pc.expected_function_definition(
                function, APPLIED, pc.INTEGRATION_FUNCTION_HISTORY
            )[1]
            for function in FUNCTIONS
        },
        "group_grants": grants,
        "options": {seed for seeds in pc.expected_insurance_seeds().values() for seed in seeds},
        "task_categories": {pc.INSURANCE_RENEWAL_CATEGORY, "OTHER"},
        "notification_kinds": pc.expected_notification_kinds(),
        "verification": {
            "rules": {"PORTFOLIO": "DEPARTMENT"},
            "departments": {"OPS", "INS"},
            "protected": {"OPS"},
        },
        "sla": good_sla(),
    }


def check(facts, applied=APPLIED, require_sla=False):
    return pc.check_integration_release(applied, facts, require_sla)


def kinds(found):
    return [kind for kind, _ in found]


# --- the expectations come from the approved sources (no database) ---------------------------


def test_the_correct_configuration_has_no_problem_in_either_mode():
    assert check(good()) == []
    assert check(good(), require_sla=True) == []


def test_the_expected_role_grants_are_the_ones_of_accounts_0023_and_roles_py():
    expected = pc.expected_role_grants()
    assert set(expected) == set(ROLE_GROUPS) == set(pc.INSURANCE_ROLE_GROUPS)
    assert expected["Insurance"] == {
        "insurance.access_prospects",
        "recurring.view_own_responsibilities",
        "tasks.view_own_tasks",
        "tasks.create_task",
        "tasks.assign",
    }
    assert expected["Insurance Manager"] == {"insurance.manage_renewals"}
    assert expected["Loan"] == {
        "tasks.view_own_tasks",
        "recurring.view_own_responsibilities",
        "tasks.create_task",
        "tasks.assign",
    }
    for role, codes in expected.items():  # the single source of truth in code agrees
        assert codes == set(roles.ROLE_PERMISSIONS[role]), role


def test_the_expected_seeds_are_the_migration_seeds():
    seeds = pc.expected_insurance_seeds()
    assert seeds[pc.INS_SEED] == {("INSURANCE_TYPE", "OTHER"), ("SOURCE_CATEGORY", "OTHER")}
    assert seeds[pc.INS_TYPES] == {
        ("INSURANCE_TYPE", "LIFE"),
        ("INSURANCE_TYPE", "MOTOR"),
        ("INSURANCE_TYPE", "FIRE"),
    }


def test_the_expected_notification_kinds_include_the_three_insurance_kinds():
    assert {"INS_RENEWAL_DUE", "INS_RENEWAL_CASE", "INS_RENEWAL_FLAG"} <= (
        pc.expected_notification_kinds()
    )


def test_the_expected_priority_sla_is_the_configure_priority_sla_policy():
    assert pc.expected_priority_sla() == (
        ("URGENT", "PRIORITY_CRITICAL_2H", 120),
        ("HIGH", "PRIORITY_HIGH_4H", 240),
        ("MEDIUM", "PRIORITY_MEDIUM_8H", 480),
        ("LOW", "PRIORITY_LOW_24H", 1440),
    )


def test_the_approved_portfolio_scope_equals_the_code_default_and_the_setting(settings):
    from apps.org.department_access import DEFAULT_PORTFOLIO_VERIFIERS

    assert pc.APPROVED_PORTFOLIO_VERIFIER_DEPARTMENTS == frozenset(DEFAULT_PORTFOLIO_VERIFIERS)
    assert pc.APPROVED_PORTFOLIO_VERIFIER_DEPARTMENTS == frozenset(
        settings.DEPARTMENT_PORTFOLIO_VERIFIERS
    )
    assert pc.MANAGE_VERIFICATION_RULES == roles.PERM_MANAGE_VERIFICATION_RULES


def test_the_function_history_covers_every_migration_that_defines_these_functions():
    """No later migration can redefine a guard function without the precheck knowing it."""
    for function, history in pc.INTEGRATION_FUNCTION_HISTORY.items():
        defining = set()
        for app in ("insurance", "performance"):
            package = importlib.import_module(f"apps.{app}.migrations")
            for path in Path(package.__path__[0]).glob("0*.py"):
                if re.search(
                    r"CREATE (?:OR REPLACE )?FUNCTION\s+" + function + r"\s*\(", path.read_text()
                ):
                    defining.add((app, path.stem))
        assert defining == {key for key, _ in history}, function
        for key, attribute in history:
            assert pc.expected_function_body(key, attribute, function)  # raises when absent
        assert set(pc.INTEGRATION_FUNCTION_MARKERS[function])


def test_every_marker_is_in_the_real_body_of_its_function():
    for function in FUNCTIONS:
        body = good()["function_sources"][function]
        for marker in pc.INTEGRATION_FUNCTION_MARKERS[function]:
            assert marker in body, (function, marker)


# --- PC-1: a function that no longer does its job is NOT READY --------------------------------


@pytest.mark.parametrize("body", ["BEGIN RETURN NEW; END", "BEGIN RETURN NULL; END", "BEGIN END"])
@pytest.mark.parametrize("function", FUNCTIONS)
def test_a_no_op_function_body_is_reported(function, body):
    facts = good()
    facts["function_sources"][function] = body
    found = check(facts)
    assert kinds(found) == ["FUNCTION-DEFINITION"]
    assert f"function {function}() no longer enforces its rule" in found[0][1]


@pytest.mark.parametrize("function", FUNCTIONS)
def test_a_body_that_still_has_every_marker_but_differs_is_reported(function):
    facts = good()
    facts["function_sources"][function] += " PERFORM 1;"
    found = check(facts)
    assert kinds(found) == ["FUNCTION-DEFINITION"]
    assert "does not match the definition this migration installs" in found[0][1]


def test_comments_and_whitespace_are_not_a_difference():
    facts = good()
    function = "insurance_block_mutation"
    body = facts["function_sources"][function]
    facts["function_sources"][function] = "-- a note\n  " + body.replace(" ", "\n   ") + "\n"
    assert check(facts) == []


def test_a_missing_function_source_is_left_to_the_function_check():
    facts = good()
    del facts["function_sources"]["insurance_block_mutation"]
    assert check(facts) == []  # check_required_protections reports "function ... is missing"


def test_the_function_checks_wait_for_their_migration():
    facts = good()
    facts["function_sources"]["performance_daily_progress_record_guard"] = "BEGIN RETURN NEW; END"
    assert check(facts, applied=APPLIED - {pc.DAILY_PROGRESS}) == []
    facts["function_sources"]["insurance_block_mutation"] = "BEGIN RETURN NEW; END"
    assert check(facts, applied=APPLIED - {pc.DAILY_PROGRESS, pc.INS_TRIGGERS}) == []


# --- PC-2: roles, grants, seeds, task category, notification kinds ----------------------------


@pytest.mark.parametrize("role", ROLE_GROUPS)
def test_a_missing_role_group_is_reported(role):
    facts = good()
    del facts["group_grants"][role]
    found = check(facts)
    assert kinds(found) == ["GROUP"] and role in found[0][1]


@pytest.mark.parametrize(
    ("role", "code"),
    [(role, code) for role in ROLE_GROUPS for code in sorted(pc.expected_role_grants()[role])],
)
def test_a_missing_grant_is_reported(role, code):
    facts = good()
    facts["group_grants"][role].discard(code)
    found = check(facts)
    assert kinds(found) == ["GROUP-GRANT"] and role in found[0][1] and code in found[0][1]


def test_an_extra_grant_is_reported_but_does_not_fail():
    facts = good()
    facts["group_grants"]["Loan"].add("clients.view_all_clients")
    facts["group_grants"]["Insurance"].add("accounts.manage_users")
    assert check(facts) == []
    assert pc.extra_role_grants(facts) == {
        "Loan": ["clients.view_all_clients"],
        "Insurance": ["accounts.manage_users"],
    }
    assert pc.extra_role_grants(good()) == {}


def test_the_role_check_waits_for_accounts_0023():
    facts = good()
    facts["group_grants"] = {pc.ADMIN_GROUP: {pc.MANAGE_VERIFICATION_RULES}}
    assert check(facts, applied=APPLIED - {pc.INS_ROLES}) == []


@pytest.mark.parametrize(
    ("migration", "option"),
    [
        (key, option)
        for key, options in pc.expected_insurance_seeds().items()
        for option in sorted(options)
    ],
)
def test_a_missing_option_seed_is_reported(migration, option):
    facts = good()
    facts["options"].discard(option)
    found = check(facts)
    assert kinds(found) == ["SEED"]
    assert option[1] in found[0][1] and migration[1] in found[0][1]
    assert check(facts, applied=APPLIED - {migration}) == []  # waits for its migration


def test_a_missing_renewal_task_category_is_reported():
    facts = good()
    facts["task_categories"].discard(pc.INSURANCE_RENEWAL_CATEGORY)
    found = check(facts)
    assert kinds(found) == ["SEED"] and "INSURANCE_RENEWAL" in found[0][1]


@pytest.mark.parametrize("kind", ["INS_RENEWAL_DUE", "INS_RENEWAL_CASE", "INS_RENEWAL_FLAG"])
def test_a_missing_notification_kind_is_reported(kind):
    facts = good()
    facts["notification_kinds"].discard(kind)
    found = check(facts)
    assert kinds(found) == ["NOTIFICATION-KIND"] and kind in found[0][1]


# --- PC-3: the PORTFOLIO verification rule ---------------------------------------------------


def test_a_missing_portfolio_rule_is_reported():
    facts = good()
    facts["verification"]["rules"] = {}
    found = check(facts)
    assert kinds(found) == ["VERIFICATION-RULE"] and "rule is missing" in found[0][1]


@pytest.mark.parametrize("mode", ["DEPARTMENT", "ASSIGNED"])
def test_both_rule_modes_the_admin_may_choose_are_accepted(mode):
    facts = good()
    facts["verification"]["rules"]["PORTFOLIO"] = mode
    assert check(facts) == []


def test_an_unknown_rule_mode_is_reported():
    facts = good()
    facts["verification"]["rules"]["PORTFOLIO"] = "EVERYONE"
    assert kinds(check(facts)) == ["VERIFICATION-RULE"]


@pytest.mark.parametrize("scope", [{"INS"}, {"OPS", "INS"}, set()])
def test_a_wrong_department_scope_is_reported(scope):
    facts = good()
    facts["verification"]["protected"] = scope
    found = check(facts)
    assert kinds(found) == ["VERIFICATION-RULE"] and "department scope" in found[0][1]


def test_a_missing_verifying_department_is_reported():
    facts = good()
    facts["verification"]["departments"] = {"INS"}
    found = check(facts)
    assert kinds(found) == ["VERIFICATION-RULE"] and "OPS does not exist" in found[0][1]


def test_an_admin_group_without_the_rule_management_permission_is_reported():
    facts = good()
    facts["group_grants"][pc.ADMIN_GROUP] = set()
    found = check(facts)
    assert kinds(found) == ["VERIFICATION-RULE"] and "manage" in found[0][1]
    del facts["group_grants"][pc.ADMIN_GROUP]
    assert kinds(check(facts)) == ["VERIFICATION-RULE"]


def test_the_portfolio_rule_check_waits_for_verification_0003():
    facts = good()
    facts["verification"] = {"rules": {}, "departments": set(), "protected": {"INS"}}
    assert check(facts, applied=APPLIED - {pc.PF_CATEGORY}) == []


# --- PC-5: the priority SLA is checked only when asked ----------------------------------------


def test_sla_differences_never_fail_without_the_flag():
    facts = good()
    facts["sla"] = {"tables": True, "mappings": {}, "rules": {}}
    assert check(facts) == []
    facts["sla"] = {"tables": False, "mappings": {}, "rules": {}}
    assert check(facts) == []
    del facts["sla"]
    assert check(facts) == []


def test_the_older_mappings_pass_without_the_flag_and_fail_with_it():
    facts = good()
    facts["sla"] = {
        "tables": True,
        "mappings": {
            "URGENT": ("PRIORITY_URGENT_8H", True),
            "HIGH": ("PRIORITY_HIGH_24H", True),
            "MEDIUM": ("PRIORITY_MEDIUM_48H", True),
            "LOW": ("PRIORITY_LOW_72H", True),
        },
        "rules": {
            "PRIORITY_URGENT_8H": (480, "DURATION"),
            "PRIORITY_HIGH_24H": (1440, "DURATION"),
            "PRIORITY_MEDIUM_48H": (2880, "DURATION"),
            "PRIORITY_LOW_72H": (4320, "DURATION"),
        },
    }
    assert check(facts) == []
    found = check(facts, require_sla=True)
    assert kinds(found) == ["SLA"] * 4
    assert all(text.startswith("--require-sla: ") for _, text in found)


def test_strict_mode_fails_on_empty_sla_tables_with_a_clear_message():
    facts = good()
    facts["sla"] = {"tables": True, "mappings": {}, "rules": {}}
    found = check(facts, require_sla=True)
    assert kinds(found) == ["SLA"] * 4
    assert "no priority mapping for URGENT -> PRIORITY_CRITICAL_2H (120 minutes)" in found[0][1]
    assert "configure_priority_sla" in found[0][1]


def test_strict_mode_fails_when_the_sla_tables_do_not_exist_or_were_not_read():
    facts = good()
    facts["sla"] = {"tables": False, "mappings": {}, "rules": {}}
    found = check(facts, require_sla=True)
    assert kinds(found) == ["SLA"] and "tables do not exist" in found[0][1]
    del facts["sla"]
    assert "not collected" in check(facts, require_sla=True)[0][1]
    assert "not collected" in check(None, require_sla=True)[0][1]
    assert check(None) == []


@pytest.mark.parametrize("priority", ["URGENT", "HIGH", "MEDIUM", "LOW"])
def test_strict_mode_names_each_wrong_mapping(priority):
    code = next(c for p, c, _ in pc.expected_priority_sla() if p == priority)
    minutes = next(m for p, _, m in pc.expected_priority_sla() if p == priority)
    wrong_mapping = good()
    wrong_mapping["sla"]["mappings"][priority] = ("PRIORITY_OTHER", True)
    found = check(wrong_mapping, require_sla=True)
    assert kinds(found) == ["SLA"] and f"{priority} maps to PRIORITY_OTHER" in found[0][1]
    inactive = good()
    inactive["sla"]["mappings"][priority] = (code, False)
    assert "switched off" in check(inactive, require_sla=True)[0][1]
    no_rule = good()
    del no_rule["sla"]["rules"][code]
    assert "has no active rule" in check(no_rule, require_sla=True)[0][1]
    wrong_duration = good()
    wrong_duration["sla"]["rules"][code] = (minutes + 1, "DURATION")
    found = check(wrong_duration, require_sla=True)
    assert f"lasts {minutes + 1} minutes, expected {minutes}" in found[0][1]
    wrong_type = good()
    wrong_type["sla"]["rules"][code] = (minutes, "END_OF_DAY")
    assert "not DURATION" in check(wrong_type, require_sla=True)[0][1]
    for facts in (wrong_mapping, inactive, no_rule, wrong_duration, wrong_type):
        assert check(facts) == []  # never without the flag


def test_the_priority_sla_facts_are_printed_not_enforced():
    facts = good()
    text = "\n".join(pc.describe_priority_sla(facts))
    assert "priority SLA matches the configure_priority_sla policy: yes" in text
    assert "URGENT=PRIORITY_CRITICAL_2H/120m" in text
    facts["sla"] = {"tables": True, "mappings": {}, "rules": {}}
    text = "\n".join(pc.describe_priority_sla(facts))
    assert "URGENT=unmapped" in text and "matches the configure_priority_sla policy: no" in text
    facts["sla"]["tables"] = False
    assert "do not exist yet" in "\n".join(pc.describe_priority_sla(facts))


def test_the_command_option_is_opt_in():
    parser = pc.Command().create_parser("manage.py", "cfs_precheck")
    assert parser.parse_args([]).require_sla is False
    assert parser.parse_args(["--require-sla"]).require_sla is True


# --- the migrated test database --------------------------------------------------------------

db = pytest.mark.django_db
guards = pytest.mark.usefixtures("required_guards_enabled")


def run(**options):
    out = StringIO()
    call_command("cfs_precheck", stdout=out, **options)
    return out.getvalue()


def run_not_ready(**options):
    out = StringIO()
    with pytest.raises(CommandError, match="NOT READY"):
        call_command("cfs_precheck", stdout=out, **options)
    return out.getvalue()


def sql(statement, params=None):
    with connection.cursor() as cursor:
        cursor.execute(statement, params)


def configure_sla(**overrides):
    """The four policy rules and mappings (what configure_priority_sla creates), written directly
    so the test does not depend on the system user. `overrides` = {priority: (rule code, minutes)}
    replaces the rule a priority is mapped to."""
    from apps.sla.models import PrioritySla, SlaRule

    for priority, code, minutes in pc.expected_priority_sla():
        use_code, use_minutes = overrides.get(priority, (code, minutes))
        SlaRule.objects.get_or_create(
            code=use_code,
            version=1,
            defaults={
                "name": use_code,
                "rule_type": "DURATION",
                "duration_minutes": use_minutes,
                "is_active": True,
            },
        )
        PrioritySla.objects.update_or_create(
            priority=priority, defaults={"rule_code": use_code, "is_active": True}
        )


@db
@guards
def test_the_correct_configuration_passes_on_the_migrated_database():
    catalog = pc.Command()._catalog()
    integration = catalog["integration"]
    assert set(integration["group_grants"]) >= set(ROLE_GROUPS)
    assert check(integration) == []
    assert pc.extra_role_grants(integration) == {}
    text = run()
    assert "NOT READY" not in text and "nothing was changed" in text
    assert "priority SLA (informational; strict check: cfs_precheck --require-sla)" in text
    assert "--require-sla: the four priority SLA mappings are checked strictly" not in text


@db
@guards
@pytest.mark.parametrize("function", FUNCTIONS)
@pytest.mark.parametrize("body", ["RETURN NEW", "RETURN NULL"])
def test_a_no_op_trigger_function_makes_the_precheck_fail(function, body):
    sql(
        f"CREATE OR REPLACE FUNCTION {function}() RETURNS trigger LANGUAGE plpgsql "
        f"AS $$ BEGIN {body}; END $$"
    )
    text = run_not_ready()
    assert "NOT READY - FUNCTION-DEFINITION" in text
    assert f"function {function}() no longer enforces its rule" in text


@db
@guards
def test_a_function_with_an_extra_statement_makes_the_precheck_fail():
    source = good()["function_sources"]["insurance_protect_prospect"]
    sql(
        "CREATE OR REPLACE FUNCTION insurance_protect_prospect() RETURNS trigger "
        f"LANGUAGE plpgsql AS $$ {source.replace('RETURN NEW;', 'PERFORM 1; RETURN NEW;')} $$"
    )
    assert "function insurance_protect_prospect() does not match" in run_not_ready()


@db
@guards
@pytest.mark.parametrize("role", ROLE_GROUPS)
def test_a_missing_role_group_makes_the_precheck_fail(role):
    Group.objects.filter(name=role).delete()
    text = run_not_ready()
    assert f"NOT READY - GROUP: accounts.0023: the group {role} does not exist" in text


@db
@guards
@pytest.mark.parametrize(
    ("role", "code"),
    [
        ("Insurance", "insurance.access_prospects"),
        ("Insurance", "tasks.assign"),
        ("Insurance Manager", "insurance.manage_renewals"),
        ("Loan", "recurring.view_own_responsibilities"),
    ],
)
def test_a_missing_grant_makes_the_precheck_fail(role, code):
    app_label, codename = code.split(".")
    permission = Permission.objects.get(content_type__app_label=app_label, codename=codename)
    Group.objects.get(name=role).permissions.remove(permission)
    text = run_not_ready()
    assert f"NOT READY - GROUP-GRANT: accounts.0023: group {role} lacks {code}" in text


@db
@guards
def test_an_extra_grant_is_reported_and_the_precheck_still_passes():
    permission = Permission.objects.get(
        content_type__app_label="tasks", codename="manage_task_categories"
    )
    Group.objects.get(name="Loan").permissions.add(permission)
    text = run()  # no CommandError
    assert "NOTE - group Loan carries grants accounts 0023 did not give it" in text
    assert "tasks.manage_task_categories" in text and "NOT READY" not in text


@db
@guards
@pytest.mark.parametrize(
    ("kind", "code"),
    [("INSURANCE_TYPE", "OTHER"), ("SOURCE_CATEGORY", "OTHER"), ("INSURANCE_TYPE", "LIFE")]
    + [("INSURANCE_TYPE", "MOTOR"), ("INSURANCE_TYPE", "FIRE")],
)
def test_a_missing_insurance_option_seed_makes_the_precheck_fail(kind, code):
    sql("DELETE FROM insurance_option WHERE kind = %s AND code = %s", [kind, code])
    text = run_not_ready()
    assert "NOT READY - SEED: insurance.00" in text
    assert f"insurance option {kind} {code} is not seeded" in text


@db
@guards
def test_a_missing_renewal_task_category_makes_the_precheck_fail():
    sql("DELETE FROM tasks_category WHERE code = 'INSURANCE_RENEWAL'")
    assert "task category INSURANCE_RENEWAL is not seeded" in run_not_ready()


@db
@guards
def test_a_notification_model_without_the_insurance_kinds_makes_the_precheck_fail(monkeypatch):
    from apps.notifications.models import Notification

    field = Notification._meta.get_field("kind")
    monkeypatch.setattr(
        field, "choices", [c for c in field.choices if c[0] != "INS_RENEWAL_FLAG"], raising=True
    )
    text = run_not_ready()
    assert "NOT READY - NOTIFICATION-KIND" in text and "INS_RENEWAL_FLAG" in text


@db
@guards
def test_a_missing_portfolio_verification_rule_makes_the_precheck_fail():
    sql("DELETE FROM verification_rule WHERE category = 'PORTFOLIO'")
    text = run_not_ready()
    assert (
        "NOT READY - VERIFICATION-RULE" in text and "PORTFOLIO verification rule is missing" in text
    )


@db
@guards
def test_a_wrong_portfolio_department_scope_makes_the_precheck_fail(settings):
    settings.DEPARTMENT_PORTFOLIO_VERIFIERS = ["INS"]
    text = run_not_ready()
    assert "NOT READY - VERIFICATION-RULE" in text and "department scope is ['INS']" in text


@db
@guards
def test_an_assigned_portfolio_rule_is_a_valid_admin_choice():
    sql("UPDATE verification_rule SET mode = 'ASSIGNED' WHERE category = 'PORTFOLIO'")
    assert "NOT READY" not in run()


@db
@guards
def test_an_admin_group_without_the_rule_permission_makes_the_precheck_fail():
    permission = Permission.objects.get(
        content_type__app_label="verification", codename="manage_verification_rules"
    )
    Group.objects.get(name=roles.ADMIN).permissions.remove(permission)
    assert "the Admin group does not hold verification.manage_verification_rules" in run_not_ready()


@db
@guards
def test_the_sla_state_never_fails_the_structural_precheck_but_strict_mode_does():
    # the migrated database has no priority SLA configured at all (empty sla tables)
    text = run()  # no CommandError, no flag
    assert "URGENT=unmapped" in text and "matches the configure_priority_sla policy: no" in text
    strict = run_not_ready(require_sla=True)
    assert "NOT READY - SLA: --require-sla: no priority mapping for URGENT" in strict
    assert strict.count("NOT READY - SLA:") == 4
    assert "--require-sla: the four priority SLA mappings are checked strictly" in strict


@db
@guards
def test_a_correct_priority_sla_passes_strict_mode():
    configure_sla()
    text = run(require_sla=True)  # no CommandError
    assert "NOT READY" not in text
    assert "priority SLA matches the configure_priority_sla policy: yes" in text


@db
@guards
def test_a_wrong_sla_mapping_fails_only_in_strict_mode():
    configure_sla(HIGH=("PRIORITY_HIGH_24H", 1440))  # the older High mapping
    assert "NOT READY" not in run()  # the structural precheck stays usable
    strict = run_not_ready(require_sla=True)
    assert "NOT READY - SLA: --require-sla: HIGH maps to PRIORITY_HIGH_24H" in strict
    assert strict.count("NOT READY - SLA:") == 1


@db
@guards
def test_a_wrong_sla_duration_fails_only_in_strict_mode():
    configure_sla(LOW=("PRIORITY_LOW_24H", 1000))
    assert "NOT READY" not in run()
    strict = run_not_ready(require_sla=True)
    assert "rule PRIORITY_LOW_24H lasts 1000 minutes, expected 1440" in strict


@db
@guards
def test_strict_mode_fails_on_the_older_mappings_while_the_precheck_passes():
    configure_sla(
        URGENT=("PRIORITY_URGENT_8H", 480),
        HIGH=("PRIORITY_HIGH_24H", 1440),
        MEDIUM=("PRIORITY_MEDIUM_48H", 2880),
        LOW=("PRIORITY_LOW_72H", 4320),
    )
    assert "NOT READY" not in run()
    assert run_not_ready(require_sla=True).count("NOT READY - SLA:") == 4
