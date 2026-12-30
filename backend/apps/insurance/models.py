"""Insurance Prospects and Follow-up Management.

Rules:
- Prospect serial is system-generated and never reused.
- ProspectEvent and InsuranceContact are append-only at the database level.
- InsuranceContact records must be created through apps.insurance.services.
- InsuranceFollowUp ownership is snapshotted when the follow-up is created.
- Overdue is derived from PENDING status and scheduled_at < current time.
- Follow-ups are completed only alongside a newly created InsuranceContact.
"""

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Coalesce, Upper
from django.utils import timezone

SERIAL_PREFIX = "IP-"


class OptionKind(models.TextChoices):
    INSURANCE_TYPE = "INSURANCE_TYPE", "Insurance type"
    SOURCE_CATEGORY = "SOURCE_CATEGORY", "Sourced-by category"


class InsuranceOption(models.Model):
    """A managed dropdown value. Deactivated, never deleted."""

    kind = models.CharField(max_length=16, choices=OptionKind.choices)
    code = models.CharField(max_length=32)
    label = models.CharField(max_length=100)
    requires_details = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=100)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "insurance_option"
        ordering = ["kind", "sort_order", "label", "id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["kind", "code"],
                name="insurance_option_kind_code_uniq",
            ),
            models.CheckConstraint(
                condition=Q(code=Upper("code")) & ~Q(code=""),
                name="insurance_option_code_upper_chk",
            ),
        ]

    def __str__(self):
        return f"{self.kind}:{self.code}"


class ProspectStatus(models.TextChoices):
    """Approved prospect statuses."""

    NEW = "NEW", "New"
    CONTACTED = "CONTACTED", "Contacted"
    INTERESTED = "INTERESTED", "Interested"
    QUOTED = "QUOTED", "Quoted"
    CONVERTED = "CONVERTED", "Converted"
    NOT_INTERESTED = "NOT_INTERESTED", "Not Interested"
    ON_HOLD = "ON_HOLD", "On Hold"


STATUS_VALUES = [value for value, _ in ProspectStatus.choices]


class Prospect(models.Model):
    name = models.CharField(max_length=150)
    name_key = models.CharField(max_length=150)

    insurance_type = models.ForeignKey(
        InsuranceOption,
        on_delete=models.PROTECT,
        related_name="+",
    )
    insurance_type_details = models.CharField(
        max_length=200,
        blank=True,
        default="",
    )

    source_category = models.ForeignKey(
        InsuranceOption,
        on_delete=models.PROTECT,
        related_name="+",
    )
    source_details = models.CharField(
        max_length=200,
        blank=True,
        default="",
    )

    estimated_premium = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
    )
    estimated_premium_input = models.CharField(
        max_length=64,
        blank=True,
        default="",
    )
    initial_remarks = models.TextField(blank=True, default="")

    status = models.CharField(
        max_length=16,
        choices=ProspectStatus.choices,
        default=ProspectStatus.NEW,
    )

    # The assigned-only access boundary (apps.insurance.scope): the owner of the prospect.
    responsible_employee = models.ForeignKey(
        "org.Employee",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    # The ORIGINAL source employee (Dec 2026, common sourcing): whoever brought the prospect in.
    # Set once at creation and never changed (database trigger); separate from the processing
    # employee above. The source employee gets the I15 credit when the policy is issued.
    source_employee = models.ForeignKey(
        "org.Employee",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )

    version = models.PositiveIntegerField(default=1)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "insurance_prospect"
        ordering = ["-id"]
        default_permissions = ()
        permissions = [
            (
                "access_prospects",
                "Work Insurance prospects (only with an active login, "
                "an active employee record and department INS)",
            ),
        ]
        indexes = [
            models.Index(
                fields=["status", "id"],
                name="ins_prospect_status_idx",
            ),
            models.Index(
                fields=["name_key", "insurance_type"],
                name="ins_prospect_dup_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=STATUS_VALUES),
                name="ins_prospect_status_chk",
            ),
            models.CheckConstraint(
                condition=(Q(estimated_premium__isnull=True) | Q(estimated_premium__gte=0)),
                name="ins_prospect_premium_nonneg_chk",
            ),
            models.CheckConstraint(
                condition=~Q(name="") & ~Q(name_key=""),
                name="ins_prospect_name_chk",
            ),
        ]

    def __str__(self):
        return self.serial

    @property
    def serial(self) -> str:
        return format_serial(self.pk)


def format_serial(pk) -> str:
    return f"{SERIAL_PREFIX}{int(pk):06d}"


class EventKind(models.TextChoices):
    CREATED = "CREATED", "Created"
    DETAILS_UPDATED = "DETAILS_UPDATED", "Details updated"
    STATUS_CHANGED = "STATUS_CHANGED", "Status changed"


class ProspectEvent(models.Model):
    """Append-only prospect history protected by a database trigger."""

    prospect = models.ForeignKey(
        Prospect,
        on_delete=models.PROTECT,
        related_name="events",
    )
    kind = models.CharField(max_length=16, choices=EventKind.choices)

    old_status = models.CharField(
        max_length=16,
        choices=ProspectStatus.choices,
        blank=True,
        default="",
    )
    new_status = models.CharField(
        max_length=16,
        choices=ProspectStatus.choices,
        blank=True,
        default="",
    )

    changes = models.JSONField(default=dict, blank=True)

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "insurance_prospect_event"
        ordering = ["id"]
        default_permissions = ()
        indexes = [
            models.Index(
                fields=["prospect", "id"],
                name="ins_prospect_event_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    (Q(kind="CREATED") & Q(old_status="") & ~Q(new_status=""))
                    | (
                        Q(kind="STATUS_CHANGED")
                        & ~Q(old_status="")
                        & ~Q(new_status="")
                        & ~Q(old_status=F("new_status"))
                    )
                    | (Q(kind="DETAILS_UPDATED") & Q(old_status="") & Q(new_status=""))
                ),
                name="ins_prospect_event_status_chk",
            ),
        ]

    def __str__(self):
        return f"{format_serial(self.prospect_id)} {self.kind}"


