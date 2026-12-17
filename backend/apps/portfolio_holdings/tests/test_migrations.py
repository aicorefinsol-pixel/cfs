"""The Phase 2A migrations: the reverse guards, what exists and - as important - what does NOT."""

import importlib
import inspect
import re

import pytest
from django.apps import apps as django_apps
from django.conf import settings
from django.db import connection, migrations

from apps.portfolio_holdings.tests.conftest import new_snapshot

pytestmark = pytest.mark.django_db


def names(sql):
    with connection.cursor() as cursor:
        cursor.execute(sql)
        return {row[0] for row in cursor.fetchall()}


def test_the_initial_migration_reverse_is_allowed_only_while_every_table_is_empty(maker):
    migration = importlib.import_module("apps.portfolio_holdings.migrations.0001_initial")
    migration.refuse_reverse_with_data(django_apps, None)  # nothing yet: allowed


@pytest.mark.parametrize("stage", ["pilot", "snapshot"])
def test_the_initial_migration_reverse_refuses_while_any_snapshot_data_exists(request, stage):
    migration = importlib.import_module("apps.portfolio_holdings.migrations.0001_initial")
    pilot = request.getfixturevalue("pilot")  # a pilot row alone is data
    with pytest.raises(RuntimeError, match="cannot be reversed.*PilotClient"):
        migration.refuse_reverse_with_data(django_apps, None)
    if stage == "snapshot":
        from apps.portfolio_holdings.models import PilotClient

        PilotClient.objects.all()  # (kept: the pilot row is what the snapshot below needs)
        new_snapshot(request.getfixturevalue("maker"), pilot)
        with pytest.raises(RuntimeError, match="cannot be reversed"):
            migration.refuse_reverse_with_data(django_apps, None)


def test_the_trigger_migration_reverse_drops_only_triggers_and_functions():
    migration = importlib.import_module(
        "apps.portfolio_holdings.migrations.0002_integrity_triggers"
    )
    reverse = migration.REVERSE
    assert not re.search(r"DROP\s+(TABLE|COLUMN|CONSTRAINT|INDEX)|DELETE|TRUNCATE ", reverse)
    created = set(re.findall(r"CREATE (?:CONSTRAINT )?TRIGGER\s+(\w+)", migration.FORWARD)) | set(
        re.findall(r"CREATE TRIGGER (\w+)", migration.TRUNCATE_FORWARD)
    )
    dropped = set(re.findall(r"DROP TRIGGER (\w+)", reverse))
    assert created == dropped and len(created) == 18
    functions = set(re.findall(r"CREATE FUNCTION\s+(\w+)", migration.FORWARD))
    assert functions == set(re.findall(r"DROP FUNCTION (\w+)", reverse)) and len(functions) == 14


def test_the_snapshot_side_tables_exist_and_nothing_later_does():
    tables = names("SELECT tablename FROM pg_tables WHERE tablename LIKE 'portfolio_holdings_%'")
    assert tables == {
        "portfolio_holdings_pilot_client",
        "portfolio_holdings_import_batch",
        "portfolio_holdings_snapshot",
        "portfolio_holdings_snapshot_line",
        "portfolio_holdings_snapshot_lot",
        "portfolio_holdings_snapshot_mandate",
        "portfolio_holdings_snapshot_evidence",
        "portfolio_holdings_snapshot_event",
        "portfolio_holdings_content_event",
        "portfolio_holdings_mandate_owner",
        "portfolio_holdings_legacy_provenance",
        # Package 2 (0006 / 0007): positions, lots, the opening ledger, the posting record, SIP
        # master
        "portfolio_holdings_position",
        "portfolio_holdings_ledger_entry",
        "portfolio_holdings_posting",
        "portfolio_holdings_sip_mandate",
        "portfolio_holdings_sip_movement",
    }
    # Package 3 / Phase 2C-2E objects must not exist yet
    for later in ("escalation", "workflow", "task", "request", "reconcil", "allocation"):
        assert not any(later in table for table in tables)
    assert {m.__name__ for m in django_apps.get_app_config("portfolio_holdings").get_models()} == {
        "PilotClient",
        "BaselineImportBatch",
        "BaselineSnapshot",
        "SnapshotLine",
        "SnapshotLineLot",
        "SnapshotMandateLine",
        "SnapshotEvidence",
        "SnapshotEvent",
        "SnapshotContentEvent",
        "MandateReferenceOwner",
        "SnapshotLegacyProvenance",
        "HoldingPosition",
        "LedgerEntry",
        "HoldingsPosting",
        "SipMandate",
        "SipMandateMovement",
    }


