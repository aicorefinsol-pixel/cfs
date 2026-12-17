"""Leave Management, Phase 1: policy foundation (no requests, balances or ledger yet).

- LeaveType: stable codes CL / SL / EL / LWP. LWP never generates a paid balance (CHECK).
- LeavePolicyVersion: one versioned, effective-dated policy per leave type (DRAFT -> ACTIVE ->
  RETIRED). Every business value is NULLABLE / blank: a DRAFT may be incomplete and nothing is
  defaulted; activation (services) refuses missing values. An ACTIVE version never changes except
  to be end-dated once or retired (database trigger, leave 0002).
- LeaveYearConfig: the versioned company-level leave year (start/end month and day).
- CalendarSnapshot / WorkingDaySnapshot: immutable records of the exact calendar facts and
  counted working dates, for later KRA use. Corrections add a NEW snapshot that supersedes the old
  one with a reason and evidence; nothing is rewritten (append-only trigger).
- Phase 3: LeaveLedgerEntry (the append-only balance ledger; there is no balance column).
- Phase 2: LeaveEntitlement (an employee's entitlement: HR enters, a different Admin verifies; no
  balance ledger, request or accrual job exists yet).
"""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import F, Q, Value
from django.db.models.functions import Mod
from django.db.models.lookups import Exact

# --- reference data ---


class LeaveTypeCode:
    CL = "CL"
    SL = "SL"
    EL = "EL"
    LWP = "LWP"
    INITIAL = (CL, SL, EL, LWP)


class LeaveType(models.Model):
    code = models.CharField(max_length=10, unique=True)
    name = models.CharField(max_length=80)
    generates_balance = models.BooleanField(
        default=True, help_text="False for leave without pay: it never creates a paid balance."
    )
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        db_table = "leave_type"
        ordering = ["sort_order", "code"]
        default_permissions = ()
        constraints = [
            models.CheckConstraint(condition=~Q(name=""), name="leave_type_name_chk"),
            # LWP never generates paid leave balance (approved).
            models.CheckConstraint(
                condition=~Q(code="LWP") | Q(generates_balance=False),
                name="leave_type_lwp_no_balance_chk",
            ),
        ]

    def __str__(self):
        return self.code


class LifecycleStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    ACTIVE = "ACTIVE", "Active"
    RETIRED = "RETIRED", "Retired"


class Consumption(models.TextChoices):
    CHARGED = "CHARGED", "Counts against the leave balance"
    NOT_CHARGED = "NOT_CHARGED", "Does not count against the leave balance"


class EntitlementMethod(models.TextChoices):
    ANNUAL_UPFRONT = "ANNUAL_UPFRONT", "Annual upfront credit"
    MONTHLY_ACCRUAL = "MONTHLY_ACCRUAL", "Monthly accrual"
    MANUAL_VERIFIED = "MANUAL_VERIFIED", "HR-entered, independently Admin-verified"


class LapseRule(models.TextChoices):
    LAPSE_UNUSED_AT_YEAR_END = "LAPSE_UNUSED_AT_YEAR_END", "Unused balance lapses at year end"
    LAPSE_CARRIED_AFTER_EXPIRY = "LAPSE_CARRIED_AFTER_EXPIRY", "Carried balance lapses after expiry"
    NO_LAPSE = "NO_LAPSE", "Balance does not lapse"


# --- versioned leave policy ---


