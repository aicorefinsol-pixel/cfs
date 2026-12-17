"""HR Performance submission storage (separate from the RM IAP workflow).

One HrMonth row per (employee, month) is the lock row. Under it, revisions of the month's
submission: at most ONE in flight (DRAFT or SUBMITTED) and at most ONE APPROVED, the baseline. The
two are separate partial unique indexes, so a correction can be drafted, submitted and rejected
beside the baseline without ever disturbing it; approving a correction supersedes the old baseline
in the same transaction. Content is frozen once a revision leaves DRAFT and nothing is ever
deleted: both are enforced by database triggers (migration 0001).
"""

import uuid
from pathlib import PurePath

from django.conf import settings
from django.db import models
from django.db.models import Q


class RevisionState(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    SUBMITTED = "SUBMITTED", "Waiting for Admin"
    APPROVED = "APPROVED", "Approved (baseline)"
    REJECTED = "REJECTED", "Rejected"
    SUPERSEDED = "SUPERSEDED", "Replaced by a later approval"
    WITHDRAWN = "WITHDRAWN", "Withdrawn draft"


IN_FLIGHT = (RevisionState.DRAFT, RevisionState.SUBMITTED)


class EventKind(models.TextChoices):
    CREATED = "CREATED", "Revision opened"
    SUBMITTED = "SUBMITTED", "Submitted"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"
    WITHDRAWN = "WITHDRAWN", "Draft withdrawn"
    SUPERSEDED = "SUPERSEDED", "Replaced as baseline"


class EvidenceKind(models.TextChoices):
    ATTENDANCE_SHEET = "ATTENDANCE_SHEET", "Signed attendance sheet"
    LEAD_LIST = "LEAD_LIST", "Lead list"
    OTHER = "OTHER", "Other supporting file"


class HrMonth(models.Model):
    """The lock row of one employee-month. Every submit / approve / reject / create takes
    SELECT ... FOR UPDATE on it first, so two requests for the same month are serialized."""

    employee = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    next_revision_no = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hr_performance_month"
        default_permissions = ()
        ordering = ["-year", "-month", "employee_id"]
        constraints = [
            models.UniqueConstraint(fields=["employee", "year", "month"], name="hrp_month_uniq"),
            models.CheckConstraint(
                condition=Q(month__gte=1) & Q(month__lte=12), name="hrp_month_range"
            ),
        ]

    def __str__(self):
        return f"{self.employee_id} {self.year}-{self.month:02d}"


class Revision(models.Model):
    month = models.ForeignKey(HrMonth, on_delete=models.PROTECT, related_name="revisions")
    revision_no = models.PositiveIntegerField()
    state = models.CharField(
        max_length=12, choices=RevisionState.choices, default=RevisionState.DRAFT
    )
    # The approved baseline this revision was copied from (a correction); null for the first.
    corrects = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    notes = models.TextField(blank=True, default="")
    version = models.PositiveIntegerField(default=1)  # optimistic-concurrency token
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "hr_performance_revision"
        default_permissions = ()
        ordering = ["month_id", "revision_no"]
        constraints = [
            models.UniqueConstraint(fields=["month", "revision_no"], name="hrp_revision_no_uniq"),
            # At most one DRAFT-or-SUBMITTED revision per month ...
            models.UniqueConstraint(
                fields=["month"],
                condition=Q(state__in=["DRAFT", "SUBMITTED"]),
                name="hrp_one_in_flight",
            ),
            # ... and, separately, at most one APPROVED revision (the baseline).
            models.UniqueConstraint(
                fields=["month"], condition=Q(state="APPROVED"), name="hrp_one_baseline"
            ),
        ]

    def __str__(self):
        return f"{self.month} r{self.revision_no} {self.state}"


class IapEntry(models.Model):
    """One IAP the HR employee led. Editable only while its revision is a DRAFT."""

    revision = models.ForeignKey(Revision, on_delete=models.PROTECT, related_name="entries")
    held_on = models.DateField()
    title = models.CharField(max_length=200)  # organisation / venue, as HR names the IAP
    attendees = models.PositiveIntegerField()
    qualified_leads = models.PositiveIntegerField(default=0)
    appointments = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True, default="")
    removed = models.BooleanField(default=False)  # soft removal inside a draft; never deleted
    removed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "hr_performance_iap_entry"
        default_permissions = ()
        ordering = ["revision_id", "held_on", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(appointments__lte=models.F("qualified_leads")),
                name="hrp_entry_appointments_le_leads",
            ),
        ]

    def __str__(self):
        return f"{self.held_on} {self.title}"


def evidence_path(instance, filename):
    """A server-generated private path. The user's filename (and any path in it) is never used;
    only the already-validated extension is kept."""
    extension = PurePath(filename or "").suffix.lower()
    return f"hr-performance-evidence/{uuid.uuid4().hex}{extension}"


class Evidence(models.Model):
    """A private supporting file. Served only through a permission-checked API view."""

    revision = models.ForeignKey(Revision, on_delete=models.PROTECT, related_name="evidence")
    entry = models.ForeignKey(
        IapEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="evidence"
    )
    kind = models.CharField(max_length=20, choices=EvidenceKind.choices, default=EvidenceKind.OTHER)
    file = models.FileField(upload_to=evidence_path, max_length=200)
    original_filename = models.CharField(max_length=255)
    size_bytes = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    removed = models.BooleanField(default=False)  # soft removal inside a draft; the file is kept
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "hr_performance_evidence"
        default_permissions = ()
        ordering = ["revision_id", "uploaded_at", "id"]

    def __str__(self):
        return self.original_filename


class Event(models.Model):
    """The complete, append-only decision and history log of a revision."""

    revision = models.ForeignKey(Revision, on_delete=models.PROTECT, related_name="events")
    kind = models.CharField(max_length=12, choices=EventKind.choices)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reason = models.TextField(blank=True, default="")
    detail = models.JSONField(default=dict, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hr_performance_event"
        default_permissions = ()
        ordering = ["revision_id", "id"]

    def __str__(self):
        return f"{self.revision_id} {self.kind}"
