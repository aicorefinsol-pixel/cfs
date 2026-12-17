"""Leave Phase 2 (employee entitlements) rules that need no database: the leave year and the
effective date, the amount rules, complete-month accrual, who may decide, the derived lifecycle, the
shape of the services, the migration, the permissions and the navigation. All numbers are TEST
values, not company policy."""

import ast
import importlib
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.leave import entitlements as ent
from apps.leave import perms

APP = Path(__file__).resolve().parents[1]
REPO = APP.parents[2]


def config(sm=4, sd=1, start=date(2027, 4, 1), end=None):
    return SimpleNamespace(
        year_start_month=sm, year_start_day=sd, effective_from=start, effective_to=end
    )


# --- the leave year ---


def test_the_year_must_start_on_a_year_start_of_the_configuration():
    assert ent.year_window(config(), date(2027, 4, 1)) == (date(2027, 4, 1), date(2028, 3, 31))
    assert ent.year_window(config(start=date(2027, 4, 1)), date(2028, 4, 1)) == (
        date(2028, 4, 1),
        date(2029, 3, 31),
    )
    for bad in (date(2027, 5, 1), date(2027, 4, 2), date(2028, 1, 1)):
        with pytest.raises(ent.EntitlementError) as caught:
            ent.year_window(config(), bad)
        assert caught.value.field == "year_start"
    with pytest.raises(ent.EntitlementError):
        ent.year_window(config(), None)


def test_the_pattern_is_the_configurations_own_not_a_fixed_year():
    assert ent.year_window(config(1, 1, date(2027, 1, 1)), date(2027, 1, 1)) == (
        date(2027, 1, 1),
        date(2027, 12, 31),
    )
    assert ent.year_window(config(3, 1, date(2027, 3, 1)), date(2027, 3, 1)) == (
        date(2027, 3, 1),
        date(2028, 2, 29),
    )  # a leap year ends on 29 February


def test_a_year_that_would_span_two_configurations_is_refused():
    with pytest.raises(ent.EntitlementError) as caught:  # starts before the setting took effect
        ent.year_window(config(start=date(2027, 4, 1)), date(2026, 4, 1))
    assert "before the leave-year setting" in caught.value.message
    with pytest.raises(ent.EntitlementError) as caught:  # runs past the setting's end
        ent.year_window(config(end=date(2028, 3, 31)), date(2028, 4, 1))
    assert "separate approved process" in caught.value.message
    assert ent.year_window(config(end=date(2028, 3, 31)), date(2027, 4, 1))[1] == date(2028, 3, 31)


# --- the effective date: full entitlement from the joining date, nothing pro-rated ---

YEAR = (date(2027, 4, 1), date(2028, 3, 31))


def test_an_existing_employee_takes_effect_on_the_year_start():
    assert ent.effective_from_for(*YEAR, date(2024, 1, 10)) == date(2027, 4, 1)
    assert ent.effective_from_for(*YEAR, date(2027, 4, 1)) == date(2027, 4, 1)


def test_a_joiner_takes_effect_on_the_joining_date_with_no_proration():
    assert ent.effective_from_for(*YEAR, date(2027, 9, 14)) == date(2027, 9, 14)
    assert ent.effective_from_for(*YEAR, date(2028, 3, 31)) == date(2028, 3, 31)


def test_a_missing_joining_date_blocks_the_entitlement_with_a_stable_code():
    with pytest.raises(ent.EntitlementError) as caught:
        ent.effective_from_for(*YEAR, None)
    assert caught.value.code == "entitlement_joining_date_missing"
    assert caught.value.field == "employee"


def test_a_joiner_after_the_year_or_a_leaver_before_it_is_refused():
    with pytest.raises(ent.EntitlementError):
        ent.effective_from_for(*YEAR, date(2028, 4, 1))
    with pytest.raises(ent.EntitlementError):
        ent.effective_from_for(*YEAR, date(2024, 1, 1), leaving_date=date(2027, 3, 31))
    assert ent.effective_from_for(*YEAR, date(2024, 1, 1), leaving_date=date(2027, 4, 1)) == date(
        2027, 4, 1
    )


