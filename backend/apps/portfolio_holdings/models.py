"""Client Portfolio Holdings Baseline - Phase 2A: the snapshot foundation.

Operations drafts a baseline snapshot of one client's verified-to-be holdings (lines, lots and SIP
mandate lines, each backed by evidence references); a DIFFERENT eligible Operations member
verifies it (later phases post holdings from a verified snapshot). Nothing here is switchable and
nothing here touches the official Portfolio Metric tables.

Position identity of a line: (client, Product Master record, identifier kind, identifier key). The
identifier VALUE keeps its original text; the KEY trims outer whitespace only and keeps the case.
The acquisition date belongs to a LOT, never to the identity. holding_basis is UNITS (lots, folio
holdings only) or DISPLAY_VALUE (no lots, shown only); product type never authorizes switching.

Evidence references its target (snapshot, line, lot or mandate line) and is append-only: a new
row supersedes an older one of the same target and kind. Required evidence (lock-in, mandate
assertion) is checked by a deferred constraint trigger on the snapshot.

The CHECK constraints and every trigger are SQL in the migrations (0001 / 0002), not Django
constraints; partial UNIQUE indexes are model constraints. Exact decimals: units NUMERIC(20,4),
INR values NUMERIC(18,2), never rounded (fields.ExactDecimalField)."""

from django.conf import settings
from django.db import models
from django.db.models import Q

from .fields import ExactDecimalField, UncappedExactDecimalField

USER = settings.AUTH_USER_MODEL


class SnapshotKind(models.TextChoices):
    INITIAL = "INITIAL", "Initial baseline"
    REBASELINE = "REBASELINE", "Rebaseline"


class SnapshotStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    PENDING = "PENDING", "Pending verification"
    VERIFIED = "VERIFIED", "Verified"
    REJECTED = "REJECTED", "Rejected"
    WITHDRAWN = "WITHDRAWN", "Withdrawn"
    SUPERSEDED = "SUPERSEDED", "Superseded"


class IdentifierKind(models.TextChoices):
    FOLIO = "FOLIO", "Folio"
    ACCOUNT = "ACCOUNT", "Account"
    POLICY = "POLICY", "Policy"
    LOAN = "LOAN", "Loan"  # a liability, never summed with assets


class HoldingBasis(models.TextChoices):
    UNITS = "UNITS", "Units"  # exact units in lots; folio holdings only
    DISPLAY_VALUE = "DISPLAY_VALUE", "Display value only"


class LockInState(models.TextChoices):
    FREE_CONFIRMED = "FREE_CONFIRMED", "Free (confirmed by evidence)"
    LOCKED_UNTIL = "LOCKED_UNTIL", "Locked until a date"
    UNKNOWN = "UNKNOWN", "Unknown"  # never switchable


class EvidenceKind(models.TextChoices):
    STATEMENT = "STATEMENT", "Statement"
    CUSTODIAN_RECORD = "CUSTODIAN_RECORD", "Custodian record"
    OTHER = "OTHER", "Other"
    # Package 2: the Maker's explicit "the client holds nothing" assertion. Once an independent
    # Verifier verifies the snapshot the client's state is VERIFIED_ZERO. Snapshot-level only; the
    # database refuses lines or mandate lines next to it.
    NO_HOLDINGS = "NO_HOLDINGS", "No-holdings declaration"


class SnapshotAction(models.TextChoices):
    CREATED = "CREATED", "Created"
    REVISED = "REVISED", "Revised"
    SUBMITTED = "SUBMITTED", "Submitted for verification"
    RETURNED = "RETURNED", "Returned to draft"
    VERIFIED = "VERIFIED", "Verified"
    REJECTED = "REJECTED", "Rejected"
    WITHDRAWN = "WITHDRAWN", "Withdrawn"
    SUPERSEDED = "SUPERSEDED", "Superseded"


class PilotStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    ENDED = "ENDED", "Ended"


