"""Baseline snapshot services (Phase 2A). SERVICE-ONLY: no API view, no URL and no screen calls
these yet.

Every operation, in this order:
  1. the baseline flag must be exactly True (apps.portfolio_changes.flags.baseline_enabled), else
     BaselineNotEnabled (404-shaped) - nothing is read or written;
  2. the actor must hold the capability the approved operation mapping names (capabilities.py);
  3. the snapshot is locked and its version and state are checked;
  4. the operation is done inside ONE transaction with its own per-operation snapshot actor and
     reason (context.set_context) and, for content writes, the content author
     (context.content_actor).
The database trigger then writes the audit event, and applies the independence set and the digest
rules. Independence is checked here first for a clean error and again by the database.

No pilot client is needed or read: the pilot workflow was cancelled (migration 0003).

Authorship is immutable and written by the database. Creator-only submission and permanent
mandate-reference ownership at first submission are enforced by the database (migration 0005).

NOT built, on purpose: any correction or reassignment of a mandate reference's owner (it raises
MandateOwnershipChangeBlocked: the approving roles are not decided), bulk import execution, and
anything that posts holdings."""

from django.db import IntegrityError, connection, transaction
from django.db.models import F, ProtectedError
from django.utils import timezone

from apps.audit import services as audit
from apps.clients.models import Client
from apps.core.errors import FieldValidationError
from apps.portfolio_changes import flags
from apps.portfolio_changes.models import InvestmentProduct

from . import capabilities, validation
from .context import content_actor, set_context
from .errors import (
    BaselineDigestMismatch,
    BaselineIndependenceError,
    BaselineIntegrityError,
    BaselineMandateConflict,
    BaselineNotAllowed,
    BaselineNotEnabled,
    BaselineNotFound,
    BaselineStateError,
    BaselineVersionConflict,
    MandateOwnershipChangeBlocked,
)
from .models import (
    BaselineSnapshot,
    SnapshotEvidence,
    SnapshotLine,
    SnapshotLineLot,
    SnapshotMandateLine,
)

ENTITY = "portfolio_baseline_snapshot"


# --- gates ----------------------------------------------------------------------------------------


def _gate(actor, operation: str) -> None:
    """The flag first (a disabled feature leaks nothing, not even who may use it), then the
    capability."""
    if not flags.baseline_enabled():
        raise BaselineNotEnabled()
    if not capabilities.may(actor, operation):
        raise BaselineNotAllowed()


def _locked(snapshot_id, version=None) -> BaselineSnapshot:
    snapshot = BaselineSnapshot.objects.select_for_update().filter(pk=snapshot_id).first()
    if snapshot is None:
        raise BaselineNotFound()
    if version is not None and snapshot.version != version:
        raise BaselineVersionConflict()
    return snapshot


def _in_independence_set(snapshot_id, user) -> bool:
    """One source of truth: the database function (creator, every submitter, content authors and
    editors, the import initiator; a pure returner is not in it)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT portfolio_holdings_in_independence_set(%s, %s)", [snapshot_id, user.pk]
        )
        return bool(cursor.fetchone()[0])


def _authorship_unknown(snapshot_id) -> bool:
    """True for a historical snapshot whose content authors could not be reconstructed (the
    database function reads the legacy-provenance table)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT portfolio_holdings_authorship_unknown(%s)", [snapshot_id])
        return bool(cursor.fetchone()[0])


def _require_independent(snapshot_id, actor) -> None:
    if _in_independence_set(snapshot_id, actor):
        raise BaselineIndependenceError()


def _require_status(snapshot, *allowed: str) -> None:
    if snapshot.status not in allowed:
        raise BaselineStateError()


def _require_maker_of(snapshot, actor) -> None:
    if snapshot.created_by_id != actor.pk:
        raise BaselineNotAllowed("Only the maker of a draft works on it.")


def _map_database_error(error: IntegrityError):
    text = str(error)
    if "ownership record" in text:
        raise BaselineMandateConflict() from error
    raise BaselineIntegrityError() from error


def _move(snapshot, actor, to_status: str, reason: str, **fields) -> BaselineSnapshot:
    """One state change: its own actor and reason, version + 1 (the trigger checks both)."""
    reason = set_context(actor, reason)
    try:
        changed = BaselineSnapshot.objects.filter(pk=snapshot.pk, version=snapshot.version).update(
            status=to_status, version=F("version") + 1, updated_at=timezone.now(), **fields
        )
    except IntegrityError as error:
        _map_database_error(error)
    if changed != 1:  # another transaction changed the snapshot first: never report a lost update
        raise BaselineVersionConflict()
    snapshot.refresh_from_db()
    return snapshot


