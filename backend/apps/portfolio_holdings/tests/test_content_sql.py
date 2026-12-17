"""Snapshot content: lines, lots, mandate lines and evidence (migration 0002).

Content changes only while the snapshot is a DRAFT; evidence is append-only; the DEFERRED
completeness constraint on the snapshot decides at COMMIT whether a PENDING or VERIFIED snapshot
is complete. A test transaction never COMMITs, so settle() runs the deferred triggers on demand
(SET CONSTRAINTS ALL IMMEDIATE); one test at the end commits for real."""

from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.portfolio_holdings.models import (
    SnapshotEvidence,
    SnapshotLine,
    SnapshotLineLot,
)
from apps.portfolio_holdings.tests.conftest import (
    TODAY,
    YESTERDAY,
    add_evidence,
    add_line,
    add_lot,
    add_mandate,
    complete_units_draft,
    move,
    new_snapshot,
    run,
    scalar,
    settle,
    submitted,
)

pytestmark = pytest.mark.django_db


@contextmanager
def refuses(match=None):
    with pytest.raises(DatabaseError, match=match):
        with transaction.atomic():
            yield
    run("SET CONSTRAINTS ALL DEFERRED")


def submit_incomplete(maker, snapshot):
    """Submit and run the deferred completeness check (the caller expects it to refuse)."""
    move(snapshot, maker, "PENDING", "Submitted")
    settle()


def digest(snapshot):
    return scalar("SELECT portfolio_holdings_snapshot_digest(%s)", [snapshot.pk])


# --- identity key: the original text is kept, the key is computed by the database ---------------


def test_the_original_identifier_is_preserved_and_the_database_computes_the_key(
    maker, pilot, product
):
    snapshot = new_snapshot(maker, pilot)
    line = SnapshotLine.objects.create(
        snapshot=snapshot,
        product=product,
        identifier_kind="FOLIO",
        identifier_value="  Ab-12 / x \t",
        identifier_key="WRONG-KEY-FROM-THE-CALLER",
        holding_basis="UNITS",
        reported_value=Decimal("1.00"),
        total_units=Decimal("1.0000"),
    )
    line.refresh_from_db()
    assert line.identifier_value == "  Ab-12 / x \t"  # original text, byte for byte
    assert line.identifier_key == "Ab-12 / x"  # outer ASCII whitespace trimmed, case kept
    assert line.identifier_key == scalar(
        "SELECT btrim(identifier_value, E' \\t\\r\\n\\f\\v') FROM portfolio_holdings_snapshot_line "
        "WHERE id = %s",
        [line.pk],
    )


def test_keys_that_differ_only_in_case_or_inner_whitespace_are_different_identities(
    maker, pilot, product
):
    snapshot = new_snapshot(maker, pilot)
    add_line(snapshot, product, "ab-1")
    add_line(snapshot, product, "AB-1")
    add_line(snapshot, product, "ab- 1")
    with refuses("pholdings_line_identity_uniq"):
        add_line(snapshot, product, " ab-1 ")  # trims to the existing key