class PilotClient(models.Model):
    """LEGACY and DORMANT. The pilot workflow was cancelled by the owner (Nov 2026): since migration
    0003 nothing in the baseline path reads this table. It, its rows, its trigger and its
    permissions are kept exactly as they were (no destructive cleanup); nothing creates or ends a
    row any more."""

    client = models.OneToOneField("clients.Client", on_delete=models.PROTECT, related_name="+")
    approval_ref = models.CharField(max_length=300)
    approved_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    approved_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=10, choices=PilotStatus.choices, default="ACTIVE")

    class Meta:
        db_table = "portfolio_holdings_pilot_client"
        ordering = ["id"]
        default_permissions = ()
        permissions = [
            (
                "approve_pilot_scope",
                "Add or end a client in the portfolio baseline pilot (Admin; never the Boss)",
            ),
            (
                "resolve_baseline_escalations",
                "Acknowledge or manually resolve a baseline escalation (Admin; never the Boss)",
            ),
        ]

    def __str__(self):
        return f"Pilot client {self.client_id}"


class BaselineImportBatch(models.Model):
    """Groups independent per-client snapshots created by one import (execution is Phase 2C). A
    batch never touches holdings; each client's snapshot is atomic on its own."""

    file_digest = models.CharField(max_length=64, blank=True, default="")
    source_note = models.CharField(max_length=300, blank=True, default="")
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "portfolio_holdings_import_batch"
        ordering = ["-id"]
        default_permissions = ()

    def __str__(self):
        return f"Import batch {self.pk}"


class BaselineSnapshot(models.Model):
    client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="+")
    number = models.PositiveIntegerField(
        default=1
    )  # assigned by the database: 1, 2, 3 ... per client
    kind = models.CharField(max_length=10, choices=SnapshotKind.choices)
    status = models.CharField(
        max_length=10, choices=SnapshotStatus.choices, default=SnapshotStatus.DRAFT
    )
    supersedes = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="superseded_by"
    )
    import_batch = models.ForeignKey(
        BaselineImportBatch, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    source_as_of_date = models.DateField()  # the actual valuation date; never in the future
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_by = models.ForeignKey(
        USER, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(
        USER, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    content_digest = models.CharField(max_length=64, blank=True, default="")  # set by the database
    verified_digest = models.CharField(
        max_length=64, blank=True, default=""
    )  # what the verifier saw
    # 1 = the original digest encoding (rows from before migration 0004 keep it); 2 = the
    # length-prefixed encoding. Set by the database at submission; never written by code.
    digest_version = models.PositiveSmallIntegerField(default=1)
    version = models.PositiveIntegerField(default=1)  # +1 on every change
    updated_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)
    last_reason = models.TextField()

    class Meta:
        db_table = "portfolio_holdings_snapshot"
        ordering = ["client", "number"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["client", "number"], name="pholdings_snapshot_client_number_uniq"
            ),
            models.UniqueConstraint(
                fields=["client"],
                condition=Q(status__in=["DRAFT", "PENDING"]),
                name="pholdings_snapshot_one_open",
            ),
            # "one VERIFIED baseline per client" is enforced by the DEFERRED constraint trigger
            # portfolio_holdings_one_verified (migration 0005), not by a unique index: a rebaseline
            # is
            # verified BEFORE its predecessor is superseded, so two rows are VERIFIED until COMMIT.
        ]

    def __str__(self):
        return f"Baseline {self.number} of client {self.client_id} ({self.status})"


class SnapshotLine(models.Model):
    """One position of the baseline. For UNITS the lots carry the units and values."""

    snapshot = models.ForeignKey(BaselineSnapshot, on_delete=models.PROTECT, related_name="lines")
    product = models.ForeignKey(
        "portfolio_changes.InvestmentProduct", on_delete=models.PROTECT, related_name="+"
    )
    identifier_kind = models.CharField(max_length=10, choices=IdentifierKind.choices)
    identifier_value = models.CharField(max_length=120)  # the original text, kept exactly
    identifier_key = models.CharField(max_length=120)  # outer whitespace trimmed, case kept
    holding_basis = models.CharField(max_length=13, choices=HoldingBasis.choices)
    # OPTIONAL since Package 2 (the owner's product-level model): a missing amount stays NULL and is
    # never shown or posted as zero
    reported_value = ExactDecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    total_units = ExactDecimalField(max_digits=20, decimal_places=4, null=True, blank=True)

    class Meta:
        db_table = "portfolio_holdings_snapshot_line"
        ordering = ["snapshot", "id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["snapshot", "product", "identifier_kind", "identifier_key"],
                name="pholdings_line_identity_uniq",
            ),
        ]

    def __str__(self):
        return f"Line {self.pk} of snapshot {self.snapshot_id}"