def _audit(action: str, snapshot, actor, reason: str, old_status: str = "") -> None:
    audit.record(
        action=f"portfolio_baseline.{action}",
        entity_type=ENTITY,
        entity_id=snapshot.pk,
        actor=actor,
        old={"status": old_status} if old_status else None,
        new={"status": snapshot.status, "version": snapshot.version},
        extra={"reason": reason, "client": snapshot.client_id},
    )


# --- the maker's operations
# --------------------------------------------------------------------------


@transaction.atomic
def create_draft(
    *, actor, client_id, source_as_of_date, reason, kind="INITIAL", supersedes_id=None
) -> BaselineSnapshot:
    """Open a DRAFT baseline (INITIAL, or a REBASELINE over the client's VERIFIED one). No pilot
    client is required."""
    _gate(actor, "create_draft")
    reason = validation.reason(reason)
    day = validation.as_of_date(source_as_of_date)
    if kind not in ("INITIAL", "REBASELINE"):
        raise FieldValidationError(fields={"kind": ["Choose INITIAL or REBASELINE."]})
    client = Client.objects.filter(pk=client_id).first()
    if client is None:
        raise FieldValidationError(fields={"client": ["Choose an existing client."]})
    if kind == "INITIAL":
        supersedes_id = None
    set_context(actor, reason)
    try:
        snapshot = BaselineSnapshot.objects.create(
            client=client,
            kind=kind,
            supersedes_id=supersedes_id,
            source_as_of_date=day,
            created_by=actor,
            updated_by=actor,
            last_reason=reason,
        )
    except IntegrityError as error:
        _map_database_error(error)
    snapshot.refresh_from_db()
    _audit("created", snapshot, actor, reason)
    return snapshot


@transaction.atomic
def revise_source_date(
    *, actor, snapshot_id, version, source_as_of_date, reason
) -> BaselineSnapshot:
    _gate(actor, "revise_source_date")
    reason = validation.reason(reason)
    day = validation.as_of_date(source_as_of_date)
    snapshot = _locked(snapshot_id, version)
    _require_status(snapshot, "DRAFT")
    _require_maker_of(snapshot, actor)
    old = snapshot.status
    snapshot = _move(snapshot, actor, "DRAFT", reason, source_as_of_date=day)
    _audit("revised", snapshot, actor, reason, old)
    return snapshot


def _draft_for_content(actor, snapshot_id, operation: str) -> BaselineSnapshot:
    _gate(actor, operation)
    snapshot = _locked(snapshot_id)
    _require_status(snapshot, "DRAFT")
    _require_maker_of(snapshot, actor)
    return snapshot


def _guarded(write):
    """Run a content write, mapping a database refusal to a controlled error."""
    try:
        return write()
    except ProtectedError as error:  # evidence is append-only and still points at it
        raise BaselineStateError(
            "This item has evidence recorded against it and cannot be removed."
        ) from error
    except IntegrityError as error:
        _map_database_error(error)


@transaction.atomic
def add_line(
    *,
    actor,
    snapshot_id,
    product_id,
    identifier_kind,
    identifier_value,
    holding_basis="DISPLAY_VALUE",
    reported_value=None,
    total_units=None,
) -> SnapshotLine:
    """A product-level baseline line: a product, its identifier and an OPTIONAL amount (None = not
    available, never zero). UNITS (legacy, lots and units) remains accepted but is not needed."""
    snapshot = _draft_for_content(actor, snapshot_id, "add_line")
    product = InvestmentProduct.objects.filter(pk=product_id, is_active=True).first()
    if product is None:
        raise FieldValidationError(fields={"product": ["Choose an active product."]})
    if identifier_kind not in validation.IDENTIFIER_KINDS:
        raise FieldValidationError(fields={"identifier_kind": ["Choose a valid kind."]})
    if holding_basis not in ("UNITS", "DISPLAY_VALUE"):
        raise FieldValidationError(fields={"holding_basis": ["Choose UNITS or DISPLAY_VALUE."]})
    key = validation.identifier_key(identifier_value)
    units = None
    if holding_basis == "UNITS":
        units = validation.units(total_units, "total_units")
        if reported_value is None:
            raise FieldValidationError(fields={"reported_value": ["A units line needs its value."]})
    amount = None if reported_value is None else validation.money(reported_value, "reported_value")
    with content_actor(actor):
        line = _guarded(
            lambda: SnapshotLine.objects.create(
                snapshot=snapshot,
                product=product,
                identifier_kind=identifier_kind,
                identifier_value=identifier_value,
                identifier_key=key,
                holding_basis=holding_basis,
                reported_value=amount,
                total_units=units,
            )
        )
    return line