class ProspectConversion(models.Model):
    """The verified conversion of a prospect into an Insurance Client (Dec 2026).

    Business rule: a prospect becomes a client only after the purchase is confirmed AND the policy
    is issued. A proposal, a verbal confirmation or an unissued policy is not a conversion. One
    row per prospect (OneToOne = database-level duplicate protection) and per client; insert-only
    (trigger). It snapshots who sourced and who processed the prospect, and is the authoritative
    record for reports and the I15 credit.
    """

    prospect = models.OneToOneField(Prospect, on_delete=models.PROTECT, related_name="conversion")
    client = models.OneToOneField(
        "InsuranceClient", on_delete=models.PROTECT, related_name="conversion"
    )
    policy = models.OneToOneField(
        "InsurancePolicy", on_delete=models.PROTECT, related_name="conversion"
    )
    term = models.OneToOneField(
        "InsurancePolicyTerm", on_delete=models.PROTECT, related_name="conversion"
    )
    source_employee = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    processing_employee = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    converted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    converted_at = models.DateTimeField(auto_now_add=True)
    policy_issued_on = models.DateField()
    first_year_premium = models.DecimalField(max_digits=14, decimal_places=2)
    evidence_ref = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        db_table = "insurance_prospect_conversion"
        ordering = ["-id"]
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(first_year_premium__gte=0), name="ins_conv_premium_nonneg_chk"
            ),
        ]

    def __str__(self):
        return f"Conversion of prospect {self.prospect_id}"

    @property
    def policy_number(self) -> str:
        """Read from the issued term (the policy service is the only writer of policy numbers)."""
        return self.term.policy_number


class InsuranceContact(models.Model):
    """One append-only interaction recorded against an Insurance prospect."""

    class ContactMode(models.TextChoices):
        CALL = "CALL", "Call"
        MEETING = "MEETING", "Meeting"
        EMAIL = "EMAIL", "Email"
        WHATSAPP = "WHATSAPP", "WhatsApp"
        OTHER = "OTHER", "Other"

    class ContactOutcome(models.TextChoices):
        CONNECTED = "CONNECTED", "Connected"
        NO_ANSWER = "NO_ANSWER", "No answer"
        INTERESTED = "INTERESTED", "Interested"
        CALLBACK_REQUIRED = "CALLBACK_REQUIRED", "Callback required"
        NOT_INTERESTED = "NOT_INTERESTED", "Not interested"
        OTHER = "OTHER", "Other"

    prospect = models.ForeignKey(
        Prospect,
        on_delete=models.PROTECT,
        related_name="contacts",
    )
    contacted_at = models.DateTimeField()
    mode = models.CharField(
        max_length=20,
        choices=ContactMode.choices,
    )
    outcome = models.CharField(
        max_length=24,
        choices=ContactOutcome.choices,
    )
    notes = models.TextField()
    next_followup_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    logged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="insurance_contacts_logged",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "insurance_contact"
        ordering = ["-contacted_at", "-id"]
        default_permissions = ()

    def __str__(self):
        return f"{format_serial(self.prospect_id)} {self.mode} {self.contacted_at}"


