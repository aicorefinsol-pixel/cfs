"""Small helpers shared by the unified-lead flows (Insurance, RM-first, Operations request)."""

from django.utils import timezone

from .models import LeadWorkCredit, SourcedProspect, SourcedProspectEvent


def work_credit(p: SourcedProspect, employee, role: str, kind: str, *, sla=None, at=None) -> None:
    """Record, once, that `employee` did `kind` as `role` on the lead. Carries no weight."""
    if employee is None:
        return
    LeadWorkCredit.objects.get_or_create(
        prospect=p,
        employee=employee,
        role=role,
        kind=kind,
        defaults={
            "sla_met": (sla.met if sla is not None else None),
            "occurred_at": at or timezone.now(),
        },
    )


def event(p, kind, actor, *, old="", new="", note="", meta=None):
    SourcedProspectEvent.objects.create(
        prospect=p,
        kind=kind,
        old_status=old,
        new_status=new,
        note=(note or "")[:2000],
        actor=actor,
        meta=meta or {},
    )


def notify(users, title: str, body: str, key: str) -> None:
    """In-app notice (existing architecture; idempotent on dedup_key). Reuses the generic
    "new task" kind, so no notification schema change."""
    from apps.notifications.models import Notification, NotificationKind

    Notification.objects.bulk_create(
        [
            Notification(
                recipient=u,
                kind=NotificationKind.TASK_GENERATED,
                title=title[:200],
                body=body[:500],
                dedup_key=f"{key}:{u.pk}",
            )
            for u in users
            if u is not None and u.is_active
        ],
        ignore_conflicts=True,
    )


def users_of_department(code: str):
    from django.contrib.auth import get_user_model

    return list(
        get_user_model().objects.filter(
            employee__department__code=code, employee__is_active=True, is_active=True
        )
    )
