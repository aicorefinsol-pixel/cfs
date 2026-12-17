"""Phase 5, step 2: coverage through the EXISTING portfolio review and Admin approval -
declarations, evidence rules for redemption-linked reviews only, returned / revised / resubmitted
reviews, items that no earlier review can clear, corrections after a void, and the unchanged
behaviour of every other review. Real services; time is controlled so "strictly after" never
depends on the clock."""

import pytest
from django.db import connection
from django.utils import timezone

from apps.clients import portfolio
from apps.clients.errors import ReviewStateError
from apps.clients.models import PortfolioChange, PortfolioReview, PortfolioValue
from apps.core.errors import FieldValidationError
from apps.redemptions import portfolio_updates
from apps.redemptions.models import (
    PortfolioUpdateItem,
    PortfolioUpdateItemDeclaration,
    PortfolioUpdateObligation,
)
from apps.redemptions.tests.exec_helpers import void
from apps.redemptions.tests.pu_helpers import (
    approve,
    at,
    draft_review,
    item_of,
    line,
    open_obligation,
    return_review,
    revise,
    submit,
    verified_execution,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("open_recording")]
EVIDENCE = "Client call note 21 Nov"


@pytest.fixture
def handlers(ops_a, ops_b, ops_c):
    return ops_a, ops_b, ops_c


@pytest.fixture
def rm(rm_emp):
    return rm_emp.user


def _status(item):
    return PortfolioUpdateItem.objects.get(pk=item.pk).status


def _events(obligation):
    return list(obligation.events.values_list("action", flat=True))


# --- the happy path --------------------------------------------------------------------------


def test_an_approved_review_that_declares_the_item_covers_it_and_resolves_the_obligation(
    kyc_client, rm_emp, rm, handlers
):
    with at(0):
        ex = verified_execution(rm_emp, kyc_client, handlers, "UTR RV1", amount="40000")
        item = item_of(ex)
    with at(1):
        review = draft_review(rm, kyc_client, [(item, EVIDENCE)], lines=[line()])
        submit(rm, review)
    assert _status(item) == "PENDING"  # submitted is not approved
    with at(2):
        approve(review)
    item = PortfolioUpdateItem.objects.get(pk=item.pk)
    ob = PortfolioUpdateObligation.objects.get(pk=item.obligation_id)
    assert item.status == "COVERED" and item.covered_by_review_id == review.pk
    assert item.covered_at is not None
    assert ob.status == "RESOLVED" and ob.closed_at is not None
    assert open_obligation(kyc_client) is None
    assert "pu.item_covered" in _events(ob) and "pu.resolved" in _events(ob)
    # the portfolio changed ONLY through the approved proposal line (the RM's figure), never by
    # subtracting the redemption
    value = PortfolioValue.objects.get(client=kyc_client, metric="AUM")
    assert str(value.amount) == "4500000.00"
    assert PortfolioChange.objects.filter(client=kyc_client).count() == 1


def test_a_no_change_review_with_a_declaration_and_evidence_covers_too(
    kyc_client, rm_emp, rm, handlers
):
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RV2"))
    with at(1):
        review = draft_review(rm, kyc_client, [(item, EVIDENCE)], no_change=True)
        submit(rm, review)
    with at(2):
        approve(review)
    assert _status(item) == "COVERED"
    assert PortfolioValue.objects.count() == 0 and PortfolioChange.objects.count() == 0


def test_an_approved_review_that_declares_nothing_covers_nothing(kyc_client, rm_emp, rm, handlers):
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RV3"))
    with at(1):
        review = draft_review(rm, kyc_client, no_change=True)  # an ordinary review
        submit(rm, review)
    with at(2):
        approve(review)
    assert _status(item) == "PENDING" and open_obligation(kyc_client).status == "OPEN"


def test_a_review_covers_only_the_items_it_declared(kyc_client, rm_emp, rm, handlers):
    with at(0):
        first = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RV4"))
        second = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RV5"))
    with at(1):
        review = draft_review(rm, kyc_client, [(first, EVIDENCE)], no_change=True)
        submit(rm, review)
    with at(2):
        approve(review)
    assert (_status(first), _status(second)) == ("COVERED", "PENDING")
    assert open_obligation(kyc_client).status == "OPEN"  # one item is still owed


