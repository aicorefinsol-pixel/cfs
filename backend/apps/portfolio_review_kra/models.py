"""Quarterly Portfolio Review Completion (Package 4). Three append-only tables, enforced by database
triggers (migration 0001); nothing here touches a performance (KRA) table.

  QuarterAssignmentSnapshot        one per (quarter, RM): who is in the RM's denominator and how it
  was
                                   proven; written once, never changed (the digest and count are
                                   verified by the database at commit);
  QuarterAssignmentSnapshotClient  the clients of a snapshot, each with its historical evidence; a
                                   client appears in at most ONE snapshot per quarter;
  QuarterCompletionResult          the stored result of a CLOSED quarter; a correction is a new,
                                   superseding row with a reason."""

from django.conf import settings
from django.db import models
from django.db.models import Q


class SnapshotSource(models.TextChoices):
    SCHEDULED = "SCHEDULED", "Taken by the scheduled job at the start of the quarter"
    RECONSTRUCTED = "RECONSTRUCTED", "Reconstructed later from the recorded history"


class AssignmentDataStatus(models.TextChoices):
    COMPLETE = "COMPLETE", "Complete"
    UNRESOLVED = "UNRESOLVED", "Historical assignment evidence is incomplete"


class ActiveBasis(models.TextChoices):
    LAST_EVENT_BEFORE = "LAST_EVENT_BEFORE", "Latest (de)activation event before the quarter start"
    FIRST_EVENT_AFTER = "FIRST_EVENT_AFTER", "First (de)activation event after the quarter start"
    NEVER_DEACTIVATED = "NEVER_DEACTIVATED", "No (de)activation event ever; active today"


class ResultBasis(models.TextChoices):
    CLOSE = "CLOSE", "Stored when the quarter closed"
    CORRECTION = "CORRECTION", "A correction that supersedes an earlier result"


class QuarterAssignmentSnapshot(models.Model):
    quarter_start = models.DateField()
    rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    source = models.CharField(max_length=14, choices=SnapshotSource.choices)
    assignment_data_status = models.CharField(
        max_length=10, choices=AssignmentDataStatus.choices, default=AssignmentDataStatus.COMPLETE
    )
    # Official from Q1 2027 on; Q4 2026 is informational and never an official KRA figure.
    is_official = models.BooleanField()
    taken_at = models.DateTimeField()
    client_count = models.PositiveIntegerField()
    digest = models.CharField(
        max_length=64
    )  # sha256 of the sorted client ids, checked by the database
    # [{"client_id": .., "reason": ..}]: clients whose quarter-start RM or activity could NOT be
    # proven. They are never part of any denominator.
    unresolved = models.JSONField(default=list)
    evidence = models.JSONField(default=dict)
    txid = models.BigIntegerField(default=0, editable=False)  # written by the database

    class Meta:
        db_table = "prkra_snapshot"
        ordering = ["-quarter_start", "rm_id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["quarter_start", "rm"], name="prkra_snapshot_one_per_rm"
            ),
            models.CheckConstraint(
                condition=Q(source__in=["SCHEDULED", "RECONSTRUCTED"]),
                name="prkra_snapshot_source_chk",
            ),
            models.CheckConstraint(
                condition=Q(assignment_data_status__in=["COMPLETE", "UNRESOLVED"]),
                name="prkra_snapshot_status_chk",
            ),
        ]

    def __str__(self):
        return f"snapshot {self.quarter_start} rm {self.rm_id}"


class QuarterAssignmentSnapshotClient(models.Model):
    snapshot = models.ForeignKey(
        QuarterAssignmentSnapshot, on_delete=models.PROTECT, related_name="clients"
    )
    quarter_start = models.DateField()  # copy of the snapshot's; makes "one RM per client" a key
    client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="+")
    assignment = models.ForeignKey(
        "clients.ClientAssignment", on_delete=models.PROTECT, related_name="+"
    )
    active_basis = models.CharField(max_length=20, choices=ActiveBasis.choices)
    active_event_id = models.BigIntegerField(null=True, blank=True)

    class Meta:
        db_table = "prkra_snapshot_client"
        ordering = ["snapshot_id", "client_id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["quarter_start", "client"], name="prkra_client_one_rm_per_quarter"
            ),
        ]

    def __str__(self):
        return f"snapshot {self.snapshot_id} client {self.client_id}"


