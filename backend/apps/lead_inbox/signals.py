"""Tell the affected users to re-fetch their unread summary. The event carries no lead data or
count. Sent after commit, best effort: nothing here may fail a lead write. The browser also polls,
so a missed event only delays the badge."""

import logging

from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_save, pre_save

from apps.accounts import roles
from apps.accounts.models import User
from apps.crm.models import Opportunity
from apps.leads.models import Lead
from apps.org.models import Employee
from apps.realtime.events import publish_to_user
from apps.sourcing.models import Product, SourcedProspect

logger = logging.getLogger(__name__)
EVENT = "lead_inbox.changed"

# Only a change in one of these fields can change who sees a lead as unread.
WATCHED = {
    Lead: ("stage", "assigned_rm_id", "assigned_at"),
    SourcedProspect: ("status", "processing_employee_id", "assigned_rm_id"),
    Opportunity: ("stage", "lead_id"),
}


def _remember(sender, instance, raw=False, **kwargs):
    instance._inbox_before = None
    if raw or not settings.LEAD_UNREAD_BADGE_ENABLED or instance.pk is None:
        return
    instance._inbox_before = sender.objects.filter(pk=instance.pk).values(*WATCHED[sender]).first()


def _changed(sender, instance, raw=False, **kwargs):
    if raw or not settings.LEAD_UNREAD_BADGE_ENABLED:
        return
    before = getattr(instance, "_inbox_before", None)
    after = {f: getattr(instance, f) for f in WATCHED[sender]}
    if before == after:
        return
    before = before or {}
    transaction.on_commit(lambda: _publish(sender, before, after, instance))


def _users_of(employee_ids):
    ids = [i for i in employee_ids if i]
    return set(
        Employee.objects.filter(pk__in=ids, is_active=True, user__isnull=False).values_list(
            "user_id", flat=True
        )
    )


def _recipients(sender, before, after, instance) -> set[int]:
    if sender is Lead:
        return _users_of([before.get("assigned_rm_id"), after["assigned_rm_id"]])
    if sender is Opportunity:
        if not after["lead_id"]:
            return set()
        rm = Lead.objects.filter(pk=after["lead_id"]).values_list("assigned_rm_id", flat=True)
        return _users_of(list(rm))
    users = _users_of(
        [
            before.get("processing_employee_id"),
            after["processing_employee_id"],
            before.get("assigned_rm_id"),
            after["assigned_rm_id"],
        ]
    )
    # the department queue: it gained or lost a lead
    if not after["processing_employee_id"] or not before.get("processing_employee_id"):
        queue = Employee.objects.filter(
            department_id=instance.processing_department_id,
            is_active=True,
            user__isnull=False,
        )
        if instance.product == Product.INSURANCE:
            queue = queue.filter(user__groups__name=roles.INSURANCE_MANAGER)
        users |= set(queue.values_list("user_id", flat=True))
    admins = User.objects.filter(groups__name=roles.ADMIN, is_active=True)
    return users | set(admins.values_list("pk", flat=True))


def _publish(sender, before, after, instance):
    try:
        for user_id in _recipients(sender, before, after, instance):
            publish_to_user(user_id, EVENT)
    except Exception:  # best effort, never break the caller
        logger.warning("Unread-lead event not sent.", exc_info=True)


def connect():
    for model in WATCHED:
        uid = f"lead_inbox.{model._meta.label_lower}"
        pre_save.connect(_remember, sender=model, dispatch_uid=f"{uid}.pre")
        post_save.connect(_changed, sender=model, dispatch_uid=f"{uid}.post")
