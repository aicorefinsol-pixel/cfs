"""Leave Phase 3 (the append-only balance ledger) rules that need no database: the accounting of the
six entry types, half-day amounts, the parent/child limits, idempotency and digests, the leave-date
bucket, the dry-run reconciliation, and the shape of the services, migration, permissions, API and
navigation. All numbers are TEST values, not company policy."""

import ast
import importlib
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.leave import ledger as lg
from apps.leave import perms

APP = Path(__file__).resolve().parents[1]
REPO = APP.parents[2]
D = Decimal


def entry(entry_type, days):
    return SimpleNamespace(entry_type=entry_type, days=D(str(days)))


def bal(*entries):
    return lg.balance_of([entry(t, d) for t, d in entries])


# --- amounts: positive, whole or half days only ---


@pytest.mark.parametrize("raw", ["0.5", "1", 1.5, "12", "0.50", "7.00", "9999.5"])
def test_whole_and_half_days_are_accepted(raw):
    assert lg.is_half_day(raw) and lg.clean_days(raw) == D(str(raw)).quantize(D("0.01"))


@pytest.mark.parametrize(
    "raw", ["0", "-1", "0.25", "0.75", "1.1", "2.33", "0.125", "abc", "", "10000"]
)
def test_anything_but_a_positive_half_day_step_is_refused(raw):
    with pytest.raises(lg.LedgerError) as caught:
        lg.clean_days(raw)
    assert caught.value.field == "days"
    if raw in ("0.25", "0.75", "1.1", "2.33"):  # no hourly or quarter-day leave
        assert caught.value.code == "leave_ledger_half_day"


# --- the accounting of the six entry types ---


def test_a_credit_adds_to_credited_and_available():
    b = bal((lg.CREDIT, 12))
    assert (b.credited, b.reserved, b.consumed, b.expired, b.available) == (D(12), 0, 0, 0, D(12))


def test_a_reservation_reduces_available_without_being_consumed():
    b = bal((lg.CREDIT, 12), (lg.RESERVE, 5))
    assert (b.reserved, b.consumed, b.available) == (D(5), D(0), D(7))


def test_consuming_moves_days_from_reserved_to_consumed_and_never_counts_them_twice():
    before = bal((lg.CREDIT, 12), (lg.RESERVE, 5))
    after = lg.apply_entry(before, lg.CONSUME, 3)
    assert (after.reserved, after.consumed, after.available) == (D(2), D(3), D(7))
    assert after.available == before.available  # the same days were already reserved: no change
    assert after.reserved + after.consumed == before.reserved  # moved, not added


def test_releasing_an_unconsumed_reservation_restores_the_balance():
    b = bal((lg.CREDIT, 12), (lg.RESERVE, 4), (lg.RELEASE, 4))
    assert (b.reserved, b.consumed, b.available) == (D(0), D(0), D(12))


def test_a_partly_taken_leave_consumes_some_and_releases_the_rest():
    b = bal((lg.CREDIT, 12), (lg.RESERVE, 5), (lg.CONSUME, 3), (lg.RELEASE, 2))
    assert (b.credited, b.reserved, b.consumed, b.available) == (D(12), D(0), D(3), D(9))


def test_a_consumed_leave_correction_restores_balance():
    b = bal((lg.CREDIT, 12), (lg.RESERVE, 5), (lg.CONSUME, 5), (lg.CONSUME_REVERSAL, 1))
    assert (b.consumed, b.available) == (D(4), D(8))


def test_reversing_a_credit_reduces_credited():
    b = bal((lg.CREDIT, 12), (lg.CREDIT_REVERSAL, 12))
    assert (b.credited, b.available) == (D(0), D(0))


def test_an_entitlement_correction_replaces_the_credit_in_two_entries():
    b = bal((lg.CREDIT, 12), (lg.CREDIT, 14), (lg.CREDIT_REVERSAL, 12))  # new credit, then reversal
    assert b.credited == D(14)


