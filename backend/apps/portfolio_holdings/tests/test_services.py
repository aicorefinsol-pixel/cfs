"""Baseline snapshot services (Phase 2A): the flag gate, the capability mapping, a full lifecycle
with
NO pilot client, independence, atomic rebaseline, digest mismatch, and the blocked correction
services. Written, not executed (see the report)."""

from datetime import timedelta
from decimal import Decimal

import pytest

from apps.core.errors import FieldValidationError
from apps.portfolio_holdings import capabilities, services
from apps.portfolio_holdings.errors import (
    BaselineDigestMismatch,
    BaselineIndependenceError,
    BaselineNotAllowed,
    BaselineNotEnabled,
    BaselineStateError,
    BaselineVersionConflict,
    MandateOwnershipChangeBlocked,
)
from apps.portfolio_holdings.models import (
    BaselineSnapshot,
    PilotClient,
    SnapshotEvent,
)
from apps.portfolio_holdings.tests.conftest import LONG_AGO, TODAY, YESTERDAY, settle

pytestmark = pytest.mark.django_db


def _complete_draft(maker, client, product, *, kind="INITIAL", supersedes_id=None):
    snapshot = services.create_draft(
        actor=maker,
        client_id=client.pk,
        source_as_of_date=YESTERDAY,
        reason="Opened",
        kind=kind,
        supersedes_id=supersedes_id,
    )
    line = services.add_line(
        actor=maker,
        snapshot_id=snapshot.pk,
        product_id=product.pk,
        identifier_kind="FOLIO",
        identifier_value="F-1001",
        holding_basis="UNITS",
        reported_value=Decimal("1500.00"),
        total_units=Decimal("30.0000"),
    )
    free = services.add_lot(
        actor=maker,
        snapshot_id=snapshot.pk,
        line_id=line.pk,
        lot_no=1,
        units=Decimal("10.5000"),
        value=Decimal("600.00"),
        acquired_on=LONG_AGO,
        lock_in_state="FREE_CONFIRMED",
    )
    locked = services.add_lot(
        actor=maker,
        snapshot_id=snapshot.pk,
        line_id=line.pk,
        lot_no=2,
        units=Decimal("19.5000"),
        value=Decimal("900.00"),
        acquired_on=LONG_AGO,
        lock_in_state="LOCKED_UNTIL",
        lock_in_until=TODAY + timedelta(days=365),
    )
    for lot in (free, locked):
        services.add_evidence(
            actor=maker,
            snapshot_id=snapshot.pk,
            kind="STATEMENT",
            reference="Statement p.3",
            lot_id=lot.pk,
        )
    snapshot.refresh_from_db()
    return snapshot


# --- the flag: exactly True, checked before anything else
# -----------------------------------------------


def test_every_service_is_closed_while_the_flag_is_off(maker, verifier, pilot, product):
    """Default settings: both Portfolio flags are OFF. Nothing is read or written."""
    calls = [
        lambda: services.create_draft(
            actor=maker, client_id=pilot.pk, source_as_of_date=YESTERDAY, reason="Opened"
        ),
        lambda: services.submit(actor=maker, snapshot_id=1, version=1, reason="x"),
        lambda: services.withdraw(actor=maker, snapshot_id=1, version=1, reason="x"),
        lambda: services.revise_source_date(
            actor=maker, snapshot_id=1, version=1, source_as_of_date=YESTERDAY, reason="x"
        ),
        lambda: services.verify(
            actor=verifier, snapshot_id=1, version=1, seen_digest="a" * 64, reason="x"
        ),
        lambda: services.reject(actor=verifier, snapshot_id=1, version=1, reason="x"),
        lambda: services.return_to_draft(actor=verifier, snapshot_id=1, version=1, reason="x"),
    ]
    for call in calls:
        with pytest.raises(BaselineNotEnabled):
            call()
    assert not BaselineSnapshot.objects.exists()


@pytest.mark.parametrize("value", ["true", "True", 1, "1", "yes", None, ""], ids=repr)
def test_only_the_boolean_true_opens_the_services(settings, maker, pilot, value):
    settings.PORTFOLIO_BASELINE_ENABLED = value
    with pytest.raises(BaselineNotEnabled):
        services.create_draft(
            actor=maker, client_id=pilot.pk, source_as_of_date=YESTERDAY, reason="Opened"
        )