def test_a_later_effective_date_must_stay_inside_the_year_and_after_the_earliest():
    ent.check_effective_from(date(2027, 10, 1), date(2027, 4, 1), date(2028, 3, 31))
    for bad in (date(2027, 3, 31), date(2028, 4, 1)):
        with pytest.raises(ent.EntitlementError) as caught:
            ent.check_effective_from(bad, date(2027, 4, 1), date(2028, 3, 31))
        assert caught.value.field == "effective_from"
    with pytest.raises(ent.EntitlementError):  # never before the joining-date based earliest
        ent.check_effective_from(date(2027, 5, 1), date(2027, 9, 14), date(2028, 3, 31))


# --- the amount ---


def pol(method, annual=None, monthly=None):
    return SimpleNamespace(
        entitlement_method=method, annual_credit_days=annual, monthly_accrual_days=monthly
    )


def test_annual_and_monthly_amounts_are_the_policys_own():
    assert ent.policy_amount(pol("ANNUAL_UPFRONT", annual=Decimal("12"))) == (
        "ANNUAL_UPFRONT",
        Decimal("12.00"),
    )
    assert ent.policy_amount(pol("MONTHLY_ACCRUAL", monthly=Decimal("1.5"))) == (
        "MONTHLY_ACCRUAL",
        Decimal("1.50"),
    )
    assert ent.policy_amount(pol("MANUAL_VERIFIED")) == ("MANUAL_VERIFIED", None)


@pytest.mark.parametrize(
    "row",
    [
        pol(""),
        pol("SOMETHING"),
        pol("ANNUAL_UPFRONT"),
        pol("ANNUAL_UPFRONT", annual=Decimal("0")),
        pol("MONTHLY_ACCRUAL", monthly=None),
    ],
)
def test_a_policy_without_a_method_or_amount_is_refused_not_defaulted(row):
    with pytest.raises(ent.EntitlementError) as caught:
        ent.policy_amount(row)
    assert caught.value.field == "leave_type"


@pytest.mark.parametrize("raw,expected", [("9", "9.00"), (12.5, "12.50"), ("0.01", "0.01")])
def test_a_manual_number_of_days_is_positive_and_two_decimals(raw, expected):
    assert ent.clean_days(raw) == Decimal(expected)


@pytest.mark.parametrize("raw", ["", "abc", "0", "-1", "10000"])
def test_a_manual_number_of_days_that_is_not_a_sensible_number_is_refused(raw):
    with pytest.raises(ent.EntitlementError) as caught:
        ent.clean_days(raw)
    assert caught.value.field == "days"


# --- monthly accrual: complete calendar months employed for the whole month ---

END = date(2028, 3, 31)


@pytest.mark.parametrize(
    "effective,as_of,months",
    [
        (date(2027, 4, 1), date(2027, 10, 15), 6),  # April to September are complete
        (date(2027, 4, 1), date(2027, 9, 30), 6),  # the last day of September completes it
        (date(2027, 4, 1), date(2027, 9, 29), 5),
        (date(2027, 4, 15), date(2027, 10, 15), 5),  # joined mid-April: May to September
        (date(2027, 4, 2), date(2027, 5, 31), 1),  # joined on the 2nd: April does not count
        (date(2027, 4, 1), date(2027, 4, 15), 0),
        (date(2027, 4, 1), date(2029, 1, 1), 12),  # never beyond the leave year
        (date(2027, 4, 1), date(2027, 3, 1), 0),  # before the start
    ],
)
def test_only_complete_months_of_full_employment_are_counted(effective, as_of, months):
    assert ent.complete_months(effective, END, as_of) == months


def test_a_leaver_accrues_only_for_months_that_ended_before_leaving():
    assert ent.complete_months(date(2027, 4, 1), END, date(2028, 3, 31), date(2027, 8, 20)) == 4
    assert ent.complete_months(date(2027, 4, 1), END, date(2028, 3, 31), date(2027, 8, 31)) == 5


def test_accrual_is_the_rate_times_complete_months_with_no_proration():
    assert ent.accrued_days(Decimal("1.50"), 6) == Decimal("9.00")
    assert ent.accrued_days(Decimal("1.50"), 0) == Decimal("0.00")


