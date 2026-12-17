"""The schema constraints of migration 0001, tested ON THEIR OWN: the integrity triggers of 0002
are bypassed inside the test's transaction with session_replication_role = replica (needs the
test database's owner or a superuser; rolled back with the transaction), so a refusal here can
only come from a CHECK constraint or a unique index."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone

from apps.portfolio_holdings.models import (
    BaselineImportBatch,
    BaselineSnapshot,
    PilotClient,
    SnapshotEvent,
    SnapshotEvidence,
    SnapshotLine,
    SnapshotLineLot,
    SnapshotMandateLine,
)
from apps.portfolio_holdings.tests.conftest import LONG_AGO, TODAY, YESTERDAY

pytestmark = pytest.mark.django_db
NOW = timezone.now()


@pytest.fixture(autouse=True)
def no_triggers():
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL session_replication_role = replica")


def refused(create, match=None):
    with pytest.raises((IntegrityError, DatabaseError), match=match), transaction.atomic():
        create()


@pytest.fixture
def snap(maker, rm_client):
    return BaselineSnapshot.objects.create(
        client=rm_client,
        number=1,
        kind="INITIAL",
        source_as_of_date=YESTERDAY,
        created_by=maker,
        updated_by=maker,
        last_reason="Opened",
    )


def make_line(snap, product, **over):
    values = {
        "identifier_kind": "FOLIO",
        "identifier_value": "F-1",
        "identifier_key": "F-1",
        "holding_basis": "UNITS",
        "reported_value": Decimal("10.00"),
        "total_units": Decimal("1.0000"),
        **over,
    }
    return SnapshotLine.objects.create(snapshot=snap, product=product, **values)


# --- snapshot -------------------------------------------------------------------------------------


def test_one_open_snapshot_and_one_verified_snapshot_per_client(snap, maker, verifier, rm_client):
    def draft(number):
        return lambda: BaselineSnapshot.objects.create(
            client=rm_client,
            number=number,
            kind="INITIAL",
            source_as_of_date=YESTERDAY,
            created_by=maker,
            updated_by=maker,
            last_reason="x",
        )

    def verified(number, status="VERIFIED"):
        digest = "c" * 64
        return lambda: BaselineSnapshot.objects.create(
            client=rm_client,
            number=number,
            kind="INITIAL",
            status=status,
            source_as_of_date=YESTERDAY,
            created_by=maker,
            updated_by=maker,
            last_reason="x",
            content_digest=digest,
            verified_digest=digest,
            submitted_by=maker,
            submitted_at=NOW,
            verified_by=verifier,
            verified_at=NOW,
        )

    refused(draft(2), "pholdings_snapshot_one_open")  # snap is already an open DRAFT
    refused(draft(1), "pholdings_snapshot_client_number_uniq")  # the number is unique per client
    BaselineSnapshot.objects.filter(pk=snap.pk).update(status="WITHDRAWN")  # no longer open
    draft(2)()  # a new open snapshot is allowed once the first is closed
    verified(3)()
    # "one current VERIFIED per client" is a DEFERRED trigger since migration 0005 (a rebaseline is
    # verified before its predecessor is superseded); it is tested in test_snapshot_sql.py.
    verified(5, "SUPERSEDED")()  # superseded ones are history and do not count


def test_the_status_kind_and_consistency_checks(snap, maker, verifier):
    def bad(**fields):
        return lambda: BaselineSnapshot.objects.filter(pk=snap.pk).update(**fields)

    refused(bad(status="DONE"), r"pholdings_snapshot_stat(e|us)_chk")  # either check refuses it
    refused(bad(kind="REBASELINE"), "pholdings_snapshot_kind_chk")  # needs a predecessor
    refused(bad(version=0), "pholdings_snapshot_number_chk")
    refused(bad(last_reason="  "), "pholdings_snapshot_reason_chk")
    refused(bad(content_digest="xyz"), "pholdings_snapshot_digest_chk")
    refused(bad(status="PENDING"), "pholdings_snapshot_state_chk")  # no digest or submitter
    digest = "a" * 64
    refused(
        bad(
            status="VERIFIED",
            content_digest=digest,
            verified_digest=digest,
            submitted_by=maker,
            submitted_at=NOW,
            verified_by=maker,
            verified_at=NOW,
        ),
        "pholdings_snapshot_independence_chk",  # verifier = maker = submitter
    )
    BaselineSnapshot.objects.filter(pk=snap.pk).update(
        status="VERIFIED",
        content_digest=digest,
        verified_digest=digest,
        submitted_by=maker,
        submitted_at=NOW,
        verified_by=verifier,
        verified_at=NOW,
    )  # the consistent state is accepted


def test_a_verified_digest_must_equal_the_submitted_one(snap, maker, verifier):
    refused(
        lambda: BaselineSnapshot.objects.filter(pk=snap.pk).update(
            status="VERIFIED",
            content_digest="a" * 64,
            verified_digest="b" * 64,
            submitted_by=maker,
            submitted_at=NOW,
            verified_by=verifier,
            verified_at=NOW,
        ),
        "pholdings_snapshot_state_chk",
    )


# --- line -----------------------------------------------------------------------------------------


def test_the_line_identity_is_unique_per_snapshot_product_kind_and_key(snap, product):
    make_line(snap, product)
    refused(lambda: make_line(snap, product), "pholdings_line_identity_uniq")
    make_line(snap, product, identifier_value="f-1", identifier_key="f-1")  # case is kept: new key
    make_line(
        snap,
        product,
        identifier_value="F-1",
        identifier_key="F-1",
        identifier_kind="ACCOUNT",
        holding_basis="DISPLAY_VALUE",
        total_units=None,
    )  # another kind: another identity


def test_the_identifier_key_is_the_value_with_outer_whitespace_trimmed(snap, product):
    refused(
        lambda: make_line(snap, product, identifier_value=" F-1 ", identifier_key=" F-1 "),
        "pholdings_line_key_chk",
    )
    refused(
        lambda: make_line(snap, product, identifier_value="F-1", identifier_key="f-1"),
        "pholdings_line_key_chk",
    )
    refused(
        lambda: make_line(snap, product, identifier_value="  ", identifier_key=""),
        "pholdings_line_key_chk",
    )
    line = make_line(snap, product, identifier_value="\t A b \n", identifier_key="A b")
    assert line.identifier_value == "\t A b \n"  # the original text is preserved


def test_units_only_for_a_folio_and_display_value_has_no_units(snap, product):
    refused(
        lambda: make_line(
            snap, product, identifier_kind="ACCOUNT", identifier_value="A-1", identifier_key="A-1"
        ),
        "pholdings_line_units_chk",
    )
    refused(
        lambda: make_line(snap, product, holding_basis="DISPLAY_VALUE"),
        "pholdings_line_units_chk",
    )
    refused(lambda: make_line(snap, product, total_units=None), "pholdings_line_units_chk")
    refused(lambda: make_line(snap, product, total_units=Decimal("0")), "pholdings_line_units_chk")
    refused(lambda: make_line(snap, product, identifier_kind="ISIN"), "pholdings_line_kind_chk")
    refused(lambda: make_line(snap, product, holding_basis="OTHER"), "pholdings_line_basis_chk")
    refused(
        lambda: make_line(snap, product, reported_value=Decimal("-1")), "pholdings_line_value_chk"
    )
    for kind in ("POLICY", "LOAN", "ACCOUNT"):  # display-only kinds are fine
        make_line(
            snap,
            product,
            identifier_kind=kind,
            identifier_value=kind,
            identifier_key=kind,
            holding_basis="DISPLAY_VALUE",
            total_units=None,
        )


# --- lot ------------------------------------------------------------------------------------------


@pytest.fixture
def line(snap, product):
    return make_line(snap, product)


def make_lot(line, no=1, **over):
    values = {
        "units": Decimal("1.0000"),
        "value": Decimal("10.00"),
        "acquired_on": LONG_AGO,
        "lock_in_state": "FREE_CONFIRMED",
        "lock_in_until": None,
        **over,
    }
    return SnapshotLineLot.objects.create(line=line, lot_no=no, **values)


def test_several_lots_per_line_with_unique_numbers_and_positive_units(line):
    make_lot(line, 1)
    make_lot(line, 2)
    refused(lambda: make_lot(line, 2), "pholdings_lot_no_uniq")
    refused(lambda: make_lot(line, 3, units=Decimal("0")), "pholdings_lot_amount_chk")
    refused(lambda: make_lot(line, 3, value=Decimal("-0.01")), "pholdings_lot_amount_chk")
    refused(lambda: make_lot(line, 0), "pholdings_lot_no_chk")


def test_a_lock_in_date_goes_with_locked_until_and_nothing_else(line):
    until = TODAY + timedelta(days=30)
    make_lot(line, 1, lock_in_state="LOCKED_UNTIL", lock_in_until=until)
    make_lot(line, 2, lock_in_state="UNKNOWN")
    refused(lambda: make_lot(line, 3, lock_in_state="LOCKED_UNTIL"), "pholdings_lot_lock_in_chk")
    refused(
        lambda: make_lot(line, 3, lock_in_state="FREE_CONFIRMED", lock_in_until=until),
        "pholdings_lot_lock_in_chk",
    )
    refused(
        lambda: make_lot(line, 3, lock_in_state="UNKNOWN", lock_in_until=until),
        "pholdings_lot_lock_in_chk",
    )
    refused(lambda: make_lot(line, 3, lock_in_state="LOCKED"), "pholdings_lot_lock_in_chk")


# --- mandate line ---------------------------------------------------------------------------------


def make_mandate(snap, product, **over):
    values = {
        "provider_key": "EXAMPLE AMC",
        "mandate_reference": "M-1",
        "reference_key": "M-1",
        "amount": Decimal("100.00"),
        "frequency_code": "M",
        "start_date": LONG_AGO,
        "source_status": "LIVE",
        "active_as_of_asserted": True,
        **over,
    }
    return SnapshotMandateLine.objects.create(snapshot=snap, product=product, **values)


def test_a_mandate_needs_a_reference_amount_frequency_and_status(snap, product):
    make_mandate(snap, product)
    refused(lambda: make_mandate(snap, product), "pholdings_mandate_ref_uniq")

    def other(**kw):
        values = {"mandate_reference": "M-2", "reference_key": "M-2", **kw}
        return make_mandate(snap, product, **values)

    refused(lambda: other(mandate_reference="  ", reference_key=""), "pholdings_mandate_ref_chk")
    refused(lambda: other(amount=Decimal("0")), "pholdings_mandate_amount_chk")
    refused(lambda: other(frequency_code="  "), "pholdings_mandate_text_chk")
    refused(lambda: other(source_status=""), "pholdings_mandate_text_chk")
    refused(lambda: other(end_date=LONG_AGO), "pholdings_mandate_dates_chk")
    refused(lambda: other(provider_key=" "), "pholdings_mandate_ref_chk")
    other(frequency_code="whatever-the-provider-says", frequency_label="")  # no frequency enum
    other_ref = make_mandate(
        snap,
        product,
        mandate_reference="M-3",
        reference_key="M-3",
        end_date=TODAY + timedelta(days=10),
    )
    assert other_ref.end_date > TODAY


# --- evidence -------------------------------------------------------------------------------------


def make_evidence(maker, **over):
    values = {"kind": "STATEMENT", "reference": "Statement p1", "version": 1, **over}
    return SnapshotEvidence.objects.create(created_by=maker, **values)


def test_evidence_has_exactly_one_target(snap, line, maker):
    lot = make_lot(line, 1)
    make_evidence(maker, snapshot=snap)
    make_evidence(maker, line=line)
    make_evidence(maker, lot=lot)
    refused(lambda: make_evidence(maker), "pholdings_evidence_target_chk")  # no target
    refused(lambda: make_evidence(maker, snapshot=snap, line=line), "pholdings_evidence_target_chk")
    refused(lambda: make_evidence(maker, line=line, lot=lot), "pholdings_evidence_target_chk")


def test_evidence_kind_text_and_version_rules(snap, maker):
    refused(lambda: make_evidence(maker, snapshot=snap, kind="FILE"), "pholdings_evidence_kind_chk")
    refused(
        lambda: make_evidence(maker, snapshot=snap, reference=" "), "pholdings_evidence_text_chk"
    )
    refused(
        lambda: make_evidence(maker, snapshot=snap, version=2), "pholdings_evidence_version_chk"
    )
    first = make_evidence(maker, snapshot=snap)
    second = make_evidence(maker, snapshot=snap, supersedes=first, version=2)
    refused(
        lambda: make_evidence(maker, snapshot=snap, supersedes=first, version=3),
        "supersedes",  # a row is superseded at most once (one-to-one)
    )
    refused(
        lambda: make_evidence(maker, snapshot=snap, supersedes=second, version=1),
        "pholdings_evidence_version_chk",
    )


# --- event, pilot, batch -------------------------------------------------------------------------


def test_the_event_table_checks_and_uniqueness(snap, maker):
    def event(**over):
        values = {
            "version": 1,
            "action": "CREATED",
            "from_status": "",
            "to_status": "DRAFT",
            "reason": "Opened",
            "content_digest": "",
            "created_at": NOW,
            **over,
        }
        return lambda: SnapshotEvent.objects.create(snapshot=snap, actor=maker, **values)

    event()()
    refused(event(), "pholdings_event_version_uniq")
    refused(event(version=2, action="DELETED"), "pholdings_event_action_chk")
    refused(event(version=2, to_status="GONE"), "pholdings_event_status_chk")
    refused(event(version=2, reason=" "), "pholdings_event_reason_chk")
    refused(event(version=2, content_digest="nothex"), "pholdings_event_digest_chk")


def test_pilot_rows_and_import_batches(rm_client, approver, maker):
    refused(
        lambda: PilotClient.objects.create(
            client=rm_client, approval_ref="  ", approved_by=approver
        ),
        "pholdings_pilot_ref_chk",
    )
    refused(
        lambda: PilotClient.objects.create(
            client=rm_client, approval_ref="A-1", approved_by=approver, status="PAUSED"
        ),
        "pholdings_pilot_status_chk",
    )
    PilotClient.objects.create(client=rm_client, approval_ref="A-1", approved_by=approver)
    refused(
        lambda: PilotClient.objects.create(
            client=rm_client, approval_ref="A-2", approved_by=approver
        ),
        "client_id",  # one pilot row per client
    )
    assert BaselineImportBatch.objects.create(created_by=maker).file_digest == ""
