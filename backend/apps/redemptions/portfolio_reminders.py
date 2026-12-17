"""Portfolio update obligations (Phase 5, package 3): in-app notifications, the reminder /
escalation schedule and its scheduled job. In-app only: no e-mail is sent and no e-mail
provider is used.

Schedule (business days of the company calendar after the anchor date, IST dates):
    initial      when the obligation / an item is created (portfolio_updates, same transaction)
    followup     UNABLE only: on / after next_followup_on                       stage "fu:<date>"
    reminder     to the responsible RM after REMINDER_DAYS (3) business days    stage "rm:3:<date>"
    escalation   after ESCALATION_DAYS (7), then every ESCALATION_REPEAT_DAYS (7) until the
                 obligation is closed                                 stage "esc:<n>:<date>"
Anchor: the OLDEST outstanding item's basis time (a verified execution's verified_at; a
correction's void time), so a newer item never resets the clock; for an UNABLE obligation the
next_followup_on date. The anchor date is part of every stage key, so a new anchor starts a new
cycle without ever repeating a stage.

Each stage is recorded ONCE: a PortfolioUpdateEvent with that stage key (unique per obligation,
database constraint) and a Notification with a unique dedup_key per recipient. If the job was down
and several stages are due, only the HIGHEST due stage is sent; the others are recorded as
"pu.stage_skipped" events. Escalations go to the configured designated Operations Manager, else to
the responsible RM's reporting manager; if neither is an active eligible user a "pu.no_recipient"
event is recorded once for the stage (and counted in the job summary).

Each obligation is processed in its own transaction, client row first and then the obligation row
(the client -> obligation -> item order of portfolio_updates), so a retry or a second worker sees
the stage already recorded, and a failure leaves no half-recorded stage or notification.
"""

import logging
from datetime import date, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.module_loading import import_string

from apps.calendars import services as calendar
from apps.core.timeutils import to_ist
from apps.notifications.models import Notification, NotificationKind

from . import lifecycle
from .models import (
    ItemStatus,
    ObligationKind,
    ObligationStatus,
    PortfolioUpdateEvent,
    PortfolioUpdateItem,
    PortfolioUpdateObligation,
)

logger = logging.getLogger(__name__)

OPEN = (ObligationStatus.OPEN, ObligationStatus.UNABLE)
REMINDER_DAYS_DEFAULT, ESCALATION_DAYS_DEFAULT, ESCALATION_REPEAT_DEFAULT = 3, 7, 7
DEFAULT_RESOLVER = "apps.redemptions.portfolio_reminders.default_escalation_recipient"
BATCH = 200
SHOWN_ITEMS = 5

FOLLOWUP, REMINDER, ESCALATION = "followup", "reminder", "escalation"
ACTION = {
    FOLLOWUP: "pu.followup_due_sent",
    REMINDER: "pu.reminder_sent",
    ESCALATION: "pu.escalation_sent",
}
NO_RECIPIENT_ACTION, SKIPPED_ACTION = "pu.no_recipient", "pu.stage_skipped"
STAGE_ACTIONS = (*ACTION.values(), NO_RECIPIENT_ACTION)


class PortfolioReminderError(RuntimeError):
    """Raised AFTER every obligation was attempted, when some of them failed (never swallowed)."""


# --- configuration ------------------------------------------------------------------------------


def reminder_days() -> int:
    return int(getattr(settings, "REDEMPTION_PORTFOLIO_REMINDER_DAYS", REMINDER_DAYS_DEFAULT))


def escalation_days() -> int:
    return int(getattr(settings, "REDEMPTION_PORTFOLIO_ESCALATION_DAYS", ESCALATION_DAYS_DEFAULT))


def escalation_repeat_days() -> int:
    return max(
        1,
        int(
            getattr(
                settings, "REDEMPTION_PORTFOLIO_ESCALATION_REPEAT_DAYS", ESCALATION_REPEAT_DEFAULT
            )
        ),
    )


def _usable(user):
    return user if user is not None and user.is_active else None


