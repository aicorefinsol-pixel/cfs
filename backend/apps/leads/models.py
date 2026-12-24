"""Lead Management core (approved plan revision 2, slices S1-S3).

Rules baked into the data layout:
- The Lead ID is the primary key (shown as L-000123), never reused, and a trigger forbids
  changing it, its creation time or its creator, and forbids deleting a lead.
- The ORIGINAL SOURCE lives in its own write-once table (database trigger blocks UPDATE and
  DELETE). It is never copied into the lead, events, audit rows or notifications (C-1, C-2).
- Events and duplicate decisions are append-only (database trigger).
All writes go through apps.leads.services (one transaction, row lock, version check, audit).
"""

from django.conf import settings
from django.db import models
from django.db.models import Q


class LeadStage(models.TextChoices):
    UNASSIGNED = "UNASSIGNED", "Unassigned"
    ASSIGNED = "ASSIGNED", "Assigned"
    # Terminal stages (C-9 rules apply): CONVERTED is set by services.mark_converted, called from
    # clients.conversion.convert; CLOSED is set by services.decide_closure when DME approves a
    # closure request.
    CONVERTED = "CONVERTED", "Converted"
    CLOSED = "CLOSED", "Closed"


TERMINAL_STAGES = (LeadStage.CONVERTED, LeadStage.CLOSED)


class LeadSource(models.TextChoices):
    """Approved source values (C-2)."""

    META_ADS = "META_ADS", "Meta Ads"
    GOOGLE_ADS = "GOOGLE_ADS", "Google Ads"
    WEBSITE = "WEBSITE", "Website"
    REFERRAL = "REFERRAL", "Referral"
    IAP = "IAP", "IAP"
    WALK_IN = "WALK_IN", "Walk-in"
    OTHER = "OTHER", "Other"
    # Set only by the RM Add Client intake (apps.clients.intake). Never offered, accepted or
    # imported through any Lead API; see apps.leads.internal for who may see such a lead.
    RM_INTERNAL_ENTRY = "RM_INTERNAL_ENTRY", "RM internal entry"


# The sources a person may choose or import. The internal value is deliberately absent.
PUBLIC_LEAD_SOURCES = tuple(s for s in LeadSource if s != LeadSource.RM_INTERNAL_ENTRY)