class SnapshotLineLot(models.Model):
    """One acquisition / lock-in lot of a UNITS line. Required lock-in evidence is a
    SnapshotEvidence row that references THIS lot (the lot has no evidence column)."""

    line = models.ForeignKey(SnapshotLine, on_delete=models.PROTECT, related_name="lots")
    lot_no = models.PositiveSmallIntegerField()
    units = ExactDecimalField(max_digits=20, decimal_places=4)
    value = ExactDecimalField(max_digits=18, decimal_places=2)
    acquired_on = models.DateField()
    lock_in_state = models.CharField(max_length=14, choices=LockInState.choices)
    lock_in_until = models.DateField(null=True, blank=True)

    class Meta:
        db_table = "portfolio_holdings_snapshot_lot"
        ordering = ["line", "lot_no"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=["line", "lot_no"], name="pholdings_lot_no_uniq"),
        ]

    def __str__(self):
        return f"Lot {self.lot_no} of line {self.line_id}"


class SnapshotMandateLine(models.Model):
    """A SIP mandate observed as ACTIVE on the snapshot's source_as_of_date. Frequency and status
    are stored exactly as the provider supplies them (no enum, no scheduling logic). The
    assertion that it was active on that date is backed by evidence rows that reference this
    mandate line."""

    snapshot = models.ForeignKey(
        BaselineSnapshot, on_delete=models.PROTECT, related_name="mandate_lines"
    )
    product = models.ForeignKey(
        "portfolio_changes.InvestmentProduct", on_delete=models.PROTECT, related_name="+"
    )
    provider_key = models.CharField(max_length=200)  # computed by the database from the product
    mandate_reference = models.CharField(max_length=120)  # the original text, kept exactly
    reference_key = models.CharField(max_length=120)  # outer whitespace trimmed, case kept
    amount = ExactDecimalField(max_digits=18, decimal_places=2)
    frequency_code = models.CharField(max_length=40)  # provider-supplied, as given
    frequency_label = models.CharField(max_length=80, blank=True, default="")
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    source_status = models.CharField(max_length=80)  # provider-supplied, as given
    active_as_of_asserted = models.BooleanField(default=False)  # must be true to submit

    class Meta:
        db_table = "portfolio_holdings_snapshot_mandate"
        ordering = ["snapshot", "id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["snapshot", "provider_key", "reference_key"],
                name="pholdings_mandate_ref_uniq",
            ),
        ]

    def __str__(self):
        return f"Mandate line {self.pk} of snapshot {self.snapshot_id}"


class SnapshotEvidence(models.Model):
    """An evidence REFERENCE (text only, no file). Exactly one target. Never updated or deleted;
    a correction is a new row that supersedes the old one (same target, same kind)."""

    snapshot = models.ForeignKey(
        BaselineSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name="evidence"
    )
    line = models.ForeignKey(
        SnapshotLine, null=True, blank=True, on_delete=models.PROTECT, related_name="evidence"
    )
    lot = models.ForeignKey(
        SnapshotLineLot, null=True, blank=True, on_delete=models.PROTECT, related_name="evidence"
    )
    mandate_line = models.ForeignKey(
        SnapshotMandateLine,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="evidence",
    )
    kind = models.CharField(max_length=16, choices=EvidenceKind.choices)
    reference = models.CharField(max_length=300)
    version = models.PositiveIntegerField(default=1)
    supersedes = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="superseded_by"
    )
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "portfolio_holdings_snapshot_evidence"
        ordering = ["id"]
        default_permissions = ()

    def __str__(self):
        return f"Evidence {self.pk} ({self.kind})"


class SnapshotEvent(models.Model):
    """One row per snapshot creation or change, written BY THE DATABASE (migration 0002) in the
    same statement; never inserted by code, never changed or deleted."""

    snapshot = models.ForeignKey(BaselineSnapshot, on_delete=models.PROTECT, related_name="events")
    version = models.PositiveIntegerField()
    action = models.CharField(max_length=10, choices=SnapshotAction.choices)
    from_status = models.CharField(max_length=10, blank=True, default="")
    to_status = models.CharField(max_length=10)
    actor = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    reason = models.TextField()
    content_digest = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField()

    class Meta:
        db_table = "portfolio_holdings_snapshot_event"
        ordering = ["snapshot", "version"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["snapshot", "version"], name="pholdings_event_version_uniq"
            ),
        ]

    def __str__(self):
        return f"{self.action} snapshot {self.snapshot_id} v{self.version}"