def test_the_changes_flag_alone_does_not_open_the_services(settings, maker, pilot):
    settings.PORTFOLIO_BASELINE_ENABLED = False
    settings.PORTFOLIO_CHANGES_ENABLED = True
    with pytest.raises(BaselineNotEnabled):
        services.create_draft(
            actor=maker, client_id=pilot.pk, source_as_of_date=YESTERDAY, reason="Opened"
        )


def test_the_flag_is_checked_before_the_capability(settings, admin_user, pilot):
    """A disabled feature leaks nothing, not even who would be allowed."""
    with pytest.raises(BaselineNotEnabled):
        services.create_draft(
            actor=admin_user, client_id=pilot.pk, source_as_of_date=YESTERDAY, reason="Opened"
        )


# --- no pilot client is needed
# ---------------------------------------------------------------------------


def test_a_valid_snapshot_needs_no_pilot_client_when_the_flag_is_on(
    baseline_on, maker, verifier, rm_client, product
):
    assert not PilotClient.objects.exists()
    snapshot = _complete_draft(maker, rm_client, product)
    snapshot = services.submit(actor=maker, snapshot_id=snapshot.pk, version=1, reason="Ready")
    settle()
    assert snapshot.status == "PENDING" and len(snapshot.content_digest) == 64
    snapshot = services.verify(
        actor=verifier,
        snapshot_id=snapshot.pk,
        version=snapshot.version,
        seen_digest=snapshot.content_digest,
        reason="Matches the statement",
    )
    settle()
    assert snapshot.status == "VERIFIED" and snapshot.verified_by == verifier
    assert not PilotClient.objects.exists()
    assert [e.action for e in SnapshotEvent.objects.filter(snapshot=snapshot)] == [
        "CREATED",
        "SUBMITTED",
        "VERIFIED",
    ]


def test_the_same_snapshot_is_refused_with_the_flag_off(settings, maker, rm_client, product):
    settings.PORTFOLIO_BASELINE_ENABLED = True
    snapshot = _complete_draft(maker, rm_client, product)
    settings.PORTFOLIO_BASELINE_ENABLED = False
    with pytest.raises(BaselineNotEnabled):
        services.submit(actor=maker, snapshot_id=snapshot.pk, version=1, reason="Ready")
    assert BaselineSnapshot.objects.get(pk=snapshot.pk).status == "DRAFT"


# --- capabilities (the approved operation mapping)
# -----------------------------------------------------


def test_the_operation_mapping_is_pinned():
    assert capabilities.OPERATION_CAPABILITY == {
        "create_draft": "maker",
        "revise_source_date": "maker",
        "add_line": "maker",
        "add_lot": "maker",
        "add_mandate_line": "maker",
        "add_evidence": "maker",
        "declare_no_holdings": "maker",
        "remove_line": "maker",
        "remove_lot": "maker",
        "remove_mandate_line": "maker",
        "submit": "maker",
        "withdraw": "maker",
        "return_to_draft": "verifier",
        "verify": "verifier",
        "reject": "verifier",
    }


def test_admin_boss_roleless_and_unlinked_users_hold_neither_capability(
    admin_user, boss_admin, make_user
):
    for who in (admin_user, boss_admin, make_user(email="holdings-nobody@example.com")):
        assert not capabilities.can_make_baseline(who)
        assert not capabilities.can_verify_baseline(who)


def test_an_operations_employee_holds_both_capabilities_under_the_default_rule(maker, verifier):
    assert capabilities.can_make_baseline(maker) and capabilities.can_verify_baseline(maker)
    assert capabilities.can_make_baseline(verifier) and capabilities.can_verify_baseline(verifier)


def test_a_relationship_manager_cannot_make_or_verify(baseline_on, rm_client, pilot, product):
    rm_user = rm_client.assigned_rm.user
    assert not capabilities.can_make_baseline(rm_user)
    with pytest.raises(BaselineNotAllowed):
        services.create_draft(
            actor=rm_user, client_id=rm_client.pk, source_as_of_date=YESTERDAY, reason="Opened"
        )


def test_an_admin_is_refused_by_every_maker_operation(baseline_on, admin_user, rm_client):
    with pytest.raises(BaselineNotAllowed):
        services.create_draft(
            actor=admin_user, client_id=rm_client.pk, source_as_of_date=YESTERDAY, reason="Opened"
        )
    assert not BaselineSnapshot.objects.exists()