class Lead(models.Model):
    name = models.CharField(max_length=150)
    phone_raw = models.CharField(max_length=32)
    phone_normalized = models.CharField(max_length=15)  # duplicate key; NOT unique (warn only)
    email = models.EmailField(blank=True, default="")
    city = models.CharField(max_length=100, blank=True, default="")
    # Dec 2026: mandatory on every NEW lead created through the API; blank on older leads.
    organization_name = models.CharField(max_length=150, blank=True, default="")
    product_interest = models.CharField(max_length=100, blank=True, default="")
    insurance_type = models.ForeignKey(
        "insurance.InsuranceOption",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    insurance_type_details = models.CharField(max_length=200, blank=True, default="")
    marketing_remarks = models.TextField(blank=True, default="")
    stage = models.CharField(max_length=16, choices=LeadStage.choices, default=LeadStage.UNASSIGNED)
    assigned_rm = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    assigned_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    # When the enquiry actually arrived (DME-entered; defaults to the creation time) and the
    # client's recorded "do not contact" (set when a denial closure is approved).
    received_at = models.DateTimeField(null=True, blank=True)
    do_not_contact = models.BooleanField(default=False)

    class Meta:
        db_table = "leads_lead"
        ordering = ["-id"]
        default_permissions = ()
        permissions = [
            ("create_lead", "Create leads and choose their original source"),
            ("edit_lead_details", "Edit the original details of a lead (with a reason)"),
            ("override_duplicate", "Create or edit a lead despite a duplicate phone number"),
            ("assign_lead", "Assign and reassign leads to Relationship Managers"),
            ("decide_closure", "Approve or reject a Not Interested request"),
            ("view_all_leads", "See every lead, permanently"),
            ("view_lead_source", "See the original source of a lead"),
            ("work_own_leads", "See and work the leads assigned to me"),
            ("import_leads", "Import leads in bulk from a CSV / Excel file"),
        ]
        indexes = [
            models.Index(fields=["phone_normalized"], name="leads_lead_phone_idx"),
            models.Index(fields=["stage", "assigned_rm"], name="leads_lead_stage_rm_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(stage="ASSIGNED", assigned_rm__isnull=True)
                & ~Q(stage="UNASSIGNED", assigned_rm__isnull=False),
                name="leads_lead_stage_rm_chk",
            ),
        ]

    def __str__(self):
        return self.ref

    @property
    def ref(self) -> str:
        return format_lead_ref(self.pk)


def format_lead_ref(pk) -> str:
    return f"L-{int(pk):06d}"


class LeadOriginalSource(models.Model):
    """Confidential, write-once (C-1, C-2). Only holders of leads.view_lead_source may read it."""

    lead = models.OneToOneField(Lead, on_delete=models.PROTECT, related_name="original_source")
    source_code = models.CharField(max_length=32, choices=LeadSource.choices)
    source_detail = models.CharField(max_length=200, blank=True, default="")
    campaign = models.CharField(max_length=120, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "leads_original_source"
        default_permissions = ()

    def __str__(self):
        return f"Original source of lead {self.lead_id}"


class LeadAssignment(models.Model):
    """Assignment history. At most one current (not ended) row per lead."""

    lead = models.ForeignKey(Lead, on_delete=models.PROTECT, related_name="assignments")
    rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    assigned_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    reason = models.TextField(blank=True, default="")

    class Meta:
        db_table = "leads_assignment"
        ordering = ["id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["lead"],
                condition=Q(ended_at__isnull=True),
                name="leads_one_current_assignment",
            ),
        ]

    def __str__(self):
        return f"Assignment {self.pk} of lead {self.lead_id} to employee {self.rm_id}"


class LeadEvent(models.Model):
    """Marketing/Admin history WITH values. Append-only. Never exposed to a Relationship
    Manager. It never holds the original source."""

    lead = models.ForeignKey(Lead, on_delete=models.PROTECT, related_name="events")
    action = models.CharField(max_length=32)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reason = models.TextField(blank=True, default="")
    changes = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "leads_event"
        ordering = ["id"]
        default_permissions = ()
        indexes = [models.Index(fields=["lead", "id"], name="leads_event_lead_idx")]

    def __str__(self):
        return f"Event {self.pk} ({self.action}) on lead {self.lead_id}"


class CallOutcome(models.TextChoices):
    """Call outcomes (proposed default for open decision O-3; change here and in the label map)."""

    CONNECTED_INTERESTED = "CONNECTED_INTERESTED", "Connected - interested"
    CONNECTED_NOT_INTERESTED = "CONNECTED_NOT_INTERESTED", "Connected - not interested"
    NO_ANSWER = "NO_ANSWER", "No answer"
    BUSY_CALL_BACK = "BUSY_CALL_BACK", "Busy / call back"
    WRONG_NUMBER = "WRONG_NUMBER", "Wrong number"
    SWITCHED_OFF = "SWITCHED_OFF", "Switched off"


class LeadCall(models.Model):
    """One logged call (S4). Append-only (database trigger): a correction is a new call.

    `logged_by` and `logged_at` are set by the server only. `called_at` is what the RM says
    happened. `assignment` ties the call to the RM assignment it was made under, so the follow-up
    queue and reminders follow the CURRENT assignment: when the lead is reassigned, the previous
    RM's follow-up simply stops being current, and nothing is mutated. The open follow-up of a
    lead is `next_followup_at` of its latest call under the current assignment (null = none).
    """

    lead = models.ForeignKey(Lead, on_delete=models.PROTECT, related_name="calls")
    assignment = models.ForeignKey(LeadAssignment, on_delete=models.PROTECT, related_name="calls")
    logged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    logged_at = models.DateTimeField(auto_now_add=True)
    called_at = models.DateTimeField()
    outcome = models.CharField(max_length=24, choices=CallOutcome.choices)
    notes = models.TextField(blank=True, default="")
    next_followup_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "leads_call"
        ordering = ["-id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["lead", "id"], name="leads_call_lead_idx"),
            models.Index(fields=["assignment", "id"], name="leads_call_assignment_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(next_followup_at__isnull=True)
                | Q(next_followup_at__gt=models.F("called_at")),
                name="leads_call_followup_after_call_chk",
            ),
        ]

    def __str__(self):
        return f"Call {self.pk} on lead {self.lead_id}"


class LeadCallCorrection(models.Model):
    """Voids ONE logged call as a duplicate of an earlier call of the same lead logged by the same
    user (approved 23 Oct, item I). Append-only (database trigger): the call row itself is never
    changed or deleted, so the evidence that it was logged and later voided is kept. A voided call
    is excluded from the follow-up queue, the reminders and every RM metric (R06, R08, R09, R10,
    R15); call histories still show it, marked as voided."""

    call = models.OneToOneField(LeadCall, on_delete=models.PROTECT, related_name="correction")
    duplicate_of = models.ForeignKey(LeadCall, on_delete=models.PROTECT, related_name="+")
    reason = models.TextField()
    corrected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    corrected_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "leads_call_correction"
        ordering = ["id"]
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=~Q(call=models.F("duplicate_of")),
                name="leads_call_correction_not_self_chk",
            ),
            models.CheckConstraint(
                condition=~Q(reason=""), name="leads_call_correction_reason_chk"
            ),
        ]

    def __str__(self):
        return f"Call {self.call_id} voided as a duplicate of {self.duplicate_of_id}"


class ClosureStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"
    # Stage C (approved 16 Oct): a pending request on a lead that is converted to a client is
    # CANCELLED (never REJECTED) in the conversion transaction; its history stays.
    CANCELLED = "CANCELLED", "Cancelled (lead converted)"


class DenialEvidenceKind(models.TextChoices):
    """RM policy v3 s11: a lead is closed as denied only on a recorded denial (date, reason and
    the call recording or message)."""

    CALL_RECORDING = "CALL_RECORDING", "Call recording reference"
    MESSAGE = "MESSAGE", "Message (WhatsApp / SMS / e-mail) reference"
    OTHER = "OTHER", "Other documented evidence"


class LeadClosureRequest(models.Model):
    """A Not Interested closure request (S6). The RM submits it; only a holder of
    leads.decide_closure decides. It never closes a lead by itself. The request belongs to the
    LEAD, not to an RM, so it survives reassignment unchanged. At most one PENDING per lead
    (partial unique). Database trigger: never deleted; only PENDING -> APPROVED/REJECTED once,
    with the decision fields; the submission fields are immutable. `requested_by` is for
    Marketing/Admin only and is never sent to an RM."""

    lead = models.ForeignKey(Lead, on_delete=models.PROTECT, related_name="closure_requests")
    status = models.CharField(
        max_length=10, choices=ClosureStatus.choices, default=ClosureStatus.PENDING
    )
    reason = models.TextField()
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    # Policy s11 denial record (immutable with the rest of the submission; database trigger).
    denied_at = models.DateTimeField(null=True, blank=True)
    evidence_kind = models.CharField(
        max_length=16, choices=DenialEvidenceKind.choices, blank=True, default=""
    )
    evidence_ref = models.CharField(max_length=300, blank=True, default="")
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True, default="")

    class Meta:
        db_table = "leads_closure_request"
        ordering = ["-id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["lead", "id"], name="leads_closure_lead_idx"),
            models.Index(fields=["status"], name="leads_closure_status_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["lead"], condition=Q(status="PENDING"), name="leads_one_pending_closure"
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="PENDING", decided_by__isnull=True, decided_at__isnull=True)
                    | Q(
                        status__in=["APPROVED", "REJECTED", "CANCELLED"],
                        decided_by__isnull=False,
                        decided_at__isnull=False,
                    )
                ),
                name="leads_closure_decision_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="REJECTED", decision_note=""),
                name="leads_closure_reject_note_chk",
            ),
        ]

    def __str__(self):
        return f"Closure request {self.pk} ({self.status}) on lead {self.lead_id}"