class LeavePolicyVersion(models.Model):
    """One version of the policy of one leave type. Nothing is defaulted: a blank / NULL value is
    'not configured' and blocks activation."""

    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="policies")
    version = models.PositiveIntegerField()
    status = models.CharField(
        max_length=8, choices=LifecycleStatus.choices, default=LifecycleStatus.DRAFT
    )
    effective_from = models.DateField(null=True, blank=True)
    effective_to = models.DateField(null=True, blank=True)
    note = models.TextField(blank=True, default="")

    # A. what each kind of day costs against the balance (balance consumption only; the KRA
    # working-day calculation is separate)
    weekly_off_consumption = models.CharField(
        max_length=12, choices=Consumption.choices, blank=True, default=""
    )
    public_holiday_consumption = models.CharField(
        max_length=12, choices=Consumption.choices, blank=True, default=""
    )
    non_working_saturday_consumption = models.CharField(
        max_length=12, choices=Consumption.choices, blank=True, default=""
    )
    special_working_day_consumption = models.CharField(
        max_length=12, choices=Consumption.choices, blank=True, default=""
    )
    # B / C. notice (calendar days) and the emergency retrospective window (calendar days)
    notice_days = models.PositiveSmallIntegerField(null=True, blank=True)
    emergency_window_days = models.PositiveSmallIntegerField(null=True, blank=True)
    # D. entitlement
    entitlement_method = models.CharField(
        max_length=16, choices=EntitlementMethod.choices, blank=True, default=""
    )
    annual_credit_days = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    monthly_accrual_days = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True
    )
    # E. carry-forward
    carry_forward_allowed = models.BooleanField(null=True, blank=True)
    carry_forward_limit_days = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True
    )
    carry_forward_expiry_months = models.PositiveSmallIntegerField(null=True, blank=True)
    lapse_rule = models.CharField(max_length=26, choices=LapseRule.choices, blank=True, default="")

    # lifecycle audit
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    # Maker-checker: EVERY user id who prepared or edited this draft (the creator first, then each
    # further editor once). The activator must be none of them (service + database trigger).
    editor_ids = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    activated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    activated_at = models.DateTimeField(null=True, blank=True)
    activation_reason = models.TextField(blank=True, default="")
    params_digest = models.CharField(max_length=64, blank=True, default="")
    ended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    ended_at = models.DateTimeField(null=True, blank=True)
    retired_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    retired_at = models.DateTimeField(null=True, blank=True)
    retirement_reason = models.TextField(blank=True, default="")

    class Meta:
        db_table = "leave_policy_version"
        ordering = ["leave_type_id", "version"]
        default_permissions = ()
        permissions = [
            ("view_leave_configuration", "See leave policies and the leave year"),
            ("configure_leave_policy", "Prepare and edit DRAFT leave policy versions"),
            ("activate_leave_policy", "Activate, end-date and retire leave policy versions"),
            ("configure_leave_year", "Prepare and edit DRAFT leave-year configurations"),
            ("activate_leave_year", "Activate, end-date and retire leave-year configurations"),
            ("correct_working_day_snapshot", "Correct a stored working-day snapshot (audited)"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["leave_type", "version"], name="leave_policy_type_version_uniq"
            ),
            models.CheckConstraint(
                condition=Q(effective_to__isnull=True)
                | (Q(effective_from__isnull=False) & Q(effective_to__gte=F("effective_from"))),
                name="leave_policy_period_valid",
            ),
            models.CheckConstraint(
                condition=~Q(status="DRAFT")
                | (
                    Q(
                        activated_by__isnull=True,
                        activated_at__isnull=True,
                        params_digest="",
                        activation_reason="",
                        ended_by__isnull=True,
                        ended_at__isnull=True,
                        retired_by__isnull=True,
                        retired_at__isnull=True,
                        retirement_reason="",
                    )
                ),
                name="leave_policy_draft_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="ACTIVE")
                | (
                    Q(
                        effective_from__isnull=False,
                        activated_by__isnull=False,
                        activated_at__isnull=False,
                        retired_by__isnull=True,
                        retired_at__isnull=True,
                    )
                    & ~Q(params_digest="")
                    & ~Q(activation_reason="")
                    & ~Q(activated_by=F("created_by"))  # maker-checker (the trigger adds editors)
                    & ~Q(weekly_off_consumption="")
                    & ~Q(public_holiday_consumption="")
                    & ~Q(non_working_saturday_consumption="")
                    & ~Q(special_working_day_consumption="")
                    & Q(
                        notice_days__isnull=False,
                        emergency_window_days__isnull=False,
                        carry_forward_allowed__isnull=False,
                    )
                ),
                name="leave_policy_active_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="RETIRED")
                | (
                    Q(retired_by__isnull=False, retired_at__isnull=False) & ~Q(retirement_reason="")
                ),
                name="leave_policy_retired_chk",
            ),
            models.CheckConstraint(
                condition=Q(ended_at__isnull=True, ended_by__isnull=True)
                | Q(ended_at__isnull=False, ended_by__isnull=False, effective_to__isnull=False),
                name="leave_policy_ended_pair_chk",
            ),
        ]

    def __str__(self):
        return f"{self.leave_type_id} v{self.version} ({self.status})"


# --- versioned leave year ---


class LeaveYearConfig(models.Model):
    """The company's leave year (a recurring start and end day), versioned and effective-dated.
    Never fixed to April-March or January-December; a change never touches any balance."""

    version = models.PositiveIntegerField(unique=True)
    status = models.CharField(
        max_length=8, choices=LifecycleStatus.choices, default=LifecycleStatus.DRAFT
    )
    effective_from = models.DateField(null=True, blank=True)
    effective_to = models.DateField(null=True, blank=True)
    note = models.TextField(blank=True, default="")
    year_start_month = models.PositiveSmallIntegerField(null=True, blank=True)
    year_start_day = models.PositiveSmallIntegerField(null=True, blank=True)
    year_end_month = models.PositiveSmallIntegerField(null=True, blank=True)
    year_end_day = models.PositiveSmallIntegerField(null=True, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    activated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    activated_at = models.DateTimeField(null=True, blank=True)
    activation_reason = models.TextField(blank=True, default="")
    params_digest = models.CharField(max_length=64, blank=True, default="")
    ended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    ended_at = models.DateTimeField(null=True, blank=True)
    retired_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    retired_at = models.DateTimeField(null=True, blank=True)
    retirement_reason = models.TextField(blank=True, default="")

    class Meta:
        db_table = "leave_year_config"
        ordering = ["version"]
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(effective_to__isnull=True)
                | (Q(effective_from__isnull=False) & Q(effective_to__gte=F("effective_from"))),
                name="leave_year_period_valid",
            ),
            models.CheckConstraint(
                condition=(
                    Q(year_start_month__isnull=True)
                    | (Q(year_start_month__gte=1) & Q(year_start_month__lte=12))
                )
                & (
                    Q(year_end_month__isnull=True)
                    | (Q(year_end_month__gte=1) & Q(year_end_month__lte=12))
                )
                & (
                    Q(year_start_day__isnull=True)
                    | (Q(year_start_day__gte=1) & Q(year_start_day__lte=31))
                )
                & (
                    Q(year_end_day__isnull=True)
                    | (Q(year_end_day__gte=1) & Q(year_end_day__lte=31))
                ),
                name="leave_year_month_day_range_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="DRAFT")
                | (
                    Q(
                        activated_by__isnull=True,
                        activated_at__isnull=True,
                        params_digest="",
                        activation_reason="",
                        ended_by__isnull=True,
                        ended_at__isnull=True,
                        retired_by__isnull=True,
                        retired_at__isnull=True,
                        retirement_reason="",
                    )
                ),
                name="leave_year_draft_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="ACTIVE")
                | (
                    Q(
                        effective_from__isnull=False,
                        activated_by__isnull=False,
                        activated_at__isnull=False,
                        retired_by__isnull=True,
                        retired_at__isnull=True,
                    )
                    & ~Q(params_digest="")
                    & ~Q(activation_reason="")
                    & Q(
                        year_start_month__isnull=False,
                        year_start_day__isnull=False,
                        year_end_month__isnull=False,
                        year_end_day__isnull=False,
                    )
                ),
                name="leave_year_active_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="RETIRED")
                | (
                    Q(retired_by__isnull=False, retired_at__isnull=False) & ~Q(retirement_reason="")
                ),
                name="leave_year_retired_chk",
            ),
            models.CheckConstraint(
                condition=Q(ended_at__isnull=True, ended_by__isnull=True)
                | Q(ended_at__isnull=False, ended_by__isnull=False, effective_to__isnull=False),
                name="leave_year_ended_pair_chk",
            ),
        ]

    def __str__(self):
        return f"leave year v{self.version} ({self.status})"