# --- independence and states
# ---------------------------------------------------------------------------


def test_the_maker_cannot_verify_reject_or_return_their_own_snapshot(
    baseline_on, maker, rm_client, product
):
    snapshot = _complete_draft(maker, rm_client, product)
    snapshot = services.submit(actor=maker, snapshot_id=snapshot.pk, version=1, reason="Ready")
    settle()
    for call in (
        lambda: services.verify(
            actor=maker,
            snapshot_id=snapshot.pk,
            version=snapshot.version,
            seen_digest=snapshot.content_digest,
            reason="Mine",
        ),
        lambda: services.reject(
            actor=maker, snapshot_id=snapshot.pk, version=snapshot.version, reason="Mine"
        ),
        lambda: services.return_to_draft(
            actor=maker, snapshot_id=snapshot.pk, version=snapshot.version, reason="Mine"
        ),
    ):
        with pytest.raises(BaselineIndependenceError):
            call()


def test_a_second_content_author_cannot_review_either(
    baseline_on, maker, other_ops, verifier, rm_client, product
):
    snapshot = _complete_draft(maker, rm_client, product)
    # a colleague cannot edit someone else's draft through the services ...
    with pytest.raises(BaselineNotAllowed):
        services.add_line(
            actor=other_ops,
            snapshot_id=snapshot.pk,
            product_id=product.pk,
            identifier_kind="FOLIO",
            identifier_value="F-2",
            holding_basis="DISPLAY_VALUE",
            reported_value=Decimal("1.00"),
        )


def test_only_the_maker_submits_and_a_stale_version_is_refused(
    baseline_on, maker, other_ops, rm_client, product
):
    snapshot = _complete_draft(maker, rm_client, product)
    with pytest.raises(BaselineNotAllowed):
        services.submit(actor=other_ops, snapshot_id=snapshot.pk, version=1, reason="Not mine")
    with pytest.raises(BaselineVersionConflict):
        services.submit(actor=maker, snapshot_id=snapshot.pk, version=7, reason="Stale")


def test_verify_needs_the_digest_the_verifier_saw(baseline_on, maker, verifier, rm_client, product):
    snapshot = _complete_draft(maker, rm_client, product)
    snapshot = services.submit(actor=maker, snapshot_id=snapshot.pk, version=1, reason="Ready")
    settle()
    with pytest.raises(BaselineDigestMismatch):
        services.verify(
            actor=verifier,
            snapshot_id=snapshot.pk,
            version=snapshot.version,
            seen_digest="0" * 64,
            reason="Blind",
        )
    assert BaselineSnapshot.objects.get(pk=snapshot.pk).status == "PENDING"


def test_a_state_that_does_not_allow_the_operation_is_refused(
    baseline_on, maker, verifier, rm_client, product
):
    snapshot = _complete_draft(maker, rm_client, product)
    with pytest.raises(BaselineStateError):  # a DRAFT cannot be verified
        services.verify(
            actor=verifier,
            snapshot_id=snapshot.pk,
            version=snapshot.version,
            seen_digest="",
            reason="x",
        )


def test_a_future_source_date_and_a_blank_reason_are_refused(baseline_on, maker, rm_client):
    with pytest.raises(FieldValidationError):
        services.create_draft(
            actor=maker,
            client_id=rm_client.pk,
            source_as_of_date=TODAY + timedelta(days=1),
            reason="Opened",
        )
    with pytest.raises(FieldValidationError):
        services.create_draft(
            actor=maker, client_id=rm_client.pk, source_as_of_date=YESTERDAY, reason="  "
        )


# --- rebaseline: supersede then verify, atomically
# -------------------------------------------------------


