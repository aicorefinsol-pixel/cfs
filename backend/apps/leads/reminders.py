"""Follow-up reminders (S5), reusing the existing in-app Notification table and Celery beat.

One in-app notification per (call) follow-up, to the RM who currently handles the lead, once the
follow-up time has passed. Idempotent: `dedup_key` is unique and rows are inserted with
ignore_conflicts, so repeated or concurrent runs never duplicate. A follow-up that is no longer
current (superseded by a later call, lead reassigned/converted/closed, RM inactive) sends nothing.
No second scheduler: the beat entry lives in CELERY_BEAT_SCHEDULE next to the others.
"""

from django.db.models import CharField, Exists, OuterRef, Q, Value
from django.db.models.functions import Cast, Concat
from django.utils import timezone

from apps.core.timeutils import to_ist
from apps.notifications.models import Notification, NotificationKind

from . import perms, selectors
from .models import Lead, LeadStage

BATCH = 500  # page size (memory bound per query); the pass keeps paging until nothing is left
KEY_PREFIX = "lead-followup-due:"


def dedup_key(call_id) -> str:
    return f"{KEY_PREFIX}{call_id}"


def _due(now):
    """Due, current follow-ups that have NO notification yet. Excluding already-notified calls is
    what stops the same first rows being selected forever (no starvation)."""
    notified = Notification.objects.filter(
        dedup_key=Concat(Value(KEY_PREFIX), Cast(OuterRef("fu_call_id"), CharField()))
    )
    return (
        selectors.with_open_followup(Lead.objects.filter(stage=LeadStage.ASSIGNED))
        .filter(fu_at__isnull=False, fu_at__lte=now)
        .filter(~Exists(notified))
        .select_related("assigned_rm", "assigned_rm__user")
    )


def notify_due_followups(now=None) -> dict:
    """Idempotent. Pages through ALL eligible rows in (fu_at, id) order using a keyset cursor, so
    rows that are skipped (inactive RM / no access) can never block later ones, and rows already
    notified are excluded by the query. The unique dedup_key still guarantees no duplicates even
    under concurrent runs."""
    now = now or timezone.now()
    due = created = skipped = 0
    cursor = None
    while True:
        qs = _due(now).order_by("fu_at", "id")
        if cursor is not None:
            qs = qs.filter(Q(fu_at__gt=cursor[0]) | Q(fu_at=cursor[0], id__gt=cursor[1]))
        page = list(qs[:BATCH])
        if not page:
            break
        rows = []
        for lead in page:
            due += 1
            rm = lead.assigned_rm
            user = rm.user if rm is not None else None
            if not (
                rm
                and rm.is_active
                and user
                and user.is_active
                and user.has_perm(perms.WORK_OWN_LEADS)
            ):
                skipped += 1
                continue
            when = to_ist(lead.fu_at).strftime("%d %b %Y, %I:%M %p IST")
            rows.append(
                Notification(
                    recipient=user,
                    kind=NotificationKind.FOLLOWUP_DUE,
                    title=f"Follow-up due: {lead.ref} · {lead.name}",
                    body=f"Your follow-up with {lead.name} ({lead.ref}) was due {when}.",
                    dedup_key=dedup_key(lead.fu_call_id),
                )
            )
        before = Notification.objects.filter(kind=NotificationKind.FOLLOWUP_DUE).count()
        Notification.objects.bulk_create(rows, ignore_conflicts=True)
        created += Notification.objects.filter(kind=NotificationKind.FOLLOWUP_DUE).count() - before
        last = page[-1]
        cursor = (last.fu_at, last.pk)
    return {"due": due, "created": created, "skipped": skipped}
