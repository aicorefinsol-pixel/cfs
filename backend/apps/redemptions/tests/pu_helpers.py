"""Builders for the Phase 5 step 2 tests: real services only (redemptions, portfolio reviews).
Time is controlled with time_machine so that "submitted strictly after verified" never depends on
the 15.6 ms Windows clock tick: each step runs `at(hours)` after a fixed base instant."""

from datetime import UTC, datetime, timedelta

import time_machine
from django.utils import timezone

from apps.clients import portfolio
from apps.clients.tests.workflow import final_admin
from apps.redemptions import portfolio_updates, services
from apps.redemptions.models import PortfolioUpdateItem, PortfolioUpdateObligation
from apps.redemptions.tests.exec_helpers import rec, verify

BASE = datetime(2026, 11, 20, 4, 30, tzinfo=UTC)  # 10:00 IST


def at(hours=0.0):
    return time_machine.travel(BASE + timedelta(hours=hours), tick=False)


def approved_request_for(rm_emp, client, approver, *, category="LUMPSUM_MF", amount="100000"):
    req = services.create_request(
        actor=rm_emp.user, client_id=client.pk, product_category=category, requested_amount=amount
    )
    return services.approve(
        actor=approver, request_id=req.pk, version=req.version, approved_amount=amount
    )


def verified_execution(
    rm_emp, client, handlers, ref, *, amount="40000", category="LUMPSUM_MF", req=None
):
    """Request -> approve (handler a) -> record (b) -> verify (c): three different people."""
    first, second, third = handlers
    req = req or approved_request_for(rm_emp, client, first, category=category)
    return verify(third, rec(second, req, amount, ref))


def item_of(execution, kind="REDEMPTION_UPDATE"):
    return PortfolioUpdateItem.objects.get(execution=execution, kind=kind)


def open_obligation(client, kind="REDEMPTION_UPDATE"):
    return PortfolioUpdateObligation.objects.filter(
        client=client, kind=kind, status__in=("OPEN", "UNABLE")
    ).first()


def line(**over):
    base = {
        "metric": "AUM",
        "state": "KNOWN",
        "amount": "4500000.00",
        "as_of_date": timezone.localdate(),
        "reason": "Client redeemed part of the holding",
        "evidence_reference": "Call note, client confirmation",
    }
    base.update(over)
    return base


def draft_review(rm_user, client, declared=(), *, lines=None, no_change=False):
    """Create a review, declare `declared` ([(item, evidence), ...]), save the draft lines."""
    review = portfolio.create_review(
        actor=rm_user, client_id=client.pk, review_date=timezone.localdate()
    )
    if declared:
        portfolio_updates.declare_items(
            actor=rm_user,
            review_id=review.pk,
            declarations=[
                {"item": item.pk, "evidence_reference": evidence} for item, evidence in declared
            ],
        )
    draft = review.revisions.get(status="DRAFT")
    portfolio.save_draft(
        actor=rm_user,
        review_id=review.pk,
        version=draft.version,
        lines=lines or [],
        confirms_no_change=no_change,
    )
    review.refresh_from_db()
    return review


def submit(rm_user, review):
    portfolio.submit_review(actor=rm_user, review_id=review.pk, version=review.version)
    review.refresh_from_db()
    return review


def approve(review, admin=None):
    portfolio.decide_review(
        actor=admin or final_admin(),
        review_id=review.pk,
        decision="APPROVED",
        remarks="Reviewed and accepted",
        version=review.version,
    )
    review.refresh_from_db()
    return review


def return_review(review):
    portfolio.return_review(
        actor=final_admin(),
        review_id=review.pk,
        version=review.version,
        reason="Please update the figure",
        field_comments={"AUM": "Use the confirmed figure"},
    )
    review.refresh_from_db()
    return review


def revise(rm_user, review):
    portfolio.revise_review(actor=rm_user, review_id=review.pk, version=review.version)
    review.refresh_from_db()
    return review.revisions.get(status="DRAFT")
