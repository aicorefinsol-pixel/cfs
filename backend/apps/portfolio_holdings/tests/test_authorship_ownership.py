"""Migration 0005: immutable content authorship (fail closed), the independence function, and
permanent
mandate-reference ownership at FIRST submission. Written, not executed (see the report).

Not covered here, by design: true concurrency (two transactions submitting the same reference at the
same moment). The claim takes an advisory lock per reference in a fixed order; proving it needs two
database connections and is listed in the report as a gap."""

from contextlib import contextmanager
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.portfolio_holdings.context import clear_content_actor, content_actor
from apps.portfolio_holdings.models import (
    MandateReferenceOwner,
    SnapshotContentEvent,
    SnapshotLine,
)
from apps.portfolio_holdings.tests.conftest import (
    add_evidence,
    add_line,
    add_lot,
    add_mandate,
    move,
    new_snapshot,
    run,
    scalar,
    settle,
)

pytestmark = pytest.mark.django_db


@contextmanager
def refuses(match=None):
    with pytest.raises(DatabaseError, match=match):
        with transaction.atomic():
            yield
    run("SET CONSTRAINTS ALL DEFERRED")


def mandate_draft(maker, client, product, reference="UMRN-1"):
    snapshot = new_snapshot(maker, client)
    mandate = add_mandate(snapshot, product, reference=reference)
    add_evidence(maker, mandate_line=mandate)
    return snapshot


# --- authorship: fail closed
# ---------------------------------------------------------------------------