# --- who may decide ---


def test_nobody_enters_their_own_entitlement():
    assert ent.entry_problem(5, 5) == ent.SELF
    assert ent.entry_problem(5, 6) is None and ent.entry_problem(5, None) is None


def test_the_maker_and_the_employee_concerned_may_not_decide():
    assert ent.decision_problem(1, 1, [1], 9) == ent.MAKER  # the creator
    assert ent.decision_problem(2, 1, [1, 2], 9) == ent.MAKER  # a later editor
    assert ent.decision_problem(9, 1, [1], 9) == ent.SELF  # the employee concerned
    assert ent.decision_problem(3, 1, [1, 2], 9) is None  # a different authorised user
    assert ent.decision_problem(3, 1, [1], None) is None  # the employee has no login


# --- derived lifecycle and the chain of corrections ---


def rec(id, status="VERIFIED", kind="ENTRY", supersedes=None, days="12.00"):
    return SimpleNamespace(id=id, status=status, kind=kind, supersedes_id=supersedes, days=days)


def test_a_verified_record_is_superseded_only_by_a_verified_successor():
    assert ent.lifecycle("DRAFT", "ENTRY", False) == "AWAITING_VERIFICATION"
    assert ent.lifecycle("REJECTED", "CORRECTION", False) == "REJECTED"
    assert ent.lifecycle("VERIFIED", "ENTRY", False) == "CURRENT"
    assert ent.lifecycle("VERIFIED", "ENTRY", True) == "SUPERSEDED"
    assert ent.lifecycle("VERIFIED", "REVOCATION", False) == "REVOKED"


def test_the_current_record_is_the_verified_one_nothing_verified_supersedes():
    chain = [rec(1), rec(2, kind="CORRECTION", supersedes=1, days="14.00")]
    assert ent.current_of_chain(chain).id == 2
    # a rejected or pending correction does not change what is current
    chain = [rec(1), rec(2, "REJECTED", "CORRECTION", 1), rec(3, "DRAFT", "CORRECTION", 1)]
    assert ent.current_of_chain(chain).id == 1
    assert ent.current_of_chain([rec(4, "DRAFT")]) is None and ent.current_of_chain([]) is None


def test_paid_days_are_zero_unless_the_current_record_is_verified_and_not_a_revocation():
    assert ent.paid_days(None) == Decimal("0.00")
    assert ent.paid_days(rec(1, "DRAFT")) == Decimal("0.00")
    assert ent.paid_days(rec(1, "REJECTED")) == Decimal("0.00")
    assert ent.paid_days(rec(1)) == Decimal("12.00")
    assert ent.paid_days(rec(2, kind="REVOCATION", supersedes=1, days="0.00")) == Decimal("0.00")


def test_other_policy_versions_inside_the_year_are_noted_not_applied():
    rows = [
        SimpleNamespace(
            id=1,
            version=1,
            status="ACTIVE",
            effective_from=date(2027, 4, 1),
            effective_to=date(2027, 9, 30),
        ),
        SimpleNamespace(
            id=2, version=2, status="ACTIVE", effective_from=date(2027, 10, 1), effective_to=None
        ),
        SimpleNamespace(
            id=3, version=3, status="DRAFT", effective_from=date(2027, 11, 1), effective_to=None
        ),
        SimpleNamespace(
            id=4,
            version=0,
            status="RETIRED",
            effective_from=date(2020, 1, 1),
            effective_to=date(2021, 1, 1),
        ),
    ]
    assert ent.policy_changes_in_year(rows, 1, date(2027, 4, 1), date(2028, 3, 31)) == [2]
    assert ent.policy_changes_in_year(rows, 2, date(2027, 10, 1), date(2028, 3, 31)) == []


# --- what the verifier is shown is what is verified ---


def facts(**over):
    base = dict(
        employee_id=7,
        leave_type_code="CL",
        year_start=date(2027, 4, 1),
        year_end=date(2028, 3, 31),
        effective_from=date(2027, 4, 1),
        joining_date=date(2024, 1, 10),
        kind="ENTRY",
        supersedes_id=None,
        policy_version_id=3,
        policy_digest="a" * 64,
        method="ANNUAL_UPFRONT",
        days=Decimal("12"),
        reason="",
        evidence="",
    )
    base.update(over)
    return ent.facts_payload(**base)