def test_an_identifier_kind_other_than_the_four_is_refused_including_isin(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    with refuses("pholdings_line_kind_chk"):
        add_line(snapshot, product, "INF209K01YZ1", kind="ISIN")


# --- content is frozen unless the snapshot is a draft --------------------------------------------


def test_content_changes_only_while_the_snapshot_is_a_draft(maker, verifier, pilot, product):
    snapshot, line, (free, locked) = submitted(maker, pilot, product)
    evidence = SnapshotEvidence.objects.filter(lot=free).get()
    for change in (
        lambda: add_line(snapshot, product, "F-NEW"),
        lambda: SnapshotLine.objects.filter(pk=line.pk).update(reported_value=Decimal("1.00")),
        lambda: run("DELETE FROM portfolio_holdings_snapshot_line WHERE id = %s", [line.pk]),
        lambda: add_lot(line, 3, Decimal("1.0000"), Decimal("1.00")),
        lambda: SnapshotLineLot.objects.filter(pk=free.pk).update(units=Decimal("1.0000")),
        lambda: run("DELETE FROM portfolio_holdings_snapshot_lot WHERE id = %s", [free.pk]),
        lambda: add_mandate(snapshot, product),
        lambda: add_evidence(maker, lot=free, kind="OTHER"),
        lambda: add_evidence(maker, snapshot=snapshot),
    ):
        with refuses("only while it is a draft|only while the snapshot is a draft"):
            change()
    with refuses("append-only"):
        SnapshotEvidence.objects.filter(pk=evidence.pk).update(reference="Edited")
    verified = move(
        snapshot, verifier, "VERIFIED", "Checked", verified_digest=snapshot.content_digest
    )
    settle()
    with refuses("only while it is a draft"):
        add_line(verified, product, "F-LATE")
    with refuses("only while it is a draft"):
        SnapshotLineLot.objects.filter(pk=locked.pk).update(units=Decimal("2.0000"))


def test_terminal_snapshots_are_frozen_too(maker, verifier, pilot, product):
    rejected, line, lots = submitted(maker, pilot, product)
    move(rejected, verifier, "REJECTED", "Does not match")
    with refuses("only while it is a draft"):
        SnapshotLine.objects.filter(pk=line.pk).update(reported_value=Decimal("2.00"))


def test_a_returned_snapshot_can_be_edited_again_and_gets_a_new_digest(
    maker, verifier, pilot, product
):
    snapshot, line, (free, locked) = submitted(maker, pilot, product)
    first = snapshot.content_digest
    snapshot = move(snapshot, verifier, "DRAFT", "Correct the lot value")
    SnapshotLineLot.objects.filter(pk=free.pk).update(value=Decimal("500.00"))
    SnapshotLineLot.objects.filter(pk=locked.pk).update(value=Decimal("1000.00"))  # still adds up
    snapshot = move(snapshot, maker, "PENDING", "Resubmitted")
    settle()
    assert snapshot.content_digest != first and snapshot.version == 4


def test_a_lot_belongs_only_to_a_units_line_and_lines_never_move(
    maker, pilot, second_pilot, product
):
    snapshot = new_snapshot(maker, pilot)
    display = add_line(snapshot, product, "ACC-1", kind="ACCOUNT", basis="DISPLAY_VALUE")
    with refuses("only a UNITS line has lots"):
        add_lot(display, 1, Decimal("1.0000"), Decimal("1.00"))
    other = new_snapshot(maker, second_pilot)
    line = add_line(snapshot, product, "F-1")
    with refuses("never moves"):
        SnapshotLine.objects.filter(pk=line.pk).update(snapshot=other)
    lot = add_lot(line, 1, Decimal("1.0000"), Decimal("1.00"))
    other_line = add_line(other, product, "F-1")
    with refuses("never moves"):
        SnapshotLineLot.objects.filter(pk=lot.pk).update(line=other_line)


# --- reconciliation ------------------------------------------------------------------------------


def test_a_complete_units_snapshot_passes_at_submission(maker, pilot, product):
    snapshot, line, lots = complete_units_draft(maker, pilot, product)
    move(snapshot, maker, "PENDING", "Submitted")
    settle()


@pytest.mark.parametrize(
    ("units", "values", "match"),
    [
        (
            (Decimal("10.5000"), Decimal("19.4999")),
            (Decimal("600.00"), Decimal("900.00")),
            "add up",
        ),
        (
            (Decimal("10.5000"), Decimal("19.5000")),
            (Decimal("600.00"), Decimal("900.01")),
            "add up",
        ),
        (
            (Decimal("10.5000"), Decimal("19.5001")),
            (Decimal("600.00"), Decimal("900.00")),
            "add up",
        ),
    ],
)
def test_lot_units_and_values_must_add_up_exactly_to_the_line(
    maker, pilot, product, units, values, match
):
    snapshot = new_snapshot(maker, pilot)
    line = add_line(snapshot, product)  # 30.0000 units, 1500.00
    for no, (u, v) in enumerate(zip(units, values, strict=True), start=1):
        lot = add_lot(line, no, u, v)
        add_evidence(maker, lot=lot)
    with refuses(match):
        submit_incomplete(maker, snapshot)


def test_a_units_line_without_lots_is_refused(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    add_line(snapshot, product)
    with refuses("add up"):
        submit_incomplete(maker, snapshot)


def test_a_display_value_line_has_no_lots_even_if_the_basis_is_changed_afterwards(
    maker, pilot, product
):
    snapshot, line, lots = complete_units_draft(maker, pilot, product)
    SnapshotLine.objects.filter(pk=line.pk).update(holding_basis="DISPLAY_VALUE", total_units=None)
    with refuses("display-value line has no lots"):
        submit_incomplete(maker, snapshot)


def test_display_value_and_loan_lines_need_no_lots_or_evidence(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    add_line(
        snapshot,
        product,
        "ACC-1",
        kind="ACCOUNT",
        basis="DISPLAY_VALUE",
        reported=Decimal("100.00"),
    )
    add_line(
        snapshot, product, "LN-1", kind="LOAN", basis="DISPLAY_VALUE", reported=Decimal("250000.00")
    )
    move(snapshot, maker, "PENDING", "Submitted")
    settle()


def test_an_empty_snapshot_cannot_be_submitted(maker, pilot):
    with refuses("at least one line or mandate line"):
        submit_incomplete(maker, new_snapshot(maker, pilot))


def test_a_lot_cannot_be_acquired_after_the_valuation_date(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot, as_of=YESTERDAY)
    line = add_line(snapshot, product, total_units=Decimal("1.0000"), reported=Decimal("10.00"))
    lot = add_lot(line, 1, Decimal("1.0000"), Decimal("10.00"), acquired=TODAY)
    add_evidence(maker, lot=lot)
    with refuses("acquired after the valuation date"):
        submit_incomplete(maker, snapshot)


# --- lock-in evidence ----------------------------------------------------------------------------


def test_free_and_locked_lots_need_current_evidence_that_references_the_lot(maker, pilot, product):
    for state, until in (("FREE_CONFIRMED", None), ("LOCKED_UNTIL", TODAY + timedelta(days=30))):
        snapshot = new_snapshot(maker, pilot)
        line = add_line(snapshot, product, total_units=Decimal("1.0000"), reported=Decimal("10.00"))
        add_lot(line, 1, Decimal("1.0000"), Decimal("10.00"), state=state, until=until)
        add_evidence(maker, line=line)  # evidence of the LINE does not cover the lot
        add_evidence(maker, snapshot=snapshot)  # nor does evidence of the snapshot
        with refuses("lock-in evidence"):
            submit_incomplete(maker, snapshot)
        snapshot.refresh_from_db()  # the refused submission was rolled back
        move(snapshot, maker, "WITHDRAWN", "Done with this case")


def test_an_unknown_lock_in_needs_no_evidence_and_is_never_free(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    line = add_line(snapshot, product, total_units=Decimal("1.0000"), reported=Decimal("10.00"))
    add_lot(line, 1, Decimal("1.0000"), Decimal("10.00"), state="UNKNOWN")
    move(snapshot, maker, "PENDING", "Submitted")
    settle()  # complete, but an UNKNOWN lot is never switchable (nothing here makes it so)


def test_a_valid_correction_keeps_the_lot_covered(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    line = add_line(snapshot, product, total_units=Decimal("1.0000"), reported=Decimal("10.00"))
    lot = add_lot(line, 1, Decimal("1.0000"), Decimal("10.00"))
    first = add_evidence(maker, lot=lot)
    # the successor has the same target and kind, so the lot stays covered by CURRENT evidence
    add_evidence(maker, lot=lot, supersedes=first, version=2, reference="Corrected page ref")
    move(snapshot, maker, "PENDING", "Submitted")
    settle()


def test_the_completeness_check_ignores_superseded_evidence_even_if_the_guard_is_bypassed(
    maker, pilot, product
):
    snapshot = new_snapshot(maker, pilot)
    line = add_line(snapshot, product, total_units=Decimal("2.0000"), reported=Decimal("20.00"))
    lot_a = add_lot(line, 1, Decimal("1.0000"), Decimal("10.00"))
    lot_b = add_lot(line, 2, Decimal("1.0000"), Decimal("10.00"))
    first = add_evidence(maker, lot=lot_a)
    add_evidence(maker, lot=lot_b)
    run("SET LOCAL session_replication_role = replica")  # bypass the evidence guard on purpose
    SnapshotEvidence.objects.create(
        lot=lot_b,
        kind="STATEMENT",
        reference="Wrongly supersedes lot A's evidence",
        supersedes=first,
        version=2,
        created_by=maker,
    )
    run("SET LOCAL session_replication_role = origin")
    with refuses("lock-in evidence"):  # lot A's only evidence is superseded: not current
        submit_incomplete(maker, snapshot)


def test_the_digest_covers_current_evidence_only_and_changes_with_content(maker, pilot, product):
    snapshot, line, (free, locked) = complete_units_draft(maker, pilot, product)
    before = digest(snapshot)
    old = SnapshotEvidence.objects.get(lot=free)
    add_evidence(maker, lot=free, supersedes=old, version=2, reference="A better reference")
    after = digest(snapshot)
    assert before != after and len(after) == 64
    assert digest(snapshot) == after  # deterministic
    SnapshotLineLot.objects.filter(pk=free.pk).update(value=Decimal("601.00"))
    assert digest(snapshot) != after


def test_content_that_changes_after_submission_is_caught_when_the_snapshot_is_verified(
    maker, verifier, pilot, product
):
    snapshot, line, (free, locked) = submitted(maker, pilot, product)
    run("SET LOCAL session_replication_role = replica")  # the content guards are bypassed
    SnapshotLineLot.objects.filter(pk=free.pk).update(value=Decimal("601.00"))
    run("SET LOCAL session_replication_role = origin")
    with refuses("changed after it was submitted"):
        move(snapshot, verifier, "VERIFIED", "Checked", verified_digest=snapshot.content_digest)


# --- mandate lines -------------------------------------------------------------------------------


def test_the_database_computes_the_provider_and_reference_keys(maker, pilot, product_b):
    snapshot = new_snapshot(maker, pilot)
    mandate = add_mandate(snapshot, product_b, reference="  UMRN-0099x ")
    assert (
        mandate.provider_key == "EXAMPLE ASSET MGMT"
    )  # trimmed, upper-cased, whitespace collapsed
    assert mandate.reference_key == "UMRN-0099x"  # case preserved
    assert mandate.mandate_reference == "  UMRN-0099x "  # the original text is kept


def test_a_complete_mandate_line_passes_and_frequency_is_free_text(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    mandate = add_mandate(
        snapshot, product, frequency_code="whatever the provider sends", frequency_label=""
    )
    add_evidence(maker, mandate_line=mandate, reference="Mandate register extract")
    move(snapshot, maker, "PENDING", "Submitted")
    settle()


@pytest.mark.parametrize(
    "over",
    [
        {"active_as_of_asserted": False},
        {"start_date": TODAY},  # after the (yesterday) source date
        {"end_date": YESTERDAY},  # not after the source date
        {"end_date": YESTERDAY - timedelta(days=3)},
    ],
    ids=["not asserted", "starts after the as-of date", "ends on the as-of date", "ended before"],
)
def test_a_mandate_must_assert_it_was_active_on_the_source_date(maker, pilot, product, over):
    snapshot = new_snapshot(maker, pilot, as_of=YESTERDAY)
    mandate = add_mandate(snapshot, product, **over)
    add_evidence(maker, mandate_line=mandate)
    with refuses("asserts it was active"):
        submit_incomplete(maker, snapshot)


def test_a_mandate_needs_current_evidence_that_references_it(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    add_mandate(snapshot, product)
    add_evidence(maker, snapshot=snapshot)  # snapshot-level evidence does not cover the mandate
    with refuses("asserts it was active"):
        submit_incomplete(maker, snapshot)


def test_a_mandate_may_end_after_the_source_date(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot, as_of=YESTERDAY)
    mandate = add_mandate(snapshot, product, end_date=TODAY + timedelta(days=90))
    add_evidence(maker, mandate_line=mandate)
    move(snapshot, maker, "PENDING", "Submitted")
    settle()


def test_a_mandate_reference_is_unique_per_provider_across_clients_not_per_client(
    maker, verifier, pilot, second_pilot, product, product_b, new_product
):
    same_provider = new_product(
        code="EXAMPLE_FUND_C", name="C", provider="EXAMPLE  AMC"
    )  # the same provider after normalisation
    """Phase 2A revision: opening a DRAFT claims nothing. Ownership is decided at FIRST SUBMISSION
    (see test_mandate_ownership.py); the same reference may sit in drafts of two clients."""
    first = new_snapshot(maker, pilot)
    add_mandate(first, product, reference="UMRN-1")
    other = new_snapshot(maker, second_pilot)
    add_mandate(other, same_provider, reference="UMRN-1")  # no draft-time conflict any more
    add_mandate(other, same_provider, reference="umrn-1")  # the key keeps case: another reference
    add_mandate(other, product_b, reference="UMRN-1")  # another provider: no conflict
    with refuses("pholdings_mandate_ref_uniq"):
        add_mandate(first, product, reference="UMRN-1")  # but not twice inside one snapshot
    move(first, maker, "WITHDRAWN", "Dropped")
    add_mandate(other, product, reference="UMRN-2")


def test_a_draft_that_is_withdrawn_never_claimed_anything(maker, pilot, second_pilot, product):
    from apps.portfolio_holdings.models import MandateReferenceOwner

    first = new_snapshot(maker, pilot)
    add_mandate(first, product, reference="UMRN-5")
    move(first, maker, "WITHDRAWN", "Dropped")
    assert not MandateReferenceOwner.objects.exists()
    other = new_snapshot(maker, second_pilot)
    add_mandate(other, product, reference="UMRN-5")  # free


# --- evidence: append-only, same target and kind, versions ---------------------------------------


def test_evidence_is_never_updated_or_deleted(maker, pilot, product):
    snapshot, line, (free, locked) = complete_units_draft(maker, pilot, product)
    evidence = SnapshotEvidence.objects.filter(lot=free).get()
    with refuses("append-only"):
        SnapshotEvidence.objects.filter(pk=evidence.pk).update(reference="Edited")
    with refuses("append-only"):
        run("DELETE FROM portfolio_holdings_snapshot_evidence WHERE id = %s", [evidence.pk])
    with refuses("append-only"):
        run("DELETE FROM portfolio_holdings_snapshot_evidence")
    assert SnapshotEvidence.objects.get(pk=evidence.pk).reference == evidence.reference


def test_a_superseding_row_has_the_same_target_kind_and_the_next_version(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    line = add_line(snapshot, product)
    lot = add_lot(line, 1, Decimal("1.0000"), Decimal("10.00"))
    other_lot = add_lot(line, 2, Decimal("1.0000"), Decimal("10.00"))
    first = add_evidence(maker, lot=lot, kind="STATEMENT")
    with refuses("same target"):
        add_evidence(maker, lot=other_lot, supersedes=first, version=2)
    with refuses("same target"):
        add_evidence(maker, line=line, supersedes=first, version=2)
    with refuses("same kind"):
        add_evidence(maker, lot=lot, kind="OTHER", supersedes=first, version=2)
    with refuses("next version"):
        add_evidence(maker, lot=lot, supersedes=first, version=3)
    second = add_evidence(maker, lot=lot, supersedes=first, version=2)
    assert second.version == 2
    with refuses("supersedes"):  # an evidence row is superseded at most once
        add_evidence(maker, lot=lot, supersedes=first, version=2)
    add_evidence(maker, lot=lot, supersedes=second, version=3)


def test_evidence_is_added_by_an_eligible_user_only(
    maker, pilot, product, admin_user, boss_admin, make_user
):
    snapshot = new_snapshot(maker, pilot)
    for who, match in (
        (admin_user, "Admin or a Boss"),
        (boss_admin, "Admin or a Boss"),
        (make_user(email="holdings-nolink@example.com"), "linked active employee"),
    ):
        with refuses(match):
            add_evidence(who, snapshot=snapshot)


def test_evidence_references_text_only_and_has_one_target(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    line = add_line(snapshot, product)
    with refuses("pholdings_evidence_target_chk"):
        SnapshotEvidence.objects.create(
            kind="STATEMENT", reference="x", created_by=maker, snapshot=snapshot, line=line
        )
    with refuses("pholdings_evidence_kind_chk"):
        add_evidence(maker, snapshot=snapshot, kind="UPLOADED_FILE")
    with refuses("pholdings_evidence_text_chk"):
        add_evidence(maker, snapshot=snapshot, reference="   ")


# --- exact decimals reach the database unrounded -------------------------------------------------


def test_the_orm_refuses_a_value_with_too_many_decimals_and_the_row_keeps_exact_values(
    maker, pilot, product
):
    from django.core.exceptions import ValidationError

    snapshot = new_snapshot(maker, pilot)
    for bad in ({"total_units": Decimal("1.00001")}, {"reported": Decimal("1.005")}):
        with (
            transaction.atomic(),
            pytest.raises(ValidationError),
        ):  # a failed save needs its own savepoint
            add_line(snapshot, product, **bad)
    line = add_line(snapshot, product, total_units=Decimal("0.0001"), reported=Decimal("0.01"))
    line.refresh_from_db()
    assert (line.total_units, line.reported_value) == (Decimal("0.0001"), Decimal("0.01"))
    assert (
        scalar("SELECT pg_typeof(total_units)::text FROM portfolio_holdings_snapshot_line LIMIT 1")
        == "numeric"
    )
    precision = scalar(
        "SELECT numeric_precision || ',' || numeric_scale FROM information_schema.columns "
        "WHERE table_name = 'portfolio_holdings_snapshot_line' AND column_name = 'total_units'"
    )
    assert precision == "20,4"


# --- pilot and import batch ----------------------------------------------------------------------


def test_a_pilot_row_is_never_deleted_and_only_ever_ends(pilot, approver, second_pilot):
    from apps.portfolio_holdings.models import PilotClient

    row = PilotClient.objects.get(client=pilot)
    with refuses("ended, never deleted"):
        PilotClient.objects.filter(pk=row.pk).delete()
    with refuses("changes only its status"):
        PilotClient.objects.filter(pk=row.pk).update(approval_ref="Changed")
    with refuses("changes only its status"):
        PilotClient.objects.filter(pk=row.pk).update(client=second_pilot)
    with refuses("ACTIVE to ENDED"):
        PilotClient.objects.filter(pk=row.pk).update(status="ACTIVE")
    PilotClient.objects.filter(pk=row.pk).update(status="ENDED")
    with refuses("ACTIVE to ENDED"):  # never back
        PilotClient.objects.filter(pk=row.pk).update(status="ACTIVE")


def test_an_import_batch_is_never_deleted(maker):
    from apps.portfolio_holdings.models import BaselineImportBatch

    batch = BaselineImportBatch.objects.create(created_by=maker)
    with refuses("never deleted"):
        BaselineImportBatch.objects.filter(pk=batch.pk).delete()
