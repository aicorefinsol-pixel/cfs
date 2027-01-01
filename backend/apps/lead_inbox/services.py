"""Which leads count for a user, which of those are unread, and marking one read.

Every queryset starts from the same selectors the lead lists and detail pages use, so a count can
never include a lead the user cannot open."""

from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.leads import perms as lead_perms
from apps.leads import selectors as lead_selectors
from apps.leads.errors import LeadNotFound
from apps.leads.models import Lead
from apps.sourcing import access, lead_lists
from apps.sourcing import services as sourcing
from apps.sourcing.models import OPEN_STATUSES, Product, SourcedProspect, SourcingAssignment

from .models import LeadReadReceipt


def eligible_dm(user):
    """An RM's marketing leads: exactly the Assigned Leads list (own, open, not in the pipeline)."""
    if not user.has_perm(lead_perms.WORK_OWN_LEADS):
        return Lead.objects.none()
    return lead_selectors.rm_assigned_leads(user)


def eligible_business(user):
    """Open business leads. Admin: all. Everyone else: their Received list, where an unassigned
    queue lead counts only if this user may claim or assign it."""
    if access.is_admin(user):
        return SourcedProspect.objects.filter(status__in=OPEN_STATUSES)
    me = access.employee_of(user)
    if me is None:
        return SourcedProspect.objects.none()
    qs = lead_lists.queryset(user, "received").filter(status__in=OPEN_STATUSES)
    actionable = Q(processing_employee=me) | Q(assigned_rm=me)
    # The Received list already limits queue rows to the user's own department. Loan and
    # Operations members may claim from it; Insurance cannot be claimed, only assigned by the
    # Insurance Manager.
    queue = Q(processing_employee__isnull=True)
    if not access.can_assign(user, Product.INSURANCE):
        queue &= ~Q(product=Product.INSURANCE)
    return qs.filter(actionable | queue)


def unread_dm(user):
    seen = LeadReadReceipt.objects.filter(
        user=user, dm_lead=OuterRef("pk"), read_at__gte=OuterRef("mine_since")
    )
    return (
        eligible_dm(user)
        .annotate(mine_since=Coalesce("assigned_at", "created_at"))
        .exclude(Exists(seen))
    )


def unread_business(user):
    """A lead is unread until opened, and becomes unread again if someone else assigns it to the
    user after that."""
    since = F("created_at")
    me = access.employee_of(user)
    if me is not None:
        assigned = (
            SourcingAssignment.objects.filter(prospect=OuterRef("pk"), employee=me)
            .exclude(assigned_by=user)  # claiming a lead you already read does not flag it again
            .order_by("-assigned_at")
            .values("assigned_at")[:1]
        )
        since = Coalesce(Subquery(assigned), "created_at")
    seen = LeadReadReceipt.objects.filter(
        user=user, prospect=OuterRef("pk"), read_at__gte=OuterRef("mine_since")
    )
    return eligible_business(user).annotate(mine_since=since).exclude(Exists(seen))


def summary(user) -> dict:
    dm = list(unread_dm(user).order_by("pk").values_list("pk", flat=True))
    business = list(unread_business(user).order_by("pk").values_list("pk", flat=True))
    return {
        "total": len(dm) + len(business),
        "dm": len(dm),
        "business": len(business),
        "dm_ids": dm,
        "business_ids": business,
    }


def mark_dm_read(user, lead_id: int) -> None:
    lead = lead_selectors.rm_leads(user).filter(pk=lead_id).first()
    if lead is None:
        raise LeadNotFound()
    LeadReadReceipt.objects.update_or_create(
        user=user, dm_lead=lead, defaults={"read_at": timezone.now()}
    )


def mark_business_read(user, prospect_id: int) -> None:
    prospect = sourcing.get_visible(user, prospect_id)  # 404 when not visible
    LeadReadReceipt.objects.update_or_create(
        user=user, prospect=prospect, defaults={"read_at": timezone.now()}
    )