class ContentKind(models.TextChoices):
    LINE = "LINE", "Line"
    LOT = "LOT", "Lot"
    MANDATE = "MANDATE", "Mandate line"
    EVIDENCE = "EVIDENCE", "Evidence"


class ContentOperation(models.TextChoices):
    ADD = "ADD", "Added"
    CHANGE = "CHANGE", "Changed"
    REMOVE = "REMOVE", "Removed"


class SnapshotContentEvent(models.Model):
    """Immutable authorship of the content of a snapshot (migration 0005): who added, changed or
    removed a line, lot, mandate line or evidence row. Written BY THE DATABASE from inside the child
    guards, from the transaction-local content actor; never inserted, changed or deleted by code.
    snapshot_id is a plain number, NOT a foreign key to the content, so a deleted line, lot or
    mandate line never takes its authorship with it. These actors, with the creator, every
    submitter and the authenticated import initiator, are the people who cannot verify, reject,
    return or supersede the snapshot."""

    snapshot_id = models.BigIntegerField(db_index=True)
    content_kind = models.CharField(max_length=10, choices=ContentKind.choices)
    operation = models.CharField(max_length=6, choices=ContentOperation.choices)
    actor = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField()

    class Meta:
        db_table = "portfolio_holdings_content_event"
        ordering = ["id"]
        default_permissions = ()

    def __str__(self):
        return f"{self.operation} {self.content_kind} in snapshot {self.snapshot_id}"


class MandateReferenceOwner(models.Model):
    """Permanent ownership of a SIP mandate reference (provider key + reference key) by the client
    whose snapshot FIRST submitted it (migration 0005). Append-only: never changed, deleted or
    released, not even when the snapshot is returned, rejected or withdrawn. Correction or
    reassignment is a separate, owner-approved workflow that is NOT built (roles pending)."""

    provider_key = models.CharField(max_length=200)
    reference_key = models.CharField(max_length=120)
    client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="+")
    first_snapshot_id = models.BigIntegerField()
    created_at = models.DateTimeField()

    class Meta:
        db_table = "portfolio_holdings_mandate_owner"
        ordering = ["id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["provider_key", "reference_key"], name="pholdings_mandate_owner_uniq"
            ),
        ]

    def __str__(self):
        return f"Mandate reference owner {self.pk}"


class SnapshotLegacyProvenance(models.Model):
    """A snapshot that existed BEFORE immutable authorship (migration 0005) and whose lines, lots or
    mandate lines have no recorded author. Written once by the migration backfill; never changed or
    deleted. The database refuses to VERIFY such a snapshot (fail closed): unknown authors are never
    treated as verified provenance. How to handle these is an owner decision (not built)."""

    snapshot_id = models.BigIntegerField(unique=True)
    reason = models.CharField(max_length=300)
    recorded_at = models.DateTimeField()

    class Meta:
        db_table = "portfolio_holdings_legacy_provenance"
        ordering = ["id"]
        default_permissions = ()

    def __str__(self):
        return f"Legacy provenance of snapshot {self.snapshot_id}"


# ==================================================================================================
# Package 2: verified holdings. EVERYTHING below is written by the DATABASE, from inside the
# baseline
# verification (trigger portfolio_holdings_snapshot_post, migration 0008), in the same transaction
# as
# the verification itself. No service and no raw INSERT can create a row (the guard refuses a
# statement made outside a trigger) and no row is ever updated or deleted. The official financial
# metric tables of the clients app are never read or written here.
# ==================================================================================================


class AssetClass(models.TextChoices):
    """Derived from the identifier kind: FOLIO / ACCOUNT -> INVESTMENT, POLICY -> INSURANCE,
    LOAN -> LIABILITY. A liability is never summed with assets; insurance cover is never summed with
    investments."""

    INVESTMENT = "INVESTMENT", "Investment"
    INSURANCE = "INSURANCE", "Insurance"
    LIABILITY = "LIABILITY", "Liability"


