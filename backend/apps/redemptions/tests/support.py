"""Raw-ORM builders for the DATABASE-level tests. They deliberately bypass any service (none exists
yet) so that the constraints and triggers are what is under test."""

from datetime import date
from decimal import Decimal

from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.crm.models import ProductCategory
from apps.redemptions.models import RedemptionExecution, RedemptionRequest
from apps.redemptions.references import clean_reference, reference_key

PATHS = {  # statuses to walk through, from a fresh SUBMITTED request, to reach each status
    "SUBMITTED": [],
    "RETURNED": ["RETURNED"],
    "APPROVED": ["APPROVED"],
    "REJECTED": ["REJECTED"],
    "CANCELLED": ["CANCELLED"],
    "CLOSED": ["APPROVED", "CLOSED"],
}


def _someone_else(user, *avoid_ids):
    """`user`, unless they are one of the counterparts - the deferred independence rule of
    migration 0003 is checked on every test transaction too (Django checks constraints at the
    end of each test), so raw helpers must not put one login in two roles."""
    from apps.accounts.tests.factories import UserFactory

    return user if user.pk not in avoid_ids else UserFactory()


def new_request(client, rm, user, *, amount="100000.00", source="RM_REQUEST", **extra):
    return RedemptionRequest.objects.create(
        client=client,
        rm=rm,
        product_category=ProductCategory.objects.get(code="LUMPSUM_MF"),
        source=source,
        requested_amount=Decimal(amount),
        request_date=date(2026, 11, 10),
        initiated_by=user,
        **extra,
    )


def move_request(req, status, user, approved=None):
    now = timezone.now()
    fields = {"status": status, "version": req.version + 1}
    if status == "APPROVED":
        fields.update(
            approved_amount=Decimal(approved or req.requested_amount),
            decided_by=_someone_else(user, req.initiated_by_id),
            decided_at=now,
            decision_note="Approved",
        )
    elif status in ("RETURNED", "REJECTED"):
        fields.update(decided_by=user, decided_at=now, decision_note="Reason given")
    elif status in ("CLOSED", "CANCELLED"):
        fields.update(closed_by=user, closed_at=now, close_reason="Reason given")
    RedemptionRequest.objects.filter(pk=req.pk).update(**fields)
    req.refresh_from_db()
    return req


def request_in(status, client, rm, user, **kw):
    req = new_request(client, rm, user, **kw)
    for step in PATHS[status]:
        move_request(req, step, user)
    return req


def approved_request(client, rm, user, amount="100000.00", approved=None, decider=None):
    """An APPROVED request. The approver is a DIFFERENT login than the initiator (committed data
    must satisfy the deferred independence rule of migration 0003) unless one is passed."""
    from apps.accounts.tests.factories import UserFactory

    req = new_request(client, rm, user, amount=amount)
    return move_request(req, "APPROVED", decider or UserFactory(), approved=approved or amount)


def new_execution(req, user, amount="40000.00", ref="UTR 1001", **extra):
    cleaned = clean_reference(ref)
    return RedemptionExecution.objects.create(
        request=req,
        amount=Decimal(amount),
        execution_date=date(2026, 11, 12),
        reference=cleaned,
        reference_key=reference_key(cleaned),
        submitted_by=user,
        **extra,
    )


def move_execution(ex, status, user):
    now = timezone.now()
    fields = {"status": status, "version": ex.version + 1}
    if status in ("VERIFIED", "REJECTED"):
        fields.update(
            verified_by=_someone_else(user, ex.submitted_by_id, ex.request.decided_by_id),
            verified_at=now,
            decision_note="Reason given" if status == "REJECTED" else "",
        )
    elif status == "VOIDED":
        fields.update(
            voided_by=_someone_else(user, ex.verified_by_id),
            voided_at=now,
            void_reason="Reason given",
        )
    RedemptionExecution.objects.filter(pk=ex.pk).update(**fields)
    ex.refresh_from_db()
    return ex


def execution_in(status, req, user, **kw):
    ex = new_execution(req, user, **kw)
    for step in {
        "RECORDED": [],
        "VERIFIED": ["VERIFIED"],
        "REJECTED": ["REJECTED"],
        "VOIDED": ["VERIFIED", "VOIDED"],
    }[status]:
        move_execution(ex, step, user)
    return ex


def refused(callable_):
    """True when the database refused the statement (CHECK, unique index or trigger)."""
    try:
        with transaction.atomic():
            callable_()
    except DatabaseError:
        return True
    return False
