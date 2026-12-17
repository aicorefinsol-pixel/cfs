"""Portfolio Phase 1: the Investment Product Master and its audit events.

Identity fields (code, product_type, category, provider, plan, option) never change after
creation; name and exit_load_disclosure change with an actor and a reason; is_active changes only
through deactivate / reactivate, alone, with an actor and a reason. product_type is a display
classification: it never authorizes switching (later phases use explicit execution profiles).

The audit event of every creation and change is written BY THE DATABASE (migration 0002): an
INSERT / UPDATE trigger on the product table writes the event itself, in the same statement; a
direct INSERT into the event table is refused; events are append-only. The service therefore
supplies only the actor (updated_by), the reason (last_reason) and version + 1. The CHECK
constraints and triggers are SQL in the migrations, not Django constraints."""

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.portfolio_holdings.fields import ExactDecimalField


class InvestmentProduct(models.Model):
    code = models.CharField(max_length=30, unique=True)  # identity, immutable
    name = models.CharField(max_length=200)  # mutable with reason and audit event
    product_type = models.CharField(max_length=30)  # identity; display classification only
    category = models.ForeignKey(
        "crm.ProductCategory", on_delete=models.PROTECT, related_name="+"
    )  # identity, immutable
    provider = models.CharField(max_length=200)  # identity, immutable
    plan = models.CharField(max_length=30, blank=True, default="")  # identity, immutable
    option = models.CharField(max_length=30, blank=True, default="")  # identity, immutable
    exit_load_disclosure = models.TextField(blank=True, default="")  # mutable with reason + event
    is_active = models.BooleanField(default=True)  # only via deactivate / reactivate
    version = models.PositiveIntegerField(default=1)  # system-managed: +1 per change
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)
    last_reason = models.TextField()

    class Meta:
        db_table = "portfolio_changes_product"
        ordering = ["code"]
        default_permissions = ()
        permissions = [
            (
                "manage_products",
                "Create, edit and deactivate Product Master entries (Admin; never the Boss)",
            ),
        ]

    def __str__(self):
        return f"{self.code}: {self.name}"


class ProductEventAction(models.TextChoices):
    CREATED = "CREATED", "Created"
    UPDATED = "UPDATED", "Updated"
    DEACTIVATED = "DEACTIVATED", "Deactivated"
    REACTIVATED = "REACTIVATED", "Reactivated"


class InvestmentProductEvent(models.Model):
    """Append-only. Rows are written only by the database trigger of the product table; the
    application reads them and never inserts, updates or deletes one."""

    product = models.ForeignKey(InvestmentProduct, on_delete=models.PROTECT, related_name="events")
    version = models.PositiveIntegerField()  # the product version this event produced
    action = models.CharField(max_length=12, choices=ProductEventAction.choices)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reason = models.TextField()
    snapshot_old = models.JSONField(blank=True, null=True)
    snapshot_new = models.JSONField()
    created_at = models.DateTimeField()

    class Meta:
        db_table = "portfolio_changes_product_event"
        ordering = ["product_id", "version"]
        default_permissions = ()

    def __str__(self):
        return f"{self.action} of product {self.product_id} (v{self.version})"


# ==================================================================================================
# Package 3 (Nov 2026): RM product-change recommendations, Operations tasks, execution, independent
# post-execution review, Admin escalation and separate mandate tasks.
#
# Review CONTENT reuses the existing review chain: a ProductChangeLine hangs off a
# clients.PortfolioReviewRevision (draft -> frozen at submission, history kept, a rejection opens
# the
# next revision). Nothing here writes the official metric tables (clients_portfolio_value /
# clients_portfolio_change). Holdings change ONLY when an Operations task is executed
# (portfolio_changes 0006 trigger -> the product-level ledger of portfolio_holdings 0009).
# ==================================================================================================


class ChangeArea(models.TextChoices):
    """The five approved Portfolio Value / Change Areas. There is deliberately NO AUM area."""

    LUMP_SUM = "LUMP_SUM", "Lump Sum"
    SIP_MONTHLY = "SIP_MONTHLY", "SIP (Monthly)"
    INSURANCE_PREMIUM_COVER = "INSURANCE_PREMIUM_COVER", "Insurance Premium / Cover"
    LOAN_SANCTIONED = "LOAN_SANCTIONED", "Loan Sanctioned"
    LOAN_OUTSTANDING = "LOAN_OUTSTANDING", "Loan Outstanding"


