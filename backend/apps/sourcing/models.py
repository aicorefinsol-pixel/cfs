"""Common business sourcing (Dec 2026).

Source employee  = who found the prospect. PERMANENT (DB trigger), credited on verified completion.
Processing employee = who works the prospect in the processing department queue. Separate identity.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q


class Product(models.TextChoices):
    INSURANCE = "INSURANCE", "Insurance"
    LOAN = "LOAN", "Loan"
    SIP = "SIP", "SIP"
    LUMPSUM = "LUMPSUM", "Lumpsum"


# Processing department (org.Department.code) that works each product's prospects.
PROCESSING_DEPARTMENT = {
    Product.INSURANCE: "INS",
    Product.LOAN: "LOAN",
    Product.SIP: "OPS",
    Product.LUMPSUM: "OPS",
}
# Common quarterly KPI (I15-I18) credited by each product.
PRODUCT_TARGET_CODE = {
    Product.INSURANCE: "I15",
    Product.SIP: "I16",
    Product.LOAN: "I17",
    Product.LUMPSUM: "I18",
}


class SourcingStatus(models.TextChoices):
    SUBMITTED = "SUBMITTED", "Submitted (in queue)"
    ASSIGNED = "ASSIGNED", "Assigned to a processing employee"
    IN_PROGRESS = "IN_PROGRESS", "In progress"
    COMPLETED = "COMPLETED", "Completed (verified)"
    CANCELLED = "CANCELLED", "Cancelled"
    FAILED = "FAILED", "Failed / lost"
    NOT_INTERESTED = "NOT_INTERESTED", "Not interested"


OPEN_STATUSES = ("SUBMITTED", "ASSIGNED", "IN_PROGRESS")


class SourcedProspect(models.Model):
    product = models.CharField(max_length=10, choices=Product.choices)
    # Optional company metadata on sourced prospects; blank is valid.
    organization_name = models.CharField(max_length=150, blank=True, default="")
    name = models.CharField(max_length=150)
    name_key = models.CharField(max_length=160)
    mobile = models.CharField(max_length=24, blank=True, default="")
    details = models.TextField(blank=True, default="")
    estimated_value = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    # The ORIGINAL source employee, set once and never changed (database trigger).
    # NULL only for a lead an Admin without an Employee record created (Dec 2026,
    # Option A): such a lead earns no sourcing credit.
    source_employee = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    processing_department = models.ForeignKey(
        "org.Department", on_delete=models.PROTECT, related_name="+"
    )
    processing_employee = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(
        max_length=16, choices=SourcingStatus.choices, default=SourcingStatus.SUBMITTED
    )
    # Product-specific working stage (see stages.py). VERIFIED / EVIDENCE_SUBMITTED are system
    # stages: only the evidence service writes them, never a manual status dropdown.
    stage = models.CharField(max_length=24, blank=True, default="SUBMITTED")
    # SIP / Lumpsum: the Relationship Manager chosen by the Operations employee. After completion
    # this RM owns the client; the RM never receives sourcing credit.
    client_owner = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    crm_client = models.ForeignKey(
        "clients.Client", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    loan_client = models.ForeignKey(
        "sourcing.LoanClient",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="loan_prospects",
    )
    # Reuse of existing models: an insurance prospect lives in insurance.Prospect; a loan / SIP /
    # lumpsum completion is a verified crm.BusinessTransaction.
    insurance_prospect = models.OneToOneField(
        "insurance.Prospect", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    transaction = models.OneToOneField(
        "crm.BusinessTransaction", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    close_reason = models.CharField(max_length=500, blank=True, default="")
    # Dec 2026 (RM Purpose / Product stage): Goal Planning is recorded on the
    # RM-first lead WITHOUT moving its stage; the product the RM selected (SIP /
    # Lumpsum / Loan / Insurance) is the only thing that lets the lead advance.
    goal_planning_at = models.DateTimeField(null=True, blank=True)
    goal_planning_by = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    goal_planning_note = models.CharField(max_length=500, blank=True, default="")
    selected_product = models.CharField(max_length=10, blank=True, default="")
    selected_product_at = models.DateTimeField(null=True, blank=True)
    # Dec 2026 (Operations request): KYC Status is asked BEFORE Document
    # Collection. YES skips document collection.
    kyc_status = models.CharField(max_length=3, blank=True, default="")
    kyc_recorded_at = models.DateTimeField(null=True, blank=True)
    kyc_recorded_by = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # --- Unified Leads (Dec 2026) -------------------------------------------------------------
    # Which processing workflow the lead follows (see stages.py): STANDARD (Loan and every lead
    # that existed before), INS_V2 (Insurance: first touch -> quotation -> payment -> conversion),
    # RM_FIRST (a SIP / Lumpsum lead: the assigned RM qualifies it first) and OPS_REQUEST (the
    # Operations processing request an RM opens for ONE interested product of an RM_FIRST lead).
    workflow = models.CharField(max_length=12, default="STANDARD")
    # An Operations request points at the canonical RM_FIRST lead it belongs to. The source
    # employee, client and RM are copied from it and never diverge.
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="requests"
    )
    # The RM who qualifies a SIP / Lumpsum lead first (identity 2 of 4: creator, RM, Operations
    # processor, client owner).
    assigned_rm = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # The existing CFS client the lead was raised from (RM client profile). Not the client the
    # completion creates (crm_client / loan_client / the insurance client).
    existing_client = models.ForeignKey(
        "clients.Client", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    origin = models.CharField(max_length=24, blank=True, default="LEADS")
    # Immutable lineage (RM pipeline, Dec 2026): the DM lead this request was raised from. Set once
    # at creation, never changed (database trigger); never inferred from a mobile number.
    origin_lead = models.ForeignKey(
        "leads.Lead", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # The verified business amount of the completion. estimated_value stays the submitted estimate.
    actual_amount = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "sourcing_prospect"
        ordering = ["-id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["source_employee", "status"], name="src_p_source_idx"),
            models.Index(
                fields=["processing_department", "status", "processing_employee"],
                name="src_p_queue_idx",
            ),
        ]
        constraints = [
            # DB-level duplicate protection: one OPEN prospect per product + normalised name +
            # mobile, whoever sources it.
            models.UniqueConstraint(
                fields=["product", "name_key", "mobile"],
                condition=Q(
                    status__in=["SUBMITTED", "ASSIGNED", "IN_PROGRESS"], parent__isnull=True
                ),
                name="src_p_open_unique",
            ),
            # One Operations request per product of a lead, ever.
            models.UniqueConstraint(
                fields=["parent", "product"],
                condition=Q(parent__isnull=False),
                name="src_p_request_unique",
            ),
            models.CheckConstraint(
                condition=Q(estimated_value__isnull=True) | Q(estimated_value__gte=0),
                name="src_p_value_chk",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.product})"

    @property
    def lead_no(self) -> str:
        return f"LD-{int(self.pk):06d}"


class EventKind(models.TextChoices):
    SUBMITTED = "SUBMITTED", "Submitted"
    ASSIGNED = "ASSIGNED", "Assigned"
    STATUS = "STATUS", "Status changed"
    CALL = "CALL", "Call / activity"
    NOTE = "NOTE", "Note"
    LINKED = "LINKED", "Transaction linked"
    COMPLETED = "COMPLETED", "Completed (verified)"
    CREDITED = "CREDITED", "Credit given to the source employee"
    REVERSED = "REVERSED", "Credit reversed"
    CORRECTED = "CORRECTED", "Credit corrected"
    STAGE = "STAGE_CHANGE", "Stage changed"
    CONTACT = "CONTACT", "Call logged"
    FOLLOWUP = "FOLLOWUP", "Follow-up"
    DOCUMENT = "DOCUMENT", "Document"
    OWNER = "OWNER", "Relationship Manager selected"
    EVIDENCE = "EVIDENCE", "Completion evidence submitted"
    AUTO_VERIFIED = "AUTO_VERIFIED", "Automatically verified"
    CLIENT = "CLIENT", "Client created / linked"
    NOT_INTERESTED = "NOT_INTERESTED", "Not interested"
    REOPENED = "REOPENED", "Reopened"
    SLA_STARTED = "SLA_STARTED", "Stage clock started"
    SLA_DONE = "SLA_DONE", "Stage completed"
    SLA_OVERDUE = "SLA_OVERDUE", "Stage overdue"
    OVERDUE_REASON = "OVERDUE_REASON", "Overdue reason submitted"
    SLA_STOPPED = "SLA_STOPPED", "Stage clock stopped"
    OVERDUE_REVIEW = "OVERDUE_REVIEW", "Overdue reason reviewed"
    QUOTATION = "QUOTATION", "Quotation"
    QUOTE_DECISION = "QUOTE_DECISION", "Client decision on quotation"
    PAYMENT = "PAYMENT", "Payment"
    PROPOSAL = "PROPOSAL", "Product proposal"
    REQUEST = "REQUEST", "Operations request"
    PURCHASE = "PURCHASE", "Purchase"
    LOAN_P4 = "LOAN_P4", "Loan referral workflow"


class SourcedProspectEvent(models.Model):
    """Append-only stage history and call / activity log (trigger-protected)."""

    prospect = models.ForeignKey(SourcedProspect, on_delete=models.PROTECT, related_name="events")
    kind = models.CharField(max_length=16, choices=EventKind.choices)
    old_status = models.CharField(max_length=24, blank=True, default="")
    new_status = models.CharField(max_length=24, blank=True, default="")
    note = models.TextField(blank=True, default="")
    meta = models.JSONField(blank=True, default=dict)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sourcing_prospect_event"
        ordering = ["id"]
        default_permissions = ()

    def __str__(self):
        return f"{self.kind} for lead #{self.prospect_id}"


class CreditState(models.TextChoices):
    CREDITED = "CREDITED", "Credited"
    REVERSED = "REVERSED", "Reversed"


class SourcingCredit(models.Model):
    """Credit to the ORIGINAL source employee for one verified completion event."""

    prospect = models.OneToOneField(
        SourcedProspect, on_delete=models.PROTECT, related_name="credit"
    )
    product = models.CharField(max_length=10, choices=Product.choices)
    source_employee = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    quarter_start = models.DateField(help_text="First day of the credited quarter")
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    completion_ref = models.CharField(
        max_length=120, help_text="Policy number / transaction id: the idempotency key"
    )
    evidence_ref = models.CharField(max_length=300, blank=True, default="")
    state = models.CharField(
        max_length=10, choices=CreditState.choices, default=CreditState.CREDITED
    )
    credited_at = models.DateTimeField(auto_now_add=True)
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversal_reason = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        db_table = "sourcing_credit"
        ordering = ["-id"]
        default_permissions = ()
        indexes = [
            models.Index(
                fields=["source_employee", "product", "quarter_start", "state"],
                name="src_credit_kpi_idx",
            )
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["product", "completion_ref"], name="src_credit_completion_unique"
            ),
            models.CheckConstraint(condition=Q(amount__gt=0), name="src_credit_amount_chk"),
            models.CheckConstraint(
                condition=Q(state="CREDITED", reversed_at__isnull=True)
                | (Q(state="REVERSED", reversed_at__isnull=False) & ~Q(reversal_reason="")),
                name="src_credit_state_chk",
            ),
        ]

    def __str__(self):
        return f"{self.product} credit for lead #{self.prospect_id}"


class CommonTarget(models.Model):
    """Versioned common quarterly target (I15-I18). Rows are never edited: Admin adds a new
    version effective from a quarter; the highest version with effective_from <= quarter wins.
    A finalised quarter (QuarterFinalization) can no longer receive a version."""

    code = models.CharField(max_length=3)
    effective_from = models.DateField(help_text="First day of the first quarter it applies to")
    version = models.PositiveIntegerField()
    target_value = models.DecimalField(max_digits=18, decimal_places=2)
    min_average_ticket = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    weight = models.DecimalField(max_digits=5, decimal_places=3, default="0.125")
    reason = models.CharField(max_length=500, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sourcing_common_target"
        ordering = ["code", "-effective_from", "-version"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=["code", "version"], name="src_target_version_unique"),
            models.CheckConstraint(
                condition=Q(code__in=["I15", "I16", "I17", "I18"]), name="src_target_code_chk"
            ),
            models.CheckConstraint(condition=Q(target_value__gt=0), name="src_target_value_chk"),
            models.CheckConstraint(condition=Q(weight__gt=0), name="src_target_weight_chk"),
        ]

    def __str__(self):
        return f"{self.code} v{self.version}"


class QuarterFinalization(models.Model):
    quarter_start = models.DateField(unique=True)
    finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    finalized_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sourcing_quarter_finalization"
        default_permissions = ()

    def __str__(self):
        return f"Finalized quarter {self.quarter_start:%Y-%m-%d}"


# --- complete interactive workflow (Dec 2026) --------------------------------------------------


class ContactMode(models.TextChoices):
    CALL = "CALL", "Call"
    MEETING = "MEETING", "Meeting"
    WHATSAPP = "WHATSAPP", "WhatsApp"
    EMAIL = "EMAIL", "Email"
    OTHER = "OTHER", "Other"


class ContactOutcome(models.TextChoices):
    CONNECTED = "CONNECTED", "Connected"
    NO_ANSWER = "NO_ANSWER", "No answer"
    INTERESTED = "INTERESTED", "Interested"
    CALLBACK = "CALLBACK", "Call back later"
    NOT_INTERESTED = "NOT_INTERESTED", "Not interested"
    OTHER = "OTHER", "Other"


class SourcingContact(models.Model):
    """One call / contact. Append-only (trigger-protected)."""

    prospect = models.ForeignKey(SourcedProspect, on_delete=models.PROTECT, related_name="contacts")
    contacted_at = models.DateTimeField()
    mode = models.CharField(max_length=10, choices=ContactMode.choices, default=ContactMode.CALL)
    outcome = models.CharField(max_length=16, choices=ContactOutcome.choices)
    notes = models.TextField(blank=True, default="")
    next_followup_at = models.DateTimeField(null=True, blank=True)
    caller = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    logged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sourcing_contact"
        ordering = ["-contacted_at", "-id"]
        default_permissions = ()
        indexes = [models.Index(fields=["prospect", "contacted_at"], name="src_contact_p_idx")]

    def __str__(self):
        return f"{self.outcome} contact for lead #{self.prospect_id}"


class FollowUpStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    COMPLETED = "COMPLETED", "Completed"
    RESCHEDULED = "RESCHEDULED", "Rescheduled"
    CANCELLED = "CANCELLED", "Cancelled"


class SourcingFollowUp(models.Model):
    """A scheduled follow-up. A reschedule closes the old row (RESCHEDULED + reason) and opens a
    new PENDING row that points back at it, so the whole chain is visible."""

    prospect = models.ForeignKey(
        SourcedProspect, on_delete=models.PROTECT, related_name="followups"
    )
    due_at = models.DateTimeField()
    note = models.CharField(max_length=500, blank=True, default="")
    assigned_employee = models.ForeignKey(
        "org.Employee", on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(
        max_length=12, choices=FollowUpStatus.choices, default=FollowUpStatus.PENDING
    )
    rescheduled_from = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="rescheduled_to"
    )
    reschedule_reason = models.CharField(max_length=500, blank=True, default="")
    outcome = models.CharField(max_length=500, blank=True, default="")
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sourcing_followup"
        ordering = ["due_at", "id"]
        default_permissions = ()
        indexes = [models.Index(fields=["status", "due_at"], name="src_fu_due_idx")]
        constraints = [
            models.CheckConstraint(
                condition=Q(status="PENDING", closed_at__isnull=True)
                | (~Q(status="PENDING") & Q(closed_at__isnull=False)),
                name="src_fu_closed_chk",
            ),
            models.UniqueConstraint(
                fields=["prospect", "due_at"],
                condition=Q(status="PENDING"),
                name="src_fu_pending_slot_uniq",
            ),
        ]

    def __str__(self):
        return f"Follow-up for lead #{self.prospect_id} due {self.due_at:%Y-%m-%d %H:%M}"


class AssignmentKind(models.TextChoices):
    PROCESSING = "PROCESSING", "Processing employee"
    CLIENT_OWNER = "CLIENT_OWNER", "Client owner (RM)"


class SourcingAssignment(models.Model):
    """Append-only assignment / reassignment history (who assigned whom, and when)."""

    prospect = models.ForeignKey(
        SourcedProspect, on_delete=models.PROTECT, related_name="assignments"
    )
    kind = models.CharField(max_length=14, choices=AssignmentKind.choices)
    employee = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    previous_employee = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    reason = models.CharField(max_length=500, blank=True, default="")
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sourcing_assignment"
        ordering = ["id"]
        default_permissions = ()

    def __str__(self):
        return f"{self.kind} assignment for lead #{self.prospect_id}"


class SourcingDocument(models.Model):
    """A document the processing employee records as received / uploaded. CFS One stores a
    reference (file name, DMS / drive link or note), exactly like `evidence_ref` elsewhere; it does
    not store the file itself. Append-only."""

    prospect = models.ForeignKey(
        SourcedProspect, on_delete=models.PROTECT, related_name="documents"
    )
    title = models.CharField(max_length=150)
    reference = models.CharField(max_length=300)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sourcing_document"
        ordering = ["id"]
        default_permissions = ()

    def __str__(self):
        return f"{self.title} for lead #{self.prospect_id}"


class SourcingEvidence(models.Model):
    """The completion evidence that was ACCEPTED by automatic validation (a rejected submission
    stores nothing and the whole transaction rolls back). A reversal voids the row (history kept)
    so the employee can submit corrected evidence."""

    prospect = models.ForeignKey(SourcedProspect, on_delete=models.PROTECT, related_name="evidence")
    product = models.CharField(max_length=10, choices=Product.choices)
    reference = models.CharField(
        max_length=120, help_text="Policy number / loan reference / SIP folio+txn / lumpsum txn no."
    )
    event_date = models.DateField(
        help_text="Issue / disbursement / first-instalment-cleared / credit date"
    )
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    instalment_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    category = models.CharField(max_length=120, blank=True, default="")
    details = models.JSONField(blank=True, default=dict)
    proof_ref = models.CharField(max_length=300)
    transaction = models.ForeignKey(
        "crm.BusinessTransaction", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    submitted_at = models.DateTimeField(auto_now_add=True)
    auto_verified_at = models.DateTimeField()
    voided_at = models.DateTimeField(null=True, blank=True)
    void_reason = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        db_table = "sourcing_evidence"
        ordering = ["-id"]
        default_permissions = ()
        constraints = [
            # One live evidence per prospect, and one live use of a reference per product.
            models.UniqueConstraint(
                fields=["prospect"], condition=Q(voided_at__isnull=True), name="src_ev_one_live"
            ),
            models.UniqueConstraint(
                fields=["product", "reference"],
                condition=Q(voided_at__isnull=True),
                name="src_ev_ref_live_uniq",
            ),
            models.UniqueConstraint(
                fields=["transaction"],
                condition=Q(voided_at__isnull=True, transaction__isnull=False),
                name="src_ev_txn_live_uniq",
            ),
            models.CheckConstraint(condition=Q(amount__gt=0), name="src_ev_amount_chk"),
            models.CheckConstraint(
                condition=Q(voided_at__isnull=True) | ~Q(void_reason=""), name="src_ev_void_chk"
            ),
        ]

    def __str__(self):
        return f"{self.product} evidence {self.reference}"


class LoanClientStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    CLOSED = "CLOSED", "Closed (loan repaid / closed)"
    INACTIVE = "INACTIVE", "Inactive"


class LoanClient(models.Model):
    """Loan department client. Created ONLY by a validated Loan disbursement evidence (never from
    an unverified prospect). Owner = the Loan processing employee; the source employee is shown
    separately and keeps the sourcing credit. The CRM `clients.Client` is an RM-owned wealth client
    (assigned_rm is mandatory), so a Loan client is a separate, department-owned record.

    The client is the PERSON (unique mobile). Each disbursed loan is a SourcedProspect that points
    here (`SourcedProspect.loan_client`) with its accepted SourcingEvidence
    (reference, amount, date, type, proof) and optional verified CRM transaction,
    so a repeat customer is linked, not copied.
    `prospect` is the prospect that created the client."""

    client_code = models.CharField(max_length=24, unique=True)
    name = models.CharField(max_length=150)
    name_key = models.CharField(max_length=160)
    mobile = models.CharField(max_length=24, unique=True)
    email = models.EmailField(blank=True, default="")
    owner = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    source_employee = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    prospect = models.OneToOneField(
        SourcedProspect, on_delete=models.PROTECT, related_name="loan_client_record"
    )
    status = models.CharField(
        max_length=10, choices=LoanClientStatus.choices, default=LoanClientStatus.ACTIVE
    )
    version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "loan_client"
        ordering = ["-id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["owner", "status"], name="loan_client_owner_idx"),
            models.Index(fields=["name_key"], name="loan_client_name_idx"),
        ]

    def __str__(self):
        return f"{self.client_code} — {self.name}"


class LoanClientEvent(models.Model):
    """Append-only client activity / history (trigger-protected)."""

    client = models.ForeignKey(LoanClient, on_delete=models.PROTECT, related_name="events")
    action = models.CharField(max_length=40)
    note = models.TextField(blank=True, default="")
    changes = models.JSONField(blank=True, default=dict)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "loan_client_event"
        ordering = ["id"]
        default_permissions = ()

    def __str__(self):
        return f"{self.action} for loan client #{self.client_id}"


# =============================================================================================
# Unified Leads (Dec 2026): stage clocks, Insurance quotation / payment, RM-first proposals and
# the independent work credits. Stage clocks and credits are append-only (see migration 0006).
# =============================================================================================


class SlaStage(models.TextChoices):
    INS_FIRST_TOUCH = "INS_FIRST_TOUCH", "First Touch"
    INS_QUOTATION = "INS_QUOTATION", "Prepare Quotation"
    INS_PAYMENT_LINK = "INS_PAYMENT_LINK", "Share Payment Link"
    INS_PAYMENT_CONFIRM = "INS_PAYMENT_CONFIRM", "Payment Confirmation"
    RM_FIRST_CONTACT = "RM_FIRST_CONTACT", "First Contact"
    RM_PRODUCT_SELECTION = "RM_PRODUCT_SELECTION", "Purpose / Product selection"
    OPS_DOC_COLLECTION = "OPS_DOC_COLLECTION", "Document Collection"
    OPS_PURCHASE_LINK = "OPS_PURCHASE_LINK", "Share Purchase Link"
    OPS_PURCHASE_OUTCOME = "OPS_PURCHASE_OUTCOME", "Purchase Outcome"
    LOAN_P4_2 = "LOAN_P4_2", "P4.2 Contact client and send checklist"
    LOAN_P4_3 = "LOAN_P4_3", "P4.3 Collect documents / chase client"
    LOAN_P4_4 = "LOAN_P4_4", "P4.4 Inform RM after client silence"
    LOAN_P4_5 = "LOAN_P4_5", "P4.5 RM collects documents"
    LOAN_P4_6 = "LOAN_P4_6", "P4.6 Confirm file completion"


class LeadStageSla(models.Model):
    """ONE occurrence of a timed stage of a lead (a revised quotation is a new cycle of
    INS_QUOTATION, never a reset of the old row). Backend timestamps are the only clock. Only
    completed_at / completed_by / overdue_at / state may change after creation (trigger)."""

    prospect = models.ForeignKey(SourcedProspect, on_delete=models.PROTECT, related_name="slas")
    stage = models.CharField(max_length=24, choices=SlaStage.choices)
    cycle = models.PositiveSmallIntegerField(default=1)
    started_at = models.DateTimeField()
    due_at = models.DateTimeField()
    seconds = models.PositiveIntegerField()
    clock = models.CharField(max_length=8)  # WORKING | WALL
    # Who held the stage. NULL while the lead still waits in a department queue (the clock runs
    # from queue entry); set ONCE when someone takes it. A later reassignment never rewrites it:
    # the stage stays with the person who held it, the current processor is on the lead.
    employee = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    overdue_at = models.DateTimeField(null=True, blank=True)  # when the system first saw it late
    met = models.BooleanField(null=True, blank=True)  # decided at completion: completed <= due
    # Dec 2026: the clock was STOPPED because the lead was closed as Not
    # Interested. A stopped clock is not completed, not overdue-flagged any more
    # and not an active obligation; an overdue fact that already exists is kept.
    # Set once (trigger).
    stopped_at = models.DateTimeField(null=True, blank=True)
    stop_reason = models.CharField(max_length=500, blank=True, default="")
    stopped_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sourcing_stage_sla"
        default_permissions = ()
        ordering = ["id"]
        indexes = [models.Index(fields=["completed_at", "due_at"], name="src_sla_open_idx")]
        constraints = [
            models.UniqueConstraint(
                fields=["prospect", "stage", "cycle"], name="src_sla_cycle_uniq"
            ),
            models.CheckConstraint(
                condition=Q(due_at__gt=models.F("started_at")), name="src_sla_due_chk"
            ),
        ]

    def __str__(self):
        return f"{self.stage} cycle {self.cycle} for lead #{self.prospect_id}"


class SlaOverdueReason(models.Model):
    """The responsible employee's reason for a missed stage, sent to Admin / the manager. One per
    stage occurrence; append-only. It never clears the overdue fact or its KPI impact."""

    sla = models.OneToOneField(LeadStageSla, on_delete=models.PROTECT, related_name="reason")
    reason = models.TextField()
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sourcing_sla_reason"
        default_permissions = ()

    def __str__(self):
        return f"Overdue reason for stage clock #{self.sla_id}"


class OverdueReviewStatus(models.TextChoices):
    PENDING = "PENDING_REVIEW", "Pending review"
    ACCEPTED = "ACCEPTED", "Accepted"
    REJECTED = "REJECTED", "Rejected"
    CLARIFICATION = "CLARIFICATION_REQUIRED", "Clarification required"


class SlaOverdueReview(models.Model):
    """Admin's review of an employee's overdue reason (Dec 2026). ONE row per overdue occurrence
    (OneToOne to the stage clock: processing the same overdue event again never creates a second
    one). It is accountability only: no decision here changes the clock, the overdue fact, the
    completion time or any KPI. The full chain is in SlaOverdueReviewLog."""

    sla = models.OneToOneField(LeadStageSla, on_delete=models.PROTECT, related_name="review")
    status = models.CharField(
        max_length=24, choices=OverdueReviewStatus.choices, default=OverdueReviewStatus.PENDING
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    admin_comment = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sourcing_sla_review"
        default_permissions = ()

    def __str__(self):
        return f"Overdue review for stage clock #{self.sla_id}"


class OverdueLogKind(models.TextChoices):
    SUBMITTED = "SUBMITTED", "Reason submitted"
    EMPLOYEE_RESPONSE = "EMPLOYEE_RESPONSE", "Employee response"
    ACCEPTED = "ACCEPTED", "Accepted by Admin"
    REJECTED = "REJECTED", "Rejected by Admin"
    CLARIFICATION = "CLARIFICATION_REQUESTED", "Clarification requested by Admin"


class SlaOverdueReviewLog(models.Model):
    """Append-only history of one overdue review (submission, Admin decisions,
    employee responses)."""

    review = models.ForeignKey(SlaOverdueReview, on_delete=models.PROTECT, related_name="log")
    kind = models.CharField(max_length=24, choices=OverdueLogKind.choices)
    status_after = models.CharField(max_length=24, choices=OverdueReviewStatus.choices)
    comment = models.TextField(blank=True, default="")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sourcing_sla_review_log"
        ordering = ["id"]
        default_permissions = ()

    def __str__(self):
        return f"{self.kind} for overdue review #{self.review_id}"


class QuoteDecision(models.TextChoices):
    PENDING = "PENDING", "Awaiting the client"
    ACCEPTED = "ACCEPTED", "Accepted"
    REVISE = "REVISE", "Not satisfied: revised quotation needed"
    DECLINED = "DECLINED", "Declined"


class InsuranceQuotation(models.Model):
    """Every quotation version of an Insurance lead. Rows are never overwritten: a revision is a
    new version; the client decision is recorded once per version."""

    prospect = models.ForeignKey(
        SourcedProspect, on_delete=models.PROTECT, related_name="quotations"
    )
    version_no = models.PositiveSmallIntegerField()
    insurer = models.CharField(max_length=150)
    insurance_type = models.CharField(max_length=100, blank=True, default="")
    premium = models.DecimalField(max_digits=14, decimal_places=2)
    details = models.TextField(blank=True, default="")
    evidence_ref = models.CharField(max_length=300, blank=True, default="")
    revision_reason = models.CharField(max_length=500, blank=True, default="")
    prepared_at = models.DateTimeField()
    prepared_by = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    shared_at = models.DateTimeField(null=True, blank=True)
    shared_by = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decision = models.CharField(
        max_length=10, choices=QuoteDecision.choices, default=QuoteDecision.PENDING
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decision_note = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        db_table = "sourcing_quotation"
        default_permissions = ()
        ordering = ["version_no"]
        constraints = [
            models.UniqueConstraint(fields=["prospect", "version_no"], name="src_quote_ver_uniq"),
            models.UniqueConstraint(
                fields=["prospect"], condition=Q(decision="ACCEPTED"), name="src_quote_one_accepted"
            ),
            models.CheckConstraint(condition=Q(premium__gt=0), name="src_quote_premium_chk"),
        ]

    def __str__(self):
        return f"Quotation v{self.version_no} for lead #{self.prospect_id}"


class QuotationAttachment(models.Model):
    """The mandatory quotation file of a Quotation Working version (Dec 2026).

    Replaces the free-text evidence reference for NEW quotations. Insert-only (database trigger):
    a wrong file is corrected by preparing a new quotation version. Quotations created before this
    existed keep their old evidence_ref text and simply have no attachment row.
    Files live under MEDIA_ROOT and are only served through a permission-checked
    view; the type, size and content are checked by
    apps.tasks.attachments.inspect_upload (PDF, PNG, JPG, XLSX, EML; at most 10 MB)."""

    quotation = models.ForeignKey(
        InsuranceQuotation, on_delete=models.PROTECT, related_name="attachments"
    )
    file = models.FileField(upload_to="quotation-attachments/%Y/%m/", max_length=200)
    original_filename = models.CharField(max_length=255)
    size_bytes = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sourcing_quotation_attachment"
        default_permissions = ()
        ordering = ["id"]
        indexes = [models.Index(fields=["quotation"], name="src_quote_att_idx")]

    def __str__(self):
        return self.original_filename


class PaymentStatus(models.TextChoices):
    LINK_PENDING = "LINK_PENDING", "Payment link not shared yet"
    AWAITING = "AWAITING", "Awaiting payment"
    PAID = "PAID", "Paid"
    FAILED = "FAILED", "Failed"
    EXPIRED = "EXPIRED", "Not received / expired"


class LeadPayment(models.Model):
    """The payment of an Insurance lead's ACCEPTED quotation, or of an Operations request's
    purchase link. No payment gateway exists in CFS One: the employee records the reference and
    the proof, and the status is never inferred from elapsed time."""

    prospect = models.OneToOneField(
        SourcedProspect, on_delete=models.PROTECT, related_name="payment"
    )
    quotation = models.ForeignKey(
        InsuranceQuotation, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(
        max_length=14, choices=PaymentStatus.choices, default=PaymentStatus.LINK_PENDING
    )
    channel = models.CharField(max_length=40, blank=True, default="")
    link_ref = models.CharField(max_length=300, blank=True, default="")
    link_created_at = models.DateTimeField(null=True, blank=True)
    link_sent_at = models.DateTimeField(null=True, blank=True)
    link_sent_by = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    payment_ref = models.CharField(max_length=200, blank=True, default="")
    amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "sourcing_payment"
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["payment_ref"],
                condition=~Q(payment_ref="") & Q(status="PAID"),
                name="src_payment_ref_paid_uniq",
            ),
        ]

    def __str__(self):
        return f"Payment for lead #{self.prospect_id} ({self.status})"


class PaymentEvent(models.Model):
    """Append-only history of every payment status change."""

    payment = models.ForeignKey(LeadPayment, on_delete=models.PROTECT, related_name="events")
    old_status = models.CharField(max_length=14, blank=True, default="")
    new_status = models.CharField(max_length=14)
    note = models.CharField(max_length=500, blank=True, default="")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sourcing_payment_event"
        default_permissions = ()
        ordering = ["id"]

    def __str__(self):
        return f"{self.old_status} -> {self.new_status} for payment #{self.payment_id}"


class ProposalResponse(models.TextChoices):
    PENDING = "PENDING", "Awaiting the client's answer"
    INTERESTED = "INTERESTED", "Interested: proceed"
    CALLBACK = "CALLBACK", "Call back / follow up"
    NOT_INTERESTED = "NOT_INTERESTED", "Not interested"


class LeadProposal(models.Model):
    """RM-first qualification: a product the assigned RM proposed on an RM_FIRST lead, and the
    client's ACTUAL answer. INTERESTED opens the linked Operations request (request)."""

    prospect = models.ForeignKey(
        SourcedProspect, on_delete=models.PROTECT, related_name="proposals"
    )
    product = models.CharField(max_length=10, choices=Product.choices)
    proposed_at = models.DateTimeField()
    proposed_by = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    notes = models.TextField(blank=True, default="")
    response = models.CharField(
        max_length=14, choices=ProposalResponse.choices, default=ProposalResponse.PENDING
    )
    responded_at = models.DateTimeField(null=True, blank=True)
    interest_level = models.CharField(max_length=10, blank=True, default="")
    objection = models.CharField(max_length=500, blank=True, default="")
    next_followup_at = models.DateTimeField(null=True, blank=True)
    expected_amount = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    request = models.OneToOneField(
        SourcedProspect, null=True, blank=True, on_delete=models.PROTECT, related_name="proposal"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "sourcing_proposal"
        default_permissions = ()
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["prospect", "product"], name="src_proposal_uniq")
        ]

    def __str__(self):
        return f"{self.product} proposal for lead #{self.prospect_id}"