def test_the_digest_is_stable_and_changes_with_every_fact():
    assert ent.facts_digest(facts()) == ent.facts_digest(facts())
    assert len(ent.facts_digest(facts())) == 64
    for change in (
        {"days": Decimal("13")},
        {"employee_id": 8},
        {"leave_type_code": "SL"},
        {"effective_from": date(2027, 10, 1)},
        {"policy_version_id": 4},
        {"policy_digest": "b" * 64},
        {"method": "MANUAL_VERIFIED"},
        {"reason": "r"},
        {"evidence": "e"},
        {"kind": "CORRECTION"},
        {"supersedes_id": 1},
        {"year_start": date(2028, 4, 1), "year_end": date(2029, 3, 31)},
        {"joining_date": date(2024, 1, 11)},
    ):
        assert ent.facts_digest(facts(**change)) != ent.facts_digest(facts()), change
    assert ent.facts_digest(facts(days=Decimal("12.0"))) == ent.facts_digest(facts())  # 12 == 12.00


# --- the services: their shape, checked without a database ---


def service_source(name):
    source = (APP / "entitlement_services.py").read_text()
    func = {n.name: n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef)}[name]
    return func, ast.get_source_segment(source, func)


def test_each_write_checks_its_permission_before_anything_else():
    expected = {
        "create_entitlement": "ENTER_ENTITLEMENT",
        "update_draft_entitlement": "ENTER_ENTITLEMENT",
        "discard_draft_entitlement": "ENTER_ENTITLEMENT",
        "start_correction": "ENTER_ENTITLEMENT",
        "start_revocation": "ENTER_ENTITLEMENT",
        "verify_entitlement": "VERIFY_ENTITLEMENT",
        "reject_entitlement": "VERIFY_ENTITLEMENT",
    }
    for name, permission in expected.items():
        _, body = service_source(name)
        assert f"perms.{permission}" in body, name
        assert (
            body.index("base._require(") < body.index("transaction")
            if "transaction" in body
            else True
        )


@pytest.mark.parametrize(
    "name",
    ["create_entitlement", "update_draft_entitlement", "_start_successor", "verify_entitlement"],
)
def test_a_unique_index_conflict_is_translated_outside_the_failed_transaction(name):
    func, _ = service_source(name)
    tries = [
        n
        for n in ast.walk(func)
        if isinstance(n, ast.Try)
        and any(isinstance(h.type, ast.Name) and h.type.id == "IntegrityError" for h in n.handlers)
    ]
    assert len(tries) == 1, name
    inside = [
        h
        for w in ast.walk(ast.Module(body=[s for s in tries[0].body], type_ignores=[]))
        if isinstance(w, ast.With) and "transaction.atomic()" in ast.unparse(w.items[0])
        for h in ast.walk(ast.Module(body=w.body, type_ignores=[]))
        if isinstance(h, ast.ExceptHandler)
        and isinstance(h.type, ast.Name)
        and h.type.id == "IntegrityError"
    ]
    assert inside == [], name


def test_only_the_three_expected_constraints_are_translated():
    _, body = service_source("_translate")
    for constraint in ("DRAFT_CONSTRAINT", "ENTRY_CONSTRAINT", "SUCCESSOR_CONSTRAINT"):
        assert constraint in body
    assert body.rstrip().endswith("raise error")  # anything else is re-raised untouched


def test_the_decision_checks_maker_checker_and_self_before_the_digest_and_the_write():
    _, body = service_source("_decide")
    order = [
        body.index(text)
        for text in (
            "ent.decision_problem(",
            "EntitlementMakerChecker()",
            "digest != row.facts_digest",
            "_check_still_valid(row)",
            "row.save()",
        )
    ]
    assert order == sorted(order)