# area -> the asset class of the holdings it concerns, and whether an execution changes the AMOUNT
# of
# a holding. A monthly SIP contribution and a loan sanction are not current holding values (Package
# 2
# keeps them out of every holding amount), so executing them never reduces or closes an existing
# holding; they only make sure the recommended product appears among the holdings.
AREA_ASSET_CLASS = {
    "LUMP_SUM": "INVESTMENT",
    "SIP_MONTHLY": "INVESTMENT",
    "INSURANCE_PREMIUM_COVER": "INSURANCE",
    "LOAN_SANCTIONED": "LIABILITY",
    "LOAN_OUTSTANDING": "LIABILITY",
}
# The kind of ledger value each area carries. A SIP (Monthly) carries NO holding value: an executed
# SIP
# is a monthly commitment counted per product by the holdings read model
# (portfolio_holdings.selectors).
AREA_VALUE_KIND = {
    "LUMP_SUM": "CURRENT_VALUE",
    "INSURANCE_PREMIUM_COVER": "INSURANCE_COVER",
    "LOAN_SANCTIONED": "LOAN_SANCTIONED",
    "LOAN_OUTSTANDING": "LOAN_OUTSTANDING",
}
# Replacing an existing product (full or partial) is REQUIRED for these areas, OPTIONAL for Loan
# Sanctioned (empty = the existing loan is untouched) and not applicable to a SIP.
CLOSURE_REQUIRED_AREAS = ("LUMP_SUM", "INSURANCE_PREMIUM_COVER", "LOAN_OUTSTANDING")
# ACTIONS inside an area (not new areas): a redemption / exit of an existing holding and the stop
# of a
# SIP commitment. "" is the ordinary change / switch.
REDEMPTION_ACTIONS = ("PARTIAL_REDEMPTION", "FULL_REDEMPTION")
ACTION_LABELS = {
    "PARTIAL_REDEMPTION": "Partial Redemption / Partial Exit",
    "FULL_REDEMPTION": "Full Redemption / Full Exit",
    "SIP_STOP": "SIP Stop / Mandate Cancellation",
}
AREA_ACTIONS = {
    "LUMP_SUM": REDEMPTION_ACTIONS,
    "INSURANCE_PREMIUM_COVER": REDEMPTION_ACTIONS,
    "LOAN_OUTSTANDING": REDEMPTION_ACTIONS,
    "SIP_MONTHLY": ("SIP_STOP",),
    "LOAN_SANCTIONED": (),
}
SIP_SOURCES = ("BASELINE_MANDATE", "EXECUTED_TASK")
CLOSURE_OPTIONAL_AREAS = ("LOAN_SANCTIONED",)
VALUE_BEARING_AREAS = (*CLOSURE_REQUIRED_AREAS, *CLOSURE_OPTIONAL_AREAS)
AREA_IDENTIFIER_KINDS = {
    "INVESTMENT": ("FOLIO", "ACCOUNT"),
    "INSURANCE": ("POLICY",),
    "LIABILITY": ("LOAN",),
}


