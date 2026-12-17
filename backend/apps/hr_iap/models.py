"""HR IAP event workflow storage. Every table is additive; nothing here changes an existing table.

Append-only tables (call log, follow-up changes, transitions, schedule history, config history,
evidence replacements) are protected by a database trigger (migration 0001) as well as by the
service layer."""

import uuid
from pathlib import PurePath

from django.conf import settings
from django.db import models
from django.db.models import Q


class Outcome(models.TextChoices):
    INTERESTED = "INTERESTED", "Interested"
    NOT_INTERESTED = "NOT_INTERESTED", "Not Interested"
    NO_ANSWER = "NO_ANSWER", "No Answer"
    BUSY_CALL_BACK = "BUSY_CALL_BACK", "Busy - Call Back"
    WRONG_NUMBER = "WRONG_NUMBER", "Wrong Number"


# Outcomes that need a next follow-up date (the prospect stays open).
FOLLOW_UP_OUTCOMES = (Outcome.NO_ANSWER, Outcome.BUSY_CALL_BACK)


class ProspectStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    INTERESTED = "INTERESTED", "Interested - moved to IAP Recorder"
    NOT_INTERESTED = "NOT_INTERESTED", "Not interested"
    CLOSED = "CLOSED", "Closed (wrong number)"


class HrIapSettings(models.Model):
    """One row (pk=1): Admin-configured Digital Marketing coordinator who receives the pamphlet
    task. No random fallback exists anywhere."""

    dm_coordinator = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Effective-period strategy: H05-H07 for months starting on/after this date are measured from
    # the HR IAP event records; earlier months keep the manual HR submission calculation. NULL =
    # event-based measurement is not rolled out. Never mixed within one month.
    event_based_from = models.DateField(null=True, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    updated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "hr_iap_settings"
        default_permissions = ()

    def __str__(self):
        return f"HR IAP settings #{self.pk}"


class PreIapProspect(models.Model):
    """An organisation prospect (not a CRM customer Lead)."""

    org_name = models.CharField(max_length=200)
    org_type = models.CharField(max_length=80, blank=True, default="")
    address = models.TextField(blank=True, default="")
    location = models.CharField(max_length=120, blank=True, default="")
    city = models.CharField(max_length=100, blank=True, default="")
    contact_person = models.CharField(max_length=150)
    designation = models.CharField(max_length=100, blank=True, default="")
    mobile = models.CharField(max_length=32)
    email = models.EmailField(blank=True, default="")
    staff_strength = models.PositiveIntegerField(null=True, blank=True)
    initial_remarks = models.TextField(blank=True, default="")
    status = models.CharField(
        max_length=16, choices=ProspectStatus.choices, default=ProspectStatus.OPEN
    )
    not_interested_reason = models.TextField(blank=True, default="")
    next_followup_at = models.DateTimeField(null=True, blank=True, db_index=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    owner = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "hr_iap_prospect"
        default_permissions = ()
        ordering = ["next_followup_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=~Q(status="NOT_INTERESTED") | ~Q(not_interested_reason=""),
                name="hr_iap_prospect_ni_reason",
            ),
            models.CheckConstraint(
                condition=Q(status="OPEN") | Q(next_followup_at__isnull=True),
                name="hr_iap_prospect_closed_no_followup",
            ),
        ]

    def __str__(self):
        return f"{self.org_name} ({self.city})"


class PreIapCall(models.Model):
    """Append-only call log row."""

    prospect = models.ForeignKey(PreIapProspect, on_delete=models.PROTECT, related_name="calls")
    called_at = models.DateTimeField()
    outcome = models.CharField(max_length=16, choices=Outcome.choices)
    notes = models.TextField(blank=True, default="")
    next_followup_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hr_iap_call"
        default_permissions = ()
        ordering = ["-called_at", "-id"]

    def __str__(self):
        return f"{self.outcome} call for prospect #{self.prospect_id}"


class PreIapFollowupChange(models.Model):
    """Append-only: every move of the next follow-up (rescheduling)."""

    prospect = models.ForeignKey(
        PreIapProspect, on_delete=models.PROTECT, related_name="followup_changes"
    )
    old_at = models.DateTimeField(null=True, blank=True)
    new_at = models.DateTimeField(null=True, blank=True)
    reason = models.TextField()
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hr_iap_followup_change"
        default_permissions = ()
        ordering = ["-id"]

    def __str__(self):
        return f"Follow-up change for prospect #{self.prospect_id}"


class EventStatus(models.TextChoices):
    DATE_PENDING = "DATE_PENDING", "Interested - date not confirmed"
    DATE_CONFIRMED = "DATE_CONFIRMED", "Date confirmed"
    HELD = "HELD", "Event held"
    HANDED_OVER = "HANDED_OVER", "Attendance and lead list submitted to DM"
    ROTATION_PENDING = "ROTATION_PENDING", "Leads imported - rotation pending"
    ASSIGNED = "ASSIGNED", "Leads assigned to RMs"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"


class EventMode(models.TextChoices):
    IN_PERSON = "IN_PERSON", "In person"
    ONLINE = "ONLINE", "Online"
    HYBRID = "HYBRID", "Hybrid"


class HrIapEvent(models.Model):
    prospect = models.OneToOneField(PreIapProspect, on_delete=models.PROTECT, related_name="event")
    org_name = models.CharField(max_length=200)
    org_details = models.TextField(blank=True, default="")
    contact_person = models.CharField(max_length=150, blank=True, default="")
    contact_mobile = models.CharField(max_length=32, blank=True, default="")
    contact_email = models.EmailField(blank=True, default="")
    title = models.CharField(max_length=200, blank=True, default="")
    expected_attendees = models.PositiveIntegerField(null=True, blank=True)
    event_date = models.DateField(null=True, blank=True)
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    venue = models.CharField(max_length=250, blank=True, default="")
    mode = models.CharField(max_length=10, choices=EventMode.choices, default=EventMode.IN_PERSON)
    notes = models.TextField(blank=True, default="")
    hr_owner = models.ForeignKey(
        "org.Employee", on_delete=models.PROTECT, related_name="hr_iap_events"
    )
    status = models.CharField(
        max_length=16, choices=EventStatus.choices, default=EventStatus.DATE_PENDING
    )

    # Minimum attendees: a SNAPSHOT taken when the date is confirmed (never recomputed).
    min_attendees_snapshot = models.PositiveIntegerField(null=True, blank=True)
    min_attendees_source = models.CharField(max_length=10, blank=True, default="")  # KRA | DEFAULT
    min_attendees_plan_version = models.ForeignKey(
        "performance.KPIWeightVersion",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    min_snapshot_at = models.DateTimeField(null=True, blank=True)

    # Session record.
    actual_date = models.DateField(null=True, blank=True)
    actual_start = models.TimeField(null=True, blank=True)
    actual_end = models.TimeField(null=True, blank=True)
    actual_attendees = models.PositiveIntegerField(null=True, blank=True)
    session_notes = models.TextField(blank=True, default="")
    session_recorded_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.TextField(blank=True, default="")

    # Handover (server timestamps only).
    handed_over_at = models.DateTimeField(null=True, blank=True)
    handed_over_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # H05 snapshot written at handover (audit); the metric recomputes from the same facts.
    h05_credit = models.DecimalField(max_digits=3, decimal_places=2, null=True, blank=True)
    h05_eligible = models.BooleanField(null=True, blank=True)
    h05_deadline_at = models.DateTimeField(null=True, blank=True)
    month_order = models.PositiveSmallIntegerField(null=True, blank=True)
    revenue_share_reference = models.BooleanField(default=False)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "hr_iap_event"
        default_permissions = ()
        ordering = ["-id"]

    def __str__(self):
        return f"{self.title} — {self.org_name}"


class EventTransition(models.Model):
    """Append-only history of status changes, reschedules and cancellations."""

    event = models.ForeignKey(HrIapEvent, on_delete=models.PROTECT, related_name="transitions")
    action = models.CharField(max_length=24)
    from_status = models.CharField(max_length=16, blank=True, default="")
    to_status = models.CharField(max_length=16, blank=True, default="")
    reason = models.TextField(blank=True, default="")
    detail = models.JSONField(default=dict, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hr_iap_event_transition"
        default_permissions = ()
        ordering = ["id"]

    def __str__(self):
        return f"{self.action} for event #{self.event_id}"


class ScheduleEntry(models.Model):
    """The DME schedule entry of a confirmed HR event (one per event)."""

    event = models.OneToOneField(
        HrIapEvent, on_delete=models.PROTECT, related_name="schedule_entry"
    )
    event_date = models.DateField()
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    is_cancelled = models.BooleanField(default=False)
    task = models.OneToOneField(
        "tasks.Task",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="hr_iap_schedule",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "hr_iap_schedule_entry"
        default_permissions = ()

    def __str__(self):
        return f"Schedule for event #{self.event_id} on {self.event_date:%Y-%m-%d}"


class ScheduleChange(models.Model):
    """Append-only: old/new date for every reschedule or cancellation."""

    entry = models.ForeignKey(ScheduleEntry, on_delete=models.PROTECT, related_name="changes")
    old_date = models.DateField(null=True, blank=True)
    new_date = models.DateField(null=True, blank=True)
    reason = models.TextField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hr_iap_schedule_change"
        default_permissions = ()
        ordering = ["id"]

    def __str__(self):
        return f"Schedule change for entry #{self.entry_id}"


class EvidenceKind(models.TextChoices):
    ATTENDANCE_SHEET = "ATTENDANCE_SHEET", "Signed attendance sheet"
    LEAD_LIST = "LEAD_LIST", "Structured lead list"


def evidence_path(instance, filename):
    extension = PurePath(filename or "").suffix.lower()
    return f"hr-iap-evidence/{uuid.uuid4().hex}{extension}"


class IapEvidence(models.Model):
    """Private file. One current row per (event, kind); a replacement before handover keeps the
    previous file's facts in the transition history."""

    event = models.ForeignKey(HrIapEvent, on_delete=models.PROTECT, related_name="evidence")
    kind = models.CharField(max_length=20, choices=EvidenceKind.choices)
    file = models.FileField(upload_to=evidence_path, max_length=200)
    original_filename = models.CharField(max_length=255)
    size_bytes = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)  # filing timestamp (server)

    class Meta:
        db_table = "hr_iap_evidence"
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=["event", "kind"], name="hr_iap_evidence_one_per_kind")
        ]

    def __str__(self):
        return f"{self.kind} evidence for event #{self.event_id}"


class Participant(models.Model):
    """Participant register row from the structured lead list (attendance is not consent)."""

    event = models.ForeignKey(HrIapEvent, on_delete=models.PROTECT, related_name="participants")
    row_no = models.PositiveIntegerField()
    name = models.CharField(max_length=150, blank=True, default="")
    phone_raw = models.CharField(max_length=32, blank=True, default="")
    phone_normalized = models.CharField(max_length=15, blank=True, default="")
    email = models.CharField(max_length=254, blank=True, default="")
    designation = models.CharField(max_length=100, blank=True, default="")
    attended = models.BooleanField(default=True)
    icp_fit = models.BooleanField(null=True)
    consent = models.BooleanField(null=True)
    row_error = models.CharField(max_length=300, blank=True, default="")
    lead = models.ForeignKey(
        "leads.Lead", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    lead_was_created = models.BooleanField(null=True)
    linked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "hr_iap_participant"
        default_permissions = ()
        ordering = ["event_id", "row_no"]
        constraints = [
            models.UniqueConstraint(fields=["event", "row_no"], name="hr_iap_participant_row_uniq")
        ]

    def __str__(self):
        return f"{self.name or 'Participant'} — event #{self.event_id}"

    @property
    def qualified(self) -> bool:
        return not self.row_error and self.icp_fit is True and self.consent is True


class RotationCursor(models.Model):
    """One row (pk=1): the last RM employee that received a lead, so the next rotation continues
    after them (fair across events). Locked with SELECT ... FOR UPDATE during commit."""

    last_rm = models.ForeignKey(
        "org.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    updated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "hr_iap_rotation_cursor"
        default_permissions = ()

    def __str__(self):
        return f"Rotation cursor #{self.pk}"


class RotationBatch(models.Model):
    event = models.OneToOneField(HrIapEvent, on_delete=models.PROTECT, related_name="rotation")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    rm_ids = models.JSONField(default=list)
    mapping = models.JSONField(default=list)  # [{participant_id, rm_id, sequence}]
    committed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hr_iap_rotation_batch"
        default_permissions = ()

    def __str__(self):
        return f"Rotation batch for event #{self.event_id}"


class RotationAssignment(models.Model):
    batch = models.ForeignKey(RotationBatch, on_delete=models.PROTECT, related_name="assignments")
    participant = models.OneToOneField(
        Participant, on_delete=models.PROTECT, related_name="assignment"
    )
    rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    lead = models.ForeignKey("leads.Lead", on_delete=models.PROTECT, related_name="+")
    sequence = models.PositiveIntegerField()
    created_new_lead = models.BooleanField()

    class Meta:
        db_table = "hr_iap_rotation_assignment"
        default_permissions = ()
        ordering = ["batch_id", "sequence"]

    def __str__(self):
        return f"Participant #{self.participant_id} assigned to RM #{self.rm_id}"
