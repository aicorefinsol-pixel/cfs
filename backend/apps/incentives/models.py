"""Incentives (policy s11; owner rule 18 Oct): work completed -> verified (only VERIFIED
transactions; the KRA month FINALIZED by its reviewer) -> eligibility calculated -> approved
by Boss / Admin (never the employee) -> PAID as a separate, single, append-only record.

No incentive rule values are invented: a plan stays DRAFT (inactive) until its gate and slabs are
complete and someone with incentives.configure_incentives (Admin) activates it. Nothing is seeded.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q


class PlanStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft (inactive)"
    ACTIVE = "ACTIVE", "Active"
    RETIRED = "RETIRED", "Retired"


class IncentivePlan(models.Model):
    code = models.CharField(max_length=30)
    version = models.PositiveIntegerField()
    name = models.CharField(max_length=120)
    status = models.CharField(max_length=8, choices=PlanStatus.choices, default=PlanStatus.DRAFT)
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    # Optional KRA gate: the month's finalized KRA score (out of 10) must reach this value
    # (the RM policy s9 sets no KRA gate; null = none).
    min_kra_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    # Manager verification step: calculate only once the month's KRA review is FINALIZED.
    requires_finalized_kra = models.BooleanField(default=True)
    # Policy s9: paid once eligibility is met, in addition to the revenue incentive.
    activation_bonus = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    # Values marked as placeholders in the policy (dagger); shown on every statement.
    has_placeholder_values = models.BooleanField(default=False)
    notes = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )  # null = seed
    created_at = models.DateTimeField(auto_now_add=True)
    activated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    activated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "incentives_plan"
        ordering = ["code", "-version"]
        default_permissions = ()
        permissions = [
            ("view_own_incentives", "See my own incentive statements"),
            ("view_incentives", "See every incentive statement"),
            ("configure_incentives", "Create, edit and activate incentive plans"),
            ("approve_incentive", "Calculate and approve incentive statements"),
            ("mark_incentive_paid", "Record the payment of an approved incentive"),
            ("hold_incentive", "Put an incentive statement on hold or release it"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["code", "version"], name="incentives_plan_version_uniq"
            ),
            models.CheckConstraint(
                condition=Q(min_kra_score__isnull=True)
                | (Q(min_kra_score__gte=0) & Q(min_kra_score__lte=10)),
                name="incentives_plan_gate_range",
            ),
            models.CheckConstraint(
                condition=Q(effective_to__isnull=True)
                | Q(effective_to__gte=models.F("effective_from")),
                name="incentives_plan_period_chk",
            ),
            models.CheckConstraint(
                condition=Q(activation_bonus__gte=0), name="incentives_plan_bonus_chk"
            ),
        ]

    def __str__(self):
        return f"{self.code} v{self.version}"


class MinimumMeasure(models.TextChoices):
    AMOUNT = "AMOUNT", "Verified amount"
    COUNT = "COUNT", "Number of verified transactions (cases)"


class IncentiveMinimum(models.Model):
    """Policy s9 eligibility: ALL minimums must be met in the same month."""

    plan = models.ForeignKey(IncentivePlan, on_delete=models.CASCADE, related_name="minimums")
    kpi_bucket = models.CharField(max_length=10)
    measure = models.CharField(max_length=6, choices=MinimumMeasure.choices)
    threshold = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        db_table = "incentives_minimum"
        ordering = ["plan", "kpi_bucket"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["plan", "kpi_bucket", "measure"], name="incentives_minimum_uniq"
            ),
            models.CheckConstraint(condition=Q(threshold__gte=0), name="incentives_minimum_chk"),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class SlabBasis(models.TextChoices):
    AMOUNT = "AMOUNT", "Verified business amount of the bucket"
    COMMISSION = "COMMISSION", "Net commission credited (verified transactions)"


class IncentiveSlab(models.Model):
    """The whole bucket total earns `rate_pct` of the slab it reaches (min <= total < max)."""

    plan = models.ForeignKey(IncentivePlan, on_delete=models.CASCADE, related_name="slabs")
    kpi_bucket = models.CharField(max_length=10)  # crm.KpiBucket value, or "ALL"
    basis = models.CharField(max_length=10, choices=SlabBasis.choices, default=SlabBasis.AMOUNT)
    min_amount = models.DecimalField(max_digits=18, decimal_places=2)
    max_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    rate_pct = models.DecimalField(max_digits=7, decimal_places=4)

    class Meta:
        db_table = "incentives_slab"
        ordering = ["plan", "kpi_bucket", "min_amount"]
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(min_amount__gte=0) & Q(rate_pct__gte=0) & Q(rate_pct__lte=100),
                name="incentives_slab_values_chk",
            ),
            models.CheckConstraint(
                condition=Q(max_amount__isnull=True) | Q(max_amount__gt=models.F("min_amount")),
                name="incentives_slab_range_chk",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class StatementStatus(models.TextChoices):
    CALCULATED = "CALCULATED", "Calculated (awaiting approval)"
    ON_HOLD = "ON_HOLD", "On hold"
    APPROVED = "APPROVED", "Approved"
    PAID = "PAID", "Paid"


class IncentiveStatement(models.Model):
    employee = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    year = models.PositiveIntegerField()
    month = models.PositiveSmallIntegerField()
    plan = models.ForeignKey(IncentivePlan, on_delete=models.PROTECT, related_name="statements")
    status = models.CharField(
        max_length=10, choices=StatementStatus.choices, default=StatementStatus.CALCULATED
    )
    kra_score = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    eligible = models.BooleanField(default=False)
    ineligible_reason = models.CharField(max_length=300, blank=True, default="")
    total_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    lines = models.JSONField(default=list)
    calculated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    calculated_at = models.DateTimeField()
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    hold_reason = models.TextField(blank=True, default="")
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "incentives_statement"
        ordering = ["-year", "-month", "employee"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "year", "month"], name="incentives_one_statement_per_month"
            ),
            models.CheckConstraint(
                condition=Q(month__gte=1) & Q(month__lte=12), name="incentives_statement_month_chk"
            ),
            models.CheckConstraint(
                condition=Q(total_amount__gte=0), name="incentives_statement_total_chk"
            ),
            models.CheckConstraint(
                condition=~Q(status__in=["APPROVED", "PAID"])
                | Q(approved_by__isnull=False, eligible=True),
                name="incentives_statement_approved_chk",
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class IncentivePayment(models.Model):
    """One per statement (OneToOne: a statement can never be paid twice). Append-only."""

    statement = models.OneToOneField(
        IncentiveStatement, on_delete=models.PROTECT, related_name="payment"
    )
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    paid_on = models.DateField()
    payment_ref = models.CharField(max_length=120)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "incentives_payment"
        ordering = ["-paid_on", "-id"]
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gte=0) & ~Q(payment_ref=""), name="incentives_payment_chk"
            ),
        ]

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"