def test_the_columns_are_the_approved_exact_decimal_types():
    rows = {
        (table, column): (precision, scale)
        for table, column, precision, scale in _rows(
            "SELECT table_name, column_name, numeric_precision, numeric_scale "
            "FROM information_schema.columns WHERE table_name LIKE 'portfolio_holdings_%' "
            "AND data_type = 'numeric'"
        )
    }
    assert rows == {
        ("portfolio_holdings_snapshot_line", "total_units"): (20, 4),
        ("portfolio_holdings_snapshot_line", "reported_value"): (18, 2),
        ("portfolio_holdings_snapshot_lot", "units"): (20, 4),
        ("portfolio_holdings_snapshot_lot", "value"): (18, 2),
        ("portfolio_holdings_snapshot_mandate", "amount"): (18, 2),
        # Package 2: unscaled NUMERIC, so PostgreSQL never rounds a literal; a CHECK on each column
        # (pholdings_*_amount_chk, value = round(value, 2) / units = round(units, 4)) refuses
        # anything finer than the approved precision instead
        ("portfolio_holdings_ledger_entry", "value"): (None, None),
        ("portfolio_holdings_sip_movement", "amount"): (None, None),
    }
    assert not names(
        "SELECT column_name FROM information_schema.columns WHERE table_name LIKE "
        "'portfolio_holdings_%' AND data_type IN ('real', 'double precision')"
    )  # no binary floating point anywhere


def _rows(sql):
    with connection.cursor() as cursor:
        cursor.execute(sql)
        return cursor.fetchall()


def test_no_new_flag_no_notification_kind_and_the_flags_stay_off():
    assert settings.PORTFOLIO_BASELINE_ENABLED is False
    assert settings.PORTFOLIO_CHANGES_ENABLED is False
    flags = {
        name
        for name in dir(settings)
        if name.startswith("PORTFOLIO_") and name.endswith("_ENABLED")
    }
    # Package 4 added the quarterly completion tracker gate (default OFF)
    assert settings.PORTFOLIO_REVIEW_TRACKER_ENABLED is False
    assert flags == {
        "PORTFOLIO_BASELINE_ENABLED",
        "PORTFOLIO_CHANGES_ENABLED",
        "PORTFOLIO_REVIEW_TRACKER_ENABLED",
    }
    from apps.notifications.models import NotificationKind

    assert not [k for k in NotificationKind.values if "BASELINE" in k or k.startswith("PF_")]


def test_the_app_never_touches_the_official_portfolio_metric_tables_or_leave_kra_redemption():
    from apps.portfolio_holdings import (
        access,
        context,
        fields,
        models,
        perms,
        validation,
    )

    forbidden = (
        "PortfolioValue",
        "PortfolioChange",
        "clients_portfolio_value",
        "apps.leave",
        "apps.performance",
        "apps.redemptions",
    )
    for module in (access, context, fields, models, perms, validation):
        source = inspect.getsource(module)
        assert not [word for word in forbidden if word in source], (module.__name__, forbidden)
    # and no table of the app references one of those tables
    refs = names(
        "SELECT confrelid::regclass::text FROM pg_constraint WHERE contype = 'f' AND "
        "conrelid::regclass::text LIKE 'portfolio_holdings_%'"
    )
    assert not [
        t
        for t in refs
        if t.startswith(("clients_portfolio", "leave_", "performance_", "redemptions_"))
    ]


# --- the Phase 2A graph: 0001 -> 0002 -> 0003 -> 0004 -> 0005, and what each one does
# ----------------


def _module(name):
    return importlib.import_module(f"apps.portfolio_holdings.migrations.{name}")


