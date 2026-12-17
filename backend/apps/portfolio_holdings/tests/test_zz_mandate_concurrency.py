"""Two real database connections submit the SAME provider/reference for DIFFERENT clients at the
same
moment: exactly one may succeed (permanent ownership at first submission). Written, NOT executed.

It needs committed data (transaction=True) and a PostgreSQL database; the file name starts with
test_zz_ like the other concurrency tests, so it runs after the rest."""

import threading
import time
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import connection, connections, transaction

from apps.portfolio_holdings import services
from apps.portfolio_holdings.errors import BaselineMandateConflict
from apps.portfolio_holdings.models import (
    BaselineSnapshot,
    HoldingPosition,
    HoldingsPosting,
    LedgerEntry,
    MandateReferenceOwner,
)
from apps.portfolio_holdings.tests.conftest import LONG_AGO, YESTERDAY

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)
REFERENCE = "UMRN-RACE-1"


def _draft_with_mandate(maker, client, product):
    snapshot = services.create_draft(
        actor=maker, client_id=client.pk, source_as_of_date=YESTERDAY, reason="Opened"
    )
    mandate = services.add_mandate_line(
        actor=maker,
        snapshot_id=snapshot.pk,
        product_id=product.pk,
        mandate_reference=REFERENCE,
        amount=Decimal("5000.00"),
        frequency_code="M",
        start_date=LONG_AGO,
        source_status="LIVE",
        active_as_of_asserted=True,
    )
    services.add_evidence(
        actor=maker,
        snapshot_id=snapshot.pk,
        kind="STATEMENT",
        reference="Mandate statement",
        mandate_line_id=mandate.pk,
    )
    snapshot.refresh_from_db()
    return snapshot


