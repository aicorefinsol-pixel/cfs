"""CRM records behind the RM policy metrics (R01-R16) and incentives.

- RmActivity: client activities only (lead calls stay in leads.LeadCall, D-25). Append-only; a
  correction is a NEW row pointing at the one it corrects. `logged_at` is the server time; the
  RM states `occurred_at` (bounded). R15 compares the two IST dates.
- Opportunity: client OR lead (exactly one); stage history append-only; "stale" is derived.
- IAP register: engagement + sessions (R12: attendees >= IAP_MIN_ATTENDEES, default 5, and
  filed within IAP_FILING_HOURS, default 48, of the end of the session day).
- BusinessTransaction: the RM SUBMITS; MIS / Ops VERIFIES with an evidence reference (never
  their own and never the RM's own). Only VERIFIED transactions count for KPIs and incentives
  (policy s11, D-26). Insurance stores amount + frequency; the annual amount is derived.
  Commission: `commission_credited` is the net amount actually credited, recorded by Ops/MIS;
  `commission_estimate` is labelled as an estimate and never used for payouts.
"""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class KpiBucket(models.TextChoices):
    SIP = "SIP", "SIP (R01)"
    LUMPSUM = "LUMPSUM", "Lumpsum (R02)"
    INSURANCE = "INSURANCE", "Insurance (R03)"
    LOAN = "LOAN", "Loan (R04)"
    NONE = "NONE", "Not a KPI bucket"


class ProductCategory(models.Model):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=80)
    kpi_bucket = models.CharField(max_length=10, choices=KpiBucket.choices, default=KpiBucket.NONE)
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "crm_product_category"
        ordering = ["sort_order", "name"]
        default_permissions = ()
        permissions = [
            (
                "work_own_activities",
                "Log activities, opportunities, IAPs and transactions for my clients",
            ),
            (
                "view_all_activities",
                "See every RM's activities, opportunities, IAPs and transactions",
            ),
            ("verify_transaction", "Verify or reject submitted business transactions"),
            ("manage_crm_options", "Manage product categories and activity kinds"),
            ("view_rm_dashboards", "See the RM performance dashboards of every RM"),
        ]

    def __str__(self):
        return self.name


class ActivityKind(models.Model):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=80)
    is_meeting = models.BooleanField(default=False)
    is_call = models.BooleanField(default=False)
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "crm_activity_kind"
        ordering = ["sort_order", "name"]
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=~Q(is_meeting=True, is_call=True), name="crm_kind_meeting_or_call_chk"
            ),
        ]

    def __str__(self):
        return self.name


class MeetingMode(models.TextChoices):
    IN_PERSON = "IN_PERSON", "In person"
    VIDEO = "VIDEO", "Video"
    TELEPHONIC = "TELEPHONIC", "Telephonic (not counted as a meeting, R11)"


COUNTED_MEETING_MODES = (MeetingMode.IN_PERSON, MeetingMode.VIDEO)


class OpportunityStage(models.TextChoices):
    """Two lifecycles share this column and never mix (DB constraint crm_opportunity_lifecycle_chk):
    * CLIENT opportunities (and legacy rows):  OPEN -> WON | LOST;
    * DM-lead pipeline parents (pipeline_origin DM_LEAD): OPEN (shown as ACTIVE) ->
      NOT_INTERESTED_PENDING (closure request awaiting Marketing/Admin; back to OPEN when
      rejected) -> NOT_INTERESTED (approved) | CONVERTED (the lead became a client)."""

    OPEN = "OPEN", "Open"
    WON = "WON", "Won (closed)"
    LOST = "LOST", "Lost"
    NOT_INTERESTED_PENDING = "NOT_INTERESTED_PENDING", "Not interested (pending approval)"
    NOT_INTERESTED = "NOT_INTERESTED", "Not interested"
    CONVERTED = "CONVERTED", "Converted to client"


# Stages with no closed_at (the item is still live or waiting for a decision) and the stages each
# lifecycle may use.
LIVE_STAGES = ("OPEN", "NOT_INTERESTED_PENDING")
LEAD_LIFECYCLE_STAGES = ("OPEN", "NOT_INTERESTED_PENDING", "NOT_INTERESTED", "CONVERTED")
CLIENT_LIFECYCLE_STAGES = ("OPEN", "WON", "LOST")


