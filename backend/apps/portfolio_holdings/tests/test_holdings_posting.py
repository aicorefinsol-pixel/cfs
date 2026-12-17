"""Package 2: the atomic posting of a verified baseline - product-level positions, the append-only
opening
ledger, SIP mandates and movements, verified zero, rebaseline reversals, the history backfill and
the
database-level integrity rules. Database tests (PostgreSQL)."""

import importlib
from contextlib import contextmanager
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.clients.models import PortfolioChange, PortfolioValue
from apps.portfolio_holdings import selectors, services
from apps.portfolio_holdings.models import (
    HoldingPosition,
    HoldingsPosting,
    LedgerEntry,
    MandateReferenceOwner,
    SipMandate,
    SipMandateMovement,
    SnapshotLegacyProvenance,
    SnapshotLine,
)
from apps.portfolio_holdings.tests.conftest import (
    TODAY,
    YESTERDAY,
    add_evidence,
    add_line,
    add_mandate,
    complete_product_draft,
    move,
    new_snapshot,
    run,
    scalar,
    settle,
    submitted,
    submitted_product,
)

pytestmark = pytest.mark.django_db
M0008 = importlib.import_module(
    "apps.portfolio_holdings.migrations.0008_verified_zero_and_atomic_posting"
)


@contextmanager
def refuses(match=None):
    with pytest.raises(DatabaseError, match=match):
        with transaction.atomic():
            yield
    run("SET CONSTRAINTS ALL DEFERRED")


def verify(snapshot, verifier, reason="Checked against the statement", settle_now=True):
    snapshot.refresh_from_db()
    out = move(snapshot, verifier, "VERIFIED", reason, verified_digest=snapshot.content_digest)
    if (
        settle_now
    ):  # a rebaseline is verified first and the old baseline superseded before the check
        settle()
    return out


def verified_units(maker, verifier, client, product):
    """A LEGACY units baseline (a UNITS line with two lots): it still posts, at product level."""
    snapshot, line, lots = submitted(maker, client, product)
    return verify(snapshot, verifier), line, lots


def verified_product(maker, verifier, client, product, **kw):
    snapshot, line = submitted_product(maker, client, product, **kw)
    return verify(snapshot, verifier), line


def replica(*statements):
    run("SET LOCAL session_replication_role = replica")
    for statement in statements:
        run(
            statement
        )  # a refusal aborts the surrounding savepoint, which also undoes the SET LOCAL
    run("SET LOCAL session_replication_role = origin")


# --- VERIFIED_HOLDINGS: product-level positions, one opening entry per position
# ---------------------


def test_nothing_is_posted_before_verification(maker, pilot, product):
    submitted_product(maker, pilot, product)  # PENDING only
    assert not HoldingsPosting.objects.exists() and not LedgerEntry.objects.exists()
    assert selectors.holdings_for_client(pilot)["state"] == "BASELINE_PENDING"


def test_a_baseline_line_needs_no_units_and_no_lots(maker, pilot, product):
    snapshot, line = complete_product_draft(maker, pilot, product)
    assert (line.holding_basis, line.total_units, line.lots.count()) == ("DISPLAY_VALUE", None, 0)
    move(snapshot, maker, "PENDING", "Submitted")
    settle()  # the completeness check accepts it as it is


def test_verification_posts_the_position_and_one_opening_entry_linked_to_the_snapshot(
    maker, verifier, pilot, product
):
    snapshot, line = verified_product(maker, verifier, pilot, product)
    (position,) = HoldingPosition.objects.all()
    assert (position.client_id, position.product_id, position.identifier_kind) == (
        pilot.pk,
        product.pk,
        "FOLIO",
    )
    assert position.identifier_key == line.identifier_key and position.asset_class == "INVESTMENT"
    (entry,) = LedgerEntry.objects.all()
    assert (entry.entry_type, entry.snapshot_id, entry.position_id) == (
        "OPENING",
        snapshot.pk,
        position.pk,
    )
    assert (entry.value, entry.asset_class, entry.value_kind, entry.provenance) == (
        Decimal("1500.00"),
        "INVESTMENT",
        "CURRENT_VALUE",
        "COMPLETE",
    )
    posting = HoldingsPosting.objects.get()
    assert (posting.snapshot_id, posting.declared_zero, posting.entry_count) == (
        snapshot.pk,
        False,
        1,
    )


