"""Clients, lead conversion and portfolio review.

Design: Stage B (16 Oct) with the owner's 18 Oct decisions D-18..D-24:
- Client ID CFS-00001 from a single locked counter row; IDs are never reused (clients are never
  deleted - database trigger).
- Every client comes from a converted Lead (D-25: every prospect is a Lead).
- Mobile: unique among clients unless an Admin gave a single-use override for that lead and
  number (D-18); both the lead's saved and the submitted number are checked (D-19).
- PAN: unique when present, never overridable.
- History rows (events, conversion record, portfolio changes, snapshots) are append-only and
  carry MASKED PAN / mobile only. Full values live on the client row.
- Portfolio metrics hold a state (KNOWN / UNKNOWN / NOT_APPLICABLE); nothing is coerced to 0.
- Insurance premium: entered amount + frequency are stored, the annual figure is derived (D-23).
- Review snapshot is taken at RM submission and is immutable (D-22); approver Boss or Admin
  (clients.approve_portfolio_review, D-21).
- Release B (30 Oct 2026): a review is a PROPOSAL. The RM drafts revisions with per-metric
  proposed values and reasons; a submitted revision is immutable; official PortfolioValue rows
  change only at the final approval. Every decision is an append-only PortfolioReviewDecision row.
- Admin-only workflow (30 Oct 2026, clients 0007): a non-Boss Admin recommends or returns a
  SUBMITTED proposal (clients.recommend_portfolio_review) and approves, returns or rejects a
  RECOMMENDED one (clients.approve_portfolio_review); the same Admin may do both. The Boss has no
  authority in it. New decisions are all ADMIN-stage; BOSS-stage rows are history only.
"""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from .field_history import TRACKED_FIELDS, ClientField, PresenceSource


class ChoiceKind(models.TextChoices):
    CLIENT_TYPE = "CLIENT_TYPE", "Client type"
    POTENTIAL = "POTENTIAL", "Potential"


class ClientChoice(models.Model):
    """Admin-managed option lists (D-20 seeds: workbook values)."""

    kind = models.CharField(max_length=16, choices=ChoiceKind.choices)
    code = models.CharField(max_length=40)
    label = models.CharField(max_length=80)
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "clients_choice"
        ordering = ["kind", "sort_order", "label"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=["kind", "code"], name="clients_choice_kind_code_uniq"),
        ]

    def __str__(self):
        return self.label


class ClientIdCounter(models.Model):
    """Single row (pk=1). Locked and incremented inside the conversion transaction."""

    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "clients_id_counter"
        default_permissions = ()

    def __str__(self):
        return f"client ID counter {self.pk}"


class KycStatus(models.TextChoices):
    UNKNOWN = "UNKNOWN", "Not recorded"
    PENDING = "PENDING", "Pending"
    COMPLETED = "COMPLETED", "Completed"