def test_the_available_balance_identity_holds_for_every_sequence_of_valid_postings():
    steps = [
        (lg.CREDIT, 20),
        (lg.RESERVE, 6),
        (lg.RESERVE, 3.5),
        (lg.CONSUME, 4),
        (lg.RELEASE, 2),
        (lg.CONSUME, 3.5),
        (lg.CONSUME_REVERSAL, 1.5),
        (lg.CREDIT, 2),
        (lg.CREDIT_REVERSAL, 2),
    ]
    running = lg.Balance()
    for entry_type, days in steps:
        running = lg.after(running, entry_type, days)
        assert running.available == running.credited - running.reserved - running.consumed
        assert running.reserved >= 0 and running.consumed >= 0 and running.available >= 0
    assert running.reserved + running.consumed + running.available == running.credited


def test_expired_is_zero_in_phase_three_and_expiry_or_carry_forward_cannot_be_posted():
    assert bal((lg.CREDIT, 5)).expired == 0
    for later in ("EXPIRE", "EXPIRE_REVERSAL", "CARRY_OUT", "CARRY_IN"):
        with pytest.raises(lg.LedgerError):
            lg.apply_entry(lg.Balance(), later, 1)
    assert set(lg.ENTRY_TYPES) == {
        "CREDIT",
        "CREDIT_REVERSAL",
        "RESERVE",
        "RELEASE",
        "CONSUME",
        "CONSUME_REVERSAL",
    }


# --- no negative balance, no borrowing ---


def test_a_reservation_cannot_exceed_the_available_days():
    with pytest.raises(lg.LedgerError) as caught:
        lg.after(bal((lg.CREDIT, 5)), lg.RESERVE, 5.5)
    assert caught.value.code == "leave_ledger_insufficient_balance"
    assert lg.after(bal((lg.CREDIT, 5)), lg.RESERVE, 5).available == 0


def test_a_credit_reversal_below_what_is_reserved_or_consumed_is_refused():
    with pytest.raises(lg.LedgerError) as caught:
        lg.after(bal((lg.CREDIT, 12), (lg.RESERVE, 5), (lg.CONSUME, 3)), lg.CREDIT_REVERSAL, 12)
    assert caught.value.code == "leave_ledger_insufficient_balance"
    lg.after(bal((lg.CREDIT, 12), (lg.CREDIT, 8)), lg.CREDIT_REVERSAL, 12)  # new credit first: fine


def test_nothing_negative_is_ever_allowed():
    for broken in (
        lg.Balance(reserved=D(-1)),
        lg.Balance(consumed=D(-1)),
        lg.Balance(credited=D(1), reserved=D(2)),
    ):
        with pytest.raises(lg.LedgerError):
            lg.check_balance(broken)


# --- parent / child limits ---


def test_release_and_consume_together_never_exceed_the_reservation():
    lg.check_child(lg.CONSUME, 3, 5, 2)  # 3 + 2 = 5
    with pytest.raises(lg.LedgerError) as caught:
        lg.check_child(lg.CONSUME, 3.5, 5, 2)
    assert caught.value.code == "leave_ledger_limit_exceeded"
    with pytest.raises(lg.LedgerError):
        lg.check_child(lg.RELEASE, 0.5, 5, 5)


def test_a_consumption_reversal_never_exceeds_the_consumption():
    lg.check_child(lg.CONSUME_REVERSAL, 1, 3, 2)
    with pytest.raises(lg.LedgerError):
        lg.check_child(lg.CONSUME_REVERSAL, 1.5, 3, 2)


def test_a_credit_is_reversed_in_full_and_only_once():
    lg.check_child(lg.CREDIT_REVERSAL, 12, 12, 0)
    with pytest.raises(lg.LedgerError) as caught:
        lg.check_child(lg.CREDIT_REVERSAL, 12, 12, 12)
    assert caught.value.code == "leave_ledger_reversed"
    with pytest.raises(lg.LedgerError):
        lg.check_child(lg.CREDIT_REVERSAL, 6, 12, 0)  # not a part-reversal


def test_each_type_names_its_parent_and_its_source():
    assert lg.PARENT_TYPE == {
        "CREDIT_REVERSAL": "CREDIT",
        "RELEASE": "RESERVE",
        "CONSUME": "RESERVE",
        "CONSUME_REVERSAL": "CONSUME",
    }
    assert set(lg.NO_PARENT) == {"CREDIT", "RESERVE"}
    assert lg.SOURCE_OF["CREDIT"] == lg.SOURCE_OF["CREDIT_REVERSAL"] == "ENTITLEMENT"
    assert lg.SOURCE_OF["CONSUME_REVERSAL"] == "ADMIN_CORRECTION"
    assert set(lg.SOURCE_OF) == set(lg.ENTRY_TYPES)