class Opportunity(models.Model):
    rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    client = models.ForeignKey(
        "clients.Client",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="opportunities",
    )
    lead = models.ForeignKey(
        "leads.Lead", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    product_category = models.ForeignKey(
        ProductCategory, on_delete=models.PROTECT, related_name="+"
    )
    potential_value = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    expected_close = models.DateField(null=True, blank=True)
    stage = models.CharField(
        max_length=24, choices=OpportunityStage.choices, default=OpportunityStage.OPEN
    )
    notes = models.TextField(blank=True, default="")
    opened_at = models.DateTimeField(auto_now_add=True)
    last_activity_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    close_reason = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)
    # RM pipeline (Dec 2026). `lead` is the permanent lineage to the DM lead: once that lead is
    # converted, `client` is set as well (the opportunity then carries Client activities) and
    # `lead` is never cleared. `interested_at` is when the RM marked the DM lead Interested.
    pipeline_origin = models.CharField(max_length=10, blank=True, default="")
    interested_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "crm_opportunity"
        ordering = ["-opened_at", "-id"]
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(client__isnull=False) | Q(lead__isnull=False),
                name="crm_opportunity_client_or_lead",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(stage__in=["OPEN", "NOT_INTERESTED_PENDING"]) & Q(closed_at__isnull=True))
                    | (
                        ~Q(stage__in=["OPEN", "NOT_INTERESTED_PENDING"])
                        & Q(closed_at__isnull=False)
                    )
                ),
                name="crm_opportunity_closed_v2_chk",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        Q(pipeline_origin="DM_LEAD")
                        & Q(
                            stage__in=[
                                "OPEN",
                                "NOT_INTERESTED_PENDING",
                                "NOT_INTERESTED",
                                "CONVERTED",
                            ]
                        )
                    )
                    | (~Q(pipeline_origin="DM_LEAD") & Q(stage__in=["OPEN", "WON", "LOST"]))
                ),
                name="crm_opportunity_lifecycle_chk",
            ),
            models.UniqueConstraint(
                fields=["lead"],
                condition=Q(
                    pipeline_origin="DM_LEAD", stage__in=["OPEN", "NOT_INTERESTED_PENDING"]
                ),
                name="crm_opp_one_active_per_lead",
            ),
            models.CheckConstraint(
                condition=Q(potential_value__isnull=True) | Q(potential_value__gte=0),
                name="crm_opportunity_value_chk",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class OpportunityStageChange(models.Model):
    """Append-only (trigger)."""

    opportunity = models.ForeignKey(
        Opportunity, on_delete=models.PROTECT, related_name="stage_changes"
    )
    old_stage = models.CharField(max_length=24, blank=True, default="")
    new_stage = models.CharField(max_length=24, choices=OpportunityStage.choices)
    reason = models.TextField(blank=True, default="")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "crm_opportunity_stage_change"
        ordering = ["created_at", "id"]
        default_permissions = ()

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class PipelineProduct(models.TextChoices):
    SIP = "SIP", "SIP"
    LUMPSUM = "LUMPSUM", "Lumpsum"
    INSURANCE = "INSURANCE", "Insurance"
    LOAN = "LOAN", "Loan"


class ProposalResponse(models.TextChoices):
    PENDING = "PENDING", "Pending"
    INTERESTED = "INTERESTED", "Interested"
    CALLBACK = "CALLBACK", "Callback / follow-up"
    NOT_INTERESTED = "NOT_INTERESTED", "Not interested"


class OpportunityProposal(models.Model):
    """One product proposed under a pipeline parent (the Opportunity). Unique per parent and
    product. A proposal, an expected amount or an interested answer is NEVER verified business:
    that only exists once the linked processing request is verified by its own department."""

    opportunity = models.ForeignKey(Opportunity, on_delete=models.PROTECT, related_name="proposals")
    product = models.CharField(max_length=10, choices=PipelineProduct.choices)
    proposed_by = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    proposed_at = models.DateTimeField()
    expected_amount = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    notes = models.TextField(blank=True, default="")
    response = models.CharField(
        max_length=14, choices=ProposalResponse.choices, default=ProposalResponse.PENDING
    )
    responded_at = models.DateTimeField(null=True, blank=True)
    interest_level = models.CharField(max_length=10, blank=True, default="")
    objection = models.CharField(max_length=500, blank=True, default="")
    next_followup_at = models.DateTimeField(null=True, blank=True)
    # The existing downstream processing request (Operations request / Insurance V2 / Loan P4).
    request = models.OneToOneField(
        "sourcing.SourcedProspect",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="pipeline_proposal",
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "crm_opportunity_proposal"
        ordering = ["id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=["opportunity", "product"], name="crm_proposal_uniq"),
        ]

    def __str__(self):
        return f"{self.opportunity_id}:{self.product}"


class OpportunityEvent(models.Model):
    """Append-only history of a pipeline parent (trigger)."""

    opportunity = models.ForeignKey(Opportunity, on_delete=models.PROTECT, related_name="events")
    proposal = models.ForeignKey(
        OpportunityProposal, null=True, blank=True, on_delete=models.PROTECT, related_name="events"
    )
    kind = models.CharField(max_length=24)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    detail = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=500, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "crm_opportunity_event"
        ordering = ["created_at", "id"]
        default_permissions = ()

    def __str__(self):
        return f"{self.kind} for opportunity #{self.opportunity_id}"


class CallSource(models.TextChoices):
    LEAD_CALL = "LEAD_CALL", "Lead call"
    RM_ACTIVITY = "RM_ACTIVITY", "Client call activity"
    SOURCING_CONTACT = "SOURCING_CONTACT", "Sourcing contact"


class CallLink(models.Model):
    """Cross-source idempotency for R08 / R15 (append-only trigger). Rows that share a
    `canonical_key` are ONE real call: it is counted once, whichever screen recorded it. A row
    that is not linked counts on its own, exactly as before."""

    source = models.CharField(max_length=20, choices=CallSource.choices)
    source_id = models.BigIntegerField()
    canonical_key = models.CharField(max_length=64)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    reason = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        db_table = "crm_call_link"
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=["source", "source_id"], name="crm_call_link_uniq")
        ]
        indexes = [models.Index(fields=["canonical_key"], name="crm_call_link_key_idx")]

    def __str__(self):
        return f"{self.source}:{self.source_id} -> {self.canonical_key}"