def test_a_missing_amount_stays_unavailable_and_is_never_zero(maker, verifier, pilot, product):
    verified_product(maker, verifier, pilot, product, reported=None)
    (entry,) = LedgerEntry.objects.all()
    assert entry.value is None
    payload = selectors.holdings_for_client(pilot)
    assert payload["rows"][0]["value"] is None
    assert (
        payload["totals"]["investments"] == "0.00"
        and payload["totals"]["investments_without_amount"] == 1
    )


def test_a_legacy_units_baseline_posts_at_product_level_without_lots_or_units(
    maker, verifier, pilot, product
):
    snapshot, line, lots = verified_units(maker, verifier, pilot, product)
    (entry,) = LedgerEntry.objects.all()  # ONE entry for the position, not one per lot
    assert entry.value == line.reported_value == Decimal("1500.00")
    assert not [c for c in LedgerEntry._meta.get_fields() if "unit" in c.name or "lot" in c.name]
    assert (
        SnapshotLine.objects.get(pk=line.pk).lots.count() == 2
    )  # the legacy lots stay in the snapshot


def test_the_opening_entry_keeps_the_applicable_evidence_references(
    maker, verifier, pilot, product
):
    verified_product(maker, verifier, pilot, product)
    entry = LedgerEntry.objects.get()
    assert ("LINE", "Statement of 2026-11-01, page 3") in {
        (e["target"], e["reference"]) for e in entry.evidence
    }


def test_each_product_kind_gets_its_own_asset_class_and_value_kind_and_totals_stay_apart(
    maker, verifier, pilot, product, product_b
):
    snapshot = new_snapshot(maker, pilot)
    add_line(
        snapshot,
        product,
        "ACC-1",
        kind="ACCOUNT",
        basis="DISPLAY_VALUE",
        reported=Decimal("500.00"),
    )
    add_line(
        snapshot,
        product_b,
        "POL-1",
        kind="POLICY",
        basis="DISPLAY_VALUE",
        reported=Decimal("2000000.00"),
    )
    add_line(
        snapshot,
        product,
        "LOAN-1",
        kind="LOAN",
        basis="DISPLAY_VALUE",
        reported=Decimal("75000.00"),
    )
    snapshot = move(snapshot, maker, "PENDING", "Submitted")
    settle()
    verify(snapshot, verifier)
    kinds = {
        e.position.identifier_kind: (e.asset_class, e.value_kind)
        for e in LedgerEntry.objects.select_related("position")
    }
    assert kinds == {
        "ACCOUNT": ("INVESTMENT", "CURRENT_VALUE"),
        "POLICY": ("INSURANCE", "INSURANCE_COVER"),
        "LOAN": ("LIABILITY", "LOAN_OUTSTANDING"),
    }
    totals = selectors.holdings_for_client(pilot)["totals"]
    assert (totals["investments"], totals["liabilities"]) == (
        "500.00",
        "75000.00",
    )  # cover in neither


def test_a_second_verification_cannot_post_the_same_baseline_again(maker, verifier, pilot, product):
    snapshot, _ = verified_product(maker, verifier, pilot, product)
    with refuses("already posted"):
        run("SELECT portfolio_holdings_post_baseline(%s)", [snapshot.pk])
    assert HoldingsPosting.objects.count() == 1 and LedgerEntry.objects.count() == 1