class Client(models.Model):
    client_code = models.CharField(max_length=12, unique=True)
    name = models.CharField(max_length=150)
    mobile_raw = models.CharField(max_length=32)
    mobile_normalized = models.CharField(max_length=15)
    mobile_override = models.BooleanField(default=False)
    email = models.EmailField(blank=True, default="")
    # NULL (not "") for "no PAN": the partial unique index on pan must ignore missing values.
    pan = models.CharField(max_length=10, null=True, blank=True)  # noqa: DJ001
    city = models.CharField(max_length=100, blank=True, default="")
    client_type = models.ForeignKey(
        ClientChoice, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    potential = models.ForeignKey(
        ClientChoice, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    kyc_status = models.CharField(
        max_length=10, choices=KycStatus.choices, default=KycStatus.UNKNOWN
    )
    kyc_completed_on = models.DateField(null=True, blank=True)
    source_lead = models.OneToOneField(
        "leads.Lead", null=True, blank=True, on_delete=models.PROTECT, related_name="client"
    )
    assigned_rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    onboarded_at = models.DateTimeField()
    remarks = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True)
    version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "clients_client"
        ordering = ["-id"]
        default_permissions = ()
        permissions = [
            ("work_own_clients", "See and work the clients assigned to me"),
            ("add_own_client", "Add a new client of my own (RM Add Client)"),
            ("view_all_clients", "See every client"),
            ("manage_all_clients", "Edit any client, including mobile and PAN"),
            ("reassign_client", "Reassign a client to another Relationship Manager"),
            ("deactivate_client", "Deactivate and reactivate clients"),
            ("override_duplicate_mobile", "Approve a single-use duplicate-mobile conversion"),
            ("approve_portfolio_review", "Approve or reject a submitted portfolio review"),
            (
                "recommend_portfolio_review",
                "Recommend or return a submitted portfolio review (Admin)",
            ),
            ("manage_client_options", "Manage the Client Type and Potential lists"),
            ("update_kyc", "Record a client's KYC status"),
        ]
        indexes = [
            models.Index(fields=["mobile_normalized"], name="clients_mobile_idx"),
            models.Index(fields=["assigned_rm", "is_active"], name="clients_rm_active_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["mobile_normalized"],
                condition=Q(mobile_override=False),
                name="clients_mobile_unique_unless_override",
            ),
            models.UniqueConstraint(
                fields=["pan"], condition=Q(pan__isnull=False), name="clients_pan_unique"
            ),
            models.CheckConstraint(
                condition=Q(pan__isnull=True) | Q(pan__regex=r"^[A-Z]{5}[0-9]{4}[A-Z]$"),
                name="clients_pan_format_chk",
            ),
            models.CheckConstraint(
                condition=Q(kyc_status="COMPLETED") | Q(kyc_completed_on__isnull=True),
                name="clients_kyc_date_chk",
            ),
        ]

    def __str__(self):
        return self.client_code


class ClientAssignment(models.Model):
    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="assignments")
    rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    assigned_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    reason = models.TextField(blank=True, default="")

    class Meta:
        db_table = "clients_assignment"
        ordering = ["id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["client"],
                condition=Q(ended_at__isnull=True),
                name="clients_one_current_assignment",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class MobileDuplicateOverride(models.Model):
    """Admin's single-use approval for converting ONE lead with ONE mobile that already belongs
    to another client (D-18). Matched by an HMAC fingerprint; the raw number is not stored."""

    lead = models.ForeignKey("leads.Lead", on_delete=models.PROTECT, related_name="+")
    mobile_fingerprint = models.CharField(max_length=64)
    masked_mobile = models.CharField(max_length=20)
    reason = models.TextField()
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    approved_at = models.DateTimeField(auto_now_add=True)
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "clients_mobile_override"
        ordering = ["-id"]
        default_permissions = ()
        constraints = [
            models.CheckConstraint(condition=~Q(reason=""), name="clients_override_reason_chk"),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class ClientConversion(models.Model):
    """Write-once record of the conversion (append-only trigger). Masked values only."""

    lead = models.OneToOneField("leads.Lead", on_delete=models.PROTECT, related_name="+")
    client = models.OneToOneField(Client, on_delete=models.PROTECT, related_name="conversion")
    converted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    assigned_rm_at_conversion = models.ForeignKey(
        "org.Employee", on_delete=models.PROTECT, related_name="+"
    )
    converted_at = models.DateTimeField()
    submitted_details = models.JSONField(default=dict)
    remark = models.TextField(blank=True, default="")
    override = models.OneToOneField(
        MobileDuplicateOverride,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="conversion",
    )
    cancelled_closure_request = models.ForeignKey(
        "leads.LeadClosureRequest",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )

    class Meta:
        db_table = "clients_conversion"
        ordering = ["-id"]
        default_permissions = ()

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class ClientEvent(models.Model):
    """RM-safe client history (append-only). Masked values only; never the lead source."""

    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="events")
    action = models.CharField(max_length=40)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reason = models.TextField(blank=True, default="")
    changes = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "clients_event"
        ordering = ["created_at", "id"]
        default_permissions = ()

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class PortfolioMetric(models.TextChoices):
    AUM = "AUM", "AUM"
    SIP = "SIP", "SIP (per month)"
    INSURANCE_PREMIUM = "INSURANCE_PREMIUM", "Insurance premium (per year)"
    LOAN_SANCTIONED = "LOAN_SANCTIONED", "Loan sanctioned"
    LOAN_OUTSTANDING = "LOAN_OUTSTANDING", "Loan outstanding"


class MetricState(models.TextChoices):
    KNOWN = "KNOWN", "Known"
    UNKNOWN = "UNKNOWN", "Unknown"
    NOT_APPLICABLE = "NOT_APPLICABLE", "Not applicable"


class PremiumFrequency(models.TextChoices):
    MONTHLY = "MONTHLY", "Monthly"
    QUARTERLY = "QUARTERLY", "Quarterly"
    HALF_YEARLY = "HALF_YEARLY", "Half-yearly"
    ANNUAL = "ANNUAL", "Annual"


PREMIUM_MULTIPLIER = {"MONTHLY": 12, "QUARTERLY": 4, "HALF_YEARLY": 2, "ANNUAL": 1}


def annualize(amount: Decimal, frequency: str) -> Decimal:
    return (Decimal(amount) * PREMIUM_MULTIPLIER[frequency]).quantize(Decimal("0.01"))


_STATE_AMOUNT = Q(state="KNOWN", amount__isnull=False, amount__gte=0) | (
    ~Q(state="KNOWN") & Q(amount__isnull=True)
)
_SOURCE_PAIR = Q(source_amount__isnull=True, source_frequency="") | (
    Q(source_amount__isnull=False) & ~Q(source_frequency="")
)


class PortfolioValue(models.Model):
    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="portfolio")
    metric = models.CharField(max_length=20, choices=PortfolioMetric.choices)
    state = models.CharField(max_length=16, choices=MetricState.choices)
    amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    as_of_date = models.DateField()
    source_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    source_frequency = models.CharField(
        max_length=12, choices=PremiumFrequency.choices, blank=True, default=""
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "clients_portfolio_value"
        ordering = ["client", "metric"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["client", "metric"], name="clients_portfolio_one_per_metric"
            ),
            models.CheckConstraint(condition=_STATE_AMOUNT, name="clients_portfolio_state_chk"),
            models.CheckConstraint(condition=_SOURCE_PAIR, name="clients_portfolio_source_chk"),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class PortfolioChange(models.Model):
    """Append-only change log of portfolio values (trigger)."""

    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="portfolio_changes")
    metric = models.CharField(max_length=20, choices=PortfolioMetric.choices)
    old_state = models.CharField(max_length=16, blank=True, default="")
    old_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    old_as_of_date = models.DateField(null=True, blank=True)
    new_state = models.CharField(max_length=16, choices=MetricState.choices)
    new_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    new_as_of_date = models.DateField()
    new_source_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    new_source_frequency = models.CharField(max_length=12, blank=True, default="")
    reason = models.TextField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "clients_portfolio_change"
        ordering = ["created_at", "id"]
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=~Q(reason=""), name="clients_portfolio_change_reason_chk"
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class ReviewStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    SUBMITTED = "SUBMITTED", "Submitted (awaiting Admin recommendation)"
    RECOMMENDED = "RECOMMENDED", "Recommended (awaiting Admin final decision)"
    RETURNED = "RETURNED", "Returned for correction"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"