def test_a_later_redemption_is_never_cleared_by_an_earlier_review(kyc_client, rm_emp, rm, handlers):
    with at(0):
        first = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RV6"))
    with at(1):
        review = draft_review(rm, kyc_client, [(first, EVIDENCE)], no_change=True)
        submit(rm, review)
    with at(1.5):  # verified AFTER the review was submitted, before it is approved
        second = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RV7"))
    with at(2):
        approve(review)
    assert (_status(first), _status(second)) == ("COVERED", "PENDING")
    assert open_obligation(kyc_client).pk == second.obligation_id
    # the submitted revision cannot take the later item either: it is frozen
    with at(2.5), pytest.raises(ReviewStateError):
        portfolio_updates.declare_items(
            actor=rm,
            review_id=review.pk,
            declarations=[{"item": second.pk, "evidence_reference": EVIDENCE}],
        )


# --- evidence rules apply to redemption-linked reviews only -----------------------------------


def test_a_linked_review_needs_evidence_on_every_proposal_line(kyc_client, rm_emp, rm, handlers):
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RE1"))
    with at(1):
        review = draft_review(
            rm, kyc_client, [(item, EVIDENCE)], lines=[line(evidence_reference="")]
        )
        with pytest.raises(FieldValidationError) as caught:
            submit(rm, review)
    assert "lines.AUM.evidence_reference" in caught.value.fields
    review.refresh_from_db()
    assert review.status == "DRAFT"  # nothing was submitted


def test_an_ordinary_review_needs_no_evidence_exactly_as_before(kyc_client, rm_emp, rm, handlers):
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RE2"))
    with at(1):
        review = draft_review(rm, kyc_client, lines=[line(evidence_reference="")])
        submit(rm, review)  # no declaration: the existing rules only
    review.refresh_from_db()
    assert review.status == "SUBMITTED" and _status(item) == "PENDING"


def test_a_declared_item_that_is_no_longer_pending_blocks_the_submission(
    kyc_client, rm_emp, rm, handlers
):
    with at(0):
        ex = verified_execution(rm_emp, kyc_client, handlers, "UTR RE3")
        keep = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RE4"))
    with at(0.5):
        review = draft_review(
            rm, kyc_client, [(item_of(ex), EVIDENCE), (keep, EVIDENCE)], no_change=True
        )
        void(handlers[1], ex)  # the redemption is voided while the draft is open
    with at(1):
        with pytest.raises(FieldValidationError) as caught:
            submit(rm, review)
        assert "no longer pending" in str(caught.value.fields["declarations"])
        portfolio_updates.withdraw_declaration(
            actor=rm, review_id=review.pk, item_id=item_of(ex).pk
        )
        submit(rm, review)  # fine once the voided item is withdrawn
    with at(2):
        approve(review)
    assert (_status(item_of(ex)), _status(keep)) == ("VOIDED", "COVERED")


def test_declaring_needs_nonblank_evidence_a_pending_item_of_this_client_and_a_draft(
    kyc_client, rm_emp, rm, handlers
):
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RE5"))
    with at(1):
        review = draft_review(rm, kyc_client)
        for evidence in ("", "   "):
            with pytest.raises(FieldValidationError):
                portfolio_updates.declare_items(
                    actor=rm,
                    review_id=review.pk,
                    declarations=[{"item": item.pk, "evidence_reference": evidence}],
                )
        with pytest.raises(FieldValidationError):  # an item that does not exist for this client
            portfolio_updates.declare_items(
                actor=rm,
                review_id=review.pk,
                declarations=[{"item": 999999, "evidence_reference": EVIDENCE}],
            )
        with pytest.raises(FieldValidationError):
            portfolio_updates.declare_items(actor=rm, review_id=review.pk, declarations=[])
        first = portfolio_updates.declare_items(
            actor=rm,
            review_id=review.pk,
            declarations=[{"item": item.pk, "evidence_reference": EVIDENCE}],
        )
        again = portfolio_updates.declare_items(
            actor=rm,
            review_id=review.pk,
            declarations=[{"item": item.pk, "evidence_reference": "Corrected note"}],
        )
    assert first[0].pk == again[0].pk  # one declaration per item and revision
    assert PortfolioUpdateItemDeclaration.objects.get().evidence_reference == "Corrected note"


