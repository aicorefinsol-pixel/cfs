"""Read side of the portfolio-review declarations (Package 8): which redemption items a review can
declare, and which the current round DOES declare.

Declaring and withdrawing stay in `portfolio_updates.declare_items` / `withdraw_declaration`
(ownership, draft state, same client, PENDING only, evidence, no duplicates). Coverage stays in
`on_review_approved` after the Admin's approval. This module only reads, and only what the caller
may already read: the review through the client visibility rule, the items through
`selectors.visible_portfolio_updates`. No review id, revision id or user id is returned.
"""

from django.db.models import Q
from rest_framework.exceptions import NotFound

from apps.clients import portfolio
from apps.clients import selectors as client_selectors
from apps.clients.models import PortfolioReview, ReviewStatus, RevisionStatus

from . import selectors
from .models import (
    ItemStatus,
    ObligationStatus,
    PortfolioUpdateItem,
    PortfolioUpdateItemDeclaration,
)

OPEN = (ObligationStatus.OPEN, ObligationStatus.UNABLE)


def visible_review(user, review_id) -> PortfolioReview:
    review = PortfolioReview.objects.select_related("client").filter(pk=review_id).first()
    if (
        review is None
        or not client_selectors.visible_clients(user).filter(pk=review.client_id).exists()
    ):
        raise NotFound()
    return review


def current_revision(review):
    """The round the declarations belong to: the open DRAFT, else the latest submitted round."""
    draft = review.revisions.filter(status=RevisionStatus.DRAFT).first()
    return draft or portfolio.latest_revision(review, submitted=True)


def state(user, review) -> dict:
    revision = current_revision(review)
    declared = {}
    if revision is not None:
        declared = dict(
            PortfolioUpdateItemDeclaration.objects.filter(revision=revision).values_list(
                "item_id", "evidence_reference"
            )
        )
    obligations = selectors.visible_portfolio_updates(user).filter(client_id=review.client_id)
    items = (
        PortfolioUpdateItem.objects.filter(obligation__in=obligations)
        .filter(
            Q(status=ItemStatus.PENDING, obligation__status__in=OPEN) | Q(pk__in=list(declared))
        )
        .select_related("obligation", "product_category")
        .order_by("basis_at", "pk")
    )
    can_declare = bool(
        revision is not None
        and revision.status == RevisionStatus.DRAFT
        and review.status in (ReviewStatus.DRAFT, ReviewStatus.RETURNED)
        and portfolio.draft_owner_id(revision, review.client) == user.pk
    )
    return {
        "review_status": review.status,
        "stage": revision.status if revision is not None else "",
        "can_declare": can_declare,
        "items": [
            {
                "id": item.pk,
                "kind": item.obligation.kind,
                "status": item.status,
                "product_category": item.product_category.code,
                "execution_date": item.execution_date,
                "amount": item.amount,
                "reference": item.reference,
                "declared": item.pk in declared,
                "evidence_reference": declared.get(item.pk, ""),
            }
            for item in items
        ],
    }