# --- immutable calendar / working-day snapshots ---


class CalendarSnapshot(models.Model):
    """The exact calendar facts used for one period: the weekly pattern, the configured holiday and
    special-working-day rows inside the period and the resulting working dates, with a digest.
    Immutable (append-only trigger). The live calendar stays editable; this is the proof."""

    calendar_code = models.CharField(max_length=20)
    period_start = models.DateField()
    period_end = models.DateField()
    rules = models.JSONField()
    exception_days = models.JSONField()
    working_dates = models.JSONField()
    digest = models.CharField(max_length=64)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "leave_calendar_snapshot"
        ordering = ["-id"]
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(period_end__gte=F("period_start")), name="leave_calsnap_period_valid"
            ),
            models.CheckConstraint(condition=~Q(digest=""), name="leave_calsnap_digest_chk"),
            models.UniqueConstraint(
                fields=["calendar_code", "period_start", "period_end", "digest"],
                name="leave_calsnap_unique_facts",
            ),
        ]

    def __str__(self):
        return f"{self.calendar_code} {self.period_start} - {self.period_end}"


class WorkingDaySnapshot(models.Model):
    """The exact working dates counted for one employee and period (optionally one metric),
    with every excluded date and reason and every approved full / half-day leave adjustment.
    Immutable. A correction is a NEW row that `supersedes` the old one with a reason and an
    evidence reference; the original is kept."""

    employee = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    period_start = models.DateField()
    period_end = models.DateField()
    metric_code = models.CharField(max_length=40, blank=True, default="")
    calendar_snapshot = models.ForeignKey(
        CalendarSnapshot, on_delete=models.PROTECT, related_name="+"
    )
    counted_dates = models.JSONField()
    excluded_dates = models.JSONField()
    leave_adjustments = models.JSONField()
    eligible_working_days = models.DecimalField(max_digits=6, decimal_places=1)
    digest = models.CharField(max_length=64)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    supersedes = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="superseded_by"
    )
    correction_reason = models.TextField(blank=True, default="")
    correction_evidence = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        db_table = "leave_working_day_snapshot"
        ordering = ["-id"]
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(period_end__gte=F("period_start")), name="leave_wdsnap_period_valid"
            ),
            models.CheckConstraint(
                condition=Q(eligible_working_days__gte=0), name="leave_wdsnap_eligible_chk"
            ),
            models.CheckConstraint(condition=~Q(digest=""), name="leave_wdsnap_digest_chk"),
            models.CheckConstraint(
                condition=(
                    Q(supersedes__isnull=True, correction_reason="", correction_evidence="")
                    | (
                        Q(supersedes__isnull=False)
                        & ~Q(correction_reason="")
                        & ~Q(correction_evidence="")
                        & Q(created_by__isnull=False)
                    )
                ),
                name="leave_wdsnap_correction_chk",
            ),
            # exactly one ORIGINAL snapshot per employee, period and metric ...
            models.UniqueConstraint(
                fields=["employee", "period_start", "period_end", "metric_code"],
                condition=Q(supersedes__isnull=True),
                name="leave_wdsnap_one_original",
            ),
            # ... and a snapshot is superseded at most once (a straight line of corrections)
            models.UniqueConstraint(
                fields=["supersedes"],
                condition=Q(supersedes__isnull=False),
                name="leave_wdsnap_superseded_once",
            ),
        ]

    def __str__(self):
        return f"{self.employee_id}: {self.period_start} - {self.period_end}"


# --- Phase 2: employee entitlements (HR enters, a different Admin verifies) ---