def test_verification_re_checks_the_policy_the_joining_date_and_the_record_it_corrects():
    _, body = service_source("_check_still_valid")
    for text in (
        "date_of_joining != row.joining_date",
        "plan.policy_row.pk != row.policy_version_id",
        "params_digest != row.policy_digest",
        "plan.derived_days != row.days",
        "has_verified_successor(prior.pk)",
    ):
        assert text in body, text


def test_every_service_that_touches_one_entitlement_locks_its_key_and_its_row():
    for name in (
        "create_entitlement",
        "update_draft_entitlement",
        "discard_draft_entitlement",
        "_start_successor",
        "_decide",
    ):
        _, body = service_source(name)
        assert "base._advisory_lock(" in body, name
    for name in (
        "update_draft_entitlement",
        "discard_draft_entitlement",
        "_start_successor",
        "_decide",
    ):
        _, body = service_source(name)
        assert body.index("_advisory_lock(") < body.index("_locked("), name  # key first, then row


def test_a_refused_maker_checker_or_self_attempt_is_audited_after_the_rollback():
    _, body = service_source("_refusing")
    assert "EntitlementMakerChecker" in body and "EntitlementSelfService" in body
    assert "REFUSED" in body and body.rstrip().endswith("return decorate")


def fake_plan(method, derived=None):
    return SimpleNamespace(method=method, derived_days=derived)


def test_the_service_amount_rules_for_each_method_and_kind():
    svc = importlib.import_module("apps.leave.entitlement_services")
    derived = fake_plan("ANNUAL_UPFRONT", Decimal("12.00"))
    assert svc._amount(derived, "ENTRY", None, "", "") == (Decimal("12.00"), "", "")
    assert svc._amount(derived, "ENTRY", "12", "", "")[0] == Decimal(
        "12.00"
    )  # equal: not an override
    with pytest.raises(ent.EntitlementError) as caught:  # HR cannot override a derived value
        svc._amount(derived, "ENTRY", "20", "", "")
    assert caught.value.code == "entitlement_derived" and caught.value.field == "days"
    with pytest.raises(ent.EntitlementError):  # a correction always needs a reason and evidence
        svc._amount(derived, "CORRECTION", None, "", "")
    assert svc._amount(derived, "CORRECTION", None, "r", "e") == (Decimal("12.00"), "r", "e")
    manual = fake_plan("MANUAL_VERIFIED")
    with pytest.raises(ent.EntitlementError):  # a manual entitlement needs words and a number
        svc._amount(manual, "ENTRY", "9", "", "")
    with pytest.raises(ent.EntitlementError) as caught:
        svc._amount(manual, "ENTRY", None, "r", "e")
    assert caught.value.field == "days"
    assert svc._amount(manual, "ENTRY", "9", "r", "e") == (Decimal("9.00"), "r", "e")
    assert svc._amount(derived, "REVOCATION", None, "r", "e")[0] == Decimal("0.00")
    assert svc._amount(manual, "REVOCATION", "99", "r", "e")[0] == Decimal("0.00")


def test_the_key_is_the_same_for_every_operation_on_one_entitlement():
    svc = importlib.import_module("apps.leave.entitlement_services")
    assert svc._key(7, 1, date(2027, 4, 1)) == "leave_ent:7:1:2027-04-01"


def test_the_advisory_lock_helper_is_shared_with_phase_one(monkeypatch):
    svc = importlib.import_module("apps.leave.entitlement_services")
    from apps.leave import services

    assert svc.base is services  # Phase 2 takes the Phase 1 lock helper, never a copy of it

    # off PostgreSQL the helper is a no-op that never opens a cursor, whichever database runs the
    # suite (the real lock on PostgreSQL is test_entitlements_db's advisory-lock test)
    def no_cursor():
        raise AssertionError("the advisory-lock helper opened a cursor off PostgreSQL")

    for vendor in ("sqlite", "mysql", "oracle"):
        monkeypatch.setattr(
            services, "connection", SimpleNamespace(vendor=vendor, cursor=no_cursor)
        )
        assert services._advisory_lock("x") is None


# --- the migration, the model and the permissions ---


def migration():
    return importlib.import_module("apps.leave.migrations.0005_employee_entitlements")