# Release B (30 Oct 2026): APPROVED (the Admin final approval) is the only completed review (R13).
OPEN_REVIEW_STATUSES = (
    ReviewStatus.DRAFT,
    ReviewStatus.SUBMITTED,
    ReviewStatus.RECOMMENDED,
    ReviewStatus.RETURNED,
)
PENDING_DECISION_STATUSES = (
    ReviewStatus.SUBMITTED,
    ReviewStatus.RECOMMENDED,
    ReviewStatus.RETURNED,
)


class PortfolioReview(models.Model):
    """RM records and submits (snapshot frozen at submission, D-22); an Admin recommends and decides
    (30 Oct 2026).
    An APPROVED review is a completed review for R13 (cycle D-24)."""

    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="reviews")
    status = models.CharField(
        max_length=12, choices=ReviewStatus.choices, default=ReviewStatus.DRAFT
    )
    review_date = models.DateField()
    notes = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_remarks = models.TextField(blank=True, default="")
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "clients_portfolio_review"
        ordering = ["-review_date", "-id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["client"],
                condition=Q(status__in=["DRAFT", "SUBMITTED", "RECOMMENDED", "RETURNED"]),
                name="clients_one_open_review_v2",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="DRAFT", submitted_at__isnull=True)
                    | (
                        ~Q(status="DRAFT")
                        & Q(submitted_at__isnull=False, submitted_by__isnull=False)
                    )
                ),
                name="clients_review_submitted_chk",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status__in=["DRAFT", "SUBMITTED", "RECOMMENDED", "RETURNED"],
                        decided_at__isnull=True,
                        decided_by__isnull=True,
                    )
                    | Q(
                        status__in=["APPROVED", "REJECTED"],
                        decided_at__isnull=False,
                        decided_by__isnull=False,
                    )
                ),
                name="clients_review_decided_chk_v2",
            ),
            # N3 (27 Oct 2026): a rejected review always keeps its remarks (the service already
            # requires them; D-21). Migration clients 0004 checks existing rows first.
            models.CheckConstraint(
                condition=~Q(status="REJECTED") | ~Q(decision_remarks=""),
                name="clients_review_rejected_remarks_chk",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class ClientFieldPresence(models.Model):
    """R16 (29 Oct 2026): append-only history of whether each R16 client field was PRESENT or
    MISSING (clients.field_history). Never the value: no PAN, mobile, e-mail or name is stored.
    `recorded_at` is the server time of the write; `was_present` is the state the writer saw just
    before (None for a full observation: BASELINE at tracking start, or CONVERSION). Append-only
    (database trigger, clients 0005)."""

    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="field_presence")
    field = models.CharField(max_length=16, choices=ClientField.choices)
    present = models.BooleanField()
    was_present = models.BooleanField(null=True, blank=True)
    source = models.CharField(max_length=12, choices=PresenceSource.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    recorded_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        db_table = "clients_field_presence"
        ordering = ["client_id", "field", "recorded_at", "id"]
        default_permissions = ()
        indexes = [
            models.Index(
                fields=["client", "field", "recorded_at"], name="clients_presence_lookup_idx"
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(field__in=TRACKED_FIELDS), name="clients_presence_field_chk"
            ),
            models.CheckConstraint(
                condition=Q(source__in=PresenceSource.values), name="clients_presence_source_chk"
            ),
            models.CheckConstraint(
                condition=(
                    Q(source__in=["BASELINE", "CONVERSION"], was_present__isnull=True)
                    | (
                        Q(source__in=["UPDATE", "KYC"], was_present__isnull=False)
                        & ~Q(was_present=F("present"))
                    )
                ),
                name="clients_presence_transition_chk",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class PortfolioSnapshotValue(models.Model):
    """Values frozen at review submission (append-only trigger)."""

    review = models.ForeignKey(PortfolioReview, on_delete=models.PROTECT, related_name="snapshot")
    metric = models.CharField(max_length=20, choices=PortfolioMetric.choices)
    state = models.CharField(max_length=16, choices=MetricState.choices)
    amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    as_of_date = models.DateField(null=True, blank=True)
    source_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    source_frequency = models.CharField(max_length=12, blank=True, default="")

    class Meta:
        db_table = "clients_portfolio_snapshot_value"
        ordering = ["review", "metric"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["review", "metric"], name="clients_snapshot_one_per_metric"
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


# --- Release B (30 Oct 2026): portfolio change proposals ----------------------------------------


class RevisionStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    SUBMITTED = "SUBMITTED", "Submitted"


class PortfolioReviewRevision(models.Model):
    """One round of a portfolio review: the proposed changes as drafted and then submitted by
    the RM (or a non-Boss Admin). Editable by its creator while DRAFT; frozen once SUBMITTED
    (database trigger, clients 0006). A correction after a return is a NEW revision; nothing is
    ever overwritten. `base_portfolio_version` is the official portfolio version the proposer
    saw at submission (portfolio.portfolio_version); the final approval refuses when it moved."""

    review = models.ForeignKey(PortfolioReview, on_delete=models.PROTECT, related_name="revisions")
    number = models.PositiveIntegerField()
    status = models.CharField(
        max_length=10, choices=RevisionStatus.choices, default=RevisionStatus.DRAFT
    )
    notes = models.TextField(blank=True, default="")
    confirms_no_change = models.BooleanField(default=False)
    base_portfolio_version = models.BigIntegerField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "clients_portfolio_review_revision"
        ordering = ["review", "number"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["review", "number"], name="clients_revision_number_uniq"
            ),
            models.UniqueConstraint(
                fields=["review"], condition=Q(status="DRAFT"), name="clients_revision_one_draft"
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status="DRAFT",
                        submitted_by__isnull=True,
                        submitted_at__isnull=True,
                        base_portfolio_version__isnull=True,
                    )
                    | Q(
                        status="SUBMITTED",
                        submitted_by__isnull=False,
                        submitted_at__isnull=False,
                        base_portfolio_version__isnull=False,
                    )
                ),
                name="clients_revision_submitted_chk",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class PortfolioProposalLine(models.Model):
    """One proposed change of one metric in a revision, with its own mandatory reason. `old_*`
    are the official values when the revision was submitted (frozen with it); `new_*` follow the
    PortfolioValue rules (KNOWN with an amount >= 0, otherwise no amount; insurance premium keeps
    the entered amount and frequency, `new_amount` is the annual figure)."""

    revision = models.ForeignKey(
        PortfolioReviewRevision, on_delete=models.PROTECT, related_name="lines"
    )
    metric = models.CharField(max_length=20, choices=PortfolioMetric.choices)
    old_state = models.CharField(max_length=16, blank=True, default="")
    old_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    old_as_of_date = models.DateField(null=True, blank=True)
    old_source_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    old_source_frequency = models.CharField(max_length=12, blank=True, default="")
    new_state = models.CharField(max_length=16, choices=MetricState.choices)
    new_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    new_as_of_date = models.DateField()
    new_source_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    new_source_frequency = models.CharField(
        max_length=12, choices=PremiumFrequency.choices, blank=True, default=""
    )
    reason = models.TextField()
    evidence_reference = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        db_table = "clients_portfolio_proposal_line"
        ordering = ["revision", "metric"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["revision", "metric"], name="clients_proposal_one_per_metric"
            ),
            models.CheckConstraint(condition=~Q(reason=""), name="clients_proposal_reason_chk"),
            models.CheckConstraint(
                condition=Q(new_state="KNOWN", new_amount__isnull=False, new_amount__gte=0)
                | (~Q(new_state="KNOWN") & Q(new_amount__isnull=True)),
                name="clients_proposal_state_chk",
            ),
            models.CheckConstraint(
                condition=Q(new_source_amount__isnull=True, new_source_frequency="")
                | (Q(new_source_amount__isnull=False) & ~Q(new_source_frequency="")),
                name="clients_proposal_source_chk",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


def _summary_upload_path(instance, filename):
    return (
        f"portfolio_review_summary/{instance.revision.review_id}/{instance.revision_id}/{filename}"
    )


class PortfolioReviewSummary(models.Model):
    """19 Dec 2026: the RM's simplified submission of one revision of a portfolio review:
    Date - As of, Reason and an Attachment; the RM no longer picks or types official values.
    `nothing_changes` marks the Nothing Changes case (no Operations task, ever). Append-only in
    practice: a correction after a rejection is a NEW revision with its own summary, so earlier
    submissions and their rejection history are kept. `ops_task` is set once, only after the Admin
    approves a genuine proposed change (OneToOne = no duplicate task, whatever the retries)."""

    revision = models.OneToOneField(
        PortfolioReviewRevision, on_delete=models.PROTECT, related_name="summary"
    )
    as_of_date = models.DateField()
    reason = models.TextField()
    nothing_changes = models.BooleanField(default=False)
    attachment = models.FileField(upload_to=_summary_upload_path, max_length=300)
    attachment_name = models.CharField(max_length=255)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    ops_task = models.OneToOneField(
        "tasks.Task", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    ops_task_note = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        db_table = "clients_portfolio_review_summary"
        default_permissions = ()
        constraints = [
            models.CheckConstraint(condition=~Q(reason=""), name="clients_summary_reason_chk"),
            models.CheckConstraint(
                condition=~Q(nothing_changes=True) | Q(ops_task__isnull=True),
                name="clients_summary_nothing_no_task_chk",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class DecisionStage(models.TextChoices):
    BOSS = "BOSS", "Boss review (historical)"  # rows from before the Admin-only workflow
    ADMIN = "ADMIN", "Admin decision"


class DecisionAction(models.TextChoices):
    RECOMMEND = "RECOMMEND", "Recommend for final decision"
    RETURN = "RETURN", "Return to the proposer"
    APPROVE = "APPROVE", "Approve (final)"
    REJECT = "REJECT", "Reject (final)"


class PortfolioReviewDecision(models.Model):
    """Append-only history of every decision on a review (database trigger; new ones are
    ADMIN-stage, BOSS-stage rows are history). A
    return carries a corrective recommendation and optional per-metric comments."""

    review = models.ForeignKey(PortfolioReview, on_delete=models.PROTECT, related_name="decisions")
    revision = models.ForeignKey(
        PortfolioReviewRevision,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="decisions",
    )
    stage = models.CharField(max_length=8, choices=DecisionStage.choices)
    action = models.CharField(max_length=10, choices=DecisionAction.choices)
    comment = models.TextField()
    recommendation = models.TextField(blank=True, default="")
    field_comments = models.JSONField(default=dict, blank=True)
    observed_portfolio_version = models.BigIntegerField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "clients_portfolio_review_decision"
        ordering = ["review", "created_at", "id"]
        default_permissions = ()
        constraints = [
            models.CheckConstraint(condition=~Q(comment=""), name="clients_decision_comment_chk"),
            models.CheckConstraint(
                condition=Q(stage="BOSS", action__in=["RECOMMEND", "RETURN"])
                | Q(stage="ADMIN", action__in=["RECOMMEND", "APPROVE", "RETURN", "REJECT"]),
                name="clients_decision_stage_action_chk_v2",
            ),
            models.CheckConstraint(
                condition=~Q(action="RETURN") | ~Q(recommendation=""),
                name="clients_decision_return_recommendation_chk",
            ),
            # Release B (clients 0008): a review has at most ONE terminal decision (APPROVE or
            # REJECT). RETURN / RECOMMEND rows are not terminal and stay unlimited.
            models.UniqueConstraint(
                fields=["review"],
                condition=Q(action__in=["APPROVE", "REJECT"]),
                name="clients_decision_one_terminal_per_review",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class AcquisitionSource(models.TextChoices):
    """How the RM got the client. Confidential: stored only on ClientIntake."""

    SELF_GENERATED = "SELF_GENERATED", "Self-generated"
    REFERRAL = "REFERRAL", "Referral"
    OTHER = "OTHER", "Other"


class ClientIntake(models.Model):
    """One RM Add Client entry (apps.clients.intake): the confidential intake facts and the
    idempotency record. Append-only. `txid` is set by the database, and a deferred check
    (clients 0009) refuses to commit an internal-entry lead unless its lead, source,
    assignment, conversion and intake were all written in one transaction by the same RM.

    Nothing confidential here is copied to the lead, its events, audit rows or notifications,
    and no API returns acquisition_source, referral_name or remarks."""

    lead = models.OneToOneField("leads.Lead", on_delete=models.PROTECT, related_name="+")
    assignment = models.OneToOneField(
        "leads.LeadAssignment", on_delete=models.PROTECT, related_name="+"
    )
    client = models.OneToOneField(Client, on_delete=models.PROTECT, related_name="intake")
    rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    acquisition_source = models.CharField(max_length=16, choices=AcquisitionSource.choices)
    referral_name = models.CharField(max_length=150, blank=True, default="")
    remarks = models.TextField(blank=True, default="")
    idempotency_key = models.UUIDField()
    request_digest = models.CharField(max_length=64)
    txid = models.BigIntegerField(default=0, editable=False)  # overwritten by the database
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "clients_intake"
        ordering = ["id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["actor", "idempotency_key"], name="clients_intake_actor_key_uniq"
            ),
            models.CheckConstraint(
                condition=Q(acquisition_source__in=["SELF_GENERATED", "REFERRAL", "OTHER"]),
                name="clients_intake_source_chk",
            ),
            models.CheckConstraint(
                condition=Q(acquisition_source="REFERRAL") | Q(referral_name=""),
                name="clients_intake_referral_chk",
            ),
        ]

    def __str__(self):
        return f"client intake {self.pk}"


class ClientIntakeProof(models.Model):
    """Transaction proof, written ONLY by database triggers (clients 0009): which rows of a
    lead's creation chain were inserted by which transaction. The database refuses a direct
    insert, and every update, delete and truncate. Application code never writes it."""

    lead_id = models.BigIntegerField()
    step = models.CharField(max_length=12)  # LEAD / SOURCE / ASSIGNMENT / CONVERSION
    row_id = models.BigIntegerField()
    txid = models.BigIntegerField()

    class Meta:
        db_table = "clients_intake_proof"
        ordering = ["id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["lead_id", "step", "row_id"], name="clients_intake_proof_row_uniq"
            ),
            models.CheckConstraint(
                condition=Q(step__in=["LEAD", "SOURCE", "ASSIGNMENT", "CONVERSION"]),
                name="clients_intake_proof_step_chk",
            ),
        ]

    def __str__(self):
        return f"intake proof {self.lead_id} {self.step}"
