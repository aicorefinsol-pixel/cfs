"""P2 (27 Oct 2026): persisted verification rules.

Every verification category has a PROTECTED department scope that configuration can never widen
(settings DEPARTMENT_TRANSACTION_VERIFIER_BUCKETS / DEPARTMENT_KYC_VERIFIERS: Operations - SIP,
LUMPSUM, OTHER and KYC; Insurance - INSURANCE; Loan - LOAN). Inside that scope the Admin chooses:
- DEPARTMENT: every eligible active member of the protected department verifies (the default,
  identical to the N4 behaviour), or
- ASSIGNED: only the named members (VerifierAssignment) verify.
An assignment is only ever valid while its employee is an eligible member of the protected
department, so it can never grant cross-department powers.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q


class VerificationCategory(models.TextChoices):
    SIP = "SIP", "SIP transactions"
    LUMPSUM = "LUMPSUM", "Lumpsum transactions"
    NONE = "NONE", "Other transactions (no KPI bucket)"
    INSURANCE = "INSURANCE", "Insurance policies and premium"
    LOAN = "LOAN", "Loan disbursements"
    KYC = "KYC", "Client onboarding / KYC"
    # Redemption (2 Nov 2026): approval and execution verification of client redemptions. A
    # category of its own - never NONE, and never part of TRANSACTION_CATEGORIES (those drive the
    # KPI-bucket filters of business transactions).
    REDEMPTION = "REDEMPTION", "Redemption approval and execution verification"
    # Portfolio redesign (Nov 2026): independent verification of portfolio baselines and of
    # product-change executions. A category of its own; never part of TRANSACTION_CATEGORIES.
    # Admin and Boss manage its rule but can never verify (rules.ineligibility).
    PORTFOLIO = "PORTFOLIO", "Portfolio Change Verification"


TRANSACTION_CATEGORIES = ("SIP", "LUMPSUM", "NONE", "INSURANCE", "LOAN")
REDEMPTION_CATEGORIES = ("REDEMPTION",)


class RuleMode(models.TextChoices):
    DEPARTMENT = "DEPARTMENT", "Every eligible member of the department"
    ASSIGNED = "ASSIGNED", "Only the assigned members"


class VerificationRule(models.Model):
    category = models.CharField(max_length=12, choices=VerificationCategory.choices, unique=True)
    mode = models.CharField(max_length=12, choices=RuleMode.choices, default=RuleMode.DEPARTMENT)
    version = models.PositiveIntegerField(default=1)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    updated_at = models.DateTimeField(null=True, blank=True)
    last_reason = models.TextField(blank=True, default="")

    class Meta:
        db_table = "verification_rule"
        ordering = ["id"]
        default_permissions = ()
        permissions = [
            ("manage_verification_rules", "Configure who verifies which business (Admin)"),
        ]

    def __str__(self):
        return f"{self.category}: {self.mode}"


class VerifierAssignment(models.Model):
    """A named verifier for one category (used in ASSIGNED mode). Never deleted: removing an
    assignment ends it (is_active = False) with who, when and why."""

    category = models.CharField(max_length=12, choices=VerificationCategory.choices)
    employee = models.ForeignKey("org.Employee", on_delete=models.PROTECT, related_name="+")
    is_active = models.BooleanField(default=True)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    added_at = models.DateTimeField(auto_now_add=True)
    added_reason = models.TextField()
    removed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_reason = models.TextField(blank=True, default="")

    class Meta:
        db_table = "verification_assignment"
        ordering = ["category", "id"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["category", "employee"],
                condition=Q(is_active=True),
                name="verification_one_active_assignment",
            ),
            models.CheckConstraint(
                condition=(
                    Q(is_active=True, removed_at__isnull=True)
                    | Q(is_active=False, removed_at__isnull=False) & ~Q(removed_reason="")
                ),
                name="verification_assignment_removal_chk",
            ),
            models.CheckConstraint(
                condition=~Q(added_reason=""), name="verification_assignment_reason_chk"
            ),
        ]

    def __str__(self):
        return f"{self.category}: employee {self.employee_id}"