class RmActivity(models.Model):
    """Append-only (trigger). A correction is a new row with `corrects` set; the corrected row
    is then excluded from every count."""

    rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    client = models.ForeignKey(
        "clients.Client", on_delete=models.PROTECT, related_name="activities"
    )
    kind = models.ForeignKey(ActivityKind, on_delete=models.PROTECT, related_name="+")
    mode = models.CharField(max_length=12, choices=MeetingMode.choices, blank=True, default="")
    occurred_at = models.DateTimeField()
    logged_at = models.DateTimeField(auto_now_add=True)
    logged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    duration_seconds = models.PositiveIntegerField(null=True, blank=True)
    purpose = models.CharField(max_length=300, blank=True, default="")
    outcome = models.CharField(max_length=300, blank=True, default="")
    people_met = models.CharField(max_length=300, blank=True, default="")
    location = models.CharField(max_length=200, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    next_followup_at = models.DateTimeField(null=True, blank=True)
    opportunity = models.ForeignKey(
        Opportunity, null=True, blank=True, on_delete=models.PROTECT, related_name="activities"
    )
    corrects = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="corrected_by"
    )

    class Meta:
        db_table = "crm_activity"
        ordering = ["-occurred_at", "-id"]
        default_permissions = ()
        indexes = [models.Index(fields=["rm", "occurred_at"], name="crm_activity_rm_time_idx")]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class IapType(models.TextChoices):
    CORPORATE = "CORPORATE", "Corporate"
    SME = "SME", "SME"
    HOSPITAL = "HOSPITAL", "Hospital"
    SCHOOL = "SCHOOL", "School / college"
    ASSOCIATION = "ASSOCIATION", "Association"
    SOCIETY = "SOCIETY", "Residential society"
    GOVERNMENT = "GOVERNMENT", "Government office"
    OTHER = "OTHER", "Other"


class IapStep(models.TextChoices):
    IDENTIFIED = "IDENTIFIED", "Identified"
    CONTACTED = "CONTACTED", "First contact"
    MEETING = "MEETING", "Meeting with decision maker"
    PROPOSED = "PROPOSED", "Session proposed"
    CONFIRMED = "CONFIRMED", "Date confirmed"
    DELIVERED = "DELIVERED", "Session delivered"
    FOLLOW_UP = "FOLLOW_UP", "Post-session follow-up"
    DROPPED = "DROPPED", "Dropped"