def test_only_the_drafting_rm_can_declare(kyc_client, rm_emp, rm, rm2_emp, handlers):
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RE6"))
    with at(1):
        review = draft_review(rm, kyc_client)
        from apps.clients.errors import ClientNotAllowed, ClientNotFound

        with pytest.raises((ClientNotAllowed, ClientNotFound)):
            portfolio_updates.declare_items(
                actor=rm2_emp.user,
                review_id=review.pk,
                declarations=[{"item": item.pk, "evidence_reference": EVIDENCE}],
            )
    assert PortfolioUpdateItemDeclaration.objects.count() == 0


# --- returned, revised, resubmitted ------------------------------------------------------------


def _returned_review(kyc_client, rm_emp, rm, handlers, ref):
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, ref))
    with at(1):
        review = draft_review(rm, kyc_client, [(item, EVIDENCE)], lines=[line()])
        submit(rm, review)
    with at(2):
        return_review(review)
    return item, review


def test_a_resubmitted_revision_that_does_not_declare_again_covers_nothing(
    kyc_client, rm_emp, rm, handlers
):
    item, review = _returned_review(kyc_client, rm_emp, rm, handlers, "UTR RR1")
    with at(3):
        draft = revise(rm, review)  # prefilled lines, but NO declarations are carried over
        assert not PortfolioUpdateItemDeclaration.objects.filter(revision=draft).exists()
        submit(rm, review)  # an ordinary review now: the existing rules only
    with at(4):
        approve(review)
    assert _status(item) == "PENDING" and open_obligation(kyc_client).status == "OPEN"


def test_a_resubmitted_revision_that_declares_again_covers_with_its_own_submission_time(
    kyc_client, rm_emp, rm, handlers
):
    item, review = _returned_review(kyc_client, rm_emp, rm, handlers, "UTR RR2")
    with at(3):
        draft = revise(rm, review)
        portfolio_updates.declare_items(
            actor=rm,
            review_id=review.pk,
            declarations=[{"item": item.pk, "evidence_reference": "Updated note after the return"}],
        )
        submit(rm, review)
    with at(4):
        approve(review)
    covered = PortfolioUpdateItem.objects.get(pk=item.pk)
    assert covered.status == "COVERED" and covered.covered_by_review_id == review.pk
    latest = portfolio.latest_revision(review, submitted=True)
    assert latest.number == draft.number == 2
    assert PortfolioUpdateItemDeclaration.objects.filter(item=item).count() == 2  # both kept


def test_a_second_open_review_is_still_refused(kyc_client, rm_emp, rm, handlers):
    item, review = _returned_review(kyc_client, rm_emp, rm, handlers, "UTR RR3")
    with at(3), pytest.raises(ReviewStateError):
        portfolio.create_review(actor=rm, client_id=kyc_client.pk, review_date=timezone.localdate())
    assert PortfolioReview.objects.filter(client=kyc_client).count() == 1


# --- corrections -----------------------------------------------------------------------------


def _covered_item(kyc_client, rm_emp, rm, handlers, ref):
    with at(0):
        ex = verified_execution(rm_emp, kyc_client, handlers, ref)
    with at(1):
        review = draft_review(rm, kyc_client, [(item_of(ex), EVIDENCE)], lines=[line()])
        submit(rm, review)
    with at(2):
        approve(review)
    return ex, review