# --- idempotency and the digest ---


def test_idempotency_keys_are_readable_and_stable():
    assert lg.idempotency_key("ENTITLEMENT", 12, "credit") == "entitlement:12:credit"
    assert lg.idempotency_key("ENTITLEMENT", 13, "reverse", 5) == "entitlement:13:reverse:5"
    assert lg.idempotency_key("LEAVE_REQUEST", 7, "reserve", "2027-04-01") == (
        "leave_request:7:reserve:2027-04-01"
    )


def facts(**over):
    base = dict(
        employee_id=7,
        leave_type_code="CL",
        year_start=date(2027, 4, 1),
        year_end=date(2028, 3, 31),
        entry_type="CREDIT",
        days=D("12"),
        effective_date=date(2027, 4, 1),
        entitlement_id=5,
        reference_entry_id=None,
        source_type="ENTITLEMENT",
        source_id=5,
        policy_version_id=3,
        policy_digest="a" * 64,
        reason="",
        evidence="",
    )
    base.update(over)
    return lg.facts_payload(**base)


def test_the_digest_is_individual_stable_and_changes_with_every_fact():
    digest = lg.entry_digest(facts())
    assert digest == lg.entry_digest(facts()) and len(digest) == 64
    for change in (
        {"employee_id": 8},
        {"leave_type_code": "SL"},
        {"days": D("13")},
        {"entry_type": "RESERVE"},
        {"effective_date": date(2027, 5, 1)},
        {"entitlement_id": 6},
        {"reference_entry_id": 1},
        {"source_id": 6},
        {"policy_version_id": 4},
        {"policy_digest": "b" * 64},
        {"reason": "r"},
        {"evidence": "e"},
        {"year_start": date(2028, 4, 1), "year_end": date(2029, 3, 31)},
    ):
        assert lg.entry_digest(facts(**change)) != digest, change
    assert lg.entry_digest(facts(days=D("12.0"))) == digest  # 12 == 12.00


def test_the_digest_does_not_cover_who_posted_or_when_so_a_replay_is_recognised():
    payload = facts()
    assert not {"created_by", "created_at", "verified_by", "actor"} & set(payload)
    assert "previous" not in payload and "prev_digest" not in payload  # no hash chain (D11)


# --- the bucket follows the actual leave date ---


def year_config():
    return SimpleNamespace(year_start_month=4, year_start_day=1)


def test_the_leave_date_not_the_approval_date_selects_the_bucket():
    config = year_config()
    assert lg.bucket_for_leave_date(config, date(2028, 3, 31)) == (
        date(2027, 4, 1),
        date(2028, 3, 31),
    )
    assert lg.bucket_for_leave_date(config, date(2028, 4, 1)) == (
        date(2028, 4, 1),
        date(2029, 3, 31),
    )


def test_leave_across_a_year_end_is_split_per_date():
    config = year_config()
    days = [date(2028, 3, 30), date(2028, 3, 31), date(2028, 4, 1), date(2028, 4, 2)]
    buckets = [lg.bucket_for_leave_date(config, d)[0] for d in days]
    assert buckets == [date(2027, 4, 1), date(2027, 4, 1), date(2028, 4, 1), date(2028, 4, 1)]


def test_an_unconfigured_leave_year_is_refused():
    with pytest.raises(lg.LedgerError):
        lg.bucket_for_leave_date(None, date(2027, 4, 1))
    with pytest.raises(lg.LedgerError):
        lg.bucket_for_leave_date(
            SimpleNamespace(year_start_month=None, year_start_day=None), date(2027, 4, 1)
        )


# --- the dry-run reconciliation ---


def fact(id, **over):
    base = dict(
        id=id,
        kind="ENTRY",
        method="ANNUAL_UPFRONT",
        days=D("12"),
        superseded=False,
        credit_id=None,
        credit_days=None,
        credit_reversed=False,
    )
    base.update(over)
    return lg.EntitlementFact(**base)


def test_a_current_annual_or_manual_entitlement_without_a_credit_would_be_posted():
    report = lg.reconcile([fact(1), fact(2, method="MANUAL_VERIFIED")])
    assert report["missing_credit"] == [1, 2] and not report["anomalies"]