def test_the_migration_depends_on_phase_one_and_only_adds_the_new_objects():
    m = migration()
    assert ("leave", "0004_lwp_carry_forward_guard") in m.Migration.dependencies
    names = [type(op).__name__ for op in m.Migration.operations]
    assert names == ["CreateModel", "RunSQL", "RunPython"]
    assert m.Migration.operations[0].name == "LeaveEntitlement"
    # only objects are created: no statement alters, updates, inserts into or deletes from a table
    assert all(s.lstrip().startswith("CREATE ") for s in m.FORWARD_STATEMENTS)
    assert all(s.lstrip().startswith("DROP ") for s in m.REVERSE_STATEMENTS)
    assert "performance_" not in "\n".join(m.FORWARD_STATEMENTS)  # nothing of KRA or ApprovedLeave


def test_the_guard_function_carries_every_rule():
    sql = "\n".join(
        importlib.import_module(
            "apps.leave.migrations.0005_employee_entitlements"
        ).FORWARD_STATEMENTS
    )
    for text in (
        "leave without pay never generates a paid entitlement",
        "nobody enters their own leave entitlement",
        "annual and monthly entitlements are the values of the leave policy",
        "a leave entitlement keeps the policy version in force on its effective date",
        "p.params_digest = NEW.policy_digest",
        "different user than the one who prepared or edited it",
        "and never by the employee concerned",
        "a verified or rejected leave entitlement never changes",
        "only a DRAFT leave entitlement can be deleted",
        "a correction or revocation supersedes a VERIFIED entitlement of the same employee",
        "leave_no_truncate()",
        "lt.generates_balance",
    ):
        assert text in sql, text


def test_the_reverse_is_refused_while_entitlements_exist_and_runs_last_forward():
    m = migration()
    assert m.Migration.operations[-1].reverse_code is m.refuse_reverse_while_entitlements_exist
    source = Path(m.__file__).read_text()
    assert "Restore the backup instead" in source


def test_the_model_constraints_are_the_ones_the_database_needs():
    from django.apps import apps as django_apps
    from django.db.models import CheckConstraint, UniqueConstraint

    model = django_apps.get_model("leave", "LeaveEntitlement")
    names = {c.name for c in model._meta.constraints}
    assert names == {
        "leave_ent_year_valid",
        "leave_ent_effective_chk",
        "leave_ent_chain_chk",
        "leave_ent_days_chk",
        "leave_ent_evidence_chk",
        "leave_ent_digests_chk",
        "leave_ent_decision_chk",
        "leave_ent_one_draft",
        "leave_ent_one_verified_entry",
        "leave_ent_successor_once",
    }
    assert sum(isinstance(c, CheckConstraint) for c in model._meta.constraints) == 7
    assert sum(isinstance(c, UniqueConstraint) for c in model._meta.constraints) == 3
    assert model._meta.db_table == "leave_entitlement"


def test_the_permissions_are_registered_by_the_model_and_kept_apart_from_configuration():
    from django.apps import apps as django_apps

    model = django_apps.get_model("leave", "LeaveEntitlement")
    registered = {f"leave.{code}" for code, _ in model._meta.permissions}
    assert registered == set(perms.ENTITLEMENT)
    assert not set(perms.ENTITLEMENT) & set(perms.ALL)  # not configuration permissions
    assert not set(perms.ENTITLEMENT) & set(perms.READERS)  # and they do not open the config API
    assert set(perms.ENTITLEMENT_READERS) == set(perms.ENTITLEMENT)


def test_the_migrations_and_code_grant_these_permissions_to_no_role():
    for path in list((APP / "migrations").glob("*.py")) + [
        APP / "entitlement_services.py",
        APP / "perms.py",
    ]:
        text = path.read_text()
        assert (
            "Group" not in text
            and "user_permissions" not in text
            and "group_permissions" not in text
        ), path


class FakeUser:
    is_authenticated = True

    def __init__(self, *held):
        self.held = set(held)

    def has_perm(self, code):
        return code in self.held


def view_permission(method, write_perm, user):
    from apps.leave.api.entitlement_views import EntitlementPermission

    request = SimpleNamespace(method=method, user=user)
    return EntitlementPermission().has_permission(request, SimpleNamespace(write_perm=write_perm))