def test_voiding_a_covered_redemption_opens_a_correction_and_rewrites_nothing(
    kyc_client, rm_emp, rm, handlers
):
    ex, review = _covered_item(kyc_client, rm_emp, rm, handlers, "UTR RC1")
    value_before = PortfolioValue.objects.get(client=kyc_client, metric="AUM").amount
    changes_before = PortfolioChange.objects.count()
    with at(3):
        voided = void(handlers[1], ex)
    original = item_of(ex)
    correction = item_of(ex, "CORRECTION")
    ob = PortfolioUpdateObligation.objects.get(pk=original.obligation_id)
    assert original.status == "COVERED" and ob.status == "RESOLVED"  # history is untouched
    assert PortfolioReview.objects.get(pk=review.pk).status == "APPROVED"
    assert PortfolioValue.objects.get(client=kyc_client, metric="AUM").amount == value_before
    assert PortfolioChange.objects.count() == changes_before
    assert correction.original_item_id == original.pk and correction.status == "PENDING"
    assert correction.basis_at == voided.voided_at and correction.void_reason == voided.void_reason
    assert correction.obligation.kind == "CORRECTION" and correction.obligation.status == "OPEN"
    assert correction.frozen_rm_id == original.frozen_rm_id
    assert open_obligation(kyc_client) is None  # the redemption obligation stays closed
    assert open_obligation(kyc_client, "CORRECTION").pk == correction.obligation_id


def test_a_correction_is_cleared_only_by_a_review_submitted_after_the_void(
    kyc_client, rm_emp, rm, handlers
):
    ex, _ = _covered_item(kyc_client, rm_emp, rm, handlers, "UTR RC2")
    with at(2.5):  # a later, unrelated review, approved BEFORE the void
        other = draft_review(rm, kyc_client, no_change=True)
        submit(rm, other)
    with at(2.75):
        approve(other)
    with at(3):
        void(handlers[1], ex)
    correction = item_of(ex, "CORRECTION")
    assert _status(correction) == "PENDING"  # the earlier review declared nothing
    with at(4):
        review = draft_review(
            rm,
            kyc_client,
            [(correction, "Corrected figure confirmed")],
            lines=[line(amount="4200000.00")],
        )
        submit(rm, review)
    with at(5):
        approve(review)
    cleared = PortfolioUpdateItem.objects.get(pk=correction.pk)
    assert cleared.status == "COVERED" and cleared.covered_by_review_id == review.pk
    assert cleared.obligation.status == "RESOLVED"
    assert cleared.basis_at < portfolio.latest_revision(review, submitted=True).submitted_at


def test_voiding_after_a_review_declared_it_but_before_approval_leaves_it_uncovered(
    kyc_client, rm_emp, rm, handlers
):
    with at(0):
        ex = verified_execution(rm_emp, kyc_client, handlers, "UTR RC3")
    with at(1):
        review = draft_review(rm, kyc_client, [(item_of(ex), EVIDENCE)], no_change=True)
        submit(rm, review)
    with at(1.5):
        void(handlers[1], ex)  # voided while the declaring review awaits its decision
    with at(2):
        approve(review)
    item = item_of(ex)
    assert item.status == "VOIDED"  # never silently covered
    assert PortfolioUpdateObligation.objects.get(pk=item.obligation_id).status == "CANCELLED"
    assert not PortfolioUpdateItem.objects.filter(kind="CORRECTION").exists()


def test_two_covered_executions_voided_share_one_correction_obligation(
    kyc_client, rm_emp, rm, handlers
):
    with at(0):
        first = verified_execution(rm_emp, kyc_client, handlers, "UTR RC4")
        second = verified_execution(rm_emp, kyc_client, handlers, "UTR RC5")
    with at(1):
        review = draft_review(
            rm,
            kyc_client,
            [(item_of(first), EVIDENCE), (item_of(second), EVIDENCE)],
            no_change=True,
        )
        submit(rm, review)
    with at(2):
        approve(review)
    with at(3):
        void(handlers[1], first)
        void(handlers[1], second)
    corrections = PortfolioUpdateItem.objects.filter(kind="CORRECTION")
    assert corrections.count() == 2
    assert corrections.values("obligation").distinct().count() == 1


def test_nothing_in_the_flow_writes_outside_the_approved_proposal(kyc_client, rm_emp, rm, handlers):
    """No path deducts a redemption: with a no-change review the portfolio tables stay empty."""
    with at(0):
        ex = verified_execution(rm_emp, kyc_client, handlers, "UTR RC6", amount="90000")
    with at(1):
        review = draft_review(rm, kyc_client, [(item_of(ex), EVIDENCE)], no_change=True)
        submit(rm, review)
    with at(2):
        approve(review)
    with connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM clients_portfolio_value")
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT count(*) FROM clients_portfolio_change")
        assert cur.fetchone()[0] == 0
