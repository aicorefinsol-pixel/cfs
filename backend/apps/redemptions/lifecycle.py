"""Lifecycle notifications and realtime signals of the redemption module (Phase 5, package 9).

Called from the single event-writing function of each service (`services._write`,
`executions._write`, `portfolio_updates._log`), i.e. INSIDE the transition's own transaction:

- Persisted in-app notifications are written there, so a rolled-back transition leaves none. Each is
  keyed `<scope>:<event id>:<user id>` and inserted with ignore_conflicts, so a retry or a
  concurrent worker can never duplicate one. In-app only; no e-mail.
- Realtime signals (ids only, family `redemption.changed` / `portfolio_update.changed`) are queued
  with `transaction.on_commit` through the existing `apps.realtime` publisher: nothing goes out
  before the commit or after a rollback, a failed publication is logged and never undoes the
  committed change, and the bell keeps polling as the fallback.
- Everything is off while REDEMPTIONS_ENABLED is off.

Recipients are decided here, never by a client. The acting user is never notified of their own
action (they do get the realtime signal, so their other open tabs refresh). Users are de-duplicated.

EVENT -> RECIPIENT MATRIX (notification; "handlers" = the eligible Operations handlers now)

  request submitted      handlers (to approve); the frozen RM when Operations raised it
  request resubmitted    handlers
  request approved       initiator, frozen RM, handlers (an execution can now be recorded)
  request returned       initiator, frozen RM
  request rejected       initiator, frozen RM
  request cancelled      initiator, frozen RM, handlers
  request closed         initiator, frozen RM, handlers
  execution recorded     handlers (to verify)
  execution verified     recorder, initiator, frozen RM - except the responsible RM, who
                         already gets the portfolio-update notification of package 3
  execution rejected     recorder, initiator, frozen RM
  execution voided       recorder, verifier, initiator, frozen RM

  portfolio update: item covered / not covered, resolved / cancelled   -> the responsible RM
                    unable to assess / resumed                         -> the RM's reporting manager
                                                                          (only if they may open it)
                    reassignment                                      -> the previous RM (the new RM
                                                                          is notified by package 3)
                    opened / item added / correction opened / reminders / escalations: package 3
                    declaration / withdrawal: no notification (realtime only)

  realtime (ids only, to every user who may have the record open): the people above plus all current
  handlers (requests / executions), or the responsible RM, their reporting manager and a previous
  RM (portfolio updates).

Texts are short and carry no reason, evidence reference, exception detail or id of a person.
"""

import logging

from django.conf import settings
from django.db import transaction

from apps.clients import confidentiality
from apps.notifications.models import Notification, NotificationKind
from apps.realtime.events import publish_to_user

from . import access

logger = logging.getLogger(__name__)
REQUEST_EVENT = "redemption.changed"
PORTFOLIO_EVENT = "portfolio_update.changed"