class InsuranceFollowUp(models.Model):
    """Scheduled follow-up with a snapshotted employee owner."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    prospect = models.ForeignKey(
        Prospect,
        on_delete=models.PROTECT,
        related_name="follow_ups",
    )

    scheduled_at = models.DateTimeField()

    # Owner is copied from Prospect.responsible_employee at creation time.
    # Later prospect reassignment must not silently change this field.
    assigned_employee = models.ForeignKey(
        "org.Employee",
        on_delete=models.PROTECT,
        related_name="+",
    )

    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PENDING,
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    completed_contact = models.ForeignKey(
        InsuranceContact,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    completed_at = models.DateTimeField(null=True, blank=True)

    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "insurance_follow_up"
        ordering = ["scheduled_at", "id"]
        default_permissions = ()
        indexes = [
            models.Index(
                fields=["status", "scheduled_at", "id"],
                name="ins_followup_queue_idx",
            ),
            models.Index(
                fields=["assigned_employee", "status", "scheduled_at"],
                name="ins_followup_owner_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=["PENDING", "COMPLETED", "CANCELLED"]),
                name="ins_followup_status_chk",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        Q(status="PENDING")
                        & Q(completed_contact__isnull=True)
                        & Q(completed_by__isnull=True)
                        & Q(completed_at__isnull=True)
                        & Q(cancelled_by__isnull=True)
                        & Q(cancelled_at__isnull=True)
                    )
                    | (
                        Q(status="COMPLETED")
                        & Q(completed_contact__isnull=False)
                        & Q(completed_by__isnull=False)
                        & Q(completed_at__isnull=False)
                        & Q(cancelled_by__isnull=True)
                        & Q(cancelled_at__isnull=True)
                    )
                    | (
                        Q(status="CANCELLED")
                        & Q(completed_contact__isnull=True)
                        & Q(completed_by__isnull=True)
                        & Q(completed_at__isnull=True)
                        & Q(cancelled_by__isnull=False)
                        & Q(cancelled_at__isnull=False)
                    )
                ),
                name="ins_followup_terminal_state_chk",
            ),
        ]

    def __str__(self):
        return f"{self.prospect.serial} follow-up #{self.pk} ({self.status})"

    @property
    def is_overdue(self) -> bool:
        return self.status == self.Status.PENDING and self.scheduled_at < timezone.now()


class InsuranceSecurityApproval(models.Model):
    """Auditable two-person approval for Insurance access grants and password resets."""

    class Action(models.TextChoices):
        GRANT_ROLE = "GRANT_ROLE", "Grant Insurance role"
        RESET_PASSWORD = "RESET_PASSWORD", "Reset Insurance user password"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"

    action = models.CharField(max_length=20, choices=Action.choices)

    target_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="insurance_security_approvals_targeted",
    )
    target_email = models.EmailField(max_length=254, blank=True, default="")

    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="insurance_security_approvals_requested",
    )
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="insurance_security_approvals_decided",
    )

    reason = models.CharField(max_length=500)
    decision_reason = models.CharField(max_length=500, blank=True, default="")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)

    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "insurance_security_approval"
        default_permissions = ()
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(
                fields=["requester", "target_user", "action", "status"],
                name="ins_sec_approval_lookup",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(reason__gt=""),
                name="ins_sec_approval_reason_chk",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status="PENDING",
                        approver__isnull=True,
                        decided_at__isnull=True,
                    )
                    | Q(
                        status__in=["APPROVED", "REJECTED"],
                        approver__isnull=False,
                        decided_at__isnull=False,
                    )
                ),
                name="ins_sec_approval_decision_pair_chk",
            ),
            models.CheckConstraint(
                condition=Q(action="GRANT_ROLE") | Q(target_user__isnull=False),
                name="ins_sec_approval_target_chk",
            ),
        ]

    def __str__(self):
        return f"{self.action} - {self.status} (approval #{self.pk})"


# ---------------------------------------------------------------------------
# Insurance Clients, Insurers, Policies and Renewal Terms
# Separate from the CFS Client Master.
# ---------------------------------------------------------------------------


class InsuranceCompany(models.Model):
    name = models.CharField(max_length=160)
    name_key = models.CharField(max_length=160, unique=True)
    portal_name = models.CharField(max_length=120, blank=True, default="")
    portal_url = models.URLField(max_length=500, blank=True, default="")
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "insurance_company"
        ordering = ["name", "id"]
        default_permissions = ()

    def __str__(self):
        return self.name


class InsuranceClient(models.Model):
    name = models.CharField(max_length=150)
    name_key = models.CharField(max_length=150)
    mobile = models.CharField(max_length=24)
    mobile_key = models.CharField(max_length=24)
    email = models.EmailField(max_length=254, blank=True, default="")
    address = models.TextField(blank=True, default="")
    remarks = models.TextField(blank=True, default="")
    responsible_employee = models.ForeignKey(
        "org.Employee",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    source_prospect = models.ForeignKey(
        Prospect,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="insurance_clients",
    )
    is_active = models.BooleanField(default=True)
    version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "insurance_client"
        ordering = ["name", "id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["name_key"], name="ins_client_name_idx"),
            models.Index(fields=["mobile_key"], name="ins_client_mobile_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(name="") & ~Q(name_key="") & ~Q(mobile_key=""),
                name="ins_client_required_chk",
            ),
        ]

    def __str__(self):
        return self.name


class InsuranceClientEvent(models.Model):
    client = models.ForeignKey(InsuranceClient, on_delete=models.PROTECT, related_name="events")
    event_type = models.CharField(max_length=32)
    changes = models.JSONField(default=dict)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "insurance_client_event"
        ordering = ["id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["client", "id"], name="ins_client_event_idx"),
        ]

    def __str__(self):
        return f"{self.event_type} #{self.pk}"


class InsuranceClientCall(models.Model):
    """One call with an Insurance Client (call log / call history, 4 Nov 2026, approved plan E).

    Separate from the CFS Client Master's CRM activities (crm.RmActivity), lead calls
    (leads.LeadCall) and prospect contacts (InsuranceContact): none of those is read or written.
    - `called_by` (the logged-in employee) and `created_at` are set by the server and never change.
    - `called_at` defaults to the time of logging; only an Insurance Manager may correct it (D5-A).
    - Edits are allowed (creator: own entries; Insurance Manager: any) and each one writes an
      append-only InsuranceClientEvent "CALL_LOG_EDITED" with the old and new values.
    - Rows are never deleted (database trigger from migration 0013); there is no delete endpoint.
    - `next_follow_up_on` is informational only (D8-A): it creates no task, follow-up or reminder,
      and nothing creates call rows automatically.
    """

    class CallType(models.TextChoices):
        INCOMING = "INCOMING", "Incoming"
        OUTGOING = "OUTGOING", "Outgoing"

    class Outcome(models.TextChoices):
        CONNECTED = "CONNECTED", "Connected"
        NO_ANSWER = "NO_ANSWER", "No answer"
        BUSY = "BUSY", "Busy"
        CALL_BACK_REQUESTED = "CALL_BACK_REQUESTED", "Call back requested"
        OTHER = "OTHER", "Other"

    MAX_DURATION_MINUTES = 600

    client = models.ForeignKey(InsuranceClient, on_delete=models.PROTECT, related_name="calls")
    called_at = models.DateTimeField()
    called_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    call_type = models.CharField(max_length=10, choices=CallType.choices)
    contact_person = models.CharField(max_length=150)
    duration_minutes = models.PositiveIntegerField(null=True, blank=True)
    notes = models.TextField()
    outcome = models.CharField(max_length=24, choices=Outcome.choices)
    next_follow_up_on = models.DateField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        db_table = "insurance_client_call"
        ordering = ["-called_at", "-id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["client", "called_at"], name="ins_client_call_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(contact_person="") & ~Q(notes=""),
                name="ins_client_call_required_chk",
            ),
            models.CheckConstraint(
                condition=Q(call_type__in=["INCOMING", "OUTGOING"]),
                name="ins_client_call_type_chk",
            ),
            models.CheckConstraint(
                condition=Q(
                    outcome__in=["CONNECTED", "NO_ANSWER", "BUSY", "CALL_BACK_REQUESTED", "OTHER"]
                ),
                name="ins_client_call_outcome_chk",
            ),
            models.CheckConstraint(
                condition=Q(duration_minutes__isnull=True) | Q(duration_minutes__lte=600),
                name="ins_client_call_duration_chk",
            ),
        ]

    def __str__(self):
        return f"Call {self.pk} with insurance client {self.client_id}"


class InsurancePolicy(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        LAPSED = "LAPSED", "Lapsed"
        CANCELLED = "CANCELLED", "Cancelled"

    client = models.ForeignKey(InsuranceClient, on_delete=models.PROTECT, related_name="policies")
    company = models.ForeignKey(InsuranceCompany, on_delete=models.PROTECT, related_name="policies")
    insurance_type = models.ForeignKey(
        InsuranceOption, on_delete=models.PROTECT, related_name="policies"
    )
    # Requirement 3 (3 Nov 2026): the custom type text when the chosen type requires details
    # ("Other"); blank for the predefined types. Fixed after creation, like insurance_type (D-C).
    insurance_type_details = models.CharField(max_length=200, blank=True, default="")
    responsible_employee = models.ForeignKey(
        "org.Employee",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    portal_name = models.CharField(max_length=120, blank=True, default="")
    portal_url = models.URLField(max_length=500, blank=True, default="")
    policy_number_key = models.CharField(max_length=100, unique=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    current_term = models.ForeignKey(
        "InsurancePolicyTerm",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="current_for_policies",
    )
    version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "insurance_policy"
        ordering = ["-id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["status", "id"], name="ins_policy_status_idx"),
        ]

    def __str__(self):
        return f"Policy {self.pk}"


class InsurancePolicyTerm(models.Model):
    class Frequency(models.TextChoices):
        ANNUAL = "ANNUAL", "Annual"
        HALF_YEARLY = "HALF_YEARLY", "Half-yearly"
        QUARTERLY = "QUARTERLY", "Quarterly"
        MONTHLY = "MONTHLY", "Monthly"
        SINGLE = "SINGLE", "Single"

    policy = models.ForeignKey(InsurancePolicy, on_delete=models.PROTECT, related_name="terms")
    sequence = models.PositiveIntegerField()
    policy_number = models.CharField(max_length=100)
    premium_amount = models.DecimalField(max_digits=14, decimal_places=2)
    premium_input = models.CharField(max_length=64, blank=True, default="")
    premium_frequency = models.CharField(max_length=16, choices=Frequency.choices)
    sum_insured = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    sum_insured_input = models.CharField(max_length=64, blank=True, default="")
    start_date = models.DateField()
    expiry_date = models.DateField()
    # Dec 2026: the RENEWAL DATE is a separate anchor that drives the renewal scheduler, reminders,
    # the 30-45 day tracker and the Renewal Sheet. It never replaces start_date or expiry_date.
    # NULL = not recorded (legacy terms whose renewal date could not be derived reliably); the
    # scheduler then falls back to expiry_date and the term is listed as a gap.
    renewal_date = models.DateField(null=True, blank=True)
    # Day of month the renewal cycle is anchored on (1-31), so month-end renewals do not drift
    # (31 Jan -> 28 Feb -> 31 Mar) and 29 Feb returns in leap years.
    renewal_anchor_day = models.PositiveSmallIntegerField(null=True, blank=True)
    renewal_date_basis = models.CharField(
        max_length=16, blank=True, default=""
    )  # ENTERED / ROLLED / BACKFILL_EXPIRY / "" (not recorded)
    # The date every renewal query runs on: COALESCE(renewal_date, expiry_date), computed and
    # stored by the database so it can never disagree with the two columns it derives from.
    renewal_due = models.GeneratedField(
        expression=Coalesce("renewal_date", "expiry_date"),
        output_field=models.DateField(),
        db_persist=True,
    )
    renewed_from = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="renewed_into",
    )
    renewed_on = models.DateField(null=True, blank=True)
    superseded_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "insurance_policy_term"
        ordering = ["policy_id", "sequence"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=["policy", "sequence"], name="ins_term_sequence_uniq"),
            models.CheckConstraint(
                condition=Q(premium_amount__gte=0), name="ins_term_premium_nonneg_chk"
            ),
            models.CheckConstraint(
                condition=Q(sum_insured__isnull=True) | Q(sum_insured__gte=0),
                name="ins_term_sum_nonneg_chk",
            ),
            models.CheckConstraint(
                condition=Q(expiry_date__gte=F("start_date")),
                name="ins_term_dates_chk",
            ),
            models.CheckConstraint(
                condition=Q(renewal_anchor_day__isnull=True)
                | (Q(renewal_anchor_day__gte=1) & Q(renewal_anchor_day__lte=31)),
                name="ins_term_anchor_day_chk",
            ),
            models.CheckConstraint(
                condition=Q(renewal_date__isnull=False) | Q(renewal_date_basis=""),
                name="ins_term_renewal_basis_chk",
            ),
        ]
        indexes = [
            models.Index(fields=["renewal_due", "id"], name="ins_term_renewal_idx"),
            models.Index(fields=["expiry_date", "id"], name="ins_term_expiry_idx"),
            models.Index(fields=["policy_number", "id"], name="ins_term_number_idx"),
        ]

    def __str__(self):
        return f"Policy {self.policy_id} term {self.sequence}"

    @property
    def effective_renewal_date(self):
        """The date the renewal workflow runs on: the recorded renewal date, else (legacy terms
        without one) the expiry date, exactly as the scheduler behaved before Dec 2026."""
        return self.renewal_date or self.expiry_date

    @property
    def renewal_date_missing(self) -> bool:
        return self.renewal_date is None


class InsurancePolicyEvent(models.Model):
    policy = models.ForeignKey(InsurancePolicy, on_delete=models.PROTECT, related_name="events")
    term = models.ForeignKey(
        InsurancePolicyTerm,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="events",
    )
    event_type = models.CharField(max_length=32)
    changes = models.JSONField(default=dict)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "insurance_policy_event"
        ordering = ["id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["policy", "id"], name="ins_policy_event_idx"),
        ]

    def __str__(self):
        return f"{self.event_type} #{self.pk}"


class InsuranceBusinessReceipt(models.Model):
    """Requirement 4 (3 Nov 2026): business received from a Business RM for an Insurance client.

    Three separate events: (1) business received from an RM (this row), (2) the Insurance
    client onboarded (InsuranceClient), (3) a policy issued (InsurancePolicy, created
    separately; never automatically). The referring RM is the attribution and is independent of
    the client's responsible employee. Corrections keep old and new values (with a reason) in
    the client's append-only history; rows are never deleted (database trigger).
    source_transaction links the RM's existing CRM business record when there is one (read
    only; the CRM record is never changed); one CRM record is onboarded at most once."""

    client = models.ForeignKey(
        InsuranceClient, on_delete=models.PROTECT, related_name="business_receipts"
    )
    referring_rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    received_on = models.DateField()
    source_transaction = models.ForeignKey(
        "crm.BusinessTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    company = models.ForeignKey(
        InsuranceCompany, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    insurance_type = models.ForeignKey(
        InsuranceOption, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    insurance_type_details = models.CharField(max_length=200, blank=True, default="")
    policy_details = models.TextField(blank=True, default="")
    version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "insurance_business_receipt"
        ordering = ["received_on", "id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["client", "received_on", "id"], name="ins_receipt_client_idx"),
            models.Index(fields=["referring_rm", "received_on"], name="ins_receipt_rm_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["source_transaction"],
                condition=Q(source_transaction__isnull=False),
                name="ins_receipt_source_txn_uniq",
            ),
        ]

    def __str__(self):
        return f"Business receipt {self.pk}"


# ---------------------------------------------------------------------------
# Renewal management (3 Nov 2026): one renewal case per policy TERM.
# ---------------------------------------------------------------------------


class RenewalCaseStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    CONTACTED = "CONTACTED", "Contacted"
    QUOTATION_SENT = "QUOTATION_SENT", "Quotation sent"
    AWAITING_CLIENT = "AWAITING_CLIENT", "Awaiting client"
    RENEWED = "RENEWED", "Renewed"
    DECLINED = "DECLINED", "Declined"
    LOST = "LOST", "Lost"
    NOT_APPLICABLE = "NOT_APPLICABLE", "Not applicable"
    CANCELLED = "CANCELLED", "Policy cancelled"


class ClientResponse(models.TextChoices):
    INTERESTED = "INTERESTED", "Interested"
    NOT_INTERESTED = "NOT_INTERESTED", "Not interested"
    NO_RESPONSE = "NO_RESPONSE", "No response"


class RenewalCase(models.Model):
    """The renewal opportunity of ONE policy term (its expiry is the due date). Opened by the
    scheduler 30 days before expiry (or when a renewal/decline is recorded earlier), assigned to
    the policy's responsible employee at that moment. Exactly one case per term (unique term).
    Overdue is a flag (overdue_at) next to the workflow status, never a status of its own.
    Closed cases keep their outcome owner (KPI attribution) and are never deleted (trigger)."""

    policy = models.ForeignKey(
        InsurancePolicy, on_delete=models.PROTECT, related_name="renewal_cases"
    )
    term = models.OneToOneField(
        InsurancePolicyTerm, on_delete=models.PROTECT, related_name="renewal_case"
    )
    due_date = models.DateField()  # the term's expiry date (cohort = its month)
    status = models.CharField(
        max_length=16, choices=RenewalCaseStatus.choices, default=RenewalCaseStatus.PENDING
    )
    assigned_to = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    client_response = models.CharField(
        max_length=16, choices=ClientResponse.choices, blank=True, default=""
    )
    last_contact_at = models.DateTimeField(null=True, blank=True)
    quotation_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    quotation_input = models.CharField(max_length=64, blank=True, default="")
    next_follow_up_on = models.DateField(null=True, blank=True)
    remarks = models.TextField(blank=True, default="")
    overdue_at = models.DateTimeField(null=True, blank=True)
    # Outcome (set when closed)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    outcome_owner = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    close_reason = models.TextField(blank=True, default="")
    renewed_on = models.DateField(null=True, blank=True)  # actual renewal completion date
    renewal_term = models.OneToOneField(
        InsurancePolicyTerm,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="renewal_of_case",
    )
    task = models.OneToOneField(
        "tasks.Task", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "insurance_renewal_case"
        ordering = ["due_date", "id"]
        default_permissions = ()
        permissions = [
            (
                "manage_renewals",
                "Manage insurance renewals: reassign, exclude, see employee reports",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "due_date"], name="ins_rcase_status_due_idx"),
            models.Index(fields=["assigned_to", "status"], name="ins_rcase_assignee_idx"),
            models.Index(fields=["due_date", "id"], name="ins_rcase_due_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(status="RENEWED")
                | (Q(renewal_term__isnull=False) & Q(renewed_on__isnull=False)),
                name="ins_rcase_renewed_details_chk",
            ),
            models.CheckConstraint(
                condition=Q(
                    status__in=["PENDING", "CONTACTED", "QUOTATION_SENT", "AWAITING_CLIENT"]
                )
                | Q(closed_at__isnull=False),
                name="ins_rcase_closed_at_chk",
            ),
            models.CheckConstraint(
                condition=Q(quotation_amount__isnull=True) | Q(quotation_amount__gte=0),
                name="ins_rcase_quote_nonneg_chk",
            ),
        ]

    def __str__(self):
        return f"Renewal case {self.pk}"


class RenewalCaseEvent(models.Model):
    """Append-only history of a renewal case (database trigger refuses UPDATE and DELETE)."""

    case = models.ForeignKey(RenewalCase, on_delete=models.PROTECT, related_name="events")
    event_type = models.CharField(max_length=32)
    changes = models.JSONField(default=dict)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "insurance_renewal_case_event"
        ordering = ["id"]
        default_permissions = ()
        indexes = [models.Index(fields=["case", "id"], name="ins_rcase_event_idx")]

    def __str__(self):
        return f"{self.event_type} #{self.pk}"


class RenewalFollowUpStatus(models.TextChoices):
    SCHEDULED = "SCHEDULED", "Scheduled"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"


class RenewalFollowUp(models.Model):
    """A planned client follow-up of a renewal case (not the Prospect follow-up feature).
    Missed = still SCHEDULED after its date. Never deleted (trigger); cancelled instead."""

    case = models.ForeignKey(RenewalCase, on_delete=models.PROTECT, related_name="follow_ups")
    scheduled_on = models.DateField()
    notes = models.TextField(blank=True, default="")
    status = models.CharField(
        max_length=10,
        choices=RenewalFollowUpStatus.choices,
        default=RenewalFollowUpStatus.SCHEDULED,
    )
    assigned_to = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    completed_on = models.DateField(null=True, blank=True)
    outcome = models.TextField(blank=True, default="")
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "insurance_renewal_follow_up"
        ordering = ["scheduled_on", "id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["status", "scheduled_on"], name="ins_rfu_status_date_idx"),
            models.Index(fields=["case", "scheduled_on"], name="ins_rfu_case_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(status="COMPLETED") | Q(completed_on__isnull=False),
                name="ins_rfu_completed_chk",
            ),
        ]

    def __str__(self):
        return f"Renewal follow-up {self.pk}"


class RenewalReminder(models.Model):
    """Execution ledger of the reminder schedule: one row per (term, milestone), SENT or
    SKIPPED (with the reason). The unique pair makes every scheduler run idempotent."""

    term = models.ForeignKey(
        InsurancePolicyTerm, on_delete=models.PROTECT, related_name="renewal_reminders"
    )
    milestone = models.PositiveSmallIntegerField()  # days before expiry: 60, 30, 15, 7, 1, 0
    outcome = models.CharField(max_length=8)  # SENT / SKIPPED
    detail = models.CharField(max_length=200, blank=True, default="")
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "insurance_renewal_reminder"
        ordering = ["term_id", "-milestone"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=["term", "milestone"], name="ins_rrem_term_mile_uniq"),
        ]

    def __str__(self):
        return f"Reminder {self.milestone}d term {self.term_id}"


# ---------------------------------------------------------------------------
# CRM business -> Insurance work, and the verified identity relationship (Dec 2026,
# apps.insurance.work). Nothing here links by name or mobile.
# ---------------------------------------------------------------------------


class InsuranceWorkKind(models.TextChoices):
    NEW_BUSINESS = "NEW_BUSINESS", "New CRM insurance business"
    LEGACY_REVIEW = "LEGACY_REVIEW", "Review of an earlier link"


class InsuranceWorkStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    ASSIGNED = "ASSIGNED", "Assigned"
    PROCESSING = "PROCESSING", "Processing"
    VERIFIED = "VERIFIED", "Verified"
    RETURNED = "RETURNED", "Returned"
    CORRECTION_REQUIRED = "CORRECTION_REQUIRED", "Correction required"
    CANCELLED = "CANCELLED", "Cancelled (CRM business reversed)"


class InsuranceWorkAttention(models.TextChoices):
    """Why verification management should look. Never client information."""

    NO_REVIEWER = "NO_REVIEWER", "No eligible reviewer"
    ACCESS_REQUIRED = "ACCESS_REQUIRED", "A reviewer needs access to a record"
    OVERDUE = "OVERDUE", "Waiting too long with its reviewer"


class InsuranceWorkItem(models.Model):
    """One durable piece of Insurance work per CRM insurance transaction, created by the system
    when the transaction is verified (unique per transaction, so retries create nothing). The
    RM stays the submitter and accountable employee. It counts for nothing and blocks nothing.
    The database never deletes a row or changes what it is about (migration 0014)."""

    kind = models.CharField(max_length=16, choices=InsuranceWorkKind.choices)
    business_transaction = models.OneToOneField(
        "crm.BusinessTransaction", on_delete=models.PROTECT, related_name="insurance_work"
    )
    cfs_client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="+")
    rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    # LEGACY_REVIEW only: the earlier, unverified receipt being reviewed.
    source_receipt = models.OneToOneField(
        InsuranceBusinessReceipt,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    status = models.CharField(
        max_length=24, choices=InsuranceWorkStatus.choices, default=InsuranceWorkStatus.PENDING
    )
    assignee = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    assigned_at = models.DateTimeField(null=True, blank=True)
    attention = models.CharField(
        max_length=16, choices=InsuranceWorkAttention.choices, blank=True, default=""
    )
    escalated_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    # When the 5-minute job last looked at this item: it takes the longest-waiting first.
    last_swept_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "insurance_work_item"
        ordering = ["created_at", "id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["assignee", "status"], name="ins_work_assignee_idx"),
            models.Index(fields=["status", "created_at"], name="ins_work_status_idx"),
            models.Index(fields=["status", "last_swept_at"], name="ins_work_sweep_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    status__in=[
                        "PENDING",
                        "ASSIGNED",
                        "PROCESSING",
                        "VERIFIED",
                        "RETURNED",
                        "CORRECTION_REQUIRED",
                        "CANCELLED",
                    ]
                ),
                name="ins_work_status_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=["ASSIGNED", "PROCESSING"]) | Q(assignee__isnull=False),
                name="ins_work_assigned_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=["PENDING", "RETURNED", "CANCELLED"])
                | Q(assignee__isnull=True),
                name="ins_work_unassigned_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="VERIFIED") | Q(completed_at__isnull=False),
                name="ins_work_completed_chk",
            ),
            models.CheckConstraint(
                condition=Q(kind="NEW_BUSINESS", source_receipt__isnull=True)
                | Q(kind="LEGACY_REVIEW", source_receipt__isnull=False),
                name="ins_work_kind_chk",
            ),
        ]

    def __str__(self):
        return f"Insurance work {self.pk}"


class InsuranceLinkMethod(models.TextChoices):
    NEW_RECORD = "NEW_RECORD", "New Insurance record created from the CRM business"
    EXISTING_RECORD = "EXISTING_RECORD", "Existing Insurance record, identity verified"
    LEGACY_CONFIRMED = "LEGACY_CONFIRMED", "Earlier link, identity verified"
    LEGACY_REJECTED = "LEGACY_REJECTED", "Earlier link, rejected"
    PRIOR_VERIFICATION = "PRIOR_VERIFICATION", "Earlier identity verification applied"


class InsuranceLinkStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    REVOKED = "REVOKED", "Revoked"


class InsuranceCrmLink(models.Model):
    """THE relationship between a CRM client's business and an Insurance record. Only an ACTIVE
    row is a verified relationship. A row is never deleted; the only change the database allows
    is ACTIVE -> REVOKED. A replacement is a new row after a fresh verification."""

    work_item = models.ForeignKey(InsuranceWorkItem, on_delete=models.PROTECT, related_name="links")
    business_transaction = models.ForeignKey(
        "crm.BusinessTransaction", on_delete=models.PROTECT, related_name="insurance_links"
    )
    cfs_client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="+")
    insurance_client = models.ForeignKey(
        InsuranceClient, on_delete=models.PROTECT, related_name="crm_links"
    )
    receipt = models.OneToOneField(
        InsuranceBusinessReceipt, on_delete=models.PROTECT, related_name="crm_link"
    )
    method = models.CharField(max_length=20, choices=InsuranceLinkMethod.choices)
    # PRIOR_VERIFICATION only: the identity decision this business relies on.
    source_link = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reuses"
    )
    status = models.CharField(max_length=8, choices=InsuranceLinkStatus.choices)
    same_person_confirmed = models.BooleanField(default=False)
    evidence_ref = models.CharField(max_length=300, blank=True, default="")
    note = models.TextField(blank=True, default="")
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoke_reason = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "insurance_crm_link"
        ordering = ["created_at", "id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["business_transaction"],
                condition=Q(status="ACTIVE"),
                name="ins_crmlink_one_active_txn",
            ),
            models.UniqueConstraint(
                fields=["work_item"],
                condition=Q(status="ACTIVE"),
                name="ins_crmlink_one_active_work",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status="ACTIVE",
                        verified_by__isnull=False,
                        verified_at__isnull=False,
                        revoked_by__isnull=True,
                        revoked_at__isnull=True,
                        revoke_reason="",
                    )
                    | (
                        Q(status="REVOKED", revoked_by__isnull=False, revoked_at__isnull=False)
                        & ~Q(revoke_reason="")
                    )
                ),
                name="ins_crmlink_state_chk",
            ),
            models.CheckConstraint(
                condition=Q(method__in=["NEW_RECORD", "LEGACY_REJECTED", "PRIOR_VERIFICATION"])
                | (Q(same_person_confirmed=True) & ~Q(evidence_ref="")),
                name="ins_crmlink_identity_chk",
            ),
            models.CheckConstraint(
                condition=Q(method="PRIOR_VERIFICATION", source_link__isnull=False)
                | (~Q(method="PRIOR_VERIFICATION") & Q(source_link__isnull=True)),
                name="ins_crmlink_source_chk",
            ),
            models.CheckConstraint(
                condition=~Q(method="LEGACY_REJECTED")
                | Q(status="REVOKED", verified_by__isnull=True),
                name="ins_crmlink_rejected_chk",
            ),
        ]

    def __str__(self):
        return f"CRM link {self.pk}"


class InsuranceWorkEvent(models.Model):
    """Append-only history of a work item: creation, assignment, escalation, return,
    decisions, revocation. Reviewer-only. Never updated or deleted (database trigger)."""

    work_item = models.ForeignKey(
        InsuranceWorkItem, on_delete=models.PROTECT, related_name="events"
    )
    event_type = models.CharField(max_length=32)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    changes = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "insurance_work_event"
        ordering = ["id"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["work_item", "id"], name="ins_work_event_idx"),
        ]

    def __str__(self):
        return f"{self.event_type} #{self.pk}"


# Module-level aliases of nested choice classes, so the OpenAPI enum names can be pinned in
# SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"] (a dotted path cannot reach a nested class).
ContactMode = InsuranceContact.ContactMode
ContactOutcome = InsuranceContact.ContactOutcome
FollowUpStatus = InsuranceFollowUp.Status
PolicyStatus = InsurancePolicy.Status
CallOutcome = InsuranceClientCall.Outcome

# ---------------------------------------------------------------------------
# Recurring premium installments (30 Dec 2026): separate from policy renewals.
# ---------------------------------------------------------------------------


class PremiumInstallment(models.Model):
    """One premium payment due within a policy term. Paid evidence is immutable."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        UNVERIFIED = "UNVERIFIED", "Legacy payment needs verification"
        PAID = "PAID", "Paid"
        VOID = "VOID", "Void"

    term = models.ForeignKey(
        InsurancePolicyTerm,
        on_delete=models.PROTECT,
        related_name="premium_installments",
    )
    sequence = models.PositiveIntegerField()
    due_date = models.DateField()
    amount_due = models.DecimalField(max_digits=14, decimal_places=2)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    paid_on = models.DateField(null=True, blank=True)
    payment_reference = models.CharField(max_length=120, blank=True, default="")
    payment_notes = models.TextField(blank=True, default="")
    paid_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    version = models.PositiveIntegerField(default=1)
    schedule_version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "insurance_premium_installment"
        ordering = ["term_id", "sequence"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["term", "sequence"],
                name="ins_prem_inst_term_seq_uniq",
            ),
            models.CheckConstraint(
                condition=Q(amount_due__gte=0),
                name="ins_prem_inst_amount_nonneg",
            ),
            models.CheckConstraint(
                condition=Q(status__in=["PENDING", "UNVERIFIED", "PAID", "VOID"]),
                name="ins_prem_inst_status_chk",
            ),
            models.CheckConstraint(
                condition=(
                    Q(("status", "PAID"), ("paid_on__isnull", False), ("paid_by__isnull", False))
                    | (~Q(("status", "PAID")) & Q(("paid_on__isnull", True), ("paid_by__isnull", True)))
                ),
                name="ins_prem_inst_paid_evidence_chk",
            ),
        ]
        indexes = [
            models.Index(
                fields=["status", "due_date", "id"],
                name="ins_prem_inst_due_idx",
            ),
            models.Index(
                fields=["term", "status"],
                name="ins_prem_inst_term_status_idx",
            ),
        ]

    def __str__(self):
        return f"Premium instalment {self.sequence} for term {self.term_id}"