@transaction.atomic
def remove_line(*, actor, snapshot_id, line_id) -> None:
    snapshot = _draft_for_content(actor, snapshot_id, "remove_line")
    line = SnapshotLine.objects.filter(pk=line_id, snapshot=snapshot).first()
    if line is None:
        raise BaselineNotFound()
    with content_actor(actor):
        _guarded(lambda: [lot.delete() for lot in line.lots.all()])
        _guarded(line.delete)


@transaction.atomic
def add_lot(
    *,
    actor,
    snapshot_id,
    line_id,
    lot_no,
    units,
    value,
    acquired_on,
    lock_in_state,
    lock_in_until=None,
) -> SnapshotLineLot:
    snapshot = _draft_for_content(actor, snapshot_id, "add_lot")
    line = SnapshotLine.objects.filter(pk=line_id, snapshot=snapshot).first()
    if line is None:
        raise BaselineNotFound()
    if lock_in_state not in validation.LOCK_IN_STATES:
        raise FieldValidationError(fields={"lock_in_state": ["Choose a valid lock-in state."]})
    with content_actor(actor):
        return _guarded(
            lambda: SnapshotLineLot.objects.create(
                line=line,
                lot_no=lot_no,
                units=validation.units(units),
                value=validation.money(value),
                acquired_on=acquired_on,
                lock_in_state=lock_in_state,
                lock_in_until=lock_in_until,
            )
        )


@transaction.atomic
def remove_lot(*, actor, snapshot_id, lot_id) -> None:
    snapshot = _draft_for_content(actor, snapshot_id, "remove_lot")
    lot = SnapshotLineLot.objects.filter(pk=lot_id, line__snapshot=snapshot).first()
    if lot is None:
        raise BaselineNotFound()
    with content_actor(actor):
        _guarded(lot.delete)


@transaction.atomic
def add_mandate_line(
    *,
    actor,
    snapshot_id,
    product_id,
    mandate_reference,
    amount,
    frequency_code,
    start_date,
    source_status,
    frequency_label="",
    end_date=None,
    active_as_of_asserted=False,
) -> SnapshotMandateLine:
    """Opening a mandate line never claims the reference: ownership is decided at FIRST SUBMISSION,
    so a draft may be opened freely (and discarded) without blocking anyone."""
    snapshot = _draft_for_content(actor, snapshot_id, "add_mandate_line")
    product = InvestmentProduct.objects.filter(pk=product_id, is_active=True).first()
    if product is None:
        raise FieldValidationError(fields={"product": ["Choose an active product."]})
    key = validation.reference_key(mandate_reference)
    with content_actor(actor):
        return _guarded(
            lambda: SnapshotMandateLine.objects.create(
                snapshot=snapshot,
                product=product,
                provider_key=validation.provider_key(product.provider),
                mandate_reference=mandate_reference,
                reference_key=key,
                amount=validation.money(amount, "amount"),
                frequency_code=frequency_code,
                frequency_label=frequency_label,
                start_date=start_date,
                end_date=end_date,
                source_status=source_status,
                active_as_of_asserted=bool(active_as_of_asserted),
            )
        )


@transaction.atomic
def remove_mandate_line(*, actor, snapshot_id, mandate_line_id) -> None:
    snapshot = _draft_for_content(actor, snapshot_id, "remove_mandate_line")
    mandate = SnapshotMandateLine.objects.filter(pk=mandate_line_id, snapshot=snapshot).first()
    if mandate is None:
        raise BaselineNotFound()
    with content_actor(actor):
        _guarded(mandate.delete)