def test_the_migration_graph_is_one_linear_chain():
    from django.db.migrations.loader import MigrationLoader

    loader = MigrationLoader(None, load=False)
    loader.load_disk()
    chain = [
        "0001_initial",
        "0002_integrity_triggers",
        "0003_baseline_without_pilot_requirement",
        "0004_snapshot_digest_versioning",
        "0005_authorship_independence_mandate_ownership",
        "0006_positions_ledger",
        "0007_sip_mandate_master",
        "0008_verified_zero_and_atomic_posting",
        "0009_execution_ledger_entries",
        "0010_loan_sanctioned_value_kind",
    ]
    assert sorted(k[1] for k in loader.disk_migrations if k[0] == "portfolio_holdings") == chain
    for earlier, later in zip(chain, chain[1:], strict=False):
        deps = loader.disk_migrations[("portfolio_holdings", later)].dependencies
        assert ("portfolio_holdings", earlier) in deps


def test_the_reverse_of_0002_refuses_while_any_holdings_data_exists_and_runs_first(maker, pilot):
    """D-07 Option A: the FORWARD operation of 0002 is unchanged; only the reverse got a data-based
    refusal, as the last operation (so it runs first on a reversal)."""
    migration = _module("0002_integrity_triggers")
    assert migration.Migration.operations[-1].reverse_code is migration.refuse_reverse_with_data
    assert len(migration.Migration.operations) == 2
    with pytest.raises(RuntimeError, match="cannot be reversed"):
        migration.refuse_reverse_with_data(django_apps, None)  # the pilot row alone is data


def test_the_reverse_of_0002_is_allowed_on_an_empty_database():
    migration = _module("0002_integrity_triggers")
    migration.refuse_reverse_with_data(django_apps, None)  # no rows anywhere: allowed


def test_0003_removes_only_the_pilot_check_from_the_snapshot_guard():
    old = _module("0002_integrity_triggers")
    new = _module("0003_baseline_without_pilot_requirement")
    old_text = new._OLD_FUNCTION.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION")
    assert new.PILOT_BLOCK in old_text
    assert old_text.replace(new.PILOT_BLOCK, "") + "\n" == new.FORWARD
    assert "pilot" not in new.FORWARD.lower()
    assert new.FORWARD.count("CREATE OR REPLACE FUNCTION") == 1
    # nothing destructive, nothing about the pilot table itself
    assert not re.search(r"DROP |TRUNCATE|ALTER TABLE", new.FORWARD)
    assert "portfolio_holdings_pilot_client" in old.FORWARD  # the legacy table is still defined


def test_0003_0004_0005_have_exactly_the_approved_data_based_rollback_safeguards():
    """The owner approved one data-based refusal per migration (test_rollback_safeguards.py tests
    the
    data cases). Structure: the refusal is the LAST operation, a no-op going forward; the only other
    RunPython is the 0005 historical backfill, whose reverse is a no-op."""
    for name in (
        "0003_baseline_without_pilot_requirement",
        "0004_snapshot_digest_versioning",
        "0005_authorship_independence_mandate_ownership",
    ):
        module = _module(name)
        operations = module.Migration.operations
        assert operations[-1].reverse_code is module.refuse_reverse_with_data, name
        assert operations[-1].code is migrations.RunPython.noop, name
        others = [o for o in operations[:-1] if o.__class__.__name__ == "RunPython"]
        for operation in others:
            assert operation.reverse_code is migrations.RunPython.noop, name
    pc = importlib.import_module(
        "apps.portfolio_changes.migrations.0004_product_category_active_guard"
    )
    assert pc.Migration.operations[-1].reverse_code is pc.refuse_reverse_with_data


def test_0004_keeps_the_version_one_function_text_and_adds_the_version_two_one():
    digest = _module("0004_snapshot_digest_versioning")
    old = _module("0002_integrity_triggers")
    assert (
        digest.DIGEST_V1.replace("_digest_v1(", "_digest(").replace(
            "CREATE FUNCTION", "CREATE FUNCTION"
        )
        in old.FORWARD
    )
    assert "portfolio_holdings_snapshot_digest_v2" in digest.DIGEST_V2
    assert "'V2'" in digest.DIGEST_V2 and "LC|" in digest.DIGEST_V2