def test_an_entitlement_that_already_has_its_credit_is_not_reported_missing():
    report = lg.reconcile([fact(1, credit_id=9, credit_days=D("12"))])
    assert report["already_credited"] == [1] and report["missing_credit"] == []


def test_monthly_entitlements_are_excluded_until_phase_six_and_never_missing():
    report = lg.reconcile([fact(1, method="MONTHLY_ACCRUAL", days=D("1.5"))])
    assert report["excluded_monthly"] == [1] and report["missing_credit"] == []


def test_superseded_and_revoked_records_need_no_credit_of_their_own():
    report = lg.reconcile(
        [
            fact(1, superseded=True),
            fact(2, kind="REVOCATION", days=D("0")),
            fact(3, superseded=True, credit_id=4, credit_days=D("12"), credit_reversed=True),
        ]
    )
    assert report["superseded"] == [1, 3] and report["revoked"] == [2]
    assert report["missing_credit"] == [] and report["anomalies"] == []


def test_a_superseded_record_whose_credit_was_never_reversed_is_an_anomaly():
    report = lg.reconcile([fact(1, superseded=True, credit_id=4, credit_days=D("12"))])
    assert report["anomalies"] and report["anomalies"][0]["entitlement"] == 1


def test_a_credit_that_differs_from_its_entitlement_is_an_anomaly_not_a_missing_credit():
    report = lg.reconcile([fact(1, credit_id=9, credit_days=D("10"))])
    assert report["missing_credit"] == [] and report["anomalies"]


# --- the migration and the model ---


def migration():
    return importlib.import_module("apps.leave.migrations.0006_leave_ledger")


def test_the_migration_depends_on_phase_two_and_only_creates_objects():
    m = migration()
    assert ("leave", "0005_employee_entitlements") in m.Migration.dependencies
    assert [type(op).__name__ for op in m.Migration.operations] == [
        "CreateModel",
        "RunSQL",
        "RunPython",
    ]
    assert m.Migration.operations[0].name == "LeaveLedgerEntry"
    assert all(s.lstrip().startswith("CREATE ") for s in m.FORWARD_STATEMENTS)
    assert all(s.lstrip().startswith("DROP ") for s in m.REVERSE_STATEMENTS)
    assert "performance_" not in "\n".join(m.FORWARD_STATEMENTS)  # nothing of ApprovedLeave or KRA
    assert m.Migration.operations[-1].reverse_code is m.refuse_reverse_while_entries_exist


def test_the_guard_function_carries_the_accounting_rules():
    sql = "\n".join(migration().FORWARD_STATEMENTS)
    for text in (
        "leave ledger entries are never updated or deleted",
        "leave without pay never has a leave ledger",
        "a credit comes from a verified annual or manual entitlement and states its policy version",
        "only the current verified entitlement is credited",
        "a credit is reversed in full",
        "a credit is reversed at most once",
        "more than the original reservation or consumption still allows",
        "a leave balance never goes below zero",
        "ent.method = 'MONTHLY_ACCRUAL'",
        "leave_no_truncate()",
    ):
        assert text in sql, text


def test_the_trigger_and_the_service_lock_the_same_bucket_text():
    from apps.leave import ledger_services

    sql = "\n".join(migration().FORWARD_STATEMENTS)
    assert "hashtextextended('leave_ledger:' || NEW.employee_id::text" in sql
    assert "to_char(NEW.year_start, 'YYYY-MM-DD')" in sql
    assert ledger_services.bucket_key(7, 1, date(2027, 4, 1)) == "leave_ledger:7:1:2027-04-01"


def test_the_model_has_no_balance_column_and_the_required_columns():
    from django.apps import apps as django_apps

    model = django_apps.get_model("leave", "LeaveLedgerEntry")
    fields = {f.name for f in model._meta.get_fields() if getattr(f, "concrete", False)}
    for banned in (
        "balance",
        "available",
        "credited",
        "reserved",
        "consumed",
        "total",
        "running_balance",
    ):
        assert banned not in fields, banned
    assert {
        "employee",
        "leave_type",
        "leave_year",
        "year_start",
        "year_end",
        "entry_type",
        "days",
        "effective_date",
        "entitlement",
        "reference_entry",
        "source_type",
        "source_id",
        "idempotency_key",
        "policy_version",
        "policy_digest",
        "reason",
        "evidence",
        "created_by",
        "verified_by",
        "created_at",
        "entry_digest",
    } <= fields
    assert "references" not in fields
    assert model._meta.db_table == "leave_ledger_entry"