@transaction.atomic
def add_evidence(
    *,
    actor,
    snapshot_id,
    kind,
    reference,
    snapshot_target=False,
    line_id=None,
    lot_id=None,
    mandate_line_id=None,
    supersedes_id=None,
    version=1,
) -> SnapshotEvidence:
    """Evidence is append-only; a correction is a new row that supersedes the old one."""
    snapshot = _draft_for_content(actor, snapshot_id, "add_evidence")
    if kind not in validation.EVIDENCE_KINDS:
        raise FieldValidationError(fields={"kind": ["Choose a valid evidence kind."]})
    reference = (reference or "").strip(validation.ASCII_WS)
    if not reference or len(reference) > validation.EVIDENCE_MAX:
        raise FieldValidationError(fields={"reference": ["Give the evidence reference."]})
    with content_actor(actor):
        return _guarded(
            lambda: SnapshotEvidence.objects.create(
                snapshot=snapshot if snapshot_target else None,
                line_id=line_id,
                lot_id=lot_id,
                mandate_line_id=mandate_line_id,
                kind=kind,
                reference=reference,
                supersedes_id=supersedes_id,
                version=version,
                created_by=actor,
            )
        )


@transaction.atomic
def declare_no_holdings(*, actor, snapshot_id, reference) -> SnapshotEvidence:
    """The Maker's explicit assertion that the client holds NOTHING (becomes VERIFIED_ZERO once an
    independent Verifier verifies the snapshot). `reference` names the supporting source and is kept
    as evidence. Only on a draft with no line and no mandate line; the database enforces it both
    ways.
    A blank snapshot is never zero: without this declaration an empty snapshot cannot be
    submitted."""
    snapshot = _draft_for_content(actor, snapshot_id, "declare_no_holdings")
    reference = (reference or "").strip(validation.ASCII_WS)
    if not reference or len(reference) > validation.EVIDENCE_MAX:
        raise FieldValidationError(
            fields={"reference": ["Name the source that supports the no-holdings declaration."]}
        )
    if snapshot.lines.exists() or snapshot.mandate_lines.exists():
        raise BaselineStateError(
            "A snapshot that has lines or mandate lines cannot declare no holdings."
        )
    with content_actor(actor):
        return _guarded(
            lambda: SnapshotEvidence.objects.create(
                snapshot=snapshot, kind="NO_HOLDINGS", reference=reference, created_by=actor
            )
        )


@transaction.atomic
def submit(*, actor, snapshot_id, version, reason) -> BaselineSnapshot:
    """DRAFT -> PENDING. Only the maker submits. The database claims the mandate references for the
    client (permanent ownership at FIRST submission), computes the v2 digest, and refuses if the
    snapshot is incomplete at commit."""
    _gate(actor, "submit")
    reason = validation.reason(reason)
    snapshot = _locked(snapshot_id, version)
    _require_status(snapshot, "DRAFT")
    _require_maker_of(snapshot, actor)
    old = snapshot.status
    snapshot = _move(snapshot, actor, "PENDING", reason)
    _audit("submitted", snapshot, actor, reason, old)
    return snapshot


@transaction.atomic
def withdraw(*, actor, snapshot_id, version, reason) -> BaselineSnapshot:
    _gate(actor, "withdraw")
    reason = validation.reason(reason)
    snapshot = _locked(snapshot_id, version)
    _require_status(snapshot, "DRAFT")
    _require_maker_of(snapshot, actor)
    old = snapshot.status
    snapshot = _move(snapshot, actor, "WITHDRAWN", reason)
    _audit("withdrawn", snapshot, actor, reason, old)
    return snapshot


# --- the reviewer's operations
# --------------------------------------------------------------------------


@transaction.atomic
def return_to_draft(*, actor, snapshot_id, version, reason) -> BaselineSnapshot:
    """PENDING -> DRAFT. Only an eligible verifier (capability) may return, and never the creator
    (maker) or the submitter of the snapshot - nothing more: a content author who is neither is not
    refused here. A returner is not added to the independence set by returning alone, so the same
    person may verify after the maker resubmits, if otherwise eligible."""
    _gate(actor, "return_to_draft")
    reason = validation.reason(reason)
    snapshot = _locked(snapshot_id, version)
    _require_status(snapshot, "PENDING")
    if actor.pk in (snapshot.created_by_id, snapshot.submitted_by_id):
        raise BaselineIndependenceError(
            "You made or submitted this baseline, so you cannot return it."
        )
    old = snapshot.status
    snapshot = _move(snapshot, actor, "DRAFT", reason)
    _audit("returned", snapshot, actor, reason, old)
    return snapshot