def test_0005_content_guards_are_the_0002_text_plus_the_authorship_record():
    new = _module("0005_authorship_independence_mandate_ownership")
    for old_text, new_text, kind in (
        (new.LINE_OLD, new.LINE_NEW, "LINE"),
        (new.LOT_OLD, new.LOT_NEW, "LOT"),
    ):
        assert "portfolio_holdings_record_content" not in old_text
        assert new_text.replace(new._record(kind), "") == old_text  # exactly one added statement
    assert "already claimed by another client" in new.MANDATE_OLD
    assert "already claimed by another client" not in new.MANDATE_NEW
    assert "portfolio_holdings_claim_mandates" in new.GUARD_NEW  # ... called at submission
    assert "portfolio_holdings_in_independence_set" in new.GUARD_NEW


# --- the historical backfill of 0005 (pure planning functions; no database)
# --------------------------------


def _backfill_module():
    return _module("0005_authorship_independence_mandate_ownership")


def _entry(snapshot, client, hour, *keys):
    from datetime import UTC, datetime

    return {
        "snapshot_id": snapshot,
        "client_id": client,
        "submitted_at": datetime(2026, 10, 1, hour, tzinfo=UTC),
        "keys": list(keys),
    }


def test_ownership_goes_to_the_client_of_the_earliest_submission():
    plan = _backfill_module().plan_ownership
    owners, conflicts = plan(
        [
            _entry(2, 20, 12, ("AMC", "U-1")),
            _entry(1, 10, 9, ("AMC", "U-1"), ("AMC", "U-2")),
            _entry(3, 10, 15, ("AMC", "U-1")),  # the same client again (a later rebaseline)
        ]
    )
    assert conflicts == [
        {
            "key": ("AMC", "U-1"),
            "holders": [
                (10, 1, owners[("AMC", "U-1")][2]),
                (20, 2, _entry(2, 20, 12)["submitted_at"]),
                (10, 3, _entry(3, 10, 15)["submitted_at"]),
            ],
        }
    ]
    assert owners[("AMC", "U-1")][:2] == (10, 1)  # the earliest holder is reported, never "chosen"
    assert owners[("AMC", "U-2")][:2] == (10, 1)


def test_the_same_reference_for_one_client_only_is_not_a_conflict():
    plan = _backfill_module().plan_ownership
    owners, conflicts = plan([_entry(1, 10, 9, ("AMC", "U-1")), _entry(2, 10, 11, ("AMC", "U-1"))])
    assert conflicts == []
    assert owners[("AMC", "U-1")][:2] == (10, 1)  # first-submission timing is preserved
    assert owners[("AMC", "U-1")][2] == _entry(1, 10, 9)["submitted_at"]


def test_a_conflict_report_names_every_holder_and_says_nothing_was_changed():
    module = _backfill_module()
    _, conflicts = module.plan_ownership(
        [_entry(1, 10, 9, ("AMC", "U-1")), _entry(2, 20, 10, ("AMC", "U-1"))]
    )
    unresolved = [
        {
            "snapshot_id": 7,
            "client_id": 30,
            "status": "DRAFT",
            "keys": [("AMC", "U-9")],
            "reason": (
                "its current content no longer matches the digest recorded at its EARLIEST "
                "submission"
            ),
        }
    ]
    report = module.format_conflict_report(conflicts, unresolved)
    assert "client 10 via snapshot 1" in report and "client 20 via snapshot 2" in report
    assert "UNRESOLVED snapshot 7 (client 30, status DRAFT)" in report and "AMC/U-9" in report
    assert "Nothing was changed" in report and "never chooses an owner" in report
    assert "never defers ownership to a future submission" in report


# --- what the stored history PROVES (classify_snapshot)
# -----------------------------------------------------


def _info(status, submissions, current=("d1",), keys=(("AMC", "U-1"),)):
    from datetime import UTC, datetime

    return {
        "snapshot_id": 1,
        "client_id": 10,
        "status": status,
        "keys": list(keys),
        "current_digests": set(current),
        "submissions": [
            (datetime(2026, 10, 1, hour, tzinfo=UTC), event_id, digest)
            for event_id, (hour, digest) in enumerate(submissions, start=1)
        ],
    }