def default_escalation_recipient(obligation):
    """(user, None) or (None, reason). The designated Operations Manager (a configured e-mail of an
    active employee with an active login), else the responsible RM's reporting manager. Nobody is
    invented or hard-coded."""
    from apps.org.models import Employee

    email = (getattr(settings, "REDEMPTION_PORTFOLIO_OPS_MANAGER_EMAIL", "") or "").strip()
    if email:
        designated = (
            Employee.objects.select_related("user")
            .filter(email__iexact=email, is_active=True)
            .first()
        )
        if designated is not None and _usable(designated.user):
            return designated.user, None
    manager = obligation.responsible_rm.reporting_manager
    if manager is not None and manager.is_active and _usable(manager.user):
        return manager.user, None
    if email:
        return None, (
            "The designated Operations Manager is not an active user and the "
            "responsible RM has no active reporting manager."
        )
    return None, (
        "No designated Operations Manager is configured and the responsible RM has "
        "no active reporting manager."
    )


def escalation_recipient(obligation):
    resolver = import_string(
        getattr(settings, "REDEMPTION_PORTFOLIO_ESCALATION_RESOLVER", DEFAULT_RESOLVER)
    )
    return resolver(obligation)


def _can_open(user, obligation) -> bool:
    """True when `user` may read the obligation through the portfolio-updates API."""
    from .selectors import visible_portfolio_updates

    return visible_portfolio_updates(user).filter(pk=obligation.pk).exists()


def rm_user(obligation):
    employee = obligation.responsible_rm
    return employee.user if employee.is_active and _usable(employee.user) else None


# --- business days and stages -------------------------------------------------------------------


def business_days_after(anchor: date, today: date) -> int:
    """Working days of the company calendar in (anchor, today]."""
    if today <= anchor:
        return 0
    total, start = 0, anchor + timedelta(days=1)
    while start <= today:
        end = min(today, start + timedelta(days=360))
        total += len(calendar.working_days(start, end))
        start = end + timedelta(days=1)
    return total


def anchor_date(obligation):
    """(IST date, source) the clock runs from, or (None, None) when nothing is outstanding."""
    if obligation.status == ObligationStatus.UNABLE and obligation.next_followup_on:
        return obligation.next_followup_on, "followup"
    oldest = (
        PortfolioUpdateItem.objects.filter(obligation=obligation, status=ItemStatus.PENDING)
        .order_by("basis_at", "pk")
        .values_list("basis_at", flat=True)
        .first()
    )
    if oldest is None:
        return None, None
    return to_ist(oldest).date(), "oldest_pending"