def test_content_without_a_content_author_is_refused_for_every_kind(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    line = add_line(snapshot, product)  # written as the maker (the default of these tests)
    clear_content_actor()
    with refuses("content_actor"):
        add_line(snapshot, product, value="F-2")
    with refuses("content_actor"):
        add_lot(line, 1, Decimal("1.0000"), Decimal("1.00"))
    with refuses("content_actor"):
        add_mandate(snapshot, product)
    with refuses("content_actor"):
        add_evidence_without_author(maker, snapshot)


def add_evidence_without_author(maker, snapshot):
    from apps.portfolio_holdings.models import SnapshotEvidence

    return SnapshotEvidence.objects.create(
        kind="STATEMENT", reference="No author", created_by=maker, snapshot=snapshot
    )


@pytest.mark.parametrize("raw", ["abc", " 5", "-1", "1.5", "9" * 19, "5; SELECT 1"], ids=repr)
def test_a_malformed_content_author_is_refused(maker, pilot, product, raw):
    snapshot = new_snapshot(maker, pilot)
    with refuses("content_actor"):
        run("SELECT set_config('portfolio_holdings.content_actor', %s, true)", [raw])
        add_line(snapshot, product)


def test_the_content_author_must_be_an_eligible_person(
    maker, pilot, product, admin_user, boss_admin, make_user
):
    snapshot = new_snapshot(maker, pilot)
    for who, match in (
        (admin_user, "Admin or a Boss"),
        (boss_admin, "Admin or a Boss"),
        (make_user(email="holdings-nolink2@example.com"), "linked active employee"),
        (999999999, "active user"),
    ):
        with refuses(match):
            run(
                "SELECT set_config('portfolio_holdings.content_actor', %s, true)",
                [str(getattr(who, "pk", who))],
            )
            add_line(snapshot, product, value="X")


def test_an_evidence_row_must_be_authored_by_the_content_actor(maker, other_ops, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    with refuses("author of an evidence row"):
        run("SELECT set_config('portfolio_holdings.content_actor', %s, true)", [str(maker.pk)])
        from apps.portfolio_holdings.models import SnapshotEvidence

        SnapshotEvidence.objects.create(
            kind="STATEMENT", reference="Forged author", created_by=other_ops, snapshot=snapshot
        )


# --- authorship: recorded by the database, immutable
# ----------------------------------------------------


def test_every_content_write_records_who_did_what(maker, other_ops, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    line = add_line(snapshot, product)
    with content_actor(other_ops):
        lot = add_lot(line, 1, Decimal("1.0000"), Decimal("1.00"))
    add_mandate(snapshot, product, reference="UMRN-9")
    rows = [
        (e.content_kind, e.operation, e.actor_id)
        for e in SnapshotContentEvent.objects.filter(snapshot_id=snapshot.pk).order_by("id")
    ]
    assert rows == [
        ("LINE", "ADD", maker.pk),
        ("LOT", "ADD", other_ops.pk),
        ("MANDATE", "ADD", maker.pk),
    ]
    assert lot.pk


def test_authorship_survives_a_removal_of_the_content(maker, other_ops, pilot, product):
    """snapshot_id is a plain number and there is no key to the line: deleting it keeps who made
    it."""
    snapshot = new_snapshot(maker, pilot)
    with content_actor(other_ops):
        line = add_line(snapshot, product)
    SnapshotLine.objects.filter(pk=line.pk).delete()
    ops = [
        (e.operation, e.actor_id)
        for e in SnapshotContentEvent.objects.filter(snapshot_id=snapshot.pk).order_by("id")
    ]
    assert ops == [("ADD", other_ops.pk), ("REMOVE", maker.pk)]  # the remover is the current author


def test_the_authorship_table_is_append_only_and_written_only_by_the_guards(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    add_line(snapshot, product)
    event = SnapshotContentEvent.objects.get(snapshot_id=snapshot.pk)
    with refuses("written only by the snapshot guards"):
        run(
            "INSERT INTO portfolio_holdings_content_event "
            "(snapshot_id, content_kind, operation, actor_id, created_at) "
            "VALUES (%s, 'LINE', 'ADD', %s, now())",
            [snapshot.pk, maker.pk],
        )
    with refuses("append-only"):
        run(
            "UPDATE portfolio_holdings_content_event SET actor_id = %s WHERE id = %s",
            [maker.pk, event.pk],
        )
    with refuses("append-only"):
        run("DELETE FROM portfolio_holdings_content_event WHERE id = %s", [event.pk])


# --- independence ---------------------------------------------------------------------------------


def test_the_independence_set_is_creator_submitters_authors_and_the_import_initiator(
    maker, other_ops, verifier, make_ops, pilot, product
):
    from apps.portfolio_holdings.models import BaselineImportBatch

    importer = make_ops("holdings-importer@example.com")
    batch = BaselineImportBatch.objects.create(created_by=importer)
    snapshot = new_snapshot(maker, pilot)
    run("SET LOCAL session_replication_role = replica")  # attach the batch (identity column)
    run(
        "UPDATE portfolio_holdings_snapshot SET import_batch_id = %s WHERE id = %s",
        [batch.pk, snapshot.pk],
    )
    run("SET LOCAL session_replication_role = origin")
    with content_actor(other_ops):
        add_line(snapshot, product, basis="DISPLAY_VALUE")

    def inside(user):
        return scalar(
            "SELECT portfolio_holdings_in_independence_set(%s, %s)", [snapshot.pk, user.pk]
        )

    assert inside(maker) and inside(other_ops) and inside(importer)
    assert not inside(verifier)


# --- mandate ownership at first submission
# -------------------------------------------------------------


def test_opening_a_draft_claims_nothing_and_submission_claims_the_reference(maker, pilot, product):
    snapshot = mandate_draft(maker, pilot, product)
    assert not MandateReferenceOwner.objects.exists()
    move(snapshot, maker, "PENDING", "Submitted")
    settle()
    owner = MandateReferenceOwner.objects.get()
    assert (owner.client_id, owner.reference_key, owner.first_snapshot_id) == (
        pilot.pk,
        "UMRN-1",
        snapshot.pk,
    )


def test_another_client_cannot_submit_a_reference_that_is_already_owned_and_nothing_is_disclosed(
    maker, pilot, second_pilot, product
):
    first = mandate_draft(maker, pilot, product)
    move(first, maker, "PENDING", "Submitted")
    settle()
    second = mandate_draft(maker, second_pilot, product)  # a draft is fine
    with refuses("conflicts with an existing ownership record"):
        move(second, maker, "PENDING", "Submitted")
    assert MandateReferenceOwner.objects.get().client_id == pilot.pk


def test_the_conflict_message_never_names_the_other_client(maker, pilot, second_pilot, product):
    first = mandate_draft(maker, pilot, product)
    move(first, maker, "PENDING", "Submitted")
    settle()
    second = mandate_draft(maker, second_pilot, product)
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        move(second, maker, "PENDING", "Submitted")
    run("SET CONSTRAINTS ALL DEFERRED")
    text = str(caught.value)
    for private in (pilot.client_code, pilot.name, str(pilot.pk) + "|", "UMRN-1"):
        assert private not in text


def test_ownership_is_permanent_even_when_the_first_snapshot_is_returned_or_rejected(
    maker, verifier, pilot, second_pilot, product
):
    first = mandate_draft(maker, pilot, product)
    first = move(first, maker, "PENDING", "Submitted")
    settle()
    first = move(first, verifier, "REJECTED", "Wrong provider statement")
    settle()
    assert MandateReferenceOwner.objects.get().client_id == pilot.pk  # nothing released
    second = mandate_draft(maker, second_pilot, product)
    with refuses("conflicts with an existing ownership record"):
        move(second, maker, "PENDING", "Submitted")


def test_the_same_client_may_submit_the_reference_again(maker, verifier, pilot, product):
    first = mandate_draft(maker, pilot, product)
    first = move(first, maker, "PENDING", "Submitted")
    settle()
    first = move(first, verifier, "DRAFT", "Needs a date")  # returned: ownership stays
    first = move(first, maker, "PENDING", "Resubmitted")
    settle()
    assert MandateReferenceOwner.objects.count() == 1


def test_the_ownership_table_is_append_only_and_written_only_by_the_submission_guard(
    maker, pilot, product
):
    snapshot = mandate_draft(maker, pilot, product)
    move(snapshot, maker, "PENDING", "Submitted")
    settle()
    owner = MandateReferenceOwner.objects.get()
    with refuses("written only by the snapshot guards"):
        run(
            "INSERT INTO portfolio_holdings_mandate_owner (provider_key, reference_key, client_id, "
            "first_snapshot_id, created_at) VALUES ('P', 'R', %s, %s, now())",
            [pilot.pk, snapshot.pk],
        )
    with refuses("append-only"):
        run(
            "UPDATE portfolio_holdings_mandate_owner SET client_id = %s WHERE id = %s",
            [pilot.pk, owner.pk],
        )
    with refuses("append-only"):
        run("DELETE FROM portfolio_holdings_mandate_owner WHERE id = %s", [owner.pk])


def test_the_claim_order_is_deterministic(maker, pilot, product, product_b):
    """Two references are claimed in (provider key, reference key) order, whatever the insert order
    (the basis of the lock ordering that prevents deadlock)."""
    snapshot = new_snapshot(maker, pilot)
    for reference in ("UMRN-B", "UMRN-A"):
        mandate = add_mandate(snapshot, product, reference=reference)
        add_evidence(maker, mandate_line=mandate)
    move(snapshot, maker, "PENDING", "Submitted")
    settle()
    keys = list(
        MandateReferenceOwner.objects.order_by("id").values_list("reference_key", flat=True)
    )
    assert keys == ["UMRN-A", "UMRN-B"]
