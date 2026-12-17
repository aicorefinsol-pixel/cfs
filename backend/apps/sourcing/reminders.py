"""In-app reminders for due business-sourcing follow-ups (existing notification architecture:
apps.notifications.Notification, unique dedup_key, idempotent). Reuses the FOLLOWUP_DUE kind, so no
notification schema change; the title says it is a business-sourcing follow-up."""

from django.utils import timezone

from apps.notifications.models import Notification, NotificationKind

from .models import FollowUpStatus, SourcingFollowUp

BATCH = 500


def notify_due_followups(now=None) -> dict:
    now = now or timezone.now()
    due = created = skipped = 0
    qs = (
        SourcingFollowUp.objects.filter(status=FollowUpStatus.PENDING, due_at__lte=now)
        .select_related("assigned_employee__user", "prospect")
        .order_by("due_at", "id")
    )
    rows = []
    for fu in qs[:BATCH]:
        due += 1
        emp = fu.assigned_employee
        user = emp.user if emp else None
        if not (emp and emp.is_active and user and user.is_active):
            skipped += 1
            continue
        rows.append(
            Notification(
                recipient=user,
                kind=NotificationKind.FOLLOWUP_DUE,
                title=f"Business sourcing follow-up due: {fu.prospect.name}",
                body=f"Your {fu.prospect.get_product_display()} follow-up with {fu.prospect.name} "
                f"was due {timezone.localtime(fu.due_at):%d %b %Y, %I:%M %p} IST.",
                dedup_key=f"src-fu:{fu.pk}",
            )
        )
    before = Notification.objects.filter(dedup_key__startswith="src-fu:").count()
    Notification.objects.bulk_create(rows, ignore_conflicts=True)
    created = Notification.objects.filter(dedup_key__startswith="src-fu:").count() - before
    return {"due": due, "created": created, "skipped": skipped}