class EntitlementKind(models.TextChoices):
    ENTRY = "ENTRY", "Entitlement"
    CORRECTION = "CORRECTION", "Correction"
    REVOCATION = "REVOCATION", "Revocation"


class EntitlementStatus(models.TextChoices):
    DRAFT = "DRAFT", "Awaiting verification"
    VERIFIED = "VERIFIED", "Verified"
    REJECTED = "REJECTED", "Rejected"


class LeaveEntitlement(models.Model):
    """One employee's paid entitlement for one leave type in one leave year.

    HR enters it as a DRAFT; a different authorised Admin verifies or rejects it. Only a VERIFIED
    record gives paid days (an unverified one is worth zero). A verified or rejected record never
    changes (database trigger): a correction or a revocation is a NEW record (`supersedes` the
    verified one) with its own independent verification, and "superseded" is derived from the
    existence of a VERIFIED successor rather than stored. A rejected correction leaves the earlier
    verified record current. The leave policy version in force on the effective date, and its
    digest, are kept with the record; annual and monthly values are the policy's own."""

    employee = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="entitlements")
    leave_year = models.ForeignKey(LeaveYearConfig, on_delete=models.PROTECT, related_name="+")
    year_start = models.DateField()
    year_end = models.DateField()
    effective_from = models.DateField()
    joining_date = models.DateField()
    kind = models.CharField(max_length=12, choices=EntitlementKind.choices)
    supersedes = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="successors"
    )
    policy_version = models.ForeignKey(
        LeavePolicyVersion, on_delete=models.PROTECT, related_name="+"
    )
    policy_digest = models.CharField(max_length=64)
    method = models.CharField(max_length=16, choices=EntitlementMethod.choices)
    days = models.DecimalField(max_digits=6, decimal_places=2)
    reason = models.TextField(blank=True, default="")
    evidence = models.CharField(max_length=300, blank=True, default="")
    facts_digest = models.CharField(max_length=64)
    status = models.CharField(
        max_length=8, choices=EntitlementStatus.choices, default=EntitlementStatus.DRAFT
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    # everyone who prepared or edited the draft (the creator first): none of them may decide it
    editor_ids = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True, default="")

    class Meta:
        db_table = "leave_entitlement"
        ordering = ["-id"]
        default_permissions = ()
        permissions = [
            ("view_employee_entitlement", "See employee leave entitlements"),
            ("enter_employee_entitlement", "Enter and edit DRAFT employee leave entitlements"),
            ("verify_employee_entitlement", "Verify or reject employee leave entitlements"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(year_end__gt=F("year_start")), name="leave_ent_year_valid"
            ),
            models.CheckConstraint(
                condition=Q(effective_from__gte=F("year_start"))
                & Q(effective_from__lte=F("year_end"))
                & Q(effective_from__gte=F("joining_date")),
                name="leave_ent_effective_chk",
            ),
            models.CheckConstraint(
                condition=(
                    Q(kind="ENTRY", supersedes__isnull=True)
                    | Q(kind__in=["CORRECTION", "REVOCATION"], supersedes__isnull=False)
                ),
                name="leave_ent_chain_chk",
            ),
            models.CheckConstraint(
                condition=Q(kind="REVOCATION", days=0) | (~Q(kind="REVOCATION") & Q(days__gt=0)),
                name="leave_ent_days_chk",
            ),
            models.CheckConstraint(
                condition=(
                    Q(kind="ENTRY", method__in=["ANNUAL_UPFRONT", "MONTHLY_ACCRUAL"])
                    | (~Q(reason="") & ~Q(evidence=""))
                ),
                name="leave_ent_evidence_chk",
            ),
            models.CheckConstraint(
                condition=~Q(facts_digest="") & ~Q(policy_digest=""), name="leave_ent_digests_chk"
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="DRAFT", decided_by__isnull=True, decided_at__isnull=True)
                    | Q(status="VERIFIED", decided_by__isnull=False, decided_at__isnull=False)
                    | (
                        Q(status="REJECTED", decided_by__isnull=False, decided_at__isnull=False)
                        & ~Q(decision_note="")
                    )
                ),
                name="leave_ent_decision_chk",
            ),
            # one open (awaiting verification) record per employee, leave type and leave year ...
            models.UniqueConstraint(
                fields=["employee", "leave_type", "year_start"],
                condition=Q(status="DRAFT"),
                name="leave_ent_one_draft",
            ),
            # ... one verified original ...
            models.UniqueConstraint(
                fields=["employee", "leave_type", "year_start"],
                condition=Q(status="VERIFIED", kind="ENTRY"),
                name="leave_ent_one_verified_entry",
            ),
            # ... and a verified record is superseded by at most one verified record
            models.UniqueConstraint(
                fields=["supersedes"],
                condition=Q(status="VERIFIED", supersedes__isnull=False),
                name="leave_ent_successor_once",
            ),
        ]

    def __str__(self):
        return f"{self.employee_id} {self.leave_type_id} {self.year_start} ({self.status})"


# --- Phase 3: the append-only balance ledger ---


