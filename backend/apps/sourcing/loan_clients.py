"""Loan Client List (Loan department). Only properly created / linked clients exist here: a
LoanClient row is written solely by validated disbursement evidence (client_services), never from
an unverified prospect. Access: Loan department employees see the clients THEY own; the Loan
manager and Admin see all. Everyone else is refused."""

from django.db import transaction
from django.db.models import Count, DecimalField, Max, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce

from apps.audit.services import record
from apps.core.errors import FieldValidationError

from . import access
from .errors import SourcingDenied, SourcingNotFound, SourcingVersionConflict
from .models import (
    CreditState,
    LoanClient,
    LoanClientEvent,
    LoanClientStatus,
    SourcingEvidence,
    SourcingStatus,
)

ENTITY = "loan_client"


def _require(user):
    if not access.can_view_loan_clients(user):
        raise SourcingDenied()


def _live_loans(client):
    return SourcingEvidence.objects.filter(
        prospect__loan_client=client,
        prospect__status=SourcingStatus.COMPLETED,
        prospect__credit__state=CreditState.CREDITED,
        voided_at__isnull=True,
    )


def visible(user):
    _require(user)
    qs = LoanClient.objects.select_related("owner", "source_employee", "prospect")
    if not access.is_loan_manager(user):
        emp = access.employee_of(user)
        qs = qs.filter(owner=emp)
    return qs


def listing(user, params):
    ev = SourcingEvidence.objects.filter(
        prospect__loan_client=OuterRef("pk"),
        prospect__status=SourcingStatus.COMPLETED,
        prospect__credit__state=CreditState.CREDITED,
        voided_at__isnull=True,
    )
    qs = visible(user).annotate(
        loan_count=Count(
            "loan_prospects",
            filter=Q(loan_prospects__status=SourcingStatus.COMPLETED),
            distinct=True,
        ),
        total_disbursed=Coalesce(
            Subquery(ev.values("prospect__loan_client").annotate(t=Sum("amount")).values("t")[:1]),
            0,
            output_field=DecimalField(max_digits=18, decimal_places=2),
        ),
        last_disbursed_on=Subquery(ev.order_by("-event_date").values("event_date")[:1]),
        last_loan_type=Subquery(ev.order_by("-event_date", "-id").values("category")[:1]),
        last_reference=Subquery(ev.order_by("-event_date", "-id").values("reference")[:1]),
    )
    g = params.get
    if g("status"):
        qs = qs.filter(status=g("status"))
    if g("owner"):
        qs = qs.filter(owner_id=g("owner"))
    if g("source_employee"):
        qs = qs.filter(source_employee_id=g("source_employee"))
    if g("loan_type"):
        qs = qs.filter(
            pk__in=SourcingEvidence.objects.filter(
                product="LOAN", category__icontains=g("loan_type"), voided_at__isnull=True
            ).values("prospect__loan_client_id")
        )
    if g("search"):
        term = g("search").strip()
        digits = "".join(ch for ch in term if ch.isdigit())
        cond = Q(name_key__contains=term.casefold()) | Q(client_code__icontains=term)
        if digits:
            cond |= Q(mobile__contains=digits)
        cond |= Q(
            pk__in=SourcingEvidence.objects.filter(
                product="LOAN", reference__icontains=term, voided_at__isnull=True
            ).values("prospect__loan_client_id")
        )
        qs = qs.filter(cond)
    if g("disbursed_from"):
        qs = qs.filter(
            pk__in=SourcingEvidence.objects.filter(
                product="LOAN", event_date__gte=g("disbursed_from"), voided_at__isnull=True
            ).values("prospect__loan_client_id")
        )
    if g("disbursed_to"):
        qs = qs.filter(
            pk__in=SourcingEvidence.objects.filter(
                product="LOAN", event_date__lte=g("disbursed_to"), voided_at__isnull=True
            ).values("prospect__loan_client_id")
        )
    return qs.order_by("-id")


def get(user, pk) -> LoanClient:
    row = listing(user, {}).filter(pk=pk).first()
    if row is None:
        raise SourcingNotFound()
    return row


def loans_of(client):
    """Each verified loan of the client with its evidence and the original prospect."""
    rows = []
    for ev in (
        _live_loans(client)
        .select_related(
            "prospect", "prospect__source_employee", "prospect__processing_employee", "transaction"
        )
        .order_by("-event_date", "-id")
    ):
        rows.append(ev)
    return rows


def history(client):
    return client.events.select_related("actor").order_by("id")


def _lock(user, pk) -> LoanClient:
    row = visible(user).select_for_update(of=("self",)).filter(pk=pk).first()
    if row is None:
        raise SourcingNotFound()
    return row


def _event(client, action, actor, note="", **changes):
    LoanClientEvent.objects.create(
        client=client, action=action, note=note[:2000], changes=changes, actor=actor
    )


@transaction.atomic
def set_status(*, actor, client_id, version, status, reason=""):
    c = _lock(actor, client_id)
    if c.version != version:
        raise SourcingVersionConflict()
    if status not in LoanClientStatus.values:
        raise FieldValidationError(fields={"status": ["Choose Active, Closed or Inactive."]})
    if status == c.status:
        raise FieldValidationError(fields={"status": ["The client already has this status."]})
    reason = (reason or "").strip()
    if status != LoanClientStatus.ACTIVE and not reason:
        raise FieldValidationError(fields={"reason": ["Give the reason."]})
    old = c.status
    c.status, c.version = status, c.version + 1
    c.save()
    _event(c, "status_changed", actor, reason, **{"from": old, "to": status})
    record(
        action="loan_client.status_changed",
        entity_type=ENTITY,
        entity_id=c.pk,
        actor=actor,
        old={"status": old},
        new={"status": status, "reason": reason},
    )
    return c


@transaction.atomic
def change_owner(*, actor, client_id, version, employee_id, reason=""):
    from apps.org.models import Employee

    if not access.is_loan_manager(actor):
        raise SourcingDenied()
    c = _lock(actor, client_id)
    if c.version != version:
        raise SourcingVersionConflict()
    target = Employee.objects.filter(
        pk=employee_id, is_active=True, department__code="LOAN"
    ).first()
    if target is None:
        raise FieldValidationError(
            fields={"employee": ["Choose an active Loan department employee."]}
        )
    if target.pk == c.owner_id:
        raise FieldValidationError(fields={"employee": ["This employee already owns the client."]})
    old = c.owner
    c.owner, c.version = target, c.version + 1
    c.save()
    _event(
        c,
        "owner_changed",
        actor,
        reason,
        **{
            "from": old.pk,
            "to": target.pk,
            "from_name": old.full_name,
            "to_name": target.full_name,
        },
    )
    record(
        action="loan_client.owner_changed",
        entity_type=ENTITY,
        entity_id=c.pk,
        actor=actor,
        old={"owner_id": old.pk},
        new={"owner_id": target.pk, "reason": reason},
    )
    return c


@transaction.atomic
def add_note(*, actor, client_id, note):
    c = _lock(actor, client_id)
    note = (note or "").strip()
    if not note:
        raise FieldValidationError(fields={"note": ["Write the note."]})
    _event(c, "note", actor, note)
    return c


def summary(user) -> dict:
    qs = visible(user)
    return {
        "clients": qs.count(),
        "active": qs.filter(status=LoanClientStatus.ACTIVE).count(),
        "last_activity": qs.aggregate(m=Max("updated_at"))["m"],
    }