@pytest.mark.parametrize(
    "status", ["PENDING", "VERIFIED", "REJECTED", "SUPERSEDED", "DRAFT", "WITHDRAWN"]
)
def test_every_status_is_included_when_the_earliest_submission_is_proven_by_its_digest(status):
    """A returned-to-DRAFT or withdrawn snapshot counts exactly like a verified one."""
    verdict, entry = _backfill_module().classify_snapshot(_info(status, [(9, "d1")]))
    assert verdict == "reliable" and entry["client_id"] == 10 and entry["keys"] == [("AMC", "U-1")]


def test_the_earliest_submission_time_is_used_never_the_last():
    verdict, entry = _backfill_module().classify_snapshot(
        _info("PENDING", [(9, "d1"), (15, "d1"), (12, "d1")])
    )
    assert verdict == "reliable" and entry["submitted_at"].hour == 9


def test_content_changed_after_the_earliest_submission_is_unresolved_not_guessed():
    module = _backfill_module()
    # returned, edited and resubmitted: the current content proves only the LAST submission
    verdict, reason = module.classify_snapshot(_info("PENDING", [(9, "old"), (15, "d1")]))
    assert (
        verdict == "unresolved" and "EARLIEST submission" in reason and "2 submission(s)" in reason
    )
    verdict, reason = module.classify_snapshot(_info("DRAFT", [(9, "old")]))
    assert verdict == "unresolved"


def test_a_submitted_state_without_history_or_digest_is_unresolved_and_a_draft_is_never_submitted():
    module = _backfill_module()
    assert module.classify_snapshot(_info("VERIFIED", []))[0] == "unresolved"
    assert module.classify_snapshot(_info("PENDING", [(9, "")]))[0] == "unresolved"
    assert module.classify_snapshot(_info("DRAFT", []))[0] == "never_submitted"
    assert module.classify_snapshot(_info("WITHDRAWN", []))[0] == "never_submitted"


def test_the_backfill_runs_before_the_append_only_triggers_and_never_resolves_a_conflict():
    module = _backfill_module()
    kinds = [o.__class__.__name__ for o in module.Migration.operations]
    assert kinds.index("RunPython") < kinds.index("RunSQL")  # insert first, then the triggers
    source = inspect.getsource(module.backfill_history)
    assert "raise RuntimeError(format_conflict_report" in source
    assert "SET CONSTRAINTS ALL IMMEDIATE" in source  # pending FK checks run before the DDL
    for forbidden in (".update(", "delete(", ".save("):  # read and insert only
        assert forbidden not in source, forbidden


def test_the_one_verified_index_is_replaced_by_a_deferred_trigger_in_the_same_migration():
    module = _backfill_module()
    removals = [
        o for o in module.Migration.operations if o.__class__.__name__ == "RemoveConstraint"
    ]
    assert [o.name for o in removals] == ["pholdings_snapshot_one_verified"]
    assert "CREATE CONSTRAINT TRIGGER portfolio_holdings_one_verified" in module.FORWARD
    assert "DEFERRABLE INITIALLY DEFERRED" in module.FORWARD


def test_return_keeps_the_0002_rule_and_the_rebaseline_order_is_verify_then_supersede():
    module = _backfill_module()
    guard = module.GUARD_NEW
    assert "the maker or submitter cannot return their own snapshot" in guard  # unchanged 0002 text
    assert "cannot return it" not in guard  # no blanket independence-set rule for RETURN
    assert "WHERE p.id = OLD.supersedes_id AND p.status = 'VERIFIED'" in guard
    assert "x.supersedes_id = OLD.id AND x.status = 'VERIFIED'" in guard
    assert "must be marked superseded first" not in guard


def test_the_guard_serializes_verify_and_supersede_by_client():
    guard = _backfill_module().GUARD_NEW
    lock = "hashtextextended('pholdings_client:' || NEW.client_id::text, 0)"
    for transition in (
        "ELSIF OLD.status = 'PENDING' AND NEW.status = 'VERIFIED' THEN",
        "ELSIF OLD.status = 'VERIFIED' AND NEW.status = 'SUPERSEDED' THEN",
    ):
        start = guard.index(transition)
        assert lock in guard[start : start + 260], transition  # taken before it decides anything