def test_the_model_constraints_are_the_ones_the_database_needs():
    from django.apps import apps as django_apps
    from django.db.models import CheckConstraint, UniqueConstraint

    model = django_apps.get_model("leave", "LeaveLedgerEntry")
    names = {c.name for c in model._meta.constraints}
    assert names == {
        "leave_led_type_chk",
        "leave_led_days_chk",
        "leave_led_year_chk",
        "leave_led_effective_chk",
        "leave_led_ref_chk",
        "leave_led_credit_chk",
        "leave_led_source_chk",
        "leave_led_correction_chk",
        "leave_led_identity_chk",
        "leave_led_idem_uniq",
        "leave_led_one_credit",
        "leave_led_one_reversal",
    }
    assert sum(isinstance(c, CheckConstraint) for c in model._meta.constraints) == 9
    assert sum(isinstance(c, UniqueConstraint) for c in model._meta.constraints) == 3
    from apps.leave.models import LedgerEntryType

    assert set(LedgerEntryType.values) == set(lg.ENTRY_TYPES)


def test_the_permissions_are_registered_and_granted_to_nobody():
    from django.apps import apps as django_apps

    model = django_apps.get_model("leave", "LeaveLedgerEntry")
    assert (
        {f"leave.{code}" for code, _ in model._meta.permissions}
        == set(perms.LEDGER)
        == {"leave.view_leave_balance", "leave.correct_consumed_leave"}
    )
    others = set(perms.ALL) | set(perms.ENTITLEMENT)
    assert not set(perms.LEDGER) & others and not set(perms.LEDGER) & set(perms.READERS)
    for path in list((APP / "migrations").glob("*.py")) + [
        APP / "ledger_services.py",
        APP / "perms.py",
    ]:
        text = path.read_text()
        assert "user_permissions" not in text and "group_permissions" not in text, path
        assert "Group" not in text.replace("GROUP BY", ""), path


# --- the services: their shape, checked without a database ---


def source(module, name):
    text = (APP / module).read_text()
    func = {n.name: n for n in ast.walk(ast.parse(text)) if isinstance(n, ast.FunctionDef)}[name]
    return func, ast.get_source_segment(text, func)


def test_a_posting_locks_the_bucket_before_it_creates_and_translates_only_its_own_key():
    func, body = source("ledger_services.py", "_post")
    assert body.index("base._advisory_lock(bucket.key)") < body.index(
        "LeaveLedgerEntry.objects.create("
    )
    assert body.index("lg.after(") < body.index("LeaveLedgerEntry.objects.create(")
    tries = [
        n
        for n in ast.walk(func)
        if isinstance(n, ast.Try)
        and any(isinstance(h.type, ast.Name) and h.type.id == "IntegrityError" for h in n.handlers)
    ]
    assert len(tries) == 1
    handler = next(h for h in tries[0].handlers if h.type.id == "IntegrityError")
    text = ast.unparse(handler)
    assert "IDEMPOTENCY_CONSTRAINT" in text and text.rstrip().endswith(
        "raise"
    )  # anything else re-raised
    inside = [
        h
        for w in ast.walk(ast.Module(body=tries[0].body, type_ignores=[]))
        if isinstance(w, ast.With) and "transaction.atomic()" in ast.unparse(w.items[0])
        for h in ast.walk(ast.Module(body=w.body, type_ignores=[]))
        if isinstance(h, ast.ExceptHandler)
        and isinstance(h.type, ast.Name)
        and h.type.id == "IntegrityError"
    ]
    assert inside == []  # handled OUTSIDE the failed transaction


def test_a_replay_is_recognised_before_and_after_the_lock():
    _, body = source("ledger_services.py", "_post")
    assert (
        body.count("_same_or_conflict(") >= 3
    )  # before the lock, under the lock, after a lost race
    _, body = source("ledger_services.py", "_same_or_conflict")
    assert "entry_digest == digest" in body and "LedgerIdempotencyConflict" in body


def test_a_correction_posts_the_new_credit_first_and_the_reversal_second():
    _, body = source("ledger_services.py", "post_for_verified_entitlement")
    assert body.index("lg.CREDIT,") < body.index(
        "lg.CREDIT_REVERSAL"
    )  # never an intermediate negative


