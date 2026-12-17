"""Phase 5, step 2 regression: the obligation hooks add work after a verified redemption, but a
verified redemption ALONE never counts as, creates, or resets a portfolio review (R13), never
moves a portfolio value, and never changes the review rules of an ordinary review.

(The exact before/after equality of R01-R16, the KRA preview and the incentives across a full
redemption lifecycle - which now also runs these hooks - is test_regression_numerical.py.)"""

import pytest

from apps.clients import portfolio
from apps.clients.models import PortfolioChange, PortfolioReview, PortfolioValue
from apps.crm import dashboards
from apps.performance import metrics
from apps.redemptions.models import PortfolioUpdateObligation
from apps.redemptions.tests.pu_helpers import (
    approve,
    at,
    draft_review,
    item_of,
    submit,
    verified_execution,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("open_recording")]


def _r13(rm_emp):
    ctx = dashboards.month_context(rm_emp, 2026, 11)
    value = metrics.compute("RM_R13", ctx)
    return value.actual, value.na_reason, value.detail


def test_a_verified_redemption_alone_changes_neither_r13_nor_the_review_cycle(
    kyc_client, rm_emp, ops_a, ops_b, ops_c
):
    with at(0):
        r13_before = _r13(rm_emp)
        due_before = portfolio.review_due_date(kyc_client)
        verified_execution(rm_emp, kyc_client, (ops_a, ops_b, ops_c), "UTR RG1")
        r13_after = _r13(rm_emp)
        due_after = portfolio.review_due_date(kyc_client)
    assert PortfolioUpdateObligation.objects.count() == 1  # the hook did run
    assert r13_after == r13_before and due_after == due_before
    assert PortfolioReview.objects.count() == 0 and PortfolioValue.objects.count() == 0
    assert PortfolioChange.objects.count() == 0


def test_an_approved_linked_review_resets_the_cycle_exactly_like_any_approved_review(
    kyc_client, rm_emp, ops_a, ops_b, ops_c
):
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, (ops_a, ops_b, ops_c), "UTR RG2"))
    with at(1):
        review = draft_review(rm_emp.user, kyc_client, [(item, "Client call note")], no_change=True)
        submit(rm_emp.user, review)
    with at(2):
        approve(review)
        due = portfolio.review_due_date(kyc_client, review.review_date)
    assert due == portfolio.add_months(review.review_date, portfolio.review_cycle_months())


def test_unable_to_assess_and_the_reminders_change_neither_r13_nor_reviews_nor_values(
    kyc_client, rm_emp, ops_a, ops_b, ops_c
):
    """Package 3: marking an obligation unable, resuming it and running the reminder job (any
    number of stages) is not a review: R13, the review cycle and every portfolio value stay put."""
    from datetime import date, datetime

    import time_machine

    from apps.core.timeutils import IST
    from apps.redemptions import portfolio_reminders, portfolio_updates

    with at(0):
        r13_before = _r13(rm_emp)
        due_before = portfolio.review_due_date(kyc_client)
        obligation = item_of(
            verified_execution(rm_emp, kyc_client, (ops_a, ops_b, ops_c), "UTR RG3")
        ).obligation
    with time_machine.travel(datetime(2026, 11, 23, 10, tzinfo=IST), tick=False):
        portfolio_updates.record_unable(
            actor=rm_emp.user,
            obligation_id=obligation.pk,
            reason="Client is travelling",
            next_followup_on=date(2026, 11, 30),
        )
    for day in (30, 1, 8):
        month, number = (11, day) if day == 30 else (12, day)
        portfolio_reminders.run_portfolio_update_reminders(
            now=datetime(2026, month, number, 10, tzinfo=IST)
        )
    with time_machine.travel(datetime(2026, 12, 9, 10, tzinfo=IST), tick=False):
        portfolio_updates.resume_assessment(actor=rm_emp.user, obligation_id=obligation.pk)
    with at(0):
        assert _r13(rm_emp) == r13_before
        assert portfolio.review_due_date(kyc_client) == due_before
    assert PortfolioReview.objects.count() == 0 and PortfolioValue.objects.count() == 0
    assert PortfolioChange.objects.count() == 0
