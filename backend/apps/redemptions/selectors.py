"""Read helpers: the amounts of a request, kept apart (owner decision D15).

requested - what the client asked for;  approved - what Operations approved (never above
requested);  reserved - RECORDED + VERIFIED executions (they reserve the approved amount);
verified - VERIFIED executions only: the ACTUAL, confirmed outflow;  pending - reserved but not yet
verified;  remaining - approved minus reserved. Requested and approved amounts are never outflow.
"""

from decimal import Decimal

from django.conf import settings
from django.db.models import Q, Sum

from apps.clients import confidentiality
from apps.clients import perms as client_perms

from . import access
from .models import ExecutionStatus, PortfolioUpdateObligation, RedemptionExecution

ZERO = Decimal("0.00")


def _total(request, statuses) -> Decimal:
    value = RedemptionExecution.objects.filter(request=request, status__in=statuses).aggregate(
        total=Sum("amount")
    )["total"]
    return (value or ZERO).quantize(Decimal("0.01"))


def reserved_total(request) -> Decimal:
    return _total(request, (ExecutionStatus.RECORDED, ExecutionStatus.VERIFIED))


def verified_outflow_total(request) -> Decimal:
    """The only executed amount that counts as outflow: VERIFIED executions."""
    return _total(request, (ExecutionStatus.VERIFIED,))


def amounts(request) -> dict:
    reserved, verified = reserved_total(request), verified_outflow_total(request)
    approved = request.approved_amount
    return {
        "requested": request.requested_amount,
        "approved": approved,
        "reserved": reserved,
        "verified": verified,
        "pending": reserved - verified,
        "remaining": None if approved is None else approved - reserved,
    }


def visible_portfolio_updates(user):
    """Portfolio update obligations the user may read (server-side; everyone else sees none):
    the responsible RM; the RM's reporting manager and the configured designated Operations
    Manager (the escalation recipients); holders of clients.view_all_clients (Admin, Boss, MIS);
    and the Operations handlers of redemptions. HR and other roles see none."""
    qs = PortfolioUpdateObligation.objects.select_related("client", "responsible_rm")
    if user is None or not user.is_authenticated or not user.is_active:
        return qs.none()
    qs = confidentiality.hide(qs, user)
    if user.has_perm(client_perms.VIEW_ALL_CLIENTS) or access.is_handler(user):
        return qs
    employee = access.employee_of(user)
    if employee is None or not employee.is_active:
        return qs.none()
    designated = (getattr(settings, "REDEMPTION_PORTFOLIO_OPS_MANAGER_EMAIL", "") or "").strip()
    if designated and (employee.email or "").lower() == designated.lower():
        return qs
    return qs.filter(Q(responsible_rm=employee) | Q(responsible_rm__reporting_manager=employee))


def portfolio_update_row(obligation, today) -> dict:
    """One obligation as the API / Action Center show it: the client, the responsible RM, what is
    outstanding, and where the reminder clock stands (read-only; nothing is recorded)."""
    from .models import ItemStatus, PortfolioUpdateItem
    from .portfolio_reminders import progress

    items = PortfolioUpdateItem.objects.filter(obligation=obligation)
    pending = items.filter(status=ItemStatus.PENDING)
    return {
        "id": obligation.pk,
        "kind": obligation.kind,
        "status": obligation.status,
        "client": {
            "id": obligation.client_id,
            "code": obligation.client.client_code,
            "name": obligation.client.name,
        },
        "responsible_rm": {
            "id": obligation.responsible_rm_id,
            "name": obligation.responsible_rm.full_name,
        },
        "pending_items": pending.count(),
        "covered_items": items.filter(status=ItemStatus.COVERED).count(),
        "outstanding_amount": pending.aggregate(total=Sum("amount"))["total"] or ZERO,
        "next_followup_on": obligation.next_followup_on,
        "unable_reason": obligation.unable_reason,
        "opened_at": obligation.opened_at,
        "closed_at": obligation.closed_at,
        "version": obligation.version,
        **progress(obligation, today),
    }
