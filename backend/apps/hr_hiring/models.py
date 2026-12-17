"""HR Hiring storage (H10). Every table is additive; nothing here changes an existing table.

One Requirement carries ONE end-to-end SLA clock (original_due_at / due_at). Stages, evidence,
closures, events, overdue reasons and their review log are append-only (database triggers in
migration 0002 as well as the service layer). The H10 matrix is versioned; a requirement stores the
version it was initiated under, so a later edit never reaches it."""

import uuid
from decimal import Decimal
from pathlib import PurePath

from django.conf import settings
from django.db import models
from django.db.models import F, Q, Value
from django.db.models.lookups import Exact

H10_TOTAL = Decimal("0.750")
SLA_WORKING_DAYS = 7


class Stage(models.TextChoices):
    JD = "JD", "Prepare JD"
    INTERVIEW = "INTERVIEW", "Conduct Interview"
    CLOSE = "CLOSE", "Close Position"


STAGE_ORDER = (Stage.JD, Stage.INTERVIEW, Stage.CLOSE)


class RequirementStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "In progress"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"


class HoldStatus(models.TextChoices):
    REQUESTED = "REQUESTED", "Requested"
    APPROVED = "APPROVED", "On hold"
    REJECTED = "REJECTED", "Rejected"
    ENDED = "ENDED", "Hold ended"


class ReviewStatus(models.TextChoices):
    PENDING = "PENDING_REVIEW", "Pending review"
    ACCEPTED = "ACCEPTED", "Accepted"
    REJECTED = "REJECTED", "Rejected"
    CLARIFICATION = "CLARIFICATION_REQUIRED", "Clarification required"


class ReviewLogKind(models.TextChoices):
    SUBMITTED = "SUBMITTED", "Reason submitted"
    EMPLOYEE_RESPONSE = "EMPLOYEE_RESPONSE", "Employee response"
    ACCEPTED = "ACCEPTED", "Accepted by Admin"
    REJECTED = "REJECTED", "Rejected by Admin"
    CLARIFICATION = "CLARIFICATION_REQUESTED", "Clarification requested by Admin"


class MatrixVersion(models.Model):
    """One immutable version of the H10 stage weights. Total is exactly 0.750."""

    version = models.PositiveIntegerField(unique=True)
    jd_weight = models.DecimalField(max_digits=6, decimal_places=3)
    interview_weight = models.DecimalField(max_digits=6, decimal_places=3)
    close_weight = models.DecimalField(max_digits=6, decimal_places=3)
    effective_from = models.DateField()
    note = models.CharField(max_length=300, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hr_hiring_matrix_version"
        default_permissions = ()
        ordering = ["-effective_from", "-version"]
        constraints = [
            models.CheckConstraint(
                condition=Q(jd_weight__gte=0) & Q(interview_weight__gte=0) & Q(close_weight__gte=0),
                name="hrh_matrix_non_negative",
            ),
            models.CheckConstraint(
                condition=Exact(
                    F("jd_weight") + F("interview_weight") + F("close_weight"), Value(H10_TOTAL)
                ),
                name="hrh_matrix_total_075",
            ),
        ]

    def __str__(self):
        return f"H10 matrix v{self.version}"

    @property
    def total(self) -> Decimal:
        return self.jd_weight + self.interview_weight + self.close_weight

    def weight_of(self, stage: str) -> Decimal:
        return {
            Stage.JD: self.jd_weight,
            Stage.INTERVIEW: self.interview_weight,
            Stage.CLOSE: self.close_weight,
        }[stage]


class Requirement(models.Model):
    title = models.CharField(max_length=160)  # job title / designation
    department = models.ForeignKey("org.Department", on_delete=models.PROTECT, related_name="+")
    vacancies = models.PositiveSmallIntegerField()
    jd_details = models.TextField(blank=True, default="")
    hr_owner = models.ForeignKey(
        "org.Employee", on_delete=models.PROTECT, related_name="hiring_requirements"
    )
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    initiated_at = models.DateTimeField()  # server time; never taken from the client
    period_year = (
        models.PositiveSmallIntegerField()
    )  # IST month of initiation: the H10 attribution month
    period_month = models.PositiveSmallIntegerField()
    matrix = models.ForeignKey(MatrixVersion, on_delete=models.PROTECT, related_name="requirements")
    sla_working_days = models.PositiveSmallIntegerField(default=SLA_WORKING_DAYS)
    original_due_at = models.DateTimeField()  # never changes
    due_at = models.DateTimeField()  # original + approved hold extensions
    status = models.CharField(
        max_length=10, choices=RequirementStatus.choices, default=RequirementStatus.ACTIVE
    )
    overdue_at = models.DateTimeField(null=True, blank=True)  # when the system first saw it late
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    cancel_reason = models.CharField(max_length=500, blank=True, default="")
    version = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "hr_hiring_requirement"
        default_permissions = ()
        ordering = ["-initiated_at", "-id"]
        indexes = [
            models.Index(fields=["status", "due_at"], name="hrh_req_open_idx"),
            models.Index(fields=["hr_owner", "status"], name="hrh_req_owner_idx"),
            models.Index(fields=["period_year", "period_month"], name="hrh_req_period_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(vacancies__gte=1), name="hrh_req_vacancies_pos"),
            models.CheckConstraint(
                condition=Q(due_at__gt=F("initiated_at")), name="hrh_req_due_after_start"
            ),
            models.CheckConstraint(
                condition=~Q(status="CANCELLED")
                | (
                    ~Q(cancel_reason="")
                    & Q(cancelled_at__isnull=False)
                    & Q(cancelled_by__isnull=False)
                ),
                name="hrh_req_cancel_complete",
            ),
        ]

    def __str__(self):
        return self.ref

    @property
    def ref(self) -> str:
        return f"HR-REQ-{self.pk:05d}"


class StageRecord(models.Model):
    """A completed stage. One per (requirement, stage): duplicate credit is impossible."""

    requirement = models.ForeignKey(Requirement, on_delete=models.PROTECT, related_name="stages")
    stage = models.CharField(max_length=10, choices=Stage.choices)
    completed_at = models.DateTimeField()
    completed_by = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    note = models.TextField(blank=True, default="")
    credit = models.DecimalField(
        max_digits=6, decimal_places=3
    )  # the stage weight frozen at completion

    class Meta:
        db_table = "hr_hiring_stage"
        default_permissions = ()
        ordering = ["requirement_id", "id"]
        constraints = [
            models.UniqueConstraint(fields=["requirement", "stage"], name="hrh_stage_once"),
            models.CheckConstraint(condition=Q(credit__gte=0), name="hrh_stage_credit_nonneg"),
        ]

    def __str__(self):
        return f"{self.stage} for requirement #{self.requirement_id}"


def evidence_path(instance, filename):
    extension = PurePath(filename or "").suffix.lower()
    return f"hr-hiring-evidence/{uuid.uuid4().hex}{extension}"


class Evidence(models.Model):
    """A private file proving a stage. Append-only; served only through a permission-checked
    view."""

    requirement = models.ForeignKey(Requirement, on_delete=models.PROTECT, related_name="evidence")
    stage = models.CharField(max_length=10, choices=Stage.choices)
    file = models.FileField(upload_to=evidence_path, max_length=200)
    original_filename = models.CharField(max_length=255)
    size_bytes = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    uploaded_by = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hr_hiring_evidence"
        default_permissions = ()
        ordering = ["requirement_id", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["requirement", "stage", "sha256"], name="hrh_evidence_no_dupes"
            ),
        ]

    def __str__(self):
        return self.original_filename or f"Evidence #{self.pk}"


class Closure(models.Model):
    """Positions filled, recorded one batch at a time (append-only). The Close stage is complete
    when the batches add up to the vacancies."""

    requirement = models.ForeignKey(Requirement, on_delete=models.PROTECT, related_name="closures")
    count = models.PositiveSmallIntegerField()
    note = models.TextField(blank=True, default="")
    recorded_by = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    recorded_at = models.DateTimeField()

    class Meta:
        db_table = "hr_hiring_closure"
        default_permissions = ()
        ordering = ["requirement_id", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(count__gte=1), name="hrh_closure_count_pos")
        ]

    def __str__(self):
        return f"Closure for requirement #{self.requirement_id}"