def due_stages(obligation, today: date):
    """The stages whose business-day threshold has been reached, lowest first:
    [(key, kind, number, threshold)]. Nothing is due before the anchor date."""
    anchor, _ = anchor_date(obligation)
    if anchor is None:
        return [], None, 0
    elapsed = business_days_after(anchor, today)
    stamp = anchor.isoformat()
    stages = []
    if obligation.status == ObligationStatus.UNABLE and today >= anchor:
        stages.append((f"fu:{stamp}", FOLLOWUP, 0, 0))
    if elapsed >= reminder_days():
        stages.append((f"rm:{reminder_days()}:{stamp}", REMINDER, 1, reminder_days()))
    first, repeat = escalation_days(), escalation_repeat_days()
    if elapsed >= first:
        for number in range(1, 2 + (elapsed - first) // repeat):
            threshold = first + (number - 1) * repeat
            stages.append((f"esc:{number}:{stamp}", ESCALATION, number, threshold))
    return stages, anchor, elapsed


def progress(obligation, today: date) -> dict:
    """Read-only facts for the Action Center / API: where the clock stands and what was sent."""
    stages, anchor, elapsed = due_stages(obligation, today)
    events = PortfolioUpdateEvent.objects.filter(
        obligation=obligation, action__in=STAGE_ACTIONS
    ).order_by("-id")
    last = events.first()
    return {
        "anchor_date": anchor,
        "business_days_elapsed": elapsed,
        "stage_due": stages[-1][1] if stages else None,
        "stage_due_number": stages[-1][2] if stages else 0,
        "last_stage": (last.stage_key if last else ""),
        "last_stage_at": last.created_at if last else None,
        "no_recipient": bool(last and last.action == NO_RECIPIENT_ACTION),
        "overdue": bool(stages) and elapsed >= reminder_days(),
    }


# --- messages and notifications -----------------------------------------------------------------


def _client_label(obligation):
    client = obligation.client
    return f"{client.name} ({client.client_code})"


def _item_lines(items):
    lines = []
    for item in list(items)[:SHOWN_ITEMS]:
        lines.append(
            f"- {item.reference}: Rs {item.amount} on {item.execution_date:%d %b %Y} "
            f"({item.product_category.name}), request {item.request_id}"
        )
    extra = len(items) - SHOWN_ITEMS if hasattr(items, "__len__") else 0
    if extra > 0:
        lines.append(f"- and {extra} more")
    return lines


def _notify(user, obligation, dedup, title, body):
    """One in-app notification per (event, recipient); a retried call writes nothing new."""
    if user is None:
        return 0
    before = Notification.objects.filter(dedup_key=dedup).count()
    Notification.objects.bulk_create(
        [
            Notification(
                recipient=user,
                kind=NotificationKind.PORTFOLIO_UPDATE,
                title=title[:200],
                body=body,
                dedup_key=dedup[:120],
            )
        ],
        ignore_conflicts=True,
    )
    return Notification.objects.filter(dedup_key=dedup).count() - before


def notify_created(obligation, item, *, created):
    """The initial notification (a new obligation) or a short update (one more item)."""
    user = rm_user(obligation)
    label = _client_label(obligation)
    what = (
        "A redemption was verified"
        if item.kind == ObligationKind.REDEMPTION_UPDATE
        else "A verified redemption that your review covered was voided"
    )
    if created:
        title = f"Portfolio update needed: {label}"
        dedup = f"pu:{obligation.pk}:open:{user.pk if user else 0}"
        intro = (
            f"{what} for {label}. Contact the client and submit the updated portfolio "
            "information, or record that you are unable to assess it, with a follow-up date."
        )
    else:
        title = f"Another redemption to reflect: {label}"
        dedup = f"pu:{obligation.pk}:item{item.pk}:{user.pk if user else 0}"
        intro = f"{what} for {label}; it was added to the open portfolio update."
    body = "\n".join([intro, *_item_lines([item])])
    return _notify(user, obligation, dedup, title, body)


def notify_transferred(obligation, event, new_user):
    return _notify(
        new_user,
        obligation,
        f"pu:{obligation.pk}:xfer{event.pk}:{new_user.pk if new_user else 0}",
        f"Portfolio update now with you: {_client_label(obligation)}",
        "The client was reassigned to you; its open portfolio update is now yours.",
    )


def _stage_message(obligation, kind, number, elapsed, anchor):
    label = _client_label(obligation)
    items = list(
        PortfolioUpdateItem.objects.filter(obligation=obligation, status=ItemStatus.PENDING)
        .select_related("product_category")
        .order_by("basis_at", "pk")
    )
    lines = _item_lines(items)
    if kind == FOLLOWUP:
        return (
            f"Portfolio update follow-up due: {label}",
            [f"Your follow-up date {anchor:%d %b %Y} has come for {label}.", *lines],
        )
    if kind == REMINDER:
        return (
            f"Reminder - portfolio update pending: {label}",
            [
                f"The portfolio update for {label} has been open for {elapsed} business days "
                "after the redemption (or follow-up date).",
                *lines,
            ],
        )
    return (
        f"Escalation {number} - portfolio update overdue: {label}",
        [
            f"The portfolio update for {label} (RM: {obligation.responsible_rm.full_name}) is "
            f"{elapsed} business days overdue.",
            *lines,
        ],
    )


# --- the job ------------------------------------------------------------------------------------


def _recorded(obligation, keys):
    return set(
        PortfolioUpdateEvent.objects.filter(obligation=obligation, stage_key__in=keys).values_list(
            "stage_key", flat=True
        )
    )


def _jsonable(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _event(obligation, action, key, *, reason="", details=None, actor=None):
    details = {name: _jsonable(value) for name, value in (details or {}).items()}
    return PortfolioUpdateEvent.objects.create(
        obligation=obligation,
        action=action,
        stage_key=key,
        reason=reason,
        actor=actor,
        details=details or None,
    )


def process_obligation(obligation_id, today: date) -> dict:
    """One obligation, one transaction. Returns what happened: {"sent": 1}, {"no_recipient": 1},
    {"skipped": n} or {} (nothing due / already recorded). Client first, then the obligation."""
    from .portfolio_updates import _hold_client

    result = {}
    with transaction.atomic():
        client_id = (
            PortfolioUpdateObligation.objects.filter(pk=obligation_id)
            .values_list("client_id", flat=True)
            .first()
        )
        if client_id is None:
            return result
        _hold_client(client_id)
        obligation = (
            PortfolioUpdateObligation.objects.select_for_update(of=("self",))
            .select_related(
                "client", "responsible_rm__user", "responsible_rm__reporting_manager__user"
            )
            .get(pk=obligation_id)
        )
        if obligation.status not in OPEN:
            return result
        stages, anchor, elapsed = due_stages(obligation, today)
        if not stages:
            return result
        keys = [s[0] for s in stages] + [f"skip:{s[0]}" for s in stages]
        recorded = _recorded(obligation, keys)
        top = stages[-1]
        if top[0] in recorded:
            return result
        key, kind, number, threshold = top
        title, lines = _stage_message(obligation, kind, number, elapsed, anchor)
        recipient, reason = (
            (rm_user(obligation), "The responsible RM has no active login.")
            if kind != ESCALATION
            else escalation_recipient(obligation)
        )
        details = {
            "stage": kind,
            "number": number,
            "threshold_business_days": threshold,
            "business_days_elapsed": elapsed,
            "anchor_date": anchor,
        }
        if recipient is not None and kind == ESCALATION and not _can_open(recipient, obligation):
            # Fail closed: a recipient who could not open the obligation is never notified (the
            # API visibility is not widened for them). Recorded once for the stage.
            details["recipient"] = recipient.pk
            recipient, reason = (
                None,
                (
                    "The resolved recipient cannot open the obligation "
                    "(it is outside their visible portfolio updates)."
                ),
            )
        if recipient is None:
            _event(
                obligation,
                NO_RECIPIENT_ACTION,
                key,
                reason=reason or "No recipient.",
                details=details,
            )
            result["no_recipient"] = 1
        else:
            _event(obligation, ACTION[kind], key, details={**details, "recipient": recipient.pk})
            _notify(
                recipient,
                obligation,
                f"pu:{obligation.pk}:{key}:{recipient.pk}",
                title,
                "\n".join(lines),
            )
            lifecycle.portfolio_changed(obligation, extra_users=[recipient])
            result["sent"] = 1
        skipped = [
            s for s in stages[:-1] if s[0] not in recorded and f"skip:{s[0]}" not in recorded
        ]
        for skipped_key, skipped_kind, skipped_number, skipped_threshold in skipped:
            _event(
                obligation,
                SKIPPED_ACTION,
                f"skip:{skipped_key}",
                reason=f"Not sent: {key} was already due.",
                details={
                    "stage": skipped_kind,
                    "number": skipped_number,
                    "threshold_business_days": skipped_threshold,
                    "sent_instead": key,
                },
            )
        if skipped:
            result["skipped"] = len(skipped)
    return result


def run_portfolio_update_reminders(now=None) -> dict:
    """The scheduled job. Idempotent and safe under concurrent workers (see the module doc). A
    failing obligation is logged and counted ("error", which marks the heartbeat FAILED) after all
    others were processed, and the run then raises: nothing is swallowed."""
    now = now or timezone.now()
    today = to_ist(now).date()
    summary = {"checked": 0, "sent": 0, "no_recipient": 0, "skipped": 0, "error": 0}
    last_id = 0
    while True:
        ids = list(
            PortfolioUpdateObligation.objects.filter(status__in=OPEN, pk__gt=last_id)
            .order_by("pk")
            .values_list("pk", flat=True)[:BATCH]
        )
        if not ids:
            break
        for obligation_id in ids:
            summary["checked"] += 1
            try:
                outcome = process_obligation(obligation_id, today)
            except Exception:
                summary["error"] += 1
                logger.exception(
                    "Portfolio update reminder failed for obligation %s", obligation_id
                )
                continue
            for name in ("sent", "no_recipient", "skipped"):
                summary[name] += outcome.get(name, 0)
        last_id = ids[-1]
    if summary["error"]:
        raise PortfolioReminderError(
            f"{summary['error']} obligation(s) failed; the others were processed: {summary}"
        )
    return summary