class ProductChangeLine(models.Model):
    """One area section of a Portfolio Review revision (the same six fields in every section).
    Editable only while its revision is a DRAFT (database trigger)."""

    revision = models.ForeignKey(
        "clients.PortfolioReviewRevision", on_delete=models.PROTECT, related_name="product_lines"
    )
    area = models.CharField(max_length=24, choices=ChangeArea.choices)
    # A. NULL = "No Existing Product" (a genuinely new investment)
    existing_position = models.ForeignKey(
        "portfolio_holdings.HoldingPosition",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    existing_entry_id = models.BigIntegerField(null=True, blank=True)  # frozen at submission
    # the client's verified baseline this section was submitted against (frozen at submission):
    # Accept
    # All refuses when a rebaseline has replaced it meanwhile
    baseline_snapshot_id = models.BigIntegerField(null=True, blank=True)
    existing_amount = ExactDecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    # the ACTION of the section: "" = change / switch, a redemption / exit of the existing holding,
    # or
    # the stop of one SIP commitment (stop_source / stop_id name it; Product fields then describe
    # it)
    action = models.CharField(max_length=20, blank=True, default="")
    stop_source = models.CharField(max_length=20, blank=True, default="")
    stop_id = models.BigIntegerField(null=True, blank=True)
    # B. a Product Master product, OR a product name typed in by the RM (never a Master record)
    product = models.ForeignKey(
        InvestmentProduct, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    manual_product_name = models.CharField(max_length=200, blank=True, default="")
    # C. the real product category (not the area)
    category = models.ForeignKey("crm.ProductCategory", on_delete=models.PROTECT, related_name="+")
    # D. optional; NULL means unavailable, never zero
    amount = ExactDecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    # set when this section retries a CANCELLED Operations task (a fresh recommendation, fresh
    # approval)
    retry_of_task = models.ForeignKey(
        "ProductChangeTask", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reason = models.TextField()  # E. mandatory
    evidence_reference = models.CharField(max_length=500)  # F. mandatory
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "portfolio_changes_line"
        ordering = ["revision", "id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["revision", "existing_position"],
                condition=Q(existing_position__isnull=False),
                name="pchanges_line_one_per_position",
            ),
            models.CheckConstraint(
                condition=Q(area__in=ChangeArea.values), name="pchanges_line_area_chk"
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(action="")
                    | Q(product__isnull=False, manual_product_name="")
                    | (Q(product__isnull=True) & ~Q(manual_product_name=""))
                ),
                name="pchanges_line_product_chk",
            ),
            models.CheckConstraint(
                condition=Q(action__in=["", "PARTIAL_REDEMPTION", "FULL_REDEMPTION", "SIP_STOP"]),
                name="pchanges_line_action_chk",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        action="SIP_STOP",
                        stop_source__in=["BASELINE_MANDATE", "EXECUTED_TASK"],
                        stop_id__isnull=False,
                        existing_position__isnull=True,
                    )
                    | (~Q(action="SIP_STOP") & Q(stop_source="", stop_id__isnull=True))
                ),
                name="pchanges_line_stop_chk",
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(action__in=["PARTIAL_REDEMPTION", "FULL_REDEMPTION"])
                    | Q(existing_position__isnull=False)
                ),
                name="pchanges_line_redemption_chk",
            ),
            models.CheckConstraint(condition=~Q(reason=""), name="pchanges_line_reason_chk"),
            models.CheckConstraint(
                condition=~Q(evidence_reference=""), name="pchanges_line_evidence_chk"
            ),
            models.CheckConstraint(
                condition=Q(amount__isnull=True) | Q(amount__gte=0), name="pchanges_line_amount_chk"
            ),
        ]

    def __str__(self):
        return f"{self.area} line {self.pk}"


class TaskStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    EXECUTED = "EXECUTED", "Executed"
    # only through an APPROVED cancellation request; the task and its history are never deleted
    CANCELLED = "CANCELLED", "Cancelled"


class Closure(models.TextChoices):
    FULL = "FULL", "Full replacement"
    PARTIAL = "PARTIAL", "Partial replacement"


class ProductChangeTask(models.Model):
    """One Operations task per approved product-change line, with its own status and history. A
    task is created only by Admin Accept All (database guard) and is executed once. Failure,
    retry, cancellation and reassignment are NOT modelled (owner decisions pending)."""

    line = models.OneToOneField(ProductChangeLine, on_delete=models.PROTECT, related_name="task")
    portfolio_review = models.ForeignKey(
        "clients.PortfolioReview", on_delete=models.PROTECT, related_name="+"
    )
    client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=9, choices=TaskStatus.choices, default=TaskStatus.PENDING)
    # a fresh task that retries a CANCELLED one: it still needs its own review and Accept All
    retry_of = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="retries"
    )
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    # --- execution (all empty while PENDING) ---
    executed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    executed_at = models.DateTimeField(null=True, blank=True)
    execution_date = models.DateField(null=True, blank=True)
    closure = models.CharField(max_length=7, blank=True, default="")
    executed_amount = ExactDecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    identifier_kind = models.CharField(max_length=10, blank=True, default="")
    identifier_value = models.CharField(max_length=120, blank=True, default="")
    identifier_key = models.CharField(max_length=120, blank=True, default="")
    execution_evidence = models.CharField(max_length=500, blank=True, default="")
    execution_remarks = models.TextField(blank=True, default="")

    class Meta:
        db_table = "portfolio_changes_task"
        ordering = ["id"]
        default_permissions = ()
        indexes = [models.Index(fields=["status", "id"], name="pchanges_task_status_idx")]
        constraints = [
            # a cancelled task is retried at most once (the retry is what is retried next)
            models.UniqueConstraint(
                fields=["retry_of"],
                condition=Q(retry_of__isnull=False),
                name="pchanges_task_one_live_retry",
            ),
        ]

    def __str__(self):
        return f"Task {self.pk} ({self.status})"


class TaskEvent(models.Model):
    """Append-only history of a task and of its mandate tasks (database trigger)."""

    task = models.ForeignKey(ProductChangeTask, on_delete=models.PROTECT, related_name="events")
    mandate_task = models.ForeignKey(
        "MandateTask", null=True, blank=True, on_delete=models.PROTECT, related_name="events"
    )
    action = models.CharField(max_length=30)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "portfolio_changes_event"
        ordering = ["task", "id"]
        default_permissions = ()

    def __str__(self):
        return f"Task {self.task_id} {self.action}"