class Hold(models.Model):
    """An SLA hold. HR requests (reason mandatory), Admin approves or rejects, Admin ends it; the
    working time held is added to due_at when it ends. At most one open hold per requirement."""

    requirement = models.ForeignKey(Requirement, on_delete=models.PROTECT, related_name="holds")
    status = models.CharField(
        max_length=10, choices=HoldStatus.choices, default=HoldStatus.REQUESTED
    )
    requested_by = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    requested_by_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    request_reason = models.TextField()
    requested_at = models.DateTimeField()
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_reason = models.TextField(blank=True, default="")
    hold_start = models.DateTimeField(null=True, blank=True)
    hold_end = models.DateTimeField(null=True, blank=True)
    ended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    extended_by_seconds = models.PositiveIntegerField(
        null=True, blank=True
    )  # working seconds added
    due_before = models.DateTimeField(null=True, blank=True)
    due_after = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "hr_hiring_hold"
        default_permissions = ()
        ordering = ["requirement_id", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["requirement"],
                condition=Q(status__in=["REQUESTED", "APPROVED"]),
                name="hrh_one_open_hold",
            ),
        ]

    def __str__(self):
        return f"{self.status} hold for requirement #{self.requirement_id}"


class Event(models.Model):
    """The complete append-only history of a requirement."""

    requirement = models.ForeignKey(Requirement, on_delete=models.PROTECT, related_name="events")
    kind = models.CharField(max_length=40)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    detail = models.JSONField(default=dict, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hr_hiring_event"
        default_permissions = ()
        ordering = ["requirement_id", "id"]

    def __str__(self):
        return f"{self.kind} for requirement #{self.requirement_id}"


class OverdueReason(models.Model):
    """HR's explanation of a missed deadline. One per requirement; append-only. It never clears the
    overdue fact or any score."""

    requirement = models.OneToOneField(Requirement, on_delete=models.PROTECT, related_name="reason")
    reason = models.TextField()
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hr_hiring_overdue_reason"
        default_permissions = ()

    def __str__(self):
        return f"Overdue reason for requirement #{self.requirement_id}"


class OverdueReview(models.Model):
    """Admin's review of the reason. Accountability only: it never touches the clock, the status
    or the score."""

    requirement = models.OneToOneField(Requirement, on_delete=models.PROTECT, related_name="review")
    status = models.CharField(
        max_length=24, choices=ReviewStatus.choices, default=ReviewStatus.PENDING
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    admin_comment = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hr_hiring_overdue_review"
        default_permissions = ()

    def __str__(self):
        return f"Overdue review for requirement #{self.requirement_id}"


class OverdueReviewLog(models.Model):
    review = models.ForeignKey(OverdueReview, on_delete=models.PROTECT, related_name="log")
    kind = models.CharField(max_length=24, choices=ReviewLogKind.choices)
    status_after = models.CharField(max_length=24, choices=ReviewStatus.choices)
    comment = models.TextField(blank=True, default="")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hr_hiring_overdue_review_log"
        default_permissions = ()
        ordering = ["id"]

    def __str__(self):
        return f"{self.kind} for overdue review #{self.review_id}"