def test_a_failure_while_posting_rolls_the_verification_back(maker, verifier, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    mandate = add_mandate(snapshot, product, reference="UMRN-ATOMIC")
    add_evidence(maker, mandate_line=mandate)
    snapshot = move(snapshot, maker, "PENDING", "Submitted")
    settle()
    replica("DELETE FROM portfolio_holdings_mandate_owner")  # the first-submission owner is gone
    with refuses("first-submission owner"):
        move(snapshot, verifier, "VERIFIED", "Checked", verified_digest=snapshot.content_digest)
    snapshot.refresh_from_db()
    assert snapshot.status == "PENDING"  # the verification did not happen without its posting
    assert not HoldingsPosting.objects.exists() and not LedgerEntry.objects.exists()
    assert not SipMandate.objects.exists()


# --- append-only and exact amounts, enforced by the database
# -----------------------------------------------

INSERT_COPY = (
    "INSERT INTO portfolio_holdings_ledger_entry (client_id, position_id, snapshot_id, entry_type, "
    "reverses_id, reversal_reason, asset_class, value_kind, value, provenance, evidence, "
    "created_at) "
)


def test_the_ledger_cannot_be_updated_deleted_or_inserted_directly(maker, verifier, pilot, product):
    verified_product(maker, verifier, pilot, product)
    entry = LedgerEntry.objects.first()
    with refuses("append-only"):
        run("UPDATE portfolio_holdings_ledger_entry SET value = 1 WHERE id = %s", [entry.pk])
    with refuses("append-only"):
        run("DELETE FROM portfolio_holdings_ledger_entry WHERE id = %s", [entry.pk])
    with refuses("written only by the baseline posting"):
        run(
            INSERT_COPY
            + "SELECT client_id, position_id, snapshot_id, 'OPENING', NULL, '', asset_class, "
            "value_kind, value, provenance, '[]'::jsonb, now() FROM "
            "portfolio_holdings_ledger_entry "
            "WHERE id = %s",
            [entry.pk],
        )
    for table in ("position", "posting"):
        with refuses("append-only"):
            run(f"UPDATE portfolio_holdings_{table} SET id = id")


def test_a_duplicate_opening_entry_is_refused_by_the_database(maker, verifier, pilot, product):
    verified_product(maker, verifier, pilot, product)
    entry = LedgerEntry.objects.get()
    with refuses("pholdings_ledger_one_opening_per_position"):
        replica(  # triggers bypassed on purpose: the UNIQUE index is what refuses it
            INSERT_COPY
            + f"SELECT client_id, position_id, snapshot_id, entry_type, NULL, '', asset_class, "
            f"value_kind, value, provenance, evidence, created_at FROM "
            f"portfolio_holdings_ledger_entry "
            f"WHERE id = {entry.pk}"
        )


def test_raw_sql_cannot_slip_a_rounded_amount_into_the_ledger(maker, verifier, pilot, product):
    """The column is plain NUMERIC and a CHECK refuses more decimals than the amount keeps, so
    PostgreSQL never silently rounds a literal (even with the triggers bypassed)."""
    verified_product(maker, verifier, pilot, product)
    entry = LedgerEntry.objects.get()
    with refuses("pholdings_ledger_amount_chk"):
        replica(
            INSERT_COPY
            + f"SELECT client_id, position_id, snapshot_id, 'OPENING', NULL, '', asset_class, "
            f"value_kind, 1.005, provenance, '[]'::jsonb, now() FROM "
            f"portfolio_holdings_ledger_entry "
            f"WHERE id = {entry.pk}"
        )


def test_the_amount_columns_are_unscaled_numeric_so_nothing_is_rounded_on_the_way_in():
    for table, column in (
        ("portfolio_holdings_ledger_entry", "value"),
        ("portfolio_holdings_sip_movement", "amount"),
    ):
        assert scalar(
            "SELECT numeric_scale IS NULL AND numeric_precision IS NULL FROM "
            "information_schema.columns "
            "WHERE table_name = %s AND column_name = %s",
            [table, column],
        ), (table, column)


def test_no_lot_or_unit_structure_exists_in_the_new_tables():
    cols = run(
        "SELECT table_name, column_name FROM information_schema.columns WHERE table_name IN "
        "('portfolio_holdings_ledger_entry', 'portfolio_holdings_position', "
        "'portfolio_holdings_posting')"
    )
    assert not [c for c in cols if "lot" in c[1] or "unit" in c[1]]
    assert not scalar("SELECT to_regclass('portfolio_holdings_holding_lot') IS NOT NULL")


# --- rebaseline: a new baseline replaces the old by APPENDING reversals
# -------------------------------------


def test_a_rebaseline_reverses_the_old_opening_and_opens_the_new_holdings(
    maker, verifier, other_ops, pilot, product, product_b
):
    base, _ = verified_product(maker, verifier, pilot, product)
    successor = new_snapshot(maker, pilot, kind="REBASELINE", supersedes=base, as_of=TODAY)
    add_line(
        successor,
        product_b,
        "ACC-9",
        kind="ACCOUNT",
        basis="DISPLAY_VALUE",
        reported=Decimal("42.00"),
    )
    successor = move(successor, maker, "PENDING", "Submitted")
    settle()
    successor = verify(successor, verifier, settle_now=False)  # verified FIRST ...
    move(base, other_ops, "SUPERSEDED", "Replaced by the rebaseline")  # ... then the old one yields
    settle()
    (reversal,) = LedgerEntry.objects.filter(entry_type="REVERSAL")
    assert reversal.snapshot_id == successor.pk
    original = reversal.reverses  # one reversal per opening entry, amount for amount
    assert (original.entry_type, original.snapshot_id) == ("OPENING", base.pk)
    assert (original.value, original.position_id) == (reversal.value, reversal.position_id)
    assert LedgerEntry.objects.filter(entry_type="OPENING", snapshot=successor).count() == 1
    payload = selectors.holdings_for_client(pilot)
    assert payload["state"] == "VERIFIED_HOLDINGS" and len(payload["rows"]) == 1
    assert payload["rows"][0]["identifier_value"] == "ACC-9"  # only the CURRENT baseline is shown
    assert LedgerEntry.objects.count() == 3  # old opening + its reversal + new opening


def test_a_reversal_must_name_the_opening_entry_it_cancels(maker, verifier, pilot, product):
    verified_product(maker, verifier, pilot, product)
    entry = LedgerEntry.objects.get()
    with refuses("pholdings_ledger_reversal_chk"):
        # a REVERSAL that names nothing (triggers bypassed; the CHECK constraint refuses it)
        replica(
            INSERT_COPY
            + f"SELECT client_id, position_id, snapshot_id, 'REVERSAL', NULL, '', asset_class, "
            f"value_kind, value, provenance, '[]'::jsonb, now() FROM "
            f"portfolio_holdings_ledger_entry "
            f"WHERE id = {entry.pk}"
        )


# --- VERIFIED_ZERO --------------------------------------------------------------------------------


def test_a_blank_snapshot_is_never_zero(maker, pilot):
    snapshot = new_snapshot(maker, pilot)
    with refuses("at least one line or mandate line, or a no-holdings declaration"):
        move(snapshot, maker, "PENDING", "Submitted")
        settle()


def test_a_declared_no_holdings_snapshot_verifies_to_verified_zero_with_no_fabricated_rows(
    baseline_on, maker, verifier, rm_client
):
    snapshot = services.create_draft(
        actor=maker, client_id=rm_client.pk, source_as_of_date=YESTERDAY, reason="Opened"
    )
    evidence = services.declare_no_holdings(
        actor=maker, snapshot_id=snapshot.pk, reference="Custodian confirmation of nil holdings"
    )
    assert (evidence.kind, evidence.snapshot_id) == ("NO_HOLDINGS", snapshot.pk)
    snapshot = services.submit(actor=maker, snapshot_id=snapshot.pk, version=1, reason="Ready")
    settle()
    snapshot = services.verify(
        actor=verifier,
        snapshot_id=snapshot.pk,
        version=snapshot.version,
        seen_digest=snapshot.content_digest,
        reason="Confirmed against the custodian record",
    )
    settle()
    posting = HoldingsPosting.objects.get()
    assert (posting.declared_zero, posting.entry_count) == (True, 0)
    assert not LedgerEntry.objects.exists() and not HoldingPosition.objects.exists()
    payload = selectors.holdings_for_client(rm_client)
    assert payload["state"] == "VERIFIED_ZERO" and payload["rows"] == []
    assert payload["totals"] == {
        "investments": "0.00",
        "liabilities": "0.00",
        "loans_sanctioned": "0.00",
        "investments_without_amount": 0,
        "liabilities_without_amount": 0,
        "loans_sanctioned_without_amount": 0,
    }


def test_a_declaration_and_a_line_exclude_each_other_in_the_database(
    baseline_on, maker, rm_client, product
):
    snapshot = services.create_draft(
        actor=maker, client_id=rm_client.pk, source_as_of_date=YESTERDAY, reason="Opened"
    )
    services.declare_no_holdings(actor=maker, snapshot_id=snapshot.pk, reference="Nil statement")
    with refuses("declares no holdings"):
        add_line(snapshot, product)  # a line next to a declaration
    with refuses("declares no holdings"):
        add_mandate(snapshot, product)  # a mandate line next to a declaration


def test_a_snapshot_with_a_line_cannot_declare_no_holdings(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    add_line(snapshot, product, "F-1")
    with refuses("cannot declare no holdings"):
        add_evidence(maker, snapshot=snapshot, kind="NO_HOLDINGS", reference="Nil statement")


def test_a_declaration_is_snapshot_level_only(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    line = add_line(snapshot, product, "F-1")
    with refuses("pholdings_evidence_target_chk|snapshot itself|cannot declare no holdings"):
        add_evidence(maker, line=line, kind="NO_HOLDINGS", reference="Nil statement")


def test_a_rebaseline_to_zero_reverses_everything_the_client_held(
    baseline_on, maker, verifier, other_ops, rm_client, product
):
    base, _, _ = verified_units(maker, verifier, rm_client, product)
    zero = services.create_draft(
        actor=maker,
        client_id=rm_client.pk,
        source_as_of_date=TODAY,
        reason="Redeemed everything",
        kind="REBASELINE",
        supersedes_id=base.pk,
    )
    services.declare_no_holdings(actor=maker, snapshot_id=zero.pk, reference="Nil statement")
    zero = services.submit(actor=maker, snapshot_id=zero.pk, version=1, reason="Ready")
    settle()
    services.verify(
        actor=other_ops,
        snapshot_id=zero.pk,
        version=zero.version,
        seen_digest=zero.content_digest,
        reason="Confirmed",
    )
    settle()
    assert LedgerEntry.objects.filter(entry_type="REVERSAL").count() == 1
    payload = selectors.holdings_for_client(rm_client)
    assert (payload["state"], payload["rows"]) == ("VERIFIED_ZERO", [])


# --- SIP mandate master and movements
# ------------------------------------------------------------------------


def test_a_verified_baseline_creates_the_sip_master_on_the_ownership_record_and_an_opening_movement(
    maker, verifier, pilot, product
):
    snapshot = new_snapshot(maker, pilot)
    mandate = add_mandate(snapshot, product, reference="UMRN-77")
    add_evidence(maker, mandate_line=mandate)
    snapshot = move(snapshot, maker, "PENDING", "Submitted")
    settle()
    verify(snapshot, verifier)
    (master,) = SipMandate.objects.all()
    owner = MandateReferenceOwner.objects.get()
    assert (
        master.owner_id == owner.pk and master.client_id == pilot.pk
    )  # no second ownership registry
    (movement,) = SipMandateMovement.objects.all()
    assert (movement.movement_type, movement.amount, movement.source_mandate_line_id) == (
        "OPENING",
        Decimal("5000.00"),
        mandate.pk,
    )
    assert not LedgerEntry.objects.exists()  # SIP movements are separate from the holdings ledger
    payload = selectors.holdings_for_client(pilot)
    assert payload["state"] == "VERIFIED_HOLDINGS" and payload["rows"] == []
    assert [m["monthly_amount"] for m in payload["sip_mandates"]] == [Decimal("5000.00")]
    assert payload["totals"] == {
        "investments": "0.00",
        "liabilities": "0.00",
        "loans_sanctioned": "0.00",
        "investments_without_amount": 0,
        "liabilities_without_amount": 0,
        "loans_sanctioned_without_amount": 0,
    }  # a SIP is not a holding


def test_sip_movements_and_the_ledger_share_no_key(maker):
    columns = lambda table: {  # noqa: E731
        r[0]
        for r in run(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s", [table]
        )
    }
    assert not [
        c for c in columns("portfolio_holdings_ledger_entry") if "mandate" in c or "sip" in c
    ]
    assert not [c for c in columns("portfolio_holdings_sip_movement") if "ledger" in c]


def test_sip_rows_are_append_only_and_cannot_be_written_directly(maker, verifier, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    add_evidence(maker, mandate_line=add_mandate(snapshot, product, reference="UMRN-5"))
    snapshot = move(snapshot, maker, "PENDING", "Submitted")
    settle()
    verify(snapshot, verifier)
    movement = SipMandateMovement.objects.get()
    with refuses("append-only"):
        run("UPDATE portfolio_holdings_sip_movement SET amount = 1 WHERE id = %s", [movement.pk])
    with refuses("append-only"):
        run("DELETE FROM portfolio_holdings_sip_mandate WHERE id = %s", [movement.mandate_id])
    with refuses("written only by the baseline posting"):
        run(
            "INSERT INTO portfolio_holdings_sip_movement (mandate_id, movement_type, snapshot_id, "
            "source_mandate_line_id, amount, frequency_code, frequency_label, start_date, "
            "end_date, "
            "source_status, created_at) SELECT mandate_id, 'OPENING', snapshot_id, "
            "source_mandate_line_id, "
            "amount, frequency_code, frequency_label, start_date, end_date, source_status, now() "
            "FROM portfolio_holdings_sip_movement WHERE id = %s",
            [movement.pk],
        )


def test_a_rebaseline_closes_the_old_sip_movement_and_reopens_a_kept_mandate(
    maker, verifier, other_ops, pilot, product
):
    base = new_snapshot(maker, pilot)
    add_evidence(maker, mandate_line=add_mandate(base, product, reference="UMRN-9"))
    base = move(base, maker, "PENDING", "Submitted")
    settle()
    base = verify(base, verifier)
    successor = new_snapshot(maker, pilot, kind="REBASELINE", supersedes=base, as_of=TODAY)
    add_evidence(
        maker,
        mandate_line=add_mandate(successor, product, reference="UMRN-9", amount=Decimal("7000.00")),
    )
    successor = move(successor, maker, "PENDING", "Submitted")
    settle()
    verify(successor, verifier, settle_now=False)
    move(base, other_ops, "SUPERSEDED", "Replaced")
    settle()
    assert SipMandate.objects.count() == 1  # the same permanent mandate identity
    kinds = list(SipMandateMovement.objects.order_by("id").values_list("movement_type", "amount"))
    assert kinds == [
        ("OPENING", Decimal("5000.00")),
        ("CLOSED_BY_REBASELINE", None),
        ("OPENING", Decimal("7000.00")),
    ]
    assert [m["monthly_amount"] for m in selectors.holdings_for_client(pilot)["sip_mandates"]] == [
        Decimal("7000.00")
    ]


# --- history: already-VERIFIED snapshots are posted by the migration, provenance kept incomplete
# ---------------


def test_the_migration_posts_already_verified_snapshots_and_keeps_incomplete_provenance(
    maker, verifier, pilot, product
):
    snapshot, _, _ = verified_units(maker, verifier, pilot, product)
    # become a database that predates posting: forget the postings, mark the authorship incomplete
    replica(
        "DELETE FROM portfolio_holdings_ledger_entry",
        "DELETE FROM portfolio_holdings_position",
        "DELETE FROM portfolio_holdings_posting",
    )
    replica(
        f"INSERT INTO portfolio_holdings_legacy_provenance (snapshot_id, reason, recorded_at) "
        f"VALUES ({snapshot.pk}, 'no recorded author', now())"
    )
    assert not LedgerEntry.objects.exists()
    from django.db import connection

    with connection.cursor() as cursor:  # the migration's own backfill SQL
        cursor.execute(M0008.BACKFILL)
    settle()
    posting = HoldingsPosting.objects.get()
    assert posting.provenance == "INCOMPLETE_HISTORICAL" and posting.entry_count == 1
    assert {e.provenance for e in LedgerEntry.objects.all()} == {"INCOMPLETE_HISTORICAL"}
    payload = selectors.holdings_for_client(pilot)
    assert payload["baseline"]["provenance"] == "INCOMPLETE_HISTORICAL"
    assert {r["provenance"] for r in payload["rows"]} == {"INCOMPLETE_HISTORICAL"}
    assert SnapshotLegacyProvenance.objects.filter(snapshot_id=snapshot.pk).exists()  # still marked


def test_a_pending_legacy_snapshot_still_cannot_be_verified_so_it_never_posts(
    maker, verifier, pilot, product
):
    snapshot, _, _ = submitted(maker, pilot, product)
    replica(
        f"INSERT INTO portfolio_holdings_legacy_provenance (snapshot_id, reason, recorded_at) "
        f"VALUES ({snapshot.pk}, 'no recorded author', now())"
    )
    with refuses("cannot be reconstructed"):
        move(snapshot, verifier, "VERIFIED", "Checked", verified_digest=snapshot.content_digest)
    assert not HoldingsPosting.objects.exists()


# --- the official financial-metric tables are never touched
# --------------------------------------------------


def test_posting_never_reads_or_writes_the_official_metric_tables(maker, verifier, pilot, product):
    before = (PortfolioValue.objects.count(), PortfolioChange.objects.count())
    verified_units(maker, verifier, pilot, product)
    assert (PortfolioValue.objects.count(), PortfolioChange.objects.count()) == before
    import inspect

    source = inspect.getsource(M0008)
    for word in ("clients_portfolio_value", "clients_portfolio_change", "PortfolioValue"):
        assert word not in source


def test_the_check_that_a_verified_baseline_is_posted_is_a_deferred_constraint_trigger():
    deferrable, initially = run(
        "SELECT tgdeferrable, tginitdeferred FROM pg_trigger "
        "WHERE tgname = 'portfolio_holdings_posting_check'"
    )[0]
    assert deferrable and initially
    assert (
        scalar("SELECT count(*) FROM pg_trigger WHERE tgname = 'portfolio_holdings_snapshot_post'")
        == 1
    )