class ReviewOutcome(models.TextChoices):
    PENDING = "PENDING", "Review pending"
    SATISFACTORY = "SATISFACTORY", "Satisfactory"
    EXCEPTION_RAISED = "EXCEPTION_RAISED", "Exception raised"


class ExecutionReview(models.Model):
    """The independent post-execution review of an executed task: a SEPARATE record and indicator.
    It never gates the execution or the holdings update. EXCEPTION_RESOLVED / compensating
    corrections are NOT modelled: correction authority is an open owner decision."""

    task = models.OneToOneField(ProductChangeTask, on_delete=models.PROTECT, related_name="review")
    status = models.CharField(
        max_length=16, choices=ReviewOutcome.choices, default=ReviewOutcome.PENDING
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    remarks = models.TextField(blank=True, default="")
    evidence_reference = models.CharField(max_length=500, blank=True, default="")
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "portfolio_changes_exec_review"
        ordering = ["id"]
        default_permissions = ()

    def __str__(self):
        return f"Review of task {self.task_id} ({self.status})"


class EscalationStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    RESOLVED = "RESOLVED", "Resolved"


class PortfolioEscalation(models.Model):
    """A record and a signal, nothing more: it grants no authority and resolving it changes no
    review, execution or holdings record. Two kinds: NO_ELIGIBLE_REVIEWER (an executed task whose
    independent review has nobody eligible; points at the review) and NO_ELIGIBLE_EXECUTOR (an
    approved task still PENDING with nobody eligible to execute it; points at the task, which stays
    PENDING and is never claimed, assigned or executed by an Admin or the Boss)."""

    exec_review = models.ForeignKey(
        ExecutionReview, null=True, blank=True, on_delete=models.PROTECT, related_name="escalations"
    )
    task = models.ForeignKey(
        ProductChangeTask,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="escalations",
    )
    status = models.CharField(max_length=8, choices=EscalationStatus.choices, default="OPEN")
    reason_code = models.CharField(max_length=40, default="NO_ELIGIBLE_REVIEWER")
    opened_at = models.DateTimeField(auto_now_add=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolution_note = models.TextField(blank=True, default="")
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "portfolio_changes_escalation"
        ordering = ["id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["exec_review"],
                condition=Q(status="OPEN"),
                name="pchanges_escalation_one_open",
            ),
            models.UniqueConstraint(
                fields=["task"],
                condition=Q(status="OPEN"),
                name="pchanges_escalation_one_open_task",
            ),
        ]

    def __str__(self):
        return f"Escalation {self.pk} ({self.reason_code}, {self.status})"

    @property
    def target_task(self):
        return self.task if self.task_id is not None else self.exec_review.task


class MandateTask(models.Model):
    """A separate OPERATIONAL mandate task for ONE product change that requires a mandate. Three
    independent stages - sending/submission, verification/registration, execution/activation -
    each with its own actor, time and reference. It is not the baseline snapshot's permanent
    mandate ownership and not the holdings ledger."""

    task = models.ForeignKey(
        ProductChangeTask, on_delete=models.PROTECT, related_name="mandate_tasks"
    )
    requirement_note = models.TextField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    version = models.PositiveIntegerField(default=1)
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    sent_at = models.DateTimeField(null=True, blank=True)
    sent_reference = models.CharField(max_length=300, blank=True, default="")
    registered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    registered_at = models.DateTimeField(null=True, blank=True)
    registered_reference = models.CharField(max_length=300, blank=True, default="")
    activated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    activated_at = models.DateTimeField(null=True, blank=True)
    activated_reference = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        db_table = "portfolio_changes_mandate_task"
        ordering = ["id"]
        default_permissions = ()

    def __str__(self):
        return f"Mandate task {self.pk} for task {self.task_id}"


class CancellationStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"


class TaskCancellationRequest(models.Model):
    """An eligible OPS employee asks to cancel a PENDING task (reason mandatory); an active,
    authorized,
    uninvolved Admin - never the requester, never a Boss - approves or rejects it. Only an APPROVED
    request cancels the task (database trigger); nothing is ever deleted or reactivated."""

    task = models.ForeignKey(
        ProductChangeTask, on_delete=models.PROTECT, related_name="cancellation_requests"
    )
    status = models.CharField(
        max_length=8, choices=CancellationStatus.choices, default=CancellationStatus.PENDING
    )
    reason = models.TextField()
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True, default="")
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "portfolio_changes_cancellation"
        ordering = ["id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["task"], condition=Q(status="PENDING"), name="pchanges_cancel_one_pending"
            ),
        ]

    def __str__(self):
        return f"Cancellation request {self.pk} for task {self.task_id} ({self.status})"