class ValueKind(models.TextChoices):
    """What the monetary value MEANS (never interchangeable): what an investment is worth, the cover
    (sum assured) of a policy, the outstanding amount of a loan."""

    CURRENT_VALUE = "CURRENT_VALUE", "Current value"
    INSURANCE_COVER = "INSURANCE_COVER", "Insurance cover"
    LOAN_OUTSTANDING = "LOAN_OUTSTANDING", "Loan outstanding"
    # Package 3 follow-up: the SANCTIONED amount of a loan - a liability of its own kind, never an
    # outstanding balance and never derived from one
    LOAN_SANCTIONED = "LOAN_SANCTIONED", "Loan sanctioned"


class LedgerEntryType(models.TextChoices):
    OPENING = "OPENING", "Opening"
    REVERSAL = "REVERSAL", "Reversal"
    # Package 3: a successful Operations execution. Written ONLY by the execution posting
    # (portfolio_changes 0006); it supersedes the position's previous current entry.
    EXECUTION = "EXECUTION", "Execution"


class Provenance(models.TextChoices):
    COMPLETE = "COMPLETE", "Complete"
    INCOMPLETE_HISTORICAL = "INCOMPLETE_HISTORICAL", "Incomplete (historical)"


class HoldingPosition(models.Model):
    """One position per (client, product, identifier kind, identifier key) - Package 1's natural
    identity, nothing new. Created by the posting; immutable."""

    client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="+")
    # NULL for a product the RM entered by name (Package 3): such a position carries the name
    # instead. A Product Master record is never created for it.
    product = models.ForeignKey(
        "portfolio_changes.InvestmentProduct",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    manual_product_name = models.CharField(max_length=200, blank=True, default="")
    manual_product_key = models.CharField(max_length=200, blank=True, default="")  # lower(trim)
    identifier_kind = models.CharField(max_length=10, choices=IdentifierKind.choices)
    identifier_value = models.CharField(max_length=120)  # the original text, kept exactly
    identifier_key = models.CharField(max_length=120)
    asset_class = models.CharField(max_length=10, choices=AssetClass.choices)
    first_snapshot_id = models.BigIntegerField()
    created_at = models.DateTimeField()

    class Meta:
        db_table = "portfolio_holdings_position"
        ordering = ["id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["client", "product", "identifier_kind", "identifier_key"],
                name="pholdings_position_identity_uniq",
            ),
            models.UniqueConstraint(
                fields=["client", "manual_product_key", "identifier_kind", "identifier_key"],
                condition=Q(product__isnull=True),
                name="pholdings_position_manual_uniq",
            ),
        ]

    def __str__(self):
        return f"Position {self.pk} of client {self.client_id}"


class LedgerEntry(models.Model):
    """The APPEND-ONLY holdings ledger, product level. An OPENING entry is posted automatically,
    ONE per
    position, by the verification of a baseline; its amount is the baseline line's amount and stays
    NULL
    when the source gave none (never zero). A REVERSAL entry is posted only by the verification of a
    REBASELINE and cancels exactly one opening entry of the baseline it replaces. Package 3 adds
    corrections (separate authority); nothing here edits or deletes an entry. The amount is NUMERIC
    without a scale plus a CHECK that refuses a value with more than two decimals. No units, no
    lots."""

    client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="+")
    position = models.ForeignKey(
        HoldingPosition, on_delete=models.PROTECT, related_name="ledger_entries"
    )
    snapshot = models.ForeignKey(
        BaselineSnapshot, on_delete=models.PROTECT, related_name="ledger_entries"
    )
    entry_type = models.CharField(max_length=9, choices=LedgerEntryType.choices)
    reverses = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by"
    )
    reversal_reason = models.CharField(max_length=30, blank=True, default="")
    asset_class = models.CharField(max_length=10, choices=AssetClass.choices)
    value_kind = models.CharField(max_length=16, choices=ValueKind.choices)
    value = UncappedExactDecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    # Package 3. An EXECUTION entry REPLACES the position's previous current entry (`supersedes`):
    # the current state of a position is its newest entry that is neither superseded nor reversed.
    # `closed` = the position was fully switched out (no amount; the position is not current).
    supersedes = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="superseded_by"
    )
    closed = models.BooleanField(default=False)
    source_task_id = models.BigIntegerField(null=True, blank=True)  # the Operations task (no FK)
    provenance = models.CharField(max_length=22, choices=Provenance.choices)
    evidence = models.JSONField(default=list)  # the current evidence references at posting
    created_at = models.DateTimeField()

    class Meta:
        db_table = "portfolio_holdings_ledger_entry"
        ordering = ["id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["snapshot", "position"],
                condition=Q(entry_type="OPENING"),
                name="pholdings_ledger_one_opening_per_position",
            ),
            models.UniqueConstraint(
                fields=["source_task_id", "position"],
                condition=Q(source_task_id__isnull=False),
                name="pholdings_ledger_one_per_task_position",
            ),
        ]

    def __str__(self):
        return f"{self.entry_type} {self.pk} of position {self.position_id}"