class LedgerEntryType(models.TextChoices):
    CREDIT = "CREDIT", "Credit"
    CREDIT_REVERSAL = "CREDIT_REVERSAL", "Credit reversal"
    RESERVE = "RESERVE", "Reservation"
    RELEASE = "RELEASE", "Release of a reservation"
    CONSUME = "CONSUME", "Leave taken"
    CONSUME_REVERSAL = "CONSUME_REVERSAL", "Correction of leave taken"


class LedgerSource(models.TextChoices):
    ENTITLEMENT = "ENTITLEMENT", "Verified entitlement"
    LEAVE_REQUEST = "LEAVE_REQUEST", "Leave request"
    ADMIN_CORRECTION = "ADMIN_CORRECTION", "Admin correction"


class LeaveLedgerEntry(models.Model):
    """One immutable fact about an employee's balance of one leave type in one leave-year bucket.

    Nothing here is ever updated or deleted (database trigger); a mistake is put right by a NEW
    entry that refers to the old one through `reference_entry`. There is NO balance column: the
    balance is the sum of the entries (credited = CREDIT - CREDIT_REVERSAL, reserved = RESERVE -
    RELEASE - CONSUME, consumed = CONSUME - CONSUME_REVERSAL, available = credited - reserved -
    consumed). The database trigger enforces the accounting itself: positive half-day amounts, no
    negative balance, a release or consumption never exceeds its reservation, a consumption
    reversal never exceeds its consumption, a credit is reversed at most once, and leave without
    pay never has a ledger. Expiry and carry-forward entries are Phase 6 and cannot be posted."""

    employee = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="+")
    leave_year = models.ForeignKey(LeaveYearConfig, on_delete=models.PROTECT, related_name="+")
    year_start = models.DateField()
    year_end = models.DateField()
    entry_type = models.CharField(max_length=16, choices=LedgerEntryType.choices)
    days = models.DecimalField(max_digits=6, decimal_places=2)
    effective_date = models.DateField()
    entitlement = models.ForeignKey(
        LeaveEntitlement, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reference_entry = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    source_type = models.CharField(max_length=16, choices=LedgerSource.choices)
    source_id = models.PositiveBigIntegerField()
    idempotency_key = models.CharField(max_length=120)
    policy_version = models.ForeignKey(
        LeavePolicyVersion, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    policy_digest = models.CharField(max_length=64, blank=True, default="")
    reason = models.TextField(blank=True, default="")
    evidence = models.CharField(max_length=300, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    # a consumption correction is made by one Admin and independently verified by another
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    entry_digest = models.CharField(max_length=64)

    class Meta:
        db_table = "leave_ledger_entry"
        ordering = ["id"]
        default_permissions = ()
        permissions = [
            ("view_leave_balance", "See employee leave balances and the ledger"),
            ("correct_consumed_leave", "Make or verify a correction of consumed leave"),
        ]
        indexes = [
            models.Index(
                fields=["employee", "leave_type", "year_start", "id"], name="leave_led_bucket_idx"
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    entry_type__in=[
                        "CREDIT",
                        "CREDIT_REVERSAL",
                        "RESERVE",
                        "RELEASE",
                        "CONSUME",
                        "CONSUME_REVERSAL",
                    ]
                ),
                name="leave_led_type_chk",
            ),
            models.CheckConstraint(
                condition=Q(days__gt=0)
                & Exact(Mod(F("days"), Value(Decimal("0.5"))), Value(Decimal("0"))),
                name="leave_led_days_chk",
            ),
            models.CheckConstraint(
                condition=Q(year_end__gt=F("year_start")), name="leave_led_year_chk"
            ),
            # the actual leave date (or the entitlement's effective date) selects the bucket
            models.CheckConstraint(
                condition=Q(effective_date__gte=F("year_start"))
                & Q(effective_date__lte=F("year_end")),
                name="leave_led_effective_chk",
            ),
            models.CheckConstraint(
                condition=(
                    Q(entry_type__in=["CREDIT", "RESERVE"], reference_entry__isnull=True)
                    | Q(
                        entry_type__in=[
                            "CREDIT_REVERSAL",
                            "RELEASE",
                            "CONSUME",
                            "CONSUME_REVERSAL",
                        ],
                        reference_entry__isnull=False,
                    )
                ),
                name="leave_led_ref_chk",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        entry_type="CREDIT",
                        entitlement__isnull=False,
                        policy_version__isnull=False,
                    )
                    & ~Q(policy_digest="")
                    | (~Q(entry_type="CREDIT") & Q(policy_version__isnull=True, policy_digest=""))
                ),
                name="leave_led_credit_chk",
            ),
            models.CheckConstraint(
                condition=(
                    Q(entry_type__in=["CREDIT", "CREDIT_REVERSAL"], source_type="ENTITLEMENT")
                    | Q(
                        entry_type__in=["RESERVE", "RELEASE", "CONSUME"],
                        source_type="LEAVE_REQUEST",
                    )
                    | Q(entry_type="CONSUME_REVERSAL", source_type="ADMIN_CORRECTION")
                ),
                name="leave_led_source_chk",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        entry_type="CONSUME_REVERSAL",
                        verified_by__isnull=False,
                    )
                    & ~Q(verified_by=F("created_by"))
                    & ~Q(reason="")
                    & ~Q(evidence="")
                    | (~Q(entry_type="CONSUME_REVERSAL") & Q(verified_by__isnull=True))
                ),
                name="leave_led_correction_chk",
            ),
            models.CheckConstraint(
                condition=~Q(idempotency_key="") & ~Q(entry_digest="") & Q(source_id__gt=0),
                name="leave_led_identity_chk",
            ),
            models.UniqueConstraint(fields=["idempotency_key"], name="leave_led_idem_uniq"),
            # a verified entitlement is credited once ...
            models.UniqueConstraint(
                fields=["entitlement"],
                condition=Q(entry_type="CREDIT"),
                name="leave_led_one_credit",
            ),
            # ... and a credit is reversed at most once
            models.UniqueConstraint(
                fields=["reference_entry"],
                condition=Q(entry_type="CREDIT_REVERSAL"),
                name="leave_led_one_reversal",
            ),
        ]

    def __str__(self):
        return f"{self.employee_id} {self.leave_type_id} {self.entry_type} {self.days}"