class PremiumInstallmentReminder(models.Model):
    """Idempotency ledger for each due-date milestone and schedule version."""

    class Outcome(models.TextChoices):
        SENT = "SENT", "Sent"
        SKIPPED = "SKIPPED", "Skipped"

    installment = models.ForeignKey(
        PremiumInstallment,
        on_delete=models.PROTECT,
        related_name="reminders",
    )
    milestone = models.PositiveSmallIntegerField()
    schedule_version = models.PositiveIntegerField(default=1)
    outcome = models.CharField(max_length=8, choices=Outcome.choices)
    detail = models.CharField(max_length=200, blank=True, default="")
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "insurance_premium_installment_reminder"
        ordering = ["installment_id", "-milestone"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["installment", "milestone", "schedule_version"],
                name="ins_prem_rem_inst_msv_uniq",
            ),
            models.CheckConstraint(
                condition=Q(milestone__in=[30, 15, 7, 1, 0]),
                name="ins_prem_reminder_milestone_chk",
            ),
            models.CheckConstraint(
                condition=Q(outcome__in=["SENT", "SKIPPED"]),
                name="ins_prem_reminder_outcome_chk",
            ),
        ]
        indexes = [
            models.Index(
                fields=["milestone", "created_at"],
                name="ins_prem_reminder_ms_idx",
            ),
        ]

    def __str__(self):
        return f"Premium reminder {self.milestone}d for instalment {self.installment_id}"