class HoldingsPosting(models.Model):
    """One row per posted baseline: proof that the verification and its postings happened together,
    the duplicate-posting guard, and the source of the state (VERIFIED_ZERO when declared_zero)."""

    snapshot = models.OneToOneField(
        BaselineSnapshot, on_delete=models.PROTECT, related_name="posting"
    )
    client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="+")
    declared_zero = models.BooleanField()
    entry_count = models.PositiveIntegerField()
    provenance = models.CharField(max_length=22, choices=Provenance.choices)
    posted_at = models.DateTimeField()

    class Meta:
        db_table = "portfolio_holdings_posting"
        ordering = ["id"]
        default_permissions = ()

    def __str__(self):
        return f"Posting of snapshot {self.snapshot_id}"


class SipMovementType(models.TextChoices):
    OPENING = "OPENING", "Opening (from a verified baseline)"
    CLOSED_BY_REBASELINE = "CLOSED_BY_REBASELINE", "Closed by a rebaseline"


class SipMandate(models.Model):
    """The SIP Mandate Master: one identity per provider/reference, which IS Package 1's permanent
    ownership record (MandateReferenceOwner) - no second ownership registry. A SIP mandate and its
    movements are separate from the lump-sum holdings ledger (no key points from one to the
    other)."""

    client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="+")
    owner = models.OneToOneField(
        MandateReferenceOwner, on_delete=models.PROTECT, related_name="sip_mandate"
    )
    product = models.ForeignKey(
        "portfolio_changes.InvestmentProduct", on_delete=models.PROTECT, related_name="+"
    )
    provider_key = models.CharField(max_length=200)
    reference_key = models.CharField(max_length=120)
    mandate_reference = models.CharField(max_length=120)  # the original text, kept exactly
    first_snapshot_id = models.BigIntegerField()
    created_at = models.DateTimeField()

    class Meta:
        db_table = "portfolio_holdings_sip_mandate"
        ordering = ["id"]
        default_permissions = ()

    def __str__(self):
        return f"SIP mandate {self.pk} of client {self.client_id}"


class SipMandateMovement(models.Model):
    """APPEND-ONLY movement of a SIP mandate: the opening taken from a verified baseline (monthly
    contribution plus the provider-supplied details, exactly as the baseline recorded them) and,
    when
    a rebaseline replaces it, a closing movement. Written by the baseline verification only."""

    mandate = models.ForeignKey(SipMandate, on_delete=models.PROTECT, related_name="movements")
    movement_type = models.CharField(max_length=24, choices=SipMovementType.choices)
    snapshot = models.ForeignKey(BaselineSnapshot, on_delete=models.PROTECT, related_name="+")
    source_mandate_line = models.ForeignKey(
        SnapshotMandateLine, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    amount = UncappedExactDecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    frequency_code = models.CharField(max_length=40, blank=True, default="")
    frequency_label = models.CharField(max_length=80, blank=True, default="")
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    source_status = models.CharField(max_length=80, blank=True, default="")
    created_at = models.DateTimeField()

    class Meta:
        db_table = "portfolio_holdings_sip_movement"
        ordering = ["id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["mandate", "snapshot", "movement_type"],
                name="pholdings_sip_movement_once_per_baseline",
            ),
        ]

    def __str__(self):
        return f"{self.movement_type} of SIP mandate {self.mandate_id}"
