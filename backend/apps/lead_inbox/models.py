from django.conf import settings
from django.db import models
from django.db.models import Q


class LeadReadReceipt(models.Model):
    """This user opened this lead. Only reads are stored: an eligible lead without a receipt is
    unread, so existing leads start unread and creating a lead writes nothing here."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    dm_lead = models.ForeignKey(
        "leads.Lead", null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    prospect = models.ForeignKey(
        "sourcing.SourcedProspect",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
    )
    read_at = models.DateTimeField()

    class Meta:
        db_table = "lead_inbox_read_receipt"
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(dm_lead__isnull=False, prospect__isnull=True)
                | Q(dm_lead__isnull=True, prospect__isnull=False),
                name="lead_inbox_receipt_one_target",
            ),
            models.UniqueConstraint(
                fields=["user", "dm_lead"],
                condition=Q(dm_lead__isnull=False),
                name="lead_inbox_receipt_user_dm_uniq",
            ),
            models.UniqueConstraint(
                fields=["user", "prospect"],
                condition=Q(prospect__isnull=False),
                name="lead_inbox_receipt_user_prospect_uniq",
            ),
        ]

    def __str__(self):
        return f"user {self.user_id} read {self.dm_lead_id or self.prospect_id}"