def test_the_final_balance_is_checked_before_anything_is_written():
    _, body = source("ledger_services.py", "check_entitlement_posting")
    assert "base._advisory_lock(bucket.key)" in body and "LedgerInsufficientBalance" in body
    assert "LeaveLedgerEntry.objects.create" not in body and ".save(" not in body


def test_the_entitlement_decision_checks_then_saves_then_posts_in_one_transaction():
    _, body = source("entitlement_services.py", "_decide")
    order = [
        body.index(t)
        for t in (
            "base._advisory_lock(_key(",
            "ledger_services.check_entitlement_posting(row)",
            "row.save()",
            "ledger_services.post_for_verified_entitlement(",
        )
    ]
    assert order == sorted(
        order
    )  # entitlement key, then ledger check, then write, then ledger post
    assert "with transaction.atomic():" in body
    assert body.index("with transaction.atomic():") < order[0]


def test_only_a_verified_decision_posts_and_a_rejection_posts_nothing():
    _, body = source("entitlement_services.py", "_decide")
    assert body.count("if new_status == EntitlementStatus.VERIFIED:") == 2
    assert "ledger_services.post_for_verified_entitlement" not in body.split("row.save()")[0]


def test_only_the_phase_four_request_services_call_the_ledger_postings_and_nobody_the_correction():
    """Phase 4 (leave requests) is the one intended caller of reserve, release and consume and
    lives in request_services.py (checked in test_requests_pure.py); the Phase 5 correction
    (reverse_consumption) still has no caller outside its own module and the tests."""
    for module in APP.rglob("*.py"):
        if (
            "tests" in module.parts
            or "migrations" in module.parts
            or module.name == "ledger_services.py"
        ):
            continue
        text = module.read_text()
        names = ["reverse_consumption("]
        if module.name != "request_services.py":
            names += ["reserve(", "release(", "consume("]
        for name in names:
            assert f"ledger_services.{name}" not in text and f"svc.{name}" not in text, (
                module,
                name,
            )


def test_the_consumption_correction_needs_two_different_authorised_users_a_reason_and_evidence():
    _, body = source("ledger_services.py", "reverse_consumption")
    assert body.count("perms.CORRECT_CONSUMED") == 1 and "for user in (actor, verified_by)" in body
    assert "actor.pk == verified_by.pk" in body and "LedgerCorrectionNotIndependent" in body
    assert "reason" in body and "evidence" in body and "SRC_ADMIN_CORRECTION" in body


def test_monthly_and_revoked_entitlements_post_no_credit_in_phase_three():
    _, body = source("ledger_services.py", "_credit_days")
    assert "MONTHLY_ACCRUAL" in body and "REVOCATION" in body and 'Decimal("0.00")' in body


def test_the_dry_run_reconciliation_has_no_write_and_no_apply_mode():
    _, body = source("ledger_services.py", "reconciliation_report")
    for write in (".create(", ".save(", ".delete(", ".update(", "bulk_", "record("):
        assert write not in body, write
    command = (APP / "management" / "commands" / "leave_ledger_reconcile.py").read_text()
    assert "add_arguments" not in command and "--apply" not in command and "DRY RUN" in command
    assert ".create(" not in command and ".save(" not in command and "post_" not in command


def test_the_ledger_has_no_stored_balance_in_the_services():
    text = (APP / "ledger_services.py").read_text()
    assert (
        "balance_cache" not in text and "update_balance" not in text and "set_balance" not in text
    )


# --- the API: read-only, least privilege ---


class FakeUser:
    is_authenticated = True

    def __init__(self, *held):
        self.held = set(held)

    def has_perm(self, code):
        return code in self.held


def allowed(method, user):
    from apps.leave.api.ledger_views import BalancePermission

    return BalancePermission().has_permission(SimpleNamespace(method=method, user=user), None)


def test_only_the_balance_permission_reads_and_nothing_writes():
    assert allowed("GET", FakeUser(perms.VIEW_BALANCE))
    assert not allowed("POST", FakeUser(perms.VIEW_BALANCE, perms.CORRECT_CONSUMED))
    for other in (perms.CORRECT_CONSUMED, *perms.ENTITLEMENT, *perms.ALL):
        assert not allowed("GET", FakeUser(other)), other  # no default access: Boss, HR config, ...
    assert not allowed("GET", FakeUser())
    assert not allowed("GET", SimpleNamespace(is_authenticated=False, has_perm=lambda c: True))