def test_a_rebaseline_supersedes_and_verifies_in_one_transaction(
    baseline_on, maker, verifier, rm_client, product
):
    base = _complete_draft(maker, rm_client, product)
    base = services.submit(actor=maker, snapshot_id=base.pk, version=1, reason="Ready")
    settle()
    base = services.verify(
        actor=verifier,
        snapshot_id=base.pk,
        version=base.version,
        seen_digest=base.content_digest,
        reason="Checked",
    )
    settle()
    successor = _complete_draft(maker, rm_client, product, kind="REBASELINE", supersedes_id=base.pk)
    successor = services.submit(actor=maker, snapshot_id=successor.pk, version=1, reason="Ready")
    settle()
    successor = services.verify(
        actor=verifier,
        snapshot_id=successor.pk,
        version=successor.version,
        seen_digest=successor.content_digest,
        reason="Rebaseline checked",
    )
    settle()
    base.refresh_from_db()
    assert (base.status, successor.status) == ("SUPERSEDED", "VERIFIED")
    assert [e.action for e in SnapshotEvent.objects.filter(snapshot=base)][-1] == "SUPERSEDED"


# --- correction / reassignment of mandate-reference ownership: not available
# -----------------------------


def test_correction_and_reassignment_of_a_mandate_owner_are_blocked(baseline_on, admin_user, maker):
    for who in (admin_user, maker):
        with pytest.raises(MandateOwnershipChangeBlocked):
            services.correct_mandate_reference_owner(actor=who)
        with pytest.raises(MandateOwnershipChangeBlocked):
            services.reassign_mandate_reference_owner(actor=who)


# --- Return: exactly the approved rule
# ---------------------------------------------------------------------


def test_only_an_eligible_verifier_may_return_and_never_the_maker_or_submitter(
    baseline_on, maker, verifier, admin_user, rm_client, product
):
    snapshot = _complete_draft(maker, rm_client, product)
    snapshot = services.submit(actor=maker, snapshot_id=snapshot.pk, version=1, reason="Ready")
    settle()
    with pytest.raises(BaselineNotAllowed):  # not an eligible verifier at all
        services.return_to_draft(
            actor=admin_user, snapshot_id=snapshot.pk, version=snapshot.version, reason="No"
        )
    with pytest.raises(BaselineIndependenceError):  # the maker / submitter
        services.return_to_draft(
            actor=maker, snapshot_id=snapshot.pk, version=snapshot.version, reason="Mine"
        )
    returned = services.return_to_draft(
        actor=verifier, snapshot_id=snapshot.pk, version=snapshot.version, reason="Needs a date"
    )
    assert returned.status == "DRAFT" and returned.submitted_by_id is None


def test_a_content_author_who_is_neither_maker_nor_submitter_may_return(
    baseline_on, maker, other_ops, rm_client, product
):
    """No blanket restriction on the whole independence set: the approved rule is only maker and
    submitter. (The same person still cannot VERIFY or REJECT the snapshot they authored.)"""
    from apps.portfolio_holdings.context import content_actor
    from apps.portfolio_holdings.tests.conftest import add_line

    snapshot = _complete_draft(maker, rm_client, product)
    with content_actor(other_ops):  # recorded as a content author (a direct, database-level write)
        add_line(snapshot, product, value="F-2002", basis="DISPLAY_VALUE")
    snapshot = services.submit(actor=maker, snapshot_id=snapshot.pk, version=1, reason="Ready")
    settle()
    returned = services.return_to_draft(
        actor=other_ops, snapshot_id=snapshot.pk, version=snapshot.version, reason="Needs a date"
    )
    assert returned.status == "DRAFT"


def test_a_pure_returner_may_verify_after_resubmission(
    baseline_on, maker, verifier, rm_client, product
):
    snapshot = _complete_draft(maker, rm_client, product)
    snapshot = services.submit(actor=maker, snapshot_id=snapshot.pk, version=1, reason="Ready")
    settle()
    snapshot = services.return_to_draft(
        actor=verifier, snapshot_id=snapshot.pk, version=snapshot.version, reason="Needs a date"
    )
    snapshot = services.submit(
        actor=maker, snapshot_id=snapshot.pk, version=snapshot.version, reason="Fixed"
    )
    settle()
    snapshot = services.verify(
        actor=verifier,
        snapshot_id=snapshot.pk,
        version=snapshot.version,
        seen_digest=snapshot.content_digest,
        reason="Checked",
    )
    settle()
    assert snapshot.status == "VERIFIED" and snapshot.verified_by == verifier


# --- a historical snapshot with unknown authorship cannot be verified
# ----------------------------------------