# request / execution event name -> (notification title, body line, recipient roles)
REQUEST_MATRIX = {
    "submitted": (
        "Redemption request #{n} submitted",
        "Waiting for Operations approval.",
        ("handlers", "rm"),
    ),
    "resubmitted": (
        "Redemption request #{n} resubmitted",
        "Corrected and waiting for approval.",
        ("handlers",),
    ),
    "approved": (
        "Redemption request #{n} approved",
        "Approved for {approved}. An execution can now be recorded.",
        ("initiator", "rm", "handlers"),
    ),
    "returned": (
        "Redemption request #{n} returned",
        "Returned for correction. The reason is on the request.",
        ("initiator", "rm"),
    ),
    "rejected": (
        "Redemption request #{n} rejected",
        "Rejected. The reason is on the request.",
        ("initiator", "rm"),
    ),
    "cancelled": (
        "Redemption request #{n} cancelled",
        "Cancelled.",
        ("initiator", "rm", "handlers"),
    ),
    "closed": (
        "Redemption request #{n} closed",
        "Closed; the part not executed is abandoned.",
        ("initiator", "rm", "handlers"),
    ),
}
EXECUTION_MATRIX = {
    "execution_recorded": (
        "Execution recorded for request #{n}",
        "{amount} recorded; waiting for verification.",
        ("handlers",),
    ),
    "execution_verified": (
        "Execution verified for request #{n}",
        "{amount} verified as outflow.",
        ("recorder", "initiator", "rm"),
    ),
    "execution_rejected": (
        "Execution rejected for request #{n}",
        "{amount} rejected; it does not count as outflow.",
        ("recorder", "initiator", "rm"),
    ),
    "execution_voided": (
        "Execution voided for request #{n}",
        "{amount} voided; it no longer counts as outflow.",
        ("recorder", "verifier", "initiator", "rm"),
    ),
}
PORTFOLIO_NOTICES = {
    "item_covered": (
        "Portfolio update covered: {client}",
        "An accepted review covered a redemption for {client}.",
        "responsible",
    ),
    "item_not_covered": (
        "Portfolio update not covered: {client}",
        "An accepted review did not cover a redemption for {client}; it is "
        "still open. Declare it again in a review submitted after it.",
        "responsible",
    ),
    "resolved": (
        "Portfolio update resolved: {client}",
        "Every redemption of this update is covered. Nothing more is owed.",
        "responsible",
    ),
    "cancelled": (
        "Portfolio update closed: {client}",
        "The redemption was voided before it was covered, so nothing is owed.",
        "responsible",
    ),
    "unable": (
        "Unable to assess: {client}",
        "The RM could not assess the portfolio now and set a follow-up date.",
        "manager",
    ),
    "resumed": (
        "Assessment resumed: {client}",
        "The RM resumed assessing the portfolio.",
        "manager",
    ),
}
PORTFOLIO_SIGNALS = {
    "opened",
    "item_added",
    "correction_added",
    "item_voided",
    "item_declared",
    "declaration_withdrawn",
    "item_covered",
    "item_not_covered",
    "resolved",
    "cancelled",
    "unable",
    "resumed",
    "responsibility_transferred",
}


def enabled() -> bool:
    return bool(getattr(settings, "REDEMPTIONS_ENABLED", False))


# --- people -------------------------------------------------------------------------------------


def _active(user):
    return user if user is not None and user.is_active else None


def _employee_user(employee):
    return _active(employee.user) if employee is not None and employee.is_active else None


def _handlers():
    return [u for u in (_active(e.user) for e in access.handlers()) if u is not None]


def _unique(users):
    found = {}
    for user in users:
        if user is not None:
            found.setdefault(user.pk, user)
    return list(found.values())


def _money(value) -> str:
    return f"Rs {value:,.2f}"


def _label(client) -> str:
    return f"{client.name} ({client.client_code})"


# --- persisted notifications --------------------------------------------------------------------


def _notify(users, scope, event_pk, kind, title, body):
    """One notification per (event, user); a retry writes nothing new."""
    rows = [
        Notification(
            recipient=u,
            kind=kind,
            title=title[:200],
            body=body,
            dedup_key=f"{scope}:{event_pk}:{u.pk}"[:120],
        )
        for u in users
    ]
    if rows:
        Notification.objects.bulk_create(rows, ignore_conflicts=True)
    return len(rows)


# --- realtime -----------------------------------------------------------------------------------


def _signal(users, event: str, data: dict, *, client_id=None) -> None:
    """Queue one ids-only signal per user for AFTER the commit. Never raises into the caller.
    Even ids-only signals show activity: none goes to someone who may not see the client."""
    allowed = confidentiality.users_allowed_for_client(users, client_id)
    for user_id in sorted({u.pk for u in allowed}):
        transaction.on_commit(lambda uid=user_id: _publish(uid, event, data))


def _publish(user_id, event, data) -> None:
    try:
        sent = publish_to_user(user_id, event, data)
    except Exception:  # the committed change stands; polling is the fallback
        logger.warning("Redemption realtime signal %s was not published.", event, exc_info=True)
        return
    if not sent:
        logger.warning("Redemption realtime signal %s to a user was not delivered.", event)


# --- requests and executions --------------------------------------------------------------------


def request_event(req, actor, name, event) -> None:
    """After a request transition was written (`event` is its event row)."""
    if not enabled() or name not in REQUEST_MATRIX:
        return
    title, line, roles = REQUEST_MATRIX[name]
    people = {
        "initiator": [_active(req.initiated_by)],
        "rm": [_employee_user(req.rm)],
        "handlers": _handlers(),
    }
    recipients = _unique(u for role in roles for u in people[role])
    approved = _money(req.approved_amount) if req.approved_amount is not None else ""
    body = f"{_label(req.client)}: {line.format(approved=approved)}"
    _notify(
        [u for u in recipients if actor is None or u.pk != actor.pk],
        "rq",
        event.pk,
        NotificationKind.REDEMPTION,
        title.format(n=req.pk),
        body,
    )
    audience = _unique(
        [*recipients, _active(req.initiated_by), _employee_user(req.rm), *_handlers(), actor]
    )
    _signal(
        audience,
        REQUEST_EVENT,
        {"request": req.pk, "execution": None},
        client_id=req.client_id,
    )