# --- Phase 4: leave requests (workflow; the Phase 3 ledger stays the only source of balance) ---


class RequestStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    SUBMITTED = "SUBMITTED", "Submitted"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"
    WITHDRAWN = "WITHDRAWN", "Withdrawn"
    PARTIALLY_REVOKED = "PARTIALLY_REVOKED", "Partially revoked"
    REVOKED = "REVOKED", "Revoked"
    COMPLETED = "COMPLETED", "Completed"


class DayStatus(models.TextChoices):
    REQUESTED = "REQUESTED", "Requested"
    RESERVED = "RESERVED", "Approved (balance reserved)"
    TAKEN = "TAKEN", "Taken"
    RELEASED = "RELEASED", "Revoked (balance released)"
    REJECTED = "REJECTED", "Rejected"
    WITHDRAWN = "WITHDRAWN", "Withdrawn"


class DaySlot(models.TextChoices):
    FULL = "FULL", "Full day"
    FIRST_HALF = "FIRST_HALF", "First half"
    SECOND_HALF = "SECOND_HALF", "Second half"


class NoticeClass(models.TextChoices):
    NORMAL = "NORMAL", "Normal notice"
    SHORT_NOTICE = "SHORT_NOTICE", "Short notice"
    RETROSPECTIVE = "RETROSPECTIVE", "Retrospective"


class ApplicantCategory(models.TextChoices):
    REGULAR = "REGULAR", "Regular employee"
    HR = "HR", "HR employee"
    ADMIN = "ADMIN", "Admin"
    BOSS = "BOSS", "Boss"


class LeaveRequest(models.Model):
    """One employee-facing leave application. After submission it is never edited in place: the
    employee withdraws a pending request and submits a new one. The per-date facts live in
    LeaveRequestDay (one row per date and half-day slot), every change in LeaveRequestEvent. No
    balance is reserved at submission; the Phase 3 ledger is posted only on approval."""

    employee = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(
        max_length=20, choices=RequestStatus.choices, default=RequestStatus.SUBMITTED
    )
    version = models.PositiveIntegerField(default=1)
    client_key = models.CharField(max_length=64)
    reason = models.TextField(blank=True, default="")
    evidence = models.CharField(max_length=300, blank=True, default="")
    first_date = models.DateField()
    last_date = models.DateField()
    total_days = models.DecimalField(max_digits=6, decimal_places=2)
    charged_days = models.DecimalField(max_digits=6, decimal_places=2)
    notice_class = models.CharField(max_length=14, choices=NoticeClass.choices)
    applicant_category = models.CharField(max_length=7, choices=ApplicantCategory.choices)
    category_flags = models.JSONField(default=list, blank=True)
    # the policy in force on the SUBMISSION date: the notice and emergency settings it set
    notice_policy_version = models.ForeignKey(
        LeavePolicyVersion, on_delete=models.PROTECT, related_name="+"
    )
    notice_policy_digest = models.CharField(max_length=64)
    notice_settings = models.JSONField(default=dict)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    submitted_at = models.DateTimeField()
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    # the employee SEES a rejection reason; the reviewer note is internal and never shown to them
    decision_reason = models.TextField(blank=True, default="")
    reviewer_note = models.TextField(blank=True, default="")
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "leave_request"
        ordering = ["-id"]
        default_permissions = ()
        permissions = [
            ("submit_leave_request", "Submit one's own leave requests"),
            ("review_leave_request", "Review a regular employee's leave request (HR)"),
            ("review_hr_leave_request", "Review an HR employee's leave request (Boss/Admin)"),
            (
                "review_admin_boss_leave_request",
                "Review an Admin's or a Boss's leave request (independent reviewer)",
            ),
            ("view_leave_requests", "See the leave-request review queues"),
            ("revoke_leave_request", "Revoke approved, untaken leave days"),
        ]
        indexes = [
            models.Index(fields=["employee", "status"], name="leave_req_emp_status_idx"),
            models.Index(fields=["status", "applicant_category"], name="leave_req_queue_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=[c for c, _ in RequestStatus.choices]),
                name="leave_req_status_chk",
            ),
            models.CheckConstraint(
                condition=Q(notice_class__in=[c for c, _ in NoticeClass.choices]),
                name="leave_req_notice_chk",
            ),
            models.CheckConstraint(
                condition=Q(applicant_category__in=[c for c, _ in ApplicantCategory.choices]),
                name="leave_req_category_chk",
            ),
            models.CheckConstraint(
                condition=Q(last_date__gte=F("first_date")), name="leave_req_dates_chk"
            ),
            models.CheckConstraint(
                condition=Q(
                    total_days__gt=0, charged_days__gte=0, charged_days__lte=F("total_days")
                )
                & Exact(Mod(F("total_days"), Value(Decimal("0.5"))), Value(Decimal("0")))
                & Exact(Mod(F("charged_days"), Value(Decimal("0.5"))), Value(Decimal("0"))),
                name="leave_req_days_chk",
            ),
            models.CheckConstraint(condition=Q(version__gte=1), name="leave_req_version_chk"),
            models.CheckConstraint(condition=~Q(client_key=""), name="leave_req_client_key_chk"),
            # a short-notice or retrospective request always states why
            models.CheckConstraint(
                condition=Q(notice_class="NORMAL") | ~Q(reason=""), name="leave_req_reason_chk"
            ),
            # a decision names its decider and time
            models.CheckConstraint(
                condition=(
                    Q(
                        status__in=[
                            "APPROVED",
                            "REJECTED",
                            "PARTIALLY_REVOKED",
                            "REVOKED",
                            "COMPLETED",
                        ],
                        decided_by__isnull=False,
                        decided_at__isnull=False,
                    )
                    | Q(status__in=["DRAFT", "SUBMITTED", "WITHDRAWN"], decided_by__isnull=True)
                ),
                name="leave_req_decision_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="REJECTED") | ~Q(decision_reason=""),
                name="leave_req_rejection_reason_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="WITHDRAWN") | Q(withdrawn_at__isnull=False),
                name="leave_req_withdrawn_chk",
            ),
            models.UniqueConstraint(
                fields=["employee", "client_key"], name="leave_req_client_key_uniq"
            ),
        ]

    def __str__(self):
        return f"leave request {self.pk} ({self.status})"