class WorkRole(models.TextChoices):
    RM = "RM", "Relationship Manager"
    OPERATIONS = "OPERATIONS", "Operations"
    INSURANCE = "INSURANCE", "Insurance processing"
    LOAN_MGR = "LOAN_MGR", "Loan Manager"


class LeadWorkCredit(models.Model):
    """The operational work an RM / Operations / Insurance employee actually did on a lead. These
    are COUNTS and on-time facts, independent of the source employee's business credit
    (SourcingCredit) and carrying no weight or amount: a KPI weight is configuration the owner
    sets, never a number here. Append-only; one row per employee, role, kind and lead."""

    prospect = models.ForeignKey(
        SourcedProspect, on_delete=models.PROTECT, related_name="work_credits"
    )
    employee = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    role = models.CharField(max_length=10, choices=WorkRole.choices)
    kind = models.CharField(max_length=30)
    sla_met = models.BooleanField(null=True, blank=True)
    occurred_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sourcing_work_credit"
        default_permissions = ()
        indexes = [models.Index(fields=["employee", "role", "occurred_at"], name="src_wc_emp_idx")]
        constraints = [
            models.UniqueConstraint(
                fields=["prospect", "employee", "role", "kind"], name="src_wc_uniq"
            )
        ]

    def __str__(self):
        return f"{self.role} {self.kind} credit for lead #{self.prospect_id}"


