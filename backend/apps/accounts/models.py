from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.models import PermissionsMixin
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.utils import timezone

from .managers import UserManager, normalize_email


class User(AbstractBaseUser, PermissionsMixin):
    """Login identity. Email is the login. Users are deactivated, never deleted.

    Access comes only from roles (Django groups). `is_superuser` exists because of
    PermissionsMixin but is never set to True by this application.
    The business profile (employee record, department) is added in Phase 2.
    """

    email = models.EmailField("email address", unique=True)
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    is_active = models.BooleanField(default=True)
    date_joined = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    EMAIL_FIELD = "email"
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    class Meta:
        ordering = ["email"]
        permissions = [
            ("manage_users", "Create, edit, activate and deactivate users"),
            ("manage_boss_role", "Grant or remove the Boss role (Boss only)"),
        ]
        constraints = [
            models.UniqueConstraint(Lower("email"), name="accounts_user_email_ci_unique"),
        ]

    def __str__(self):
        return self.email

    def save(self, *args, **kwargs):
        self.email = normalize_email(self.email)
        super().save(*args, **kwargs)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    def get_full_name(self):
        return self.full_name or self.email

    def get_short_name(self):
        return self.first_name or self.email

    @property
    def role_names(self) -> list[str]:
        return sorted(self.groups.values_list("name", flat=True))


class RoleGrantRequest(models.Model):
    """Maker-checker request to grant the Insurance Manager role (Nov 2026; accounts 0024).

    One Admin requests, a DIFFERENT Admin approves or rejects, then any authorised Admin other than
    the target executes the grant. The request row is the single record of the lifecycle; the
    history shown to users is reconstructed from it, and every step also writes an audit row
    (entity_type "role_grant_request"). PENDING -> APPROVED | REJECTED; APPROVED -> EXECUTED;
    REJECTED and EXECUTED are final. There is no expiry (no expiry policy has been approved).
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        EXECUTED = "EXECUTED", "Executed"

    OPEN_STATUSES = ("PENDING", "APPROVED")
    ONLY_ROLE = "Insurance Manager"  # the only role this workflow grants

    target_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="role_grant_requests"
    )
    target_employee = models.ForeignKey(
        "org.Employee", on_delete=models.PROTECT, related_name="role_grant_requests"
    )
    requested_role = models.CharField(max_length=64, default=ONLY_ROLE)
    reason = models.TextField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True, default="")
    # The target's state when the request was approved (roles, employee, active flags). Execution
    # refuses an approval whose target changed since (stale approval).
    approved_snapshot = models.JSONField(null=True, blank=True)
    executed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    executed_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "accounts_role_grant_request"
        ordering = ["-created_at", "-id"]
        default_permissions = ()
        indexes = [models.Index(fields=["status", "created_at"], name="acc_rgr_status_idx")]
        constraints = [
            models.CheckConstraint(
                condition=Q(requested_role="Insurance Manager"), name="acc_rgr_role_chk"
            ),
            models.CheckConstraint(
                condition=Q(status__in=["PENDING", "APPROVED", "REJECTED", "EXECUTED"]),
                name="acc_rgr_status_chk",
            ),
            models.CheckConstraint(condition=Q(reason__regex=r"\S"), name="acc_rgr_reason_chk"),
            models.CheckConstraint(
                condition=(
                    Q(
                        status="PENDING",
                        decided_by__isnull=True,
                        decided_at__isnull=True,
                        approved_snapshot__isnull=True,
                        executed_by__isnull=True,
                        executed_at__isnull=True,
                    )
                    | Q(
                        status="APPROVED",
                        decided_by__isnull=False,
                        decided_at__isnull=False,
                        approved_snapshot__isnull=False,
                        executed_by__isnull=True,
                        executed_at__isnull=True,
                    )
                    | Q(
                        status="REJECTED",
                        decided_by__isnull=False,
                        decided_at__isnull=False,
                        decision_note__regex=r"\S",
                        approved_snapshot__isnull=True,
                        executed_by__isnull=True,
                        executed_at__isnull=True,
                    )
                    | Q(
                        status="EXECUTED",
                        decided_by__isnull=False,
                        decided_at__isnull=False,
                        approved_snapshot__isnull=False,
                        executed_by__isnull=False,
                        executed_at__isnull=False,
                    )
                ),
                name="acc_rgr_lifecycle_chk",
            ),
            models.CheckConstraint(
                condition=~Q(requested_by=F("decided_by")), name="acc_rgr_maker_checker_chk"
            ),
            models.CheckConstraint(
                condition=~Q(decided_by=F("target_user")), name="acc_rgr_approver_not_target_chk"
            ),
            models.CheckConstraint(
                condition=~Q(requested_by=F("target_user")),
                name="acc_rgr_requester_not_target_chk",
            ),
            models.CheckConstraint(
                condition=~Q(executed_by=F("target_user")),
                name="acc_rgr_executor_not_target_chk",
            ),
            models.UniqueConstraint(
                fields=["target_user", "requested_role"],
                condition=Q(status__in=["PENDING", "APPROVED"]),
                name="acc_rgr_one_open_per_target_role",
            ),
        ]

    def __str__(self):
        return f"{self.requested_role} for user {self.target_user_id} ({self.status})"