def test_the_ledger_views_have_no_write_methods_and_no_correction_endpoint():
    views = importlib.import_module("apps.leave.api.ledger_views")
    for name in ("BalanceListView", "LedgerListView", "LedgerDetailView", "MyLedgerView"):
        cls = getattr(views, name)
        assert {m for m in ("post", "put", "patch", "delete") if hasattr(cls, m)} == set(), name
    urls = (APP / "api" / "urls.py").read_text()
    assert (
        "correct" not in urls.split("leave/ledger/")[1]
        and "consum" not in urls.lower().split("leave/balances/")[1]
    )


def test_the_ledger_urls_are_registered_with_the_literal_path_before_the_numbered_one():
    from django.urls import reverse

    assert reverse("leave-balances") == "/api/v1/leave/balances/"
    assert reverse("leave-ledger") == "/api/v1/leave/ledger/"
    assert reverse("leave-ledger-mine") == "/api/v1/leave/ledger/mine/"
    assert reverse("leave-ledger-entry", kwargs={"pk": 3}) == "/api/v1/leave/ledger/3/"
    urls = (APP / "api" / "urls.py").read_text()
    assert urls.index("leave/ledger/mine/") < urls.index("leave/ledger/<int:pk>/")


def test_an_employee_sees_only_a_reduced_form_of_their_own_entries():
    from apps.leave.api import ledger_serializers as ls

    mine = set(ls.MyLedgerEntrySerializer().fields)
    full = set(ls.LedgerEntrySerializer().fields)
    hidden = {
        "reason",
        "evidence",
        "created_by",
        "created_by_name",
        "verified_by",
        "verified_by_name",
        "entry_digest",
        "idempotency_key",
        "policy_digest",
        "source_id",
        "entitlement",
        "reference_entry",
        "employee_name",
    }
    assert not mine & hidden
    assert hidden <= full  # HR and Admin do see the complete audit detail


def test_the_employee_view_reads_only_the_callers_own_employee_record():
    text = (APP / "api" / "ledger_views.py").read_text()
    body = text.split("class MyLedgerView")[1]
    assert (
        "Employee.objects.filter(user=request.user)" in body and "my_history(employee.pk)" in body
    )
    assert "IsAuthenticated" in body and "employee_id" not in body.replace("employee.pk", "")


def test_the_employees_summary_carries_the_four_balances_and_keeps_monthly_accrual_unposted():
    from apps.leave.api.entitlement_serializers import MyEntitlementItemSerializer

    fields = set(MyEntitlementItemSerializer().fields)
    assert {"credited", "reserved", "consumed", "available", "accrued_to_date"} <= fields


# --- the frontend agrees with the backend ---


def test_the_frontend_balance_permission_is_the_only_one_that_opens_the_screen():
    root = REPO / "frontend" / "src"
    nav = (root / "app" / "navigation.ts").read_text()
    types = (root / "api" / "types.ts").read_text()
    listed = nav.split("BALANCE_PERMS = [")[1].split("]")[0]
    names = [
        w.strip().removeprefix("PERM.") for w in listed.replace("\n", " ").split(",") if w.strip()
    ]
    codes = set()
    for name in names:
        line = next(line for line in types.splitlines() if line.strip().startswith(f"{name}:"))
        codes.add(line.split('"')[1])
    assert codes == {perms.VIEW_BALANCE}
    routes = (root / "app" / "routes.tsx").read_text()
    assert "leave/balances" in routes and "BALANCE_PERMS" in routes
    assert "correctConsumedLeave" in types  # registered ...
    assert (
        "correctConsumedLeave" not in nav and "correctConsumedLeave" not in routes
    )  # ... but no screen
    page = (root / "features" / "leave" / "BalancesPage.tsx").read_text()
    assert not re.search(r">\s*(Correct|Post|Edit|Reverse)\b", page)  # no action button on the page


def test_the_frontend_has_no_write_call_for_the_ledger():
    api = (REPO / "frontend" / "src" / "features" / "leave" / "ledgerApi.ts").read_text()
    assert "POST" not in api and "PATCH" not in api and "DELETE" not in api and "PUT" not in api