class LoanCase(models.Model):
    """The linked Loan case of ONE canonical lead (P4 referral workflow). The Loan Manager is the
    lead's processing employee and stays the accountable owner until the case closes; the referring
    RM never becomes owner. Mutable state only; every communication is an append-only LoanContactLog
    row (LN-22) and every stage clock a LeadStageSla row."""

    prospect = models.OneToOneField(
        SourcedProspect, on_delete=models.PROTECT, related_name="loan_case"
    )
    referring_rm = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    loan_need = models.TextField(blank=True, default="")
    documents_held = models.JSONField(default=list, blank=True)
    outstanding = models.JSONField(default=list, blank=True)  # documents still to be collected
    checklist = models.JSONField(default=list, blank=True)  # the checklist actually sent
    checklist_ref = models.CharField(max_length=60, blank=True, default="")
    checklist_sent_at = models.DateTimeField(null=True, blank=True)
    last_client_response_at = models.DateTimeField(null=True, blank=True)
    silence_since = models.DateTimeField(null=True, blank=True)  # start of the current silence
    rm_informed_at = models.DateTimeField(null=True, blank=True)  # P4.4, current episode
    rm_docs_done_at = models.DateTimeField(null=True, blank=True)  # P4.5 finished
    file_complete_at = models.DateTimeField(null=True, blank=True)  # P4.6 -> P6 may start
    p6_started_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "sourcing_loan_case"
        default_permissions = ()

    def __str__(self):
        return f"Loan case for lead #{self.prospect_id}"


