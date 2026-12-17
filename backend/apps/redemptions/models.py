"""Redemption management (owner decisions D1-D18, 2 Nov 2026).

- RedemptionRequest: a client's request to redeem, with the REQUESTED, APPROVED and (per execution)
  ACTUAL amounts kept apart. `rm` is the client's RM at the time of the request and never changes
  (historical attribution; a reassignment does not rewrite it).
- RedemptionExecution: one externally executed (partial) redemption with its own amount, date,
  reference, status and verification. Only VERIFIED executions are outflow; RECORDED and VERIFIED
  executions reserve part of the approved amount.
- Two event tables keep the append-only history of every transition, with the single-person
  exception fields.
Nothing is ever deleted or overwritten: database triggers (migration 0002) refuse DELETE and
TRUNCATE, freeze the identity columns, allow only the transitions in `transitions.py`, keep the
approved amount write-once, and stop the reserved amount exceeding the approved amount.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from .constants import EXCEPTION_KINDS


class RequestSource(models.TextChoices):
    RM_REQUEST = "RM_REQUEST", "Requested by the relationship manager"
    OPS_ON_BEHALF = "OPS_ON_BEHALF", "Recorded by Operations for the client"
    OPS_RECORDED_EXECUTED = (
        "OPS_RECORDED_EXECUTED",
        "Already executed externally (prior authorization)",
    )


class RequestStatus(models.TextChoices):
    SUBMITTED = "SUBMITTED", "Awaiting approval"
    RETURNED = "RETURNED", "Returned for correction"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"
    CANCELLED = "CANCELLED", "Cancelled"
    CLOSED = "CLOSED", "Closed"


class ExecutionStatus(models.TextChoices):
    RECORDED = "RECORDED", "Recorded, awaiting verification"
    VERIFIED = "VERIFIED", "Verified"
    REJECTED = "REJECTED", "Rejected"
    VOIDED = "VOIDED", "Voided after verification"


EXCEPTION_KIND_CHOICES = [(k, k.replace("_", " ").title()) for k in EXCEPTION_KINDS]


class RedemptionRequest(models.Model):
    client = models.ForeignKey(
        "clients.Client", on_delete=models.PROTECT, related_name="redemption_requests"
    )
    rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    rm_assignment = models.ForeignKey(
        "clients.ClientAssignment",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    product_category = models.ForeignKey(
        "crm.ProductCategory", on_delete=models.PROTECT, related_name="+"
    )
    source = models.CharField(max_length=24, choices=RequestSource.choices)
    requested_amount = models.DecimalField(max_digits=18, decimal_places=2)
    approved_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    request_date = models.DateField()
    note = models.CharField(max_length=300, blank=True, default="")
    prior_auth_ref = models.CharField(max_length=300, blank=True, default="")
    prior_auth_date = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=10, choices=RequestStatus.choices, default=RequestStatus.SUBMITTED
    )
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    initiated_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True, default="")
    decision_ref = models.CharField(max_length=300, blank=True, default="")
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    close_reason = models.TextField(blank=True, default="")
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "redemptions_request"
        ordering = ["-initiated_at", "-id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["client", "status"], name="redemptions_req_client_idx"),
            models.Index(fields=["rm", "status"], name="redemptions_req_rm_idx"),
            models.Index(fields=["status", "initiated_at"], name="redemptions_req_status_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(requested_amount__gt=0)
                & (
                    Q(approved_amount__isnull=True)
                    | (
                        Q(approved_amount__gt=0)
                        & Q(approved_amount__lte=models.F("requested_amount"))
                    )
                ),
                name="redemptions_req_amount_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=["SUBMITTED", "RETURNED", "REJECTED"])
                | Q(approved_amount__isnull=True),
                name="redemptions_req_unapproved_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=["APPROVED", "CLOSED"])
                | (
                    Q(approved_amount__isnull=False)
                    & Q(decided_by__isnull=False)
                    & Q(decided_at__isnull=False)
                ),
                name="redemptions_req_approved_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=["RETURNED", "REJECTED"]) | ~Q(decision_note=""),
                name="redemptions_req_decision_note_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=["CLOSED", "CANCELLED"])
                | (~Q(close_reason="") & Q(closed_by__isnull=False) & Q(closed_at__isnull=False)),
                name="redemptions_req_closed_chk",
            ),
            models.CheckConstraint(
                condition=~Q(source="OPS_RECORDED_EXECUTED")
                | (~Q(prior_auth_ref="") & Q(prior_auth_date__isnull=False)),
                name="redemptions_req_prior_auth_chk",
            ),
        ]

    def __str__(self):
        return f"Redemption request {self.pk}"


class RedemptionExecution(models.Model):
    request = models.ForeignKey(
        RedemptionRequest, on_delete=models.PROTECT, related_name="executions"
    )
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    execution_date = models.DateField()
    reference = models.CharField(max_length=60)
    reference_key = models.CharField(max_length=60)
    evidence_note = models.CharField(max_length=300, blank=True, default="")
    status = models.CharField(
        max_length=10, choices=ExecutionStatus.choices, default=ExecutionStatus.RECORDED
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    submitted_at = models.DateTimeField(auto_now_add=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True, default="")
    decision_ref = models.CharField(max_length=300, blank=True, default="")
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    voided_at = models.DateTimeField(null=True, blank=True)
    void_reason = models.TextField(blank=True, default="")
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "redemptions_execution"
        ordering = ["execution_date", "id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["request", "status"], name="redemptions_exec_request_idx"),
            models.Index(fields=["status", "execution_date"], name="redemptions_exec_date_idx"),
            models.Index(fields=["verified_at"], name="redemptions_exec_verified_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["reference_key"],
                condition=Q(status__in=["RECORDED", "VERIFIED"]),
                name="redemptions_exec_ref_active_unique",
            ),
            models.CheckConstraint(condition=Q(amount__gt=0), name="redemptions_exec_amount_chk"),
            models.CheckConstraint(
                condition=~Q(status="RECORDED")
                | (Q(verified_at__isnull=True) & Q(voided_at__isnull=True)),
                name="redemptions_exec_recorded_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="VERIFIED")
                | (
                    Q(verified_by__isnull=False)
                    & Q(verified_at__isnull=False)
                    & Q(voided_at__isnull=True)
                ),
                name="redemptions_exec_verified_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="REJECTED")
                | (
                    Q(verified_by__isnull=False)
                    & Q(verified_at__isnull=False)
                    & ~Q(decision_note="")
                ),
                name="redemptions_exec_rejected_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="VOIDED")
                | (
                    Q(verified_by__isnull=False)
                    & Q(verified_at__isnull=False)
                    & Q(voided_by__isnull=False)
                    & Q(voided_at__isnull=False)
                    & ~Q(void_reason="")
                ),
                name="redemptions_exec_voided_chk",
            ),
        ]

    def __str__(self):
        return f"Redemption execution {self.pk}"


class _EventBase(models.Model):
    """Append-only (trigger). Exception fields are filled only when one person acted in two roles
    on the same request / execution: kind, a reason of at least 10 characters, the evidence
    reference of the exception, and how many eligible handlers existed at that moment."""

    action = models.CharField(max_length=40)
    from_status = models.CharField(max_length=10, blank=True, default="")
    to_status = models.CharField(max_length=10, blank=True, default="")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reason = models.TextField(blank=True, default="")
    reference = models.CharField(max_length=300, blank=True, default="")
    snapshot_old = models.JSONField(null=True, blank=True)
    snapshot_new = models.JSONField(null=True, blank=True)
    exception_kind = models.CharField(
        max_length=24, choices=EXCEPTION_KIND_CHOICES, blank=True, default=""
    )
    exception_reason = models.TextField(blank=True, default="")
    exception_reference = models.CharField(max_length=300, blank=True, default="")
    eligible_count = models.PositiveSmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True
        ordering = ["created_at", "id"]
        default_permissions = ()


def _exception_constraints(prefix):
    return [
        models.CheckConstraint(
            condition=Q(exception_kind="") | Q(exception_kind__in=list(EXCEPTION_KINDS)),
            name=f"{prefix}_exception_kind_chk",
        ),
        models.CheckConstraint(
            condition=Q(exception_kind="")
            | (
                ~Q(exception_reason="")
                & ~Q(exception_reference="")
                & Q(eligible_count__isnull=False)
            ),
            name=f"{prefix}_exception_fields_chk",
        ),
    ]


class RedemptionRequestEvent(_EventBase):
    request = models.ForeignKey(RedemptionRequest, on_delete=models.PROTECT, related_name="events")

    class Meta(_EventBase.Meta):
        db_table = "redemptions_request_event"
        indexes = [
            models.Index(fields=["request", "created_at"], name="redemptions_reqev_request_idx")
        ]
        constraints = _exception_constraints("redemptions_reqev")

    def __str__(self):
        return f"Redemption request event {self.pk}"


class RedemptionExecutionEvent(_EventBase):
    execution = models.ForeignKey(
        RedemptionExecution, on_delete=models.PROTECT, related_name="events"
    )
    request = models.ForeignKey(RedemptionRequest, on_delete=models.PROTECT, related_name="+")

    class Meta(_EventBase.Meta):
        db_table = "redemptions_execution_event"
        indexes = [
            models.Index(fields=["execution", "created_at"], name="redemptions_exev_exec_idx"),
            models.Index(fields=["request", "created_at"], name="redemptions_exev_request_idx"),
        ]
        constraints = _exception_constraints("redemptions_exev")

    def __str__(self):
        return f"Redemption execution event {self.pk}"


# --- Phase 5, step 1 (portfolio update pending): the database foundation -------------------------
# A VERIFIED redemption execution of an eligible product obliges the responsible RM to refresh the
# client's portfolio through the EXISTING portfolio review and Admin approval. Nothing here changes
# a portfolio value, a review, an R13 input or a flow figure; the pending marker of a client is
# derived (an OPEN or UNABLE obligation exists), never a column of `Client`. Lifecycle services,
# hooks, reminders, API and screens are later steps; migration 0004 holds the integrity triggers.


class ObligationKind(models.TextChoices):
    REDEMPTION_UPDATE = "REDEMPTION_UPDATE", "Portfolio update after a verified redemption"
    CORRECTION = "CORRECTION", "Correction after a covered redemption was voided"


class ObligationStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    UNABLE = "UNABLE", "Unable to assess (follow-up set)"
    RESOLVED = "RESOLVED", "Resolved"
    CANCELLED = "CANCELLED", "Cancelled"


class ItemStatus(models.TextChoices):
    PENDING = "PENDING", "Pending a covering review"
    COVERED = "COVERED", "Covered by an approved review"
    VOIDED = "VOIDED", "Voided before it was covered"


OPEN_OBLIGATION_STATUSES = (ObligationStatus.OPEN, ObligationStatus.UNABLE)


class PortfolioUpdateObligation(models.Model):
    """At most one OPEN / UNABLE obligation per client and kind (partial unique index)."""

    client = models.ForeignKey(
        "clients.Client", on_delete=models.PROTECT, related_name="portfolio_update_obligations"
    )
    kind = models.CharField(max_length=20, choices=ObligationKind.choices)
    status = models.CharField(
        max_length=10, choices=ObligationStatus.choices, default=ObligationStatus.OPEN
    )
    # The CURRENT responsible RM; follows a client reassignment. The frozen attribution of each
    # redemption lives on its item (frozen_rm) and on the request, never here.
    responsible_rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    unable_reason = models.TextField(blank=True, default="")
    next_followup_on = models.DateField(null=True, blank=True)
    cancel_reason = models.TextField(blank=True, default="")
    opened_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "redemptions_pu_obligation"
        ordering = ["-opened_at", "-id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["client", "status"], name="redemptions_puo_client_idx"),
            models.Index(fields=["responsible_rm", "status"], name="redemptions_puo_rm_idx"),
            models.Index(fields=["status", "next_followup_on"], name="redemptions_puo_follow_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["client", "kind"],
                condition=Q(status__in=["OPEN", "UNABLE"]),
                name="redemptions_puo_one_open_per_kind",
            ),
            models.CheckConstraint(
                condition=Q(kind__in=ObligationKind.values), name="redemptions_puo_kind_chk"
            ),
            models.CheckConstraint(
                condition=Q(status__in=ObligationStatus.values), name="redemptions_puo_status_chk"
            ),
            models.CheckConstraint(
                condition=~Q(status="UNABLE")
                | (~Q(unable_reason="") & Q(next_followup_on__isnull=False)),
                name="redemptions_puo_unable_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="CANCELLED") | ~Q(cancel_reason=""),
                name="redemptions_puo_cancelled_chk",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status__in=["OPEN", "UNABLE"], closed_at__isnull=True)
                    | Q(status__in=["RESOLVED", "CANCELLED"], closed_at__isnull=False)
                ),
                name="redemptions_puo_closed_chk",
            ),
        ]

    def __str__(self):
        return f"Portfolio update obligation {self.pk}"


class PortfolioUpdateItem(models.Model):
    """One verified execution (REDEMPTION_UPDATE item) or one voided, already covered execution
    (CORRECTION item), with the amount, reference and frozen RM exactly as verified. The columns
    that copy the execution / request are checked against them by the insert trigger."""

    obligation = models.ForeignKey(
        PortfolioUpdateObligation, on_delete=models.PROTECT, related_name="items"
    )
    kind = models.CharField(max_length=20, choices=ObligationKind.choices)
    execution = models.ForeignKey(
        RedemptionExecution, on_delete=models.PROTECT, related_name="portfolio_update_items"
    )
    request = models.ForeignKey(
        RedemptionRequest, on_delete=models.PROTECT, related_name="portfolio_update_items"
    )
    product_category = models.ForeignKey(
        "crm.ProductCategory", on_delete=models.PROTECT, related_name="+"
    )
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    execution_date = models.DateField()
    reference = models.CharField(max_length=60)
    verified_at = models.DateTimeField()
    # The instant a covering revision must be submitted STRICTLY AFTER: the execution's
    # verification time (REDEMPTION_UPDATE item) or its void time (CORRECTION item).
    basis_at = models.DateTimeField()
    frozen_rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=10, choices=ItemStatus.choices, default=ItemStatus.PENDING)
    covered_by_review = models.ForeignKey(
        "clients.PortfolioReview", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    covered_at = models.DateTimeField(null=True, blank=True)
    voided_at = models.DateTimeField(null=True, blank=True)
    void_reason = models.TextField(blank=True, default="")
    original_item = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="corrections"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "redemptions_pu_item"
        ordering = ["verified_at", "id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["obligation", "status"], name="redemptions_pui_obl_idx"),
            models.Index(fields=["request"], name="redemptions_pui_request_idx"),
        ]
        constraints = [
            # One item per execution and kind: one REDEMPTION_UPDATE item and, once it was voided
            # after being covered, one CORRECTION item (an execution is voided at most once).
            models.UniqueConstraint(
                fields=["execution", "kind"], name="redemptions_pui_one_per_execution"
            ),
            models.CheckConstraint(
                condition=Q(kind__in=ObligationKind.values), name="redemptions_pui_kind_chk"
            ),
            models.CheckConstraint(
                condition=Q(status__in=ItemStatus.values), name="redemptions_pui_status_chk"
            ),
            models.CheckConstraint(condition=Q(amount__gt=0), name="redemptions_pui_amount_chk"),
            models.CheckConstraint(
                condition=(
                    Q(kind="REDEMPTION_UPDATE", original_item__isnull=True)
                    | (
                        Q(kind="CORRECTION", original_item__isnull=False)
                        & ~Q(void_reason="")
                        & ~Q(status="VOIDED")
                    )
                ),
                name="redemptions_pui_correction_chk",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="COVERED", covered_by_review__isnull=False, covered_at__isnull=False)
                    | (
                        ~Q(status="COVERED")
                        & Q(covered_by_review__isnull=True, covered_at__isnull=True)
                    )
                ),
                name="redemptions_pui_covered_chk",
            ),
            models.CheckConstraint(
                condition=(Q(status="VOIDED", voided_at__isnull=False) & ~Q(void_reason=""))
                | (~Q(status="VOIDED") & Q(voided_at__isnull=True)),
                name="redemptions_pui_voided_chk",
            ),
        ]

    def __str__(self):
        return f"Portfolio update item {self.pk}"


class PortfolioUpdateItemDeclaration(models.Model):
    """A review revision explicitly names an item it answers, with the supporting evidence. A
    returned / revised / resubmitted review declares again on its NEW revision: the unique pair
    is (item, revision). Editable only while the revision is a DRAFT (trigger)."""

    item = models.ForeignKey(
        PortfolioUpdateItem, on_delete=models.PROTECT, related_name="declarations"
    )
    revision = models.ForeignKey(
        "clients.PortfolioReviewRevision", on_delete=models.PROTECT, related_name="+"
    )
    evidence_reference = models.CharField(max_length=500)
    declared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    declared_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "redemptions_pu_declaration"
        ordering = ["declared_at", "id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["item", "revision"], name="redemptions_pud_item_revision_unique"
            ),
        ]

    def __str__(self):
        return f"Portfolio update declaration {self.pk}"


class PortfolioUpdateEvent(models.Model):
    """Append-only (trigger) history: opened, item added, unable, covered, voided, correction
    opened, reassigned, reminder / escalation sent, no recipient. `stage_key` makes a reminder
    stage unique per obligation; the actor is empty for the scheduled job."""

    obligation = models.ForeignKey(
        PortfolioUpdateObligation, on_delete=models.PROTECT, related_name="events"
    )
    item = models.ForeignKey(
        PortfolioUpdateItem, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    action = models.CharField(max_length=40)
    from_status = models.CharField(max_length=10, blank=True, default="")
    to_status = models.CharField(max_length=10, blank=True, default="")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reason = models.TextField(blank=True, default="")
    reference = models.CharField(max_length=300, blank=True, default="")
    stage_key = models.CharField(max_length=60, blank=True, default="")
    details = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "redemptions_pu_event"
        ordering = ["created_at", "id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["obligation", "created_at"], name="redemptions_pue_obl_idx")
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["obligation", "stage_key"],
                condition=~Q(stage_key=""),
                name="redemptions_pue_stage_unique",
            ),
        ]

    def __str__(self):
        return f"Portfolio update event {self.pk}"