class LeaveRequestDay(models.Model):
    """One requested date (and half-day slot) with the exact facts used for it: the calendar class,
    the policy of THAT leave date (version, digest, settings), the leave-year bucket and the
    ledger entries posted for it. A day rejected, withdrawn or released frees its date and slot."""

    request = models.ForeignKey(LeaveRequest, on_delete=models.PROTECT, related_name="days")
    employee = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    leave_date = models.DateField()
    slot = models.CharField(max_length=11, choices=DaySlot.choices)
    days = models.DecimalField(max_digits=4, decimal_places=2)
    day_kind = models.CharField(max_length=20)
    charge_days = models.DecimalField(max_digits=4, decimal_places=2)
    year_start = models.DateField()
    year_end = models.DateField()
    policy_version = models.ForeignKey(
        LeavePolicyVersion, on_delete=models.PROTECT, related_name="+"
    )
    policy_digest = models.CharField(max_length=64)
    policy_settings = models.JSONField(default=dict)
    calendar_snapshot = models.ForeignKey(
        CalendarSnapshot, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=10, choices=DayStatus.choices, default=DayStatus.REQUESTED)
    reserve_entry = models.ForeignKey(
        LeaveLedgerEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    consume_entry = models.ForeignKey(
        LeaveLedgerEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    release_entry = models.ForeignKey(
        LeaveLedgerEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    taken_at = models.DateTimeField(null=True, blank=True)
    released_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    released_at = models.DateTimeField(null=True, blank=True)
    release_reason = models.TextField(blank=True, default="")  # shown to the employee
    release_evidence = models.CharField(max_length=300, blank=True, default="")  # internal

    class Meta:
        db_table = "leave_request_day"
        ordering = ["request_id", "leave_date", "slot"]
        default_permissions = ()
        indexes = [
            models.Index(fields=["employee", "leave_date"], name="leave_reqday_emp_date_idx"),
            models.Index(fields=["status", "leave_date"], name="leave_reqday_status_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(slot__in=[c for c, _ in DaySlot.choices]), name="leave_reqday_slot_chk"
            ),
            models.CheckConstraint(
                condition=Q(status__in=[c for c, _ in DayStatus.choices]),
                name="leave_reqday_status_chk",
            ),
            models.CheckConstraint(
                condition=(
                    Q(slot="FULL", days=Decimal("1")) | ~Q(slot="FULL") & Q(days=Decimal("0.5"))
                ),
                name="leave_reqday_days_chk",
            ),
            models.CheckConstraint(
                condition=Q(charge_days=Decimal("0")) | Q(charge_days=F("days")),
                name="leave_reqday_charge_chk",
            ),
            models.CheckConstraint(
                condition=Q(
                    year_end__gt=F("year_start"),
                    leave_date__gte=F("year_start"),
                    leave_date__lte=F("year_end"),
                ),
                name="leave_reqday_bucket_chk",
            ),
            models.CheckConstraint(
                condition=Q(day_kind__in=["WORKING_DAY", "SPECIAL_WORKING_DAY"]),
                name="leave_reqday_kind_chk",
            ),
            # ledger entries only where paid days are charged
            models.CheckConstraint(
                condition=Q(charge_days__gt=0)
                | Q(
                    reserve_entry__isnull=True,
                    consume_entry__isnull=True,
                    release_entry__isnull=True,
                ),
                name="leave_reqday_zero_charge_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="RESERVED") | Q(charge_days=0) | Q(reserve_entry__isnull=False),
                name="leave_reqday_reserved_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="TAKEN")
                | (Q(taken_at__isnull=False) & (Q(charge_days=0) | Q(consume_entry__isnull=False))),
                name="leave_reqday_taken_chk",
            ),
            models.CheckConstraint(
                condition=~Q(status="RELEASED")
                | (
                    Q(released_by__isnull=False, released_at__isnull=False)
                    & ~Q(release_reason="")
                    & ~Q(release_evidence="")
                    & (Q(charge_days=0) | Q(release_entry__isnull=False))
                ),
                name="leave_reqday_released_chk",
            ),
            models.UniqueConstraint(
                fields=["request", "leave_date", "slot"], name="leave_reqday_unique_slot"
            ),
        ]

    def __str__(self):
        return f"{self.leave_date} {self.slot} ({self.status})"


class LeaveRequestEvent(models.Model):
    """Append-only history of one request (database trigger). `event_key`, when given, makes an
    event idempotent per request (one reminder event per IST day, one DAY_TAKEN per day)."""

    request = models.ForeignKey(LeaveRequest, on_delete=models.PROTECT, related_name="events")
    event_type = models.CharField(max_length=26)
    from_status = models.CharField(max_length=20, blank=True, default="")
    to_status = models.CharField(max_length=20, blank=True, default="")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    occurred_at = models.DateTimeField(auto_now_add=True)
    reason = models.TextField(blank=True, default="")
    detail = models.JSONField(default=dict, blank=True)
    event_key = models.CharField(max_length=120, blank=True, default="")

    class Meta:
        db_table = "leave_request_event"
        ordering = ["request_id", "id"]
        default_permissions = ()
        constraints = [
            models.CheckConstraint(condition=~Q(event_type=""), name="leave_reqevt_type_chk"),
            models.UniqueConstraint(
                fields=["request", "event_key"],
                condition=~Q(event_key=""),
                name="leave_reqevt_key_uniq",
            ),
        ]

    def __str__(self):
        return f"{self.request_id} {self.event_type}"


class EscalationStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    RESOLVED = "RESOLVED", "Resolved"


class LeaveEscalation(models.Model):
    """A pending request with NO eligible reviewer. It is only a record and a signal: resolving it
    never approves anything and confers no authority. While the request is still pending with no
    eligible reviewer, the daily sweep opens a new one."""

    request = models.ForeignKey(LeaveRequest, on_delete=models.PROTECT, related_name="escalations")
    status = models.CharField(
        max_length=8, choices=EscalationStatus.choices, default=EscalationStatus.OPEN
    )
    reason_code = models.CharField(max_length=40, default="NO_ELIGIBLE_REVIEWER")
    opened_at = models.DateTimeField()
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolution = models.CharField(max_length=24, blank=True, default="")
    resolution_note = models.TextField(blank=True, default="")

    class Meta:
        db_table = "leave_escalation"
        ordering = ["-id"]
        default_permissions = ()
        permissions = [
            ("view_leave_escalations", "See leave requests escalated for want of a reviewer"),
            ("resolve_leave_escalations", "Record an escalation as resolved (no approval)"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(
                        status="OPEN",
                        resolved_at__isnull=True,
                        resolved_by__isnull=True,
                        resolution="",
                    )
                    | (Q(status="RESOLVED", resolved_at__isnull=False) & ~Q(resolution=""))
                ),
                name="leave_esc_state_chk",
            ),
            models.CheckConstraint(
                condition=~Q(resolution="MANUAL")
                | (Q(resolved_by__isnull=False) & ~Q(resolution_note="")),
                name="leave_esc_manual_chk",
            ),
            models.UniqueConstraint(
                fields=["request"], condition=Q(status="OPEN"), name="leave_esc_one_open"
            ),
        ]

    def __str__(self):
        return f"escalation {self.pk} of request {self.request_id} ({self.status})"


class ReminderMode(models.TextChoices):
    ALL_DAYS = "ALL_DAYS", "Every calendar day"
    WORKING_DAYS = "WORKING_DAYS", "Working days only"


class LeaveRequestSettings(models.Model):
    """The single row of company-level request settings (like the SLA settings). It holds the
    reminder calendar: the default is every calendar day, an authorised user may change it to
    working days only, and the change applies at the next reminder run (no restart)."""

    reminder_mode = models.CharField(
        max_length=12, choices=ReminderMode.choices, default=ReminderMode.ALL_DAYS
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "leave_request_settings"
        default_permissions = ()
        permissions = [
            (
                "configure_leave_reminder_settings",
                "Change the pending-request reminder calendar (all days / working days)",
            )
        ]
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name="leave_reqset_single_row"),
            models.CheckConstraint(
                condition=Q(reminder_mode__in=[c for c, _ in ReminderMode.choices]),
                name="leave_reqset_mode_chk",
            ),
        ]

    def __str__(self):
        return f"leave request settings ({self.reminder_mode})"

    @classmethod
    def load(cls) -> "LeaveRequestSettings":
        return cls.objects.get_or_create(pk=1)[0]