class LoanContactKind(models.TextChoices):
    REFERRAL = "REFERRAL", "P4.1 Referral recorded"
    CHECKLIST_CLIENT = "CHECKLIST_CLIENT", "Checklist sent to client"
    CHECKLIST_RM = "CHECKLIST_RM", "Checklist sent to RM"
    CHASE = "CHASE", "Client chased"
    CLIENT_REPLY = "CLIENT_REPLY", "Client responded"
    RM_INFORMED_SILENCE = "RM_INFORMED_SILENCE", "RM informed of client silence"
    RM_DOCS_RECEIVED = "RM_DOCS_RECEIVED", "RM received documents"
    DOCS_RECEIVED = "DOCS_RECEIVED", "Documents received by Loan Manager"
    FILE_COMPLETE = "FILE_COMPLETE", "File confirmed complete"
    RM_INFORMED_COMPLETE = "RM_INFORMED_COMPLETE", "RM informed file is complete"


class LoanContactLog(models.Model):
    """LN-22 Loan communication log + Loan Tracker history. Append-only (trigger)."""

    case = models.ForeignKey(LoanCase, on_delete=models.PROTECT, related_name="log")
    kind = models.CharField(max_length=24, choices=LoanContactKind.choices)
    occurred_at = models.DateTimeField()  # when it happened (bounded; never in the future)
    recorded_at = models.DateTimeField(auto_now_add=True)  # server time
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    channel = models.CharField(max_length=20, blank=True, default="")
    recipient = models.CharField(max_length=150, blank=True, default="")
    checklist_ref = models.CharField(max_length=60, blank=True, default="")
    outstanding = models.JSONField(default=list, blank=True)  # snapshot after this entry
    received = models.JSONField(default=list, blank=True)
    remarks = models.TextField(blank=True, default="")
    log_ref = models.CharField(max_length=10, default="LN-22")
    sla = models.ForeignKey(
        LeadStageSla, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    meta = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "sourcing_loan_log"
        default_permissions = ()
        ordering = ["id"]
        indexes = [models.Index(fields=["case", "kind", "occurred_at"], name="src_loanlog_idx")]

    def __str__(self):
        return f"{self.kind} for Loan case #{self.case_id}"


class LoanReview(models.Model):
    """P4.7 Wednesday pipeline review. A row exists ONLY when someone records that a review was
    held; the scheduled time passing creates nothing. Append-only (trigger)."""

    scheduled_for = models.DateField()  # the Wednesday it belongs to
    held_at = models.DateTimeField()
    held_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    attendees = models.JSONField(default=list, blank=True)
    summary = models.TextField(blank=True, default="")
    refs = models.JSONField(default=list, blank=True)
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sourcing_loan_review"
        default_permissions = ()
        ordering = ["-held_at"]

    def __str__(self):
        return f"Loan review held {self.scheduled_for:%Y-%m-%d}"


class LoanReviewLine(models.Model):
    review = models.ForeignKey(LoanReview, on_delete=models.PROTECT, related_name="lines")
    prospect = models.ForeignKey(SourcedProspect, on_delete=models.PROTECT, related_name="+")
    bucket = models.CharField(max_length=14)  # LEAD / LOGIN / SANCTION / DISBURSEMENT
    stage_at_review = models.CharField(max_length=30)
    comment = models.TextField(blank=True, default="")
    next_action = models.TextField(blank=True, default="")
    next_owner = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    next_due = models.DateField(null=True, blank=True)

    class Meta:
        db_table = "sourcing_loan_review_line"
        default_permissions = ()

    def __str__(self):
        return f"{self.bucket} for lead #{self.prospect_id}"


class RmDocumentRequestStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    CLOSED = "CLOSED", "Closed"


class RmDocumentRequest(models.Model):
    """Operations asked the lead's assigned RM to collect documents from the
    client ("Collect From RM"). The work itself is an ordinary task
    (apps.tasks) assigned to that RM; this row links the task to the Operations
    request and keeps who asked, for which documents and when. At most ONE
    active request per Operations request (partial unique index). The row never
    changes the lead's owner, source or credit."""

    prospect = models.ForeignKey(
        SourcedProspect, on_delete=models.PROTECT, related_name="rm_document_requests"
    )
    rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    requested_by = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    requested_by_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    task = models.OneToOneField(
        "tasks.Task", on_delete=models.PROTECT, related_name="rm_document_request"
    )
    required_documents = models.TextField()
    status = models.CharField(
        max_length=8,
        choices=RmDocumentRequestStatus.choices,
        default=RmDocumentRequestStatus.ACTIVE,
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "sourcing_rm_document_request"
        default_permissions = ()
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["prospect"],
                condition=Q(status="ACTIVE"),
                name="src_rm_doc_request_one_active",
            ),
        ]

    def __str__(self):
        return f"Document request for lead #{self.prospect_id} ({self.status})"