def test_reads_need_any_entitlement_permission_and_writes_need_their_own():
    reader = FakeUser(perms.VIEW_ENTITLEMENTS)
    hr = FakeUser(perms.ENTER_ENTITLEMENT)
    admin = FakeUser(perms.VERIFY_ENTITLEMENT)
    config_only = FakeUser(
        perms.VIEW_CONFIGURATION, perms.ACTIVATE_POLICY, perms.CORRECT_WORKING_DAYS
    )
    for user in (reader, hr, admin):
        assert view_permission("GET", perms.ENTER_ENTITLEMENT, user)
    assert not view_permission("GET", perms.ENTER_ENTITLEMENT, config_only)
    assert not view_permission("GET", perms.ENTER_ENTITLEMENT, FakeUser())
    assert view_permission("POST", perms.ENTER_ENTITLEMENT, hr)
    assert not view_permission("POST", perms.ENTER_ENTITLEMENT, admin)
    assert view_permission("POST", perms.VERIFY_ENTITLEMENT, admin)
    assert not view_permission("POST", perms.VERIFY_ENTITLEMENT, hr)
    assert not view_permission("POST", perms.ENTER_ENTITLEMENT, reader)  # view alone cannot write
    anonymous = SimpleNamespace(is_authenticated=False, has_perm=lambda code: True)
    assert not view_permission("GET", perms.ENTER_ENTITLEMENT, anonymous)


def test_the_verify_and_reject_views_need_the_verify_permission_and_the_rest_the_enter_permission():
    views = importlib.import_module("apps.leave.api.entitlement_views")
    assert views.EntitlementVerifyView.write_perm == perms.VERIFY_ENTITLEMENT
    assert views.EntitlementRejectView.write_perm == perms.VERIFY_ENTITLEMENT
    for name in (
        "EntitlementListView",
        "EntitlementDetailView",
        "EntitlementCorrectView",
        "EntitlementRevokeView",
    ):
        assert getattr(views, name).write_perm == perms.ENTER_ENTITLEMENT, name
    assert views.MyEntitlementView.permission_classes[0].__name__ == "IsAuthenticated"


def test_the_urls_are_registered_with_the_literal_paths_before_the_numbered_ones():
    from django.urls import reverse

    for name, kwargs in (
        ("leave-entitlements", {}),
        ("leave-entitlement-preview", {}),
        ("leave-entitlement-employees", {}),
        ("leave-entitlement-mine", {}),
        ("leave-entitlement", {"pk": 1}),
        ("leave-entitlement-verify", {"pk": 1}),
        ("leave-entitlement-reject", {"pk": 1}),
        ("leave-entitlement-correct", {"pk": 1}),
        ("leave-entitlement-revoke", {"pk": 1}),
        ("leave-entitlement-history", {"pk": 1}),
    ):
        assert reverse(name, kwargs=kwargs).startswith("/api/v1/leave/entitlements/"), name


def test_the_frontend_lists_exactly_the_entitlement_permissions_and_no_other_leave_permission():
    root = REPO / "frontend" / "src"
    nav = (root / "app" / "navigation.ts").read_text()
    types = (root / "api" / "types.ts").read_text()
    listed = nav.split("ENTITLEMENT_PERMS = [")[1].split("]")[0]
    names = [
        w.strip().removeprefix("PERM.") for w in listed.replace("\n", " ").split(",") if w.strip()
    ]
    codes = set()
    for name in names:
        line = next(line for line in types.splitlines() if line.strip().startswith(f"{name}:"))
        codes.add(line.split('"')[1])
    assert codes == set(perms.ENTITLEMENT)
    assert "/leave/my-entitlement" not in nav  # not a menu item: it is linked from My profile
    profile = (root / "features" / "auth" / "ProfilePage.tsx").read_text()
    assert "/leave/my-entitlement" in profile  # the employee's own summary needs no permission
    routes = (root / "app" / "routes.tsx").read_text()
    assert "leave/my-entitlement" in routes and "ENTITLEMENT_PERMS" in routes
