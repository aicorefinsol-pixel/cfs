"""Test helpers for the Release B portfolio review workflow (30 Oct 2026).

Existing tests that need an APPROVED review, or an official portfolio value, now reach it the way
production does: the proposer submits and a non-Boss Admin recommends and approves
(Admin-only workflow). Only
`set_official` writes an official value directly (through the same internal function the final
approval uses), to set up a starting state; it is test infrastructure, never an API path."""

from django.contrib.auth.models import Group
from django.db import transaction

from apps.accounts import roles
from apps.accounts.tests.factories import UserFactory
from apps.clients import portfolio
from apps.clients.models import Client


def final_admin(email="final-admin@example.com"):
    """An Admin who does NOT hold the Boss role: the final portfolio approver."""
    from django.contrib.auth import get_user_model

    user = get_user_model().objects.filter(email=email).first() or UserFactory(email=email)
    user.groups.set(Group.objects.filter(name=roles.ADMIN))
    return user


def submit_unchanged(actor, review):
    """Submit a review that changes no value (explicitly confirmed)."""
    return portfolio.submit_review(
        actor=actor, review_id=review.pk, version=review.version, confirms_no_change=True
    )


def recommend_and_decide(
    review, *, boss=None, admin=None, decision="APPROVED", remarks="Reviewed and confirmed"
):
    """Single-Admin workflow: the Admin decides a SUBMITTED review directly (name kept so older
    callers keep working). REJECTED is not available on a submitted review any more, so such a
    caller's review is first put in the legacy RECOMMENDED state (what in-flight data looks
    like)."""
    admin = admin or final_admin()
    if decision == "REJECTED":
        legacy_recommend(review, admin)
        review.refresh_from_db()
    return portfolio.decide_review(
        actor=admin, review_id=review.pk, decision=decision, remarks=remarks, version=review.version
    )


def legacy_recommend(review, admin):
    """Put a SUBMITTED review into the legacy RECOMMENDED state, as reviews recommended before the
    single-Admin workflow are (the retired service step is bypassed on purpose)."""
    from apps.clients.models import DecisionAction, DecisionStage, PortfolioReviewDecision

    review.refresh_from_db()
    PortfolioReviewDecision.objects.create(
        review=review,
        revision=portfolio.latest_revision(review, submitted=True),
        stage=DecisionStage.ADMIN,
        action=DecisionAction.RECOMMEND,
        actor=admin,
        comment="Recommended before the single-Admin workflow",
        observed_portfolio_version=portfolio.portfolio_version(review.client),
    )
    review.status = "RECOMMENDED"
    review.version += 1
    review.save()
    return review


def set_official(
    client,
    metric,
    *,
    actor,
    state="KNOWN",
    amount=None,
    as_of_date,
    frequency="",
    reason="Test set-up: starting value",
):
    """TEST INFRASTRUCTURE ONLY: an official value as an approved proposal would write it."""
    with transaction.atomic():
        locked = Client.objects.select_for_update().get(pk=client.pk)
        return portfolio._apply_value(
            actor=actor,
            client=locked,
            metric=metric,
            state=state,
            as_of_date=as_of_date,
            reason=reason,
            amount=amount,
            frequency=frequency,
        )