def test_two_connections_submitting_the_same_reference_for_different_clients_give_one_winner(
    baseline_on, maker, rm_client, second_client, product
):
    mine = _draft_with_mandate(maker, rm_client, product)
    theirs = _draft_with_mandate(maker, second_client, product)  # a draft claims nothing: allowed
    assert not MandateReferenceOwner.objects.exists()

    first_holds_the_lock = threading.Event()
    second_is_trying = threading.Event()
    outcome = {}

    def submit_and_hold():
        """Connection 1: submits, then keeps its transaction OPEN while connection 2 tries."""
        try:
            with transaction.atomic():
                services.submit(actor=maker, snapshot_id=mine.pk, version=1, reason="Submitted")
                first_holds_the_lock.set()
                second_is_trying.wait(timeout=20)
                time.sleep(1.0)  # connection 2 is now blocked on the same mandate lock
            outcome["first"] = "submitted"
        except Exception as error:  # noqa: BLE001 - the test reports whatever happened
            outcome["first"] = error
        finally:
            connections.close_all()

    def submit_while_the_first_is_open():
        """Connection 2: its submission must WAIT for connection 1 and then be refused."""
        try:
            first_holds_the_lock.wait(timeout=20)
            second_is_trying.set()
            services.submit(actor=maker, snapshot_id=theirs.pk, version=1, reason="Submitted")
            outcome["second"] = "submitted"
        except Exception as error:  # noqa: BLE001
            outcome["second"] = error
        finally:
            connections.close_all()

    threads = [
        threading.Thread(target=submit_and_hold),
        threading.Thread(target=submit_while_the_first_is_open),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
        assert not thread.is_alive(), "a submission hung (a deadlock would look like this)"

    results = [outcome.get("first"), outcome.get("second")]
    winners = [r for r in results if r == "submitted"]
    losers = [r for r in results if isinstance(r, BaselineMandateConflict)]
    assert len(winners) == 1 and len(losers) == 1, results  # exactly one succeeds, one is refused

    owner = MandateReferenceOwner.objects.get()  # exactly one ownership record
    assert owner.reference_key == REFERENCE
    winner_snapshot = mine if outcome["first"] == "submitted" else theirs
    loser_snapshot = theirs if winner_snapshot is mine else mine
    assert owner.client_id == winner_snapshot.client_id
    assert BaselineSnapshot.objects.get(pk=winner_snapshot.pk).status == "PENDING"
    assert BaselineSnapshot.objects.get(pk=loser_snapshot.pk).status == "DRAFT"
    # the refusal never names the other client
    assert str(second_client.client_code) not in str(losers[0])
    assert str(rm_client.client_code) not in str(losers[0])


# --- verification of one client's baseline is serialized
# ----------------------------------------------------
#
# One OPEN (DRAFT or PENDING) snapshot per client is a unique index, so two different snapshots of
# one
# client can never both be PENDING and race to be verified. What CAN race is the rebaseline pair:
# the
# new snapshot is verified first while its predecessor is still VERIFIED, so two rows of the client
# are
# VERIFIED until the predecessor is superseded. These tests prove that window can never be committed
# and that concurrent verifiers are serialized by the client lock.


def _pending_baseline(maker, client, product, *, kind="INITIAL", supersedes_id=None):
    snapshot = services.create_draft(
        actor=maker,
        client_id=client.pk,
        source_as_of_date=YESTERDAY,
        reason="Opened",
        kind=kind,
        supersedes_id=supersedes_id,
    )
    services.add_line(
        actor=maker,
        snapshot_id=snapshot.pk,
        product_id=product.pk,
        identifier_kind="FOLIO",
        identifier_value=f"F-{kind}",
        holding_basis="DISPLAY_VALUE",
        reported_value=Decimal("1500.00"),
    )
    return services.submit(actor=maker, snapshot_id=snapshot.pk, version=1, reason="Ready")


def _verified_baseline(maker, verifier, client, product):
    pending = _pending_baseline(maker, client, product)
    return services.verify(
        actor=verifier,
        snapshot_id=pending.pk,
        version=pending.version,
        seen_digest=pending.content_digest,
        reason="Checked",
    )


def test_a_rebaseline_verified_alone_can_never_commit_next_to_its_verified_predecessor(
    baseline_on, maker, verifier, other_ops, rm_client, product
):
    from apps.portfolio_holdings.models import BaselineSnapshot

    base = _verified_baseline(maker, verifier, rm_client, product)
    successor = _pending_baseline(
        maker, rm_client, product, kind="REBASELINE", supersedes_id=base.pk
    )
    holding = threading.Event()
    other_waiting = threading.Event()
    outcome = {}

    def verify_without_superseding():
        """Connection 1 verifies the rebaseline but does NOT supersede the predecessor, then tries
        to commit: two VERIFIED rows for the client, which the deferred checks must refuse."""
        try:
            with transaction.atomic():
                locked = services._locked(successor.pk)
                services._move(
                    locked,
                    verifier,
                    "VERIFIED",
                    "Verified alone",
                    verified_digest=successor.content_digest,
                )
                holding.set()
                other_waiting.wait(timeout=20)
                time.sleep(1.0)
            outcome["one"] = "committed"
        except Exception as error:  # noqa: BLE001
            outcome["one"] = error
        finally:
            connections.close_all()

    def verify_properly():
        """Connection 2 verifies the same rebaseline through the service (verify, then
        supersede)."""
        try:
            holding.wait(timeout=20)
            other_waiting.set()
            services.verify(
                actor=other_ops,
                snapshot_id=successor.pk,
                version=successor.version,
                seen_digest=successor.content_digest,
                reason="Checked",
            )
            outcome["two"] = "verified"
        except Exception as error:  # noqa: BLE001
            outcome["two"] = error
        finally:
            connections.close_all()

    threads = [
        threading.Thread(target=verify_without_superseding),
        threading.Thread(target=verify_properly),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
        assert not thread.is_alive(), "a transaction hung (a deadlock would look like this)"

    assert isinstance(outcome["one"], Exception), outcome  # the unsafe commit was refused
    assert outcome["two"] == "verified", outcome  # the proper verification went through afterwards
    states = dict(BaselineSnapshot.objects.filter(client=rm_client).values_list("pk", "status"))
    assert states == {base.pk: "SUPERSEDED", successor.pk: "VERIFIED"}
    assert list(states.values()).count("VERIFIED") == 1  # never two verified baselines for a client
    # the unsafe attempt rolled back WITH its posting: one posting per baseline, one reversal, no
    # duplicates
    assert HoldingsPosting.objects.filter(client=rm_client).count() == 2
    entries = LedgerEntry.objects.filter(client=rm_client)
    assert sorted(entries.values_list("entry_type", flat=True)) == [
        "OPENING",
        "OPENING",
        "REVERSAL",
    ]


def test_two_verifiers_racing_for_the_same_snapshot_give_exactly_one_verification(
    baseline_on, maker, verifier, other_ops, rm_client, product
):
    from apps.portfolio_holdings.models import BaselineSnapshot

    pending = _pending_baseline(maker, rm_client, product)
    start = threading.Barrier(2)
    outcome = {}

    def attempt(name, actor):
        try:
            start.wait(timeout=20)
            services.verify(
                actor=actor,
                snapshot_id=pending.pk,
                version=pending.version,
                seen_digest=pending.content_digest,
                reason="Checked",
            )
            outcome[name] = "verified"
        except Exception as error:  # noqa: BLE001
            outcome[name] = error
        finally:
            connections.close_all()

    threads = [
        threading.Thread(target=attempt, args=("a", verifier)),
        threading.Thread(target=attempt, args=("b", other_ops)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
        assert not thread.is_alive(), "a verification hung"

    results = list(outcome.values())
    assert results.count("verified") == 1, results  # exactly one wins
    assert sum(1 for r in results if isinstance(r, Exception)) == 1  # the other is refused cleanly
    assert BaselineSnapshot.objects.filter(client=rm_client, status="VERIFIED").count() == 1
    # verification and posting are atomic: the loser posted nothing, the winner posted exactly once
    assert HoldingsPosting.objects.filter(client=rm_client).count() == 1
    assert LedgerEntry.objects.filter(client=rm_client, entry_type="OPENING").count() == 1
    assert HoldingPosition.objects.filter(client=rm_client).count() == 1


@pytest.fixture(scope="module", autouse=True)
def _start_from_an_empty_database(django_db_setup, django_db_blocker):
    """The committed-data tests of this project empty the database first and restore the seeded
    migration data afterwards (the same module fixture as the redemption concurrency tests)."""
    flush = dict(interactive=False, inhibit_post_migrate=True, reset_sequences=False, verbosity=0)
    with django_db_blocker.unblock():
        call_command("flush", **flush)
    yield
    with django_db_blocker.unblock():
        call_command("flush", **flush)
        seeded = getattr(connection, "_test_serialized_contents", None)
        if seeded:
            connection.creation.deserialize_db_from_string(seeded)
        else:
            call_command("flush", interactive=False, reset_sequences=False, verbosity=0)