class IapEngagement(models.Model):
    rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    company = models.CharField(max_length=200)
    iap_type = models.CharField(max_length=12, choices=IapType.choices, default=IapType.OTHER)
    address = models.CharField(max_length=300, blank=True, default="")
    staff_strength = models.PositiveIntegerField(null=True, blank=True)
    contact_name = models.CharField(max_length=150, blank=True, default="")
    contact_designation = models.CharField(max_length=120, blank=True, default="")
    contact_mobile = models.CharField(max_length=32, blank=True, default="")
    contact_email = models.EmailField(blank=True, default="")
    current_step = models.CharField(
        max_length=10, choices=IapStep.choices, default=IapStep.IDENTIFIED
    )
    first_contacted_on = models.DateField(null=True, blank=True)
    next_followup_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "crm_iap_engagement"
        ordering = ["-created_at", "-id"]
        default_permissions = ()

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class IapStepChange(models.Model):
    """Append-only (trigger)."""

    engagement = models.ForeignKey(
        IapEngagement, on_delete=models.PROTECT, related_name="step_changes"
    )
    old_step = models.CharField(max_length=10, blank=True, default="")
    new_step = models.CharField(max_length=10, choices=IapStep.choices)
    note = models.TextField(blank=True, default="")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "crm_iap_step_change"
        ordering = ["created_at", "id"]
        default_permissions = ()

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class IapSession(models.Model):
    """Append-only (trigger). `filed_at` is the server time the RM filed it."""

    engagement = models.ForeignKey(IapEngagement, on_delete=models.PROTECT, related_name="sessions")
    held_on = models.DateField()
    attendee_count = models.PositiveIntegerField()
    attendance_evidence_ref = models.CharField(max_length=300)
    lead_list_evidence_ref = models.CharField(max_length=300)
    notes = models.TextField(blank=True, default="")
    filed_at = models.DateTimeField(auto_now_add=True)
    filed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    # N5 (27 Oct 2026): a new session filed to correct a session HR rejected (once). The rejected
    # row, its decision and reason stay; only the correction can count for R12.
    corrects = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="correction"
    )

    class Meta:
        db_table = "crm_iap_session"
        ordering = ["-held_on", "-id"]
        default_permissions = ()
        permissions = [
            ("verify_iap_session", "Verify or reject the evidence of RM IAP sessions (HR)"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(attendance_evidence_ref="") & ~Q(lead_list_evidence_ref=""),
                name="crm_iap_session_evidence_chk",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class IapDecision(models.TextChoices):
    VERIFIED = "VERIFIED", "Evidence verified by HR"
    REJECTED = "REJECTED", "Evidence rejected by HR"


class IapSessionDecision(models.Model):
    """N5 (27 Oct 2026): HR's one decision on one IAP session's evidence. Append-only (trigger):
    a decision is never changed; a rejected session is corrected by a NEW session."""

    session = models.OneToOneField(IapSession, on_delete=models.PROTECT, related_name="decision")
    decision = models.CharField(max_length=10, choices=IapDecision.choices)
    reason = models.TextField(blank=True, default="")
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "crm_iap_session_decision"
        ordering = ["decided_at", "id"]
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=~Q(decision="REJECTED") | ~Q(reason=""),
                name="crm_iap_decision_reason_chk",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class TransactionStatus(models.TextChoices):
    SUBMITTED = "SUBMITTED", "Submitted by the RM"
    VERIFIED = "VERIFIED", "Verified by MIS / Ops"
    REJECTED = "REJECTED", "Rejected by MIS / Ops"
    REVERSED = "REVERSED", "Reversed after verification"


class TransactionFrequency(models.TextChoices):
    ONE_TIME = "ONE_TIME", "One time"
    MONTHLY = "MONTHLY", "Monthly"
    QUARTERLY = "QUARTERLY", "Quarterly"
    HALF_YEARLY = "HALF_YEARLY", "Half-yearly"
    ANNUAL = "ANNUAL", "Annual"


ANNUAL_MULTIPLIER = {"MONTHLY": 12, "QUARTERLY": 4, "HALF_YEARLY": 2, "ANNUAL": 1, "ONE_TIME": 1}


class BusinessTransaction(models.Model):
    client = models.ForeignKey(
        "clients.Client", on_delete=models.PROTECT, related_name="transactions"
    )
    rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    product_category = models.ForeignKey(
        ProductCategory, on_delete=models.PROTECT, related_name="+"
    )
    opportunity = models.ForeignKey(
        Opportunity, null=True, blank=True, on_delete=models.PROTECT, related_name="transactions"
    )
    transaction_date = models.DateField()
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    frequency = models.CharField(
        max_length=12, choices=TransactionFrequency.choices, default=TransactionFrequency.ONE_TIME
    )
    annualized_amount = models.DecimalField(max_digits=18, decimal_places=2)
    external_ref = models.CharField(max_length=80)
    description = models.CharField(max_length=300, blank=True, default="")
    status = models.CharField(
        max_length=10, choices=TransactionStatus.choices, default=TransactionStatus.SUBMITTED
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    submitted_at = models.DateTimeField(auto_now_add=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    evidence_ref = models.CharField(max_length=300, blank=True, default="")
    decision_note = models.TextField(blank=True, default="")
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversal_reason = models.TextField(blank=True, default="")
    commission_estimate = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True
    )
    commission_credited = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True
    )
    commission_recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    commission_recorded_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "crm_business_transaction"
        ordering = ["-transaction_date", "-id"]
        default_permissions = ()
        indexes = [
            models.Index(
                fields=["rm", "status", "transaction_date"], name="crm_txn_rm_status_date_idx"
            )
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["product_category", "external_ref"],
                condition=Q(status__in=["SUBMITTED", "VERIFIED"]),
                name="crm_txn_external_ref_unique",
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0) & Q(annualized_amount__gt=0), name="crm_txn_amount_chk"
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="SUBMITTED", verified_at__isnull=True)
                    | (
                        Q(status__in=["VERIFIED", "REJECTED", "REVERSED"])
                        & Q(verified_at__isnull=False, verified_by__isnull=False)
                    )
                ),
                name="crm_txn_decided_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="VERIFIED") | ~Q(evidence_ref=""),
                name="crm_txn_verified_evidence_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="REVERSED")
                | (Q(reversed_at__isnull=False) & ~Q(reversal_reason="")),
                name="crm_txn_reversal_chk",
            ),
            # N3 (27 Oct 2026): a rejection always keeps its reason (the service already
            # requires it; D-26). Migration crm 0003 checks existing rows first.
            models.CheckConstraint(
                condition=~Q(status="REJECTED") | ~Q(decision_note=""),
                name="crm_txn_rejected_note_chk",
            ),
            models.CheckConstraint(
                condition=(Q(commission_credited__isnull=True) | Q(commission_credited__gte=0))
                & (Q(commission_estimate__isnull=True) | Q(commission_estimate__gte=0)),
                name="crm_txn_commission_chk",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


# --- deferred-check intake (Dec 2026) -------------------------------------------------------------


class IntakeStatus(models.TextChoices):
    PENDING = "PENDING", "Received for verification"
    ACCEPTED = "ACCEPTED", "Accepted"
    NOT_ACCEPTED = "NOT_ACCEPTED", "Not accepted"


class IntakeRefusal(models.TextChoices):
    """Reviewer-only: why an intake was not accepted. Never shown to a restricted user."""

    REVIEWER_REFUSED = "REVIEWER_REFUSED", "Refused by the reviewer"
    DUPLICATE_REFERENCE = "DUPLICATE_REFERENCE", "The reference is already recorded"


class TransactionIntake(models.Model):
    """A business transaction PROPOSED by a user with Digital Marketing access, waiting for an
    independent, unrestricted reviewer (apps.crm.transaction_intake).

    It is NOT a transaction: it counts for nothing, appears in no transaction list or export, and
    reserves no reference. There is deliberately NO uniqueness on product category + reference.
    Nobody compares the reference with other records until a reviewer has checked the evidence;
    then the real BusinessTransaction is created and verified, under its own unchanged
    uniqueness rule. The database (crm 0006) keeps the proposal unchanged, allows one decision
    and never deletes a row."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    client = models.ForeignKey(
        "clients.Client", on_delete=models.PROTECT, related_name="transaction_intakes"
    )
    rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    product_category = models.ForeignKey(
        ProductCategory, on_delete=models.PROTECT, related_name="+"
    )
    opportunity = models.ForeignKey(
        Opportunity, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    transaction_date = models.DateField()
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    frequency = models.CharField(max_length=12, choices=TransactionFrequency.choices)
    external_ref = models.CharField(max_length=80)
    description = models.CharField(max_length=300, blank=True, default="")
    commission_estimate = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    submitted_at = models.DateTimeField(auto_now_add=True)
    # A retry of the same form is the same intake. Never derived from the product or reference.
    idempotency_key = models.UUIDField()
    request_digest = models.CharField(max_length=64)
    status = models.CharField(
        max_length=12, choices=IntakeStatus.choices, default=IntakeStatus.PENDING
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    # Reviewer-only fields.
    evidence_ref = models.CharField(max_length=300, blank=True, default="")
    reviewer_note = models.TextField(blank=True, default="")
    refusal_code = models.CharField(
        max_length=24, choices=IntakeRefusal.choices, blank=True, default=""
    )
    business_transaction = models.OneToOneField(
        BusinessTransaction, null=True, blank=True, on_delete=models.PROTECT, related_name="intake"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "crm_transaction_intake"
        ordering = ["submitted_at", "id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["status", "submitted_at"], name="crm_intake_status_idx"),
            models.Index(fields=["submitted_by", "submitted_at"], name="crm_intake_submitter_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["submitted_by", "idempotency_key"], name="crm_intake_actor_key_uniq"
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0) & ~Q(external_ref=""), name="crm_intake_values_chk"
            ),
            models.CheckConstraint(
                condition=Q(commission_estimate__isnull=True) | Q(commission_estimate__gte=0),
                name="crm_intake_commission_chk",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status="PENDING",
                        decided_by__isnull=True,
                        decided_at__isnull=True,
                        business_transaction__isnull=True,
                        evidence_ref="",
                        reviewer_note="",
                        refusal_code="",
                    )
                    | (
                        Q(
                            status="ACCEPTED",
                            decided_by__isnull=False,
                            decided_at__isnull=False,
                            business_transaction__isnull=False,
                            refusal_code="",
                        )
                        & ~Q(evidence_ref="")
                    )
                    | Q(
                        status="NOT_ACCEPTED",
                        decided_by__isnull=False,
                        decided_at__isnull=False,
                        business_transaction__isnull=True,
                        refusal_code__in=["REVIEWER_REFUSED", "DUPLICATE_REFERENCE"],
                    )
                ),
                name="crm_intake_state_chk",
            ),
            # A duplicate can only be found AFTER the evidence was recorded.
            models.CheckConstraint(
                condition=~Q(refusal_code="DUPLICATE_REFERENCE") | ~Q(evidence_ref=""),
                name="crm_intake_evidence_first_chk",
            ),
            models.CheckConstraint(
                condition=~Q(refusal_code="REVIEWER_REFUSED") | ~Q(reviewer_note=""),
                name="crm_intake_refusal_note_chk",
            ),
            models.CheckConstraint(
                condition=Q(decided_by__isnull=True) | ~Q(decided_by=models.F("submitted_by")),
                name="crm_intake_independent_chk",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


# --- P3 (27 Oct 2026): RM self-service appointments (My Schedule) --------------------------------


class AppointmentStatus(models.TextChoices):
    SCHEDULED = "SCHEDULED", "Scheduled"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"
    # 19 Dec 2026: the meeting did not take place and was moved to a new date. The row is kept as
    # history (never completed, never deleted); the new booking points back to it.
    NOT_HELD = "NOT_HELD", "Did not happen (rescheduled)"


class RmAppointment(models.Model):
    """A future meeting an RM books with one of their clients or leads. Owned by the RM who
    booked it (derived from the login, never from the request). A booking is only a plan: it
    creates no task, logs no activity and counts for no KPI. Never deleted - cancelled."""

    rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    client = models.ForeignKey(
        "clients.Client",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="appointments",
    )
    lead = models.ForeignKey(
        "leads.Lead", null=True, blank=True, on_delete=models.PROTECT, related_name="appointments"
    )
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    purpose = models.CharField(max_length=300)
    mode = models.CharField(max_length=12, choices=MeetingMode.choices)
    location = models.CharField(max_length=200, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    status = models.CharField(
        max_length=10, choices=AppointmentStatus.choices, default=AppointmentStatus.SCHEDULED
    )
    cancel_reason = models.TextField(blank=True, default="")
    # The previous booking this one replaces (a meeting that did not happen); chain = history.
    rescheduled_from = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="rescheduled_to"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "crm_appointment"
        ordering = ["starts_at", "id"]
        default_permissions = ()
        indexes = [models.Index(fields=["rm", "starts_at"], name="crm_appointment_rm_time_idx")]
        constraints = [
            models.CheckConstraint(
                condition=Q(client__isnull=False) | Q(lead__isnull=False),
                name="crm_appointment_party_chk",
            ),
            models.CheckConstraint(
                condition=Q(ends_at__gt=models.F("starts_at")), name="crm_appointment_time_chk"
            ),
            models.CheckConstraint(
                condition=~Q(status="CANCELLED") | ~Q(cancel_reason=""),
                name="crm_appointment_cancel_reason_chk",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


# --- P4 (27 Oct 2026): scheduled IAP sessions -------------------------------------------------


class IapScheduleStatus(models.TextChoices):
    SCHEDULED = "SCHEDULED", "Scheduled"
    CANCELLED = "CANCELLED", "Cancelled"
    FILED = "FILED", "Held and filed"


class IapScheduledSession(models.Model):
    """A FUTURE IAP session the RM plans. It is not a session: it never counts for R12. When the
    session has taken place the RM files the actual session (date, attendance, evidence) through
    the existing IapSession filing, and this plan points to it (once). Filed IapSession rows stay
    append-only and are never edited by a reschedule."""

    engagement = models.ForeignKey(
        IapEngagement, on_delete=models.PROTECT, related_name="scheduled_sessions"
    )
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    topic = models.CharField(max_length=300, blank=True, default="")
    venue = models.CharField(max_length=200, blank=True, default="")
    mode = models.CharField(
        max_length=12, choices=MeetingMode.choices, default=MeetingMode.IN_PERSON
    )
    expected_attendees = models.PositiveIntegerField(null=True, blank=True)
    notes = models.TextField(blank=True, default="")
    status = models.CharField(
        max_length=10, choices=IapScheduleStatus.choices, default=IapScheduleStatus.SCHEDULED
    )
    cancel_reason = models.TextField(blank=True, default="")
    filed_session = models.OneToOneField(
        IapSession, null=True, blank=True, on_delete=models.PROTECT, related_name="scheduled_as"
    )
    # Dec 2026: the Digital Marketing "Prepare IAP Pamphlet" task created when the session was
    # scheduled (date confirmed). One per scheduled session; never created twice.
    dm_task = models.OneToOneField(
        "tasks.Task", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "crm_iap_scheduled_session"
        ordering = ["starts_at", "id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["engagement", "starts_at"], name="crm_iap_sched_eng_time_idx")
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(ends_at__gt=models.F("starts_at")), name="crm_iap_sched_time_chk"
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="FILED", filed_session__isnull=False)
                    | ~Q(status="FILED") & Q(filed_session__isnull=True)
                ),
                name="crm_iap_sched_filed_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="CANCELLED") | ~Q(cancel_reason=""),
                name="crm_iap_sched_cancel_reason_chk",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


def iap_handover_path(instance, filename):
    import uuid
    from pathlib import PurePath

    extension = PurePath(filename or "").suffix.lower()
    return f"crm-iap-handover/{uuid.uuid4().hex}{extension}"


class IapHandover(models.Model):
    """Dec 2026: the RM's handover of a held IAP session to Digital Marketing: the real attendance
    sheet (a private file), who submitted it and when, and the R12 result worked out at that moment
    by the existing R12 rules (nothing here is a second formula). One per scheduled session
    (database-unique), so a retry or a double click can never hand over or credit it twice."""

    scheduled_session = models.OneToOneField(
        IapScheduledSession, on_delete=models.PROTECT, related_name="handover"
    )
    session = models.OneToOneField(IapSession, on_delete=models.PROTECT, related_name="handover")
    file = models.FileField(upload_to=iap_handover_path, max_length=200)
    original_filename = models.CharField(max_length=255)
    size_bytes = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    submitted_at = models.DateTimeField(auto_now_add=True)
    # R12 at submission (read from the existing R12 rule and KRA preview; the official score is
    # still finalised in the monthly review).
    r12_counts = models.BooleanField(default=False)
    r12_reason = models.CharField(max_length=300, blank=True, default="")
    r12_snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "crm_iap_handover"
        default_permissions = ()
        ordering = ["-submitted_at", "-id"]

    def __str__(self):
        return f"IAP handover {self.pk} (scheduled session {self.scheduled_session_id})"