class QuarterCompletionResult(models.Model):
    snapshot = models.ForeignKey(
        QuarterAssignmentSnapshot, on_delete=models.PROTECT, related_name="results"
    )
    quarter_start = models.DateField()
    rm = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    sequence = models.PositiveIntegerField(default=1)
    basis = models.CharField(max_length=10, choices=ResultBasis.choices)
    supersedes = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="superseded_by"
    )
    reason = models.TextField(blank=True, default="")
    numerator = models.PositiveIntegerField()
    denominator = models.PositiveIntegerField()
    percentage = models.DecimalField(
        max_digits=7, decimal_places=4, null=True, blank=True
    )  # display
    na_reason = models.CharField(max_length=40, blank=True, default="")
    counted_client_ids = models.JSONField(default=list)
    evidence = models.JSONField(default=dict)
    is_official = models.BooleanField()
    assignment_data_status = models.CharField(max_length=10, choices=AssignmentDataStatus.choices)
    computed_at = models.DateTimeField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        db_table = "prkra_result"
        ordering = ["-quarter_start", "rm_id", "-sequence"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["snapshot", "sequence"], name="prkra_result_sequence_uniq"
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        denominator=0,
                        na_reason="NO_ELIGIBLE_CLIENTS",
                        percentage__isnull=True,
                        numerator=0,
                    )
                    | Q(
                        denominator__gt=0,
                        na_reason="",
                        percentage__isnull=False,
                        numerator__lte=models.F("denominator"),
                    )
                ),
                name="prkra_result_shape_chk",
            ),
            models.CheckConstraint(
                condition=(
                    Q(sequence=1, basis="CLOSE", supersedes__isnull=True, reason="")
                    | Q(sequence__gt=1, basis="CORRECTION", supersedes__isnull=False)
                    & ~Q(reason="")
                ),
                name="prkra_result_correction_chk",
            ),
        ]

    def __str__(self):
        return f"result {self.quarter_start} rm {self.rm_id} #{self.sequence}"


class EvidenceResolutionKind(models.TextChoices):
    NOT_ELIGIBLE = (
        "NOT_ELIGIBLE_AT_QUARTER_START",
        "Verified: not an eligible client of any RM at the quarter start",
    )


class QuarterEvidenceResolution(models.Model):
    """An Admin's append-only finding about ONE unresolved client of a quarter (migration 0003):
    after
    checking the records outside this system the client is confirmed NOT eligible at the quarter
    start,
    so it is correctly in nobody's denominator. When every unresolved client of a quarter has such a
    finding the quarter's evidence is complete (the frozen snapshots never change; a correction
    result
    then carries the official status). A client that WAS eligible cannot be added to a frozen
    denominator: that quarter stays unofficial. There is no API; Admin-only service in
    `completion`."""

    quarter_start = models.DateField()
    client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="+")
    resolution = models.CharField(max_length=30, choices=EvidenceResolutionKind.choices)
    reason = models.TextField()
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    resolved_at = models.DateTimeField()

    class Meta:
        db_table = "prkra_resolution"
        ordering = ["-quarter_start", "client_id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["quarter_start", "client"], name="prkra_resolution_one_per_client"
            ),
            models.CheckConstraint(
                condition=Q(resolution="NOT_ELIGIBLE_AT_QUARTER_START") & ~Q(reason=""),
                name="prkra_resolution_shape_chk",
            ),
        ]

    def __str__(self):
        return f"resolution {self.quarter_start} client {self.client_id}"