@transaction.atomic
def reject(*, actor, snapshot_id, version, reason) -> BaselineSnapshot:
    _gate(actor, "reject")
    reason = validation.reason(reason)
    snapshot = _locked(snapshot_id, version)
    _require_status(snapshot, "PENDING")
    _require_independent(snapshot.pk, actor)
    old = snapshot.status
    snapshot = _move(snapshot, actor, "REJECTED", reason)
    _audit("rejected", snapshot, actor, reason, old)
    return snapshot


@transaction.atomic
def verify(*, actor, snapshot_id, version, seen_digest, reason) -> BaselineSnapshot:
    """PENDING -> VERIFIED. `seen_digest` is the digest the verifier was shown; it must equal the
    submitted one (the database re-checks it and re-hashes the content).

    A REBASELINE is verified FIRST, then its predecessor is superseded, both in this one transaction
    (the approved order). Between the two statements two rows are VERIFIED; the deferred database
    checks at COMMIT (one verified baseline per client, predecessor superseded, superseded baseline
    has a verified successor) make the pair all-or-nothing. The audit trail reads VERIFIED then
    SUPERSEDED."""
    _gate(actor, "verify")
    reason = validation.reason(reason)
    peek = BaselineSnapshot.objects.filter(pk=snapshot_id).values("client_id", "kind").first()
    if peek is not None and peek["kind"] == "REBASELINE":
        # the client-level lock Accept All and every execution take, FIRST; then a pending
        # Operations task refuses the rebaseline (the database re-checks it at the verification)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                [f"pholdings_client:{peek['client_id']}"],
            )
        from apps.portfolio_changes.models import ProductChangeTask

        if (
            ProductChangeTask.objects.filter(client_id=peek["client_id"])
            .exclude(status__in=["EXECUTED", "CANCELLED"])
            .exists()
        ):
            raise BaselineStateError(
                "A rebaseline cannot start while the client's approved Operations tasks are "
                "not yet "
                "executed. Let those tasks reach a resolved execution state first; an "
                "executed task "
                "whose independent review is still pending does not block it."
            )
    snapshot = _locked(snapshot_id, version)
    _require_status(snapshot, "PENDING")
    if _authorship_unknown(snapshot.pk):
        raise BaselineStateError(
            "The authorship of this historical baseline cannot be reconstructed, so it cannot be "
            "verified until the owner decides how to handle it."
        )
    _require_independent(snapshot.pk, actor)
    if (seen_digest or "") != snapshot.content_digest:
        raise BaselineDigestMismatch()
    predecessor = None
    if snapshot.kind == "REBASELINE":
        predecessor = _locked(snapshot.supersedes_id)
        _require_status(predecessor, "VERIFIED")
    old = snapshot.status
    snapshot = _move(snapshot, actor, "VERIFIED", reason, verified_digest=seen_digest)
    _audit("verified", snapshot, actor, reason, old)
    if predecessor is not None:
        old_pred = predecessor.status
        predecessor = _move(predecessor, actor, "SUPERSEDED", f"Superseded by rebaseline: {reason}")
        _audit("superseded", predecessor, actor, reason, old_pred)
    return snapshot


# --- correction / reassignment of mandate-reference ownership: NOT AVAILABLE
# -----------------------------


def correct_mandate_reference_owner(*args, **kwargs):
    """Blocked: the roles that would approve a correction are not decided. Raises always."""
    raise MandateOwnershipChangeBlocked()


def reassign_mandate_reference_owner(*args, **kwargs):
    """Blocked: the roles that would approve a reassignment are not decided. Raises always."""
    raise MandateOwnershipChangeBlocked()


def get_provenance(snapshot_id) -> dict:
    """Read-only. Whether the content authorship of a snapshot is fully recorded. A snapshot that
    existed before immutable authorship (migration 0005) is kept exactly as it was - a VERIFIED one
    stays VERIFIED - and is reported here as INCOMPLETE; an open one cannot be verified."""
    incomplete = _authorship_unknown(snapshot_id)
    return {
        "snapshot_id": snapshot_id,
        "provenance": "INCOMPLETE_HISTORICAL" if incomplete else "COMPLETE",
        "can_be_verified": not incomplete,
    }