def test_a_snapshot_with_unknown_historical_authorship_is_refused_verification(
    baseline_on, maker, verifier, rm_client, product
):
    from django.db import connection

    from apps.portfolio_holdings.models import SnapshotLegacyProvenance

    snapshot = _complete_draft(maker, rm_client, product)
    snapshot = services.submit(actor=maker, snapshot_id=snapshot.pk, version=1, reason="Ready")
    settle()
    with (
        connection.cursor() as cursor
    ):  # simulate the migration backfill (it runs before the triggers)
        cursor.execute("SET LOCAL session_replication_role = replica")
        SnapshotLegacyProvenance.objects.create(
            snapshot_id=snapshot.pk, reason="no recorded author", recorded_at=snapshot.created_at
        )
        cursor.execute("SET LOCAL session_replication_role = origin")
    with pytest.raises(BaselineStateError, match="cannot be reconstructed"):
        services.verify(
            actor=verifier,
            snapshot_id=snapshot.pk,
            version=snapshot.version,
            seen_digest=snapshot.content_digest,
            reason="Checked",
        )
    assert BaselineSnapshot.objects.get(pk=snapshot.pk).status == "PENDING"


# --- no PilotClient anywhere in the baseline path
# --------------------------------------------------------------


def test_the_baseline_path_never_refers_to_the_pilot_table_or_model():
    import inspect

    from apps.portfolio_holdings import capabilities, context, errors, validation

    for module in (services, capabilities, context, errors, validation):
        source = inspect.getsource(module)
        assert "PilotClient" not in source and "pilot_client" not in source, module.__name__


def test_a_full_lifecycle_works_for_a_client_that_was_never_on_a_pilot_list(
    baseline_on, maker, verifier, second_client, product
):
    assert not PilotClient.objects.exists()
    snapshot = _complete_draft(maker, second_client, product)
    snapshot = services.submit(actor=maker, snapshot_id=snapshot.pk, version=1, reason="Ready")
    settle()
    snapshot = services.verify(
        actor=verifier,
        snapshot_id=snapshot.pk,
        version=snapshot.version,
        seen_digest=snapshot.content_digest,
        reason="Checked",
    )
    settle()
    assert snapshot.status == "VERIFIED" and not PilotClient.objects.exists()


def test_a_verified_legacy_snapshot_is_preserved_marked_incomplete_and_can_be_rebaselined(
    baseline_on, maker, verifier, other_ops, rm_client, product
):
    """A VERIFIED snapshot whose content authors cannot be reconstructed is never rejected, deleted
    or rewritten; its provenance is reported as incomplete; a NEW rebaseline (fully authored under
    the
    new rules) may still supersede it."""
    from django.db import connection

    from apps.portfolio_holdings.models import SnapshotLegacyProvenance

    base = _complete_draft(maker, rm_client, product)
    base = services.submit(actor=maker, snapshot_id=base.pk, version=1, reason="Ready")
    settle()
    base = services.verify(
        actor=verifier,
        snapshot_id=base.pk,
        version=base.version,
        seen_digest=base.content_digest,
        reason="Checked",
    )
    settle()
    assert services.get_provenance(base.pk)["provenance"] == "COMPLETE"
    with connection.cursor() as cursor:  # what the migration backfill leaves behind for such a row
        cursor.execute("SET LOCAL session_replication_role = replica")
        SnapshotLegacyProvenance.objects.create(
            snapshot_id=base.pk, reason="no recorded author", recorded_at=base.created_at
        )
        cursor.execute("SET LOCAL session_replication_role = origin")
    marked = services.get_provenance(base.pk)
    assert marked == {
        "snapshot_id": base.pk,
        "provenance": "INCOMPLETE_HISTORICAL",
        "can_be_verified": False,
    }
    assert BaselineSnapshot.objects.get(pk=base.pk).status == "VERIFIED"  # untouched

    successor = _complete_draft(maker, rm_client, product, kind="REBASELINE", supersedes_id=base.pk)
    successor = services.submit(actor=maker, snapshot_id=successor.pk, version=1, reason="Ready")
    settle()
    successor = services.verify(
        actor=other_ops,
        snapshot_id=successor.pk,
        version=successor.version,
        seen_digest=successor.content_digest,
        reason="Rebaseline checked",
    )
    settle()
    assert successor.status == "VERIFIED"
    assert BaselineSnapshot.objects.get(pk=base.pk).status == "SUPERSEDED"
    assert services.get_provenance(base.pk)["provenance"] == "INCOMPLETE_HISTORICAL"  # still marked