def execution_event(ex, actor, name, event) -> None:
    """After an execution transition was written."""
    if not enabled():
        return
    req = ex.request
    if name in EXECUTION_MATRIX:
        title, line, roles = EXECUTION_MATRIX[name]
        responsible = _employee_user(req.client.assigned_rm) if req.client.assigned_rm_id else None
        rm = _employee_user(req.rm)
        people = {
            "recorder": [_active(ex.submitted_by)],
            "verifier": [_active(ex.verified_by)],
            "initiator": [_active(req.initiated_by)],
            "rm": [rm],
            "handlers": _handlers(),
        }
        recipients = _unique(u for role in roles for u in people[role])
        if name == "execution_verified" and responsible is not None:
            # the responsible RM is told by the portfolio-update notification (package 3)
            recipients = [u for u in recipients if u.pk != responsible.pk]
        body = f"{_label(req.client)}: {line.format(amount=_money(ex.amount))}"
        _notify(
            [u for u in recipients if actor is None or u.pk != actor.pk],
            "ex",
            event.pk,
            NotificationKind.REDEMPTION,
            title.format(n=req.pk),
            body,
        )
    else:
        recipients = []
    audience = _unique(
        [
            *recipients,
            _active(req.initiated_by),
            _employee_user(req.rm),
            _active(ex.submitted_by),
            *_handlers(),
            actor,
        ]
    )
    _signal(
        audience,
        REQUEST_EVENT,
        {"request": req.pk, "execution": ex.pk},
        client_id=req.client_id,
    )


# --- portfolio updates --------------------------------------------------------------------------


def _manager_user(obligation, may_open):
    manager = obligation.responsible_rm.reporting_manager
    user = _employee_user(manager)
    return user if user is not None and may_open(user, obligation) else None


def portfolio_event(obligation, action, actor, event) -> None:
    """After a portfolio-update event row was written (`action` without the "pu." prefix)."""
    if not enabled() or action not in PORTFOLIO_SIGNALS:
        return
    from .portfolio_reminders import _can_open  # lazy: reminders import this module

    responsible = _employee_user(obligation.responsible_rm)
    manager = _manager_user(obligation, _can_open)
    previous = None
    if action == "responsibility_transferred":
        from apps.org.models import Employee

        old = (event.details or {}).get("from_rm")
        previous = _employee_user(Employee.objects.select_related("user").filter(pk=old).first())
        if previous is not None and (actor is None or previous.pk != actor.pk):
            _notify(
                [previous],
                "pu",
                event.pk,
                NotificationKind.PORTFOLIO_UPDATE,
                f"Portfolio update moved: {_label(obligation.client)}",
                "The client was reassigned, so its open portfolio update is no longer yours.",
            )
    notice = PORTFOLIO_NOTICES.get(action)
    if notice is not None:
        title, line, who = notice
        target = responsible if who == "responsible" else manager
        if target is not None and (actor is None or target.pk != actor.pk):
            label = _label(obligation.client)
            _notify(
                [target],
                "pu",
                event.pk,
                NotificationKind.PORTFOLIO_UPDATE,
                title.format(client=label),
                line.format(client=label),
            )
    _signal(
        _unique([responsible, manager, previous, actor]),
        PORTFOLIO_EVENT,
        {"obligation": obligation.pk},
        client_id=obligation.client_id,
    )


def portfolio_changed(obligation, extra_users=()) -> None:
    """A signal without a new event row (a reminder or escalation was sent)."""
    if not enabled():
        return
    from .portfolio_reminders import _can_open

    _signal(
        _unique(
            [
                _employee_user(obligation.responsible_rm),
                _manager_user(obligation, _can_open),
                *extra_users,
            ]
        ),
        PORTFOLIO_EVENT,
        {"obligation": obligation.pk},
        client_id=obligation.client_id,
    )
