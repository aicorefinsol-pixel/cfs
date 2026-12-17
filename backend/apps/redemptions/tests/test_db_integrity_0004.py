"""Migration 0004 (portfolio update obligations) at the raw database level: every constraint and
trigger is exercised with raw ORM statements, so only the database can be what refuses. Nothing
here uses a service (none exists yet in this step).

Timestamps: a "different" value is never built with timezone.now() (on Windows the system clock
ticks every 15.6 ms, so it can equal the stored value); it is a fixed instant or the stored value
plus an explicit offset."""

import re
from datetime import UTC, date, datetime, timedelta

import pytest
import time_machine
from django.db import DatabaseError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from apps.accounts import roles
from apps.accounts.tests.factories import UserFactory
from apps.clients.models import Client, PortfolioReview, PortfolioReviewRevision
from apps.redemptions.models import (
    PortfolioUpdateEvent,
    PortfolioUpdateItem,
    PortfolioUpdateItemDeclaration,
    PortfolioUpdateObligation,
)
from apps.redemptions.tests.support import (
    approved_request,
    execution_in,
    move_execution,
    new_execution,
    refused,
)
from tests.db_isolation import assert_isolated_test_database

pytestmark = pytest.mark.django_db

TABLES = (
    "redemptions_pu_obligation",
    "redemptions_pu_item",
    "redemptions_pu_declaration",
    "redemptions_pu_event",
)
REDEMPTION, CORRECTION = "REDEMPTION_UPDATE", "CORRECTION"
LATER = date(2026, 12, 1)
LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)  # differs from any stored timestamp
SECOND = timedelta(seconds=1)
MICROSECOND = timedelta(microseconds=1)


@pytest.fixture
def ops(make_user):
    return make_user(roles.EMPLOYEE, email="ops-0004@example.com")


@pytest.fixture
def other_client(assigned_lead, convert, client_obj):
    """A second converted client (the first one is `client_obj`), assigned to the same RM."""
    lead = assigned_lead(phone="+91 98111 22233", email="bela@example.com")
    response = convert(lead, mobile="+91 98111 22233", name="Bela Rao", email="bela@example.com")
    assert response.status_code == 201, response.content
    return Client.objects.exclude(pk=client_obj.pk).get()


# --- builders (raw ORM; the triggers decide) -------------------------------------------------


def refused_with(callable_, pattern):
    """True when the database refused the statement AND its message matches `pattern`."""
    try:
        with transaction.atomic():
            callable_()
    except DatabaseError as error:
        return re.search(pattern, str(error)) is not None
    return False


def make_obligation(client, rm, kind=REDEMPTION, **extra):
    return PortfolioUpdateObligation.objects.create(
        client=client, kind=kind, responsible_rm=rm, **extra
    )


def make_item(obligation, execution, **over):
    request = execution.request
    kind = over.get("kind", REDEMPTION)
    fields = dict(
        obligation=obligation,
        kind=kind,
        execution=execution,
        request=request,
        product_category=request.product_category,
        amount=execution.amount,
        execution_date=execution.execution_date,
        reference=execution.reference,
        verified_at=execution.verified_at,
        frozen_rm=request.rm,
        basis_at=execution.verified_at if kind == REDEMPTION else execution.voided_at,
    )
    fields.update(over)
    return PortfolioUpdateItem.objects.create(**fields)


def make_review(client, user):
    return PortfolioReview.objects.create(
        client=client, review_date=date(2026, 11, 2), created_by=user
    )


def make_revision(review, user, number=1):
    return PortfolioReviewRevision.objects.create(review=review, number=number, created_by=user)


def submit_revision(revision, user, at):
    PortfolioReviewRevision.objects.filter(pk=revision.pk).update(
        status="SUBMITTED", submitted_by=user, submitted_at=at, base_portfolio_version=0
    )
    revision.refresh_from_db()
    return revision


def set_review(review, status, user, at):
    fields = {"status": status, "submitted_by": user, "submitted_at": at}
    if status == "APPROVED":
        fields.update(decided_by=user, decided_at=at, decision_remarks="Accepted")
    PortfolioReview.objects.filter(pk=review.pk).update(**fields)
    review.refresh_from_db()
    return review


def declare(item, revision, user, evidence="Client call note 12 Nov"):
    return PortfolioUpdateItemDeclaration.objects.create(
        item=item, revision=revision, evidence_reference=evidence, declared_by=user
    )


def approved_review(client, user, items, *, delta=SECOND, evidence="Client call note 12 Nov"):
    """An APPROVED review of `client` whose single submitted revision declares every item and was
    submitted `delta` after the LATEST basis time of those items."""
    review = make_review(client, user)
    revision = make_revision(review, user)
    for item in items:
        declare(item, revision, user, evidence)
    at = max(i.basis_at for i in items) + delta
    submit_revision(revision, user, at)
    return set_review(review, "APPROVED", user, at)


def cover(item, review):
    PortfolioUpdateItem.objects.filter(pk=item.pk).update(
        status="COVERED", covered_by_review=review, covered_at=timezone.now()
    )


def cover_properly(client, user, item):
    """Cover `item` the way the rules demand: an approved review that declares it, later."""
    review = approved_review(client, user, [item])
    cover(item, review)
    return review


def void_item(item, reason="Execution voided"):
    PortfolioUpdateItem.objects.filter(pk=item.pk).update(
        status="VOIDED", voided_at=timezone.now(), void_reason=reason
    )


def verified(client, rm, ops, ref, status="VERIFIED"):
    req = approved_request(client, rm, ops)
    return execution_in(status, req, ops, ref=ref)


def update(model, row, **fields):
    return lambda: model.objects.filter(pk=row.pk).update(**fields)


def obligation_in(status, client, rm, kind=REDEMPTION):
    ob = make_obligation(client, rm, kind)
    if status == "UNABLE":
        update(
            PortfolioUpdateObligation,
            ob,
            status="UNABLE",
            unable_reason="Client away",
            next_followup_on=LATER,
        )()
    elif status == "CANCELLED":
        update(
            PortfolioUpdateObligation,
            ob,
            status="CANCELLED",
            cancel_reason="No longer needed",
            closed_at=timezone.now(),
        )()
    return PortfolioUpdateObligation.objects.get(pk=ob.pk)


def target_fields(status):
    return {
        "OPEN": {"status": "OPEN"},
        "UNABLE": {"status": "UNABLE", "unable_reason": "Client away", "next_followup_on": LATER},
        "RESOLVED": {"status": "RESOLVED", "closed_at": timezone.now()},
        "CANCELLED": {
            "status": "CANCELLED",
            "cancel_reason": "No longer needed",
            "closed_at": timezone.now(),
        },
    }[status]


# --- obligation: uniqueness and state checks -------------------------------------------------


def test_only_one_open_or_unable_obligation_per_client_and_kind(client_obj, rm_emp):
    first = make_obligation(client_obj, rm_emp)
    assert refused(lambda: make_obligation(client_obj, rm_emp))
    update(
        PortfolioUpdateObligation,
        first,
        status="UNABLE",
        unable_reason="Client away",
        next_followup_on=LATER,
    )()
    assert refused(lambda: make_obligation(client_obj, rm_emp))  # UNABLE is still open
    assert make_obligation(client_obj, rm_emp, CORRECTION).pk  # another kind is independent
    update(
        PortfolioUpdateObligation,
        first,
        status="CANCELLED",
        cancel_reason="No longer needed",
        closed_at=timezone.now(),
    )()
    assert make_obligation(client_obj, rm_emp).pk  # a closed one frees the slot


def test_two_clients_each_have_their_own_open_obligation(client_obj, other_client, rm_emp):
    assert make_obligation(client_obj, rm_emp).pk and make_obligation(other_client, rm_emp).pk


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "OTHER"},
        {"status": "PAUSED"},
    ],
)
def test_unknown_kind_or_status_is_refused(client_obj, rm_emp, fields):
    assert refused(
        lambda: PortfolioUpdateObligation.objects.create(
            **{"client": client_obj, "kind": REDEMPTION, "responsible_rm": rm_emp, **fields}
        )
    )


@pytest.mark.parametrize(
    "fields, ok",
    [
        ({"unable_reason": "Client away", "next_followup_on": LATER}, True),
        ({"unable_reason": "", "next_followup_on": LATER}, False),
        ({"unable_reason": "   ", "next_followup_on": LATER}, False),  # whitespace is not a reason
        ({"unable_reason": "Client away", "next_followup_on": None}, False),
    ],
)
def test_unable_needs_a_nonblank_reason_and_a_follow_up_date(client_obj, rm_emp, fields, ok):
    ob = make_obligation(client_obj, rm_emp)
    result = refused(update(PortfolioUpdateObligation, ob, status="UNABLE", **fields))
    assert result is (not ok)


@pytest.mark.parametrize(
    "reason, closed, ok",
    [
        ("No longer needed", True, True),
        ("", True, False),
        ("   ", True, False),
        ("No longer needed", False, False),
    ],
)
def test_cancelled_needs_a_nonblank_reason_and_a_closing_time(
    client_obj, rm_emp, reason, closed, ok
):
    ob = make_obligation(client_obj, rm_emp)
    result = refused(
        update(
            PortfolioUpdateObligation,
            ob,
            status="CANCELLED",
            cancel_reason=reason,
            closed_at=timezone.now() if closed else None,
        )
    )
    assert result is (not ok)


def test_closing_time_matches_the_status(client_obj, rm_emp):
    ob = make_obligation(client_obj, rm_emp)
    assert refused(update(PortfolioUpdateObligation, ob, closed_at=timezone.now()))  # open + closed
    assert refused(
        lambda: PortfolioUpdateObligation.objects.filter(pk=ob.pk).update(
            status="CANCELLED", cancel_reason="No longer needed"
        )
    )  # cancelled without closed_at


# --- obligation: transitions and frozen columns ----------------------------------------------


def test_a_new_obligation_must_start_open(client_obj, rm_emp):
    assert refused(
        lambda: PortfolioUpdateObligation.objects.create(
            client=client_obj,
            kind=REDEMPTION,
            responsible_rm=rm_emp,
            status="UNABLE",
            unable_reason="Client away",
            next_followup_on=LATER,
        )
    )


@pytest.mark.parametrize(
    "old, new, ok",
    [
        ("OPEN", "UNABLE", True),
        ("OPEN", "CANCELLED", True),
        ("OPEN", "RESOLVED", False),
        ("UNABLE", "OPEN", True),
        ("UNABLE", "CANCELLED", True),
        ("UNABLE", "RESOLVED", False),
    ],
)
def test_open_obligation_transitions_without_any_item(client_obj, rm_emp, old, new, ok):
    """RESOLVED is refused here only because no item is covered; see the next tests."""
    ob = obligation_in(old, client_obj, rm_emp)
    assert refused(update(PortfolioUpdateObligation, ob, **target_fields(new))) is (not ok)


@pytest.mark.parametrize("final", ["CANCELLED"])
@pytest.mark.parametrize("new", ["OPEN", "UNABLE", "RESOLVED", "CANCELLED"])
def test_a_closed_obligation_is_final(client_obj, rm_emp, final, new):
    ob = obligation_in(final, client_obj, rm_emp)
    assert refused(update(PortfolioUpdateObligation, ob, **target_fields(new)))
    assert refused(update(PortfolioUpdateObligation, ob, responsible_rm=rm_emp))


def test_resolving_needs_a_covered_item_and_no_pending_one(client_obj, rm_emp, ops):
    ob = make_obligation(client_obj, rm_emp)
    first = make_item(ob, verified(client_obj, rm_emp, ops, "UTR R1"))
    resolve = update(PortfolioUpdateObligation, ob, **target_fields("RESOLVED"))
    assert refused(resolve)  # only a pending item
    cover_properly(client_obj, ops, first)
    second = make_item(ob, verified(client_obj, rm_emp, ops, "UTR R2"))
    assert refused(resolve)  # one covered but one still pending
    cover_properly(client_obj, ops, second)
    assert not refused(resolve)
    assert PortfolioUpdateObligation.objects.get(pk=ob.pk).status == "RESOLVED"
    for new in ("OPEN", "UNABLE", "CANCELLED", "RESOLVED"):  # RESOLVED is final too
        assert refused(update(PortfolioUpdateObligation, ob, **target_fields(new)))


def test_cancelling_is_refused_with_a_pending_or_a_covered_item(client_obj, rm_emp, ops):
    ob = make_obligation(client_obj, rm_emp)
    item = make_item(ob, verified(client_obj, rm_emp, ops, "UTR C1"))
    cancel = update(PortfolioUpdateObligation, ob, **target_fields("CANCELLED"))
    assert refused(cancel)  # pending
    cover_properly(client_obj, ops, item)
    assert refused(cancel)  # covered


def test_cancelling_is_allowed_when_every_item_was_voided(client_obj, rm_emp, ops):
    ob = make_obligation(client_obj, rm_emp)
    ex = verified(client_obj, rm_emp, ops, "UTR C2")
    item = make_item(ob, ex)
    move_execution(ex, "VOIDED", ops)
    void_item(item)
    assert not refused(update(PortfolioUpdateObligation, ob, **target_fields("CANCELLED")))


def test_identity_columns_are_frozen_but_the_responsible_rm_moves(
    client_obj, other_client, rm_emp, rm2_emp
):
    ob = make_obligation(client_obj, rm_emp)
    assert refused(update(PortfolioUpdateObligation, ob, client=other_client))
    assert refused(update(PortfolioUpdateObligation, ob, kind=CORRECTION))
    assert refused(update(PortfolioUpdateObligation, ob, opened_at=LONG_AGO))
    assert not refused(update(PortfolioUpdateObligation, ob, responsible_rm=rm2_emp, version=2))


def test_an_obligation_cannot_be_deleted(client_obj, rm_emp):
    ob = make_obligation(client_obj, rm_emp)
    assert refused(lambda: PortfolioUpdateObligation.objects.filter(pk=ob.pk).delete())


# --- item: uniqueness, copy of the execution, frozen identity --------------------------------


def test_one_item_per_execution_and_kind(client_obj, rm_emp, ops):
    ob = make_obligation(client_obj, rm_emp)
    ex = verified(client_obj, rm_emp, ops, "UTR U1")
    make_item(ob, ex)
    assert refused(lambda: make_item(ob, ex))
    other = make_item(ob, verified(client_obj, rm_emp, ops, "UTR U2"))
    assert other.pk


def test_an_item_is_added_only_to_an_open_obligation_of_its_own_kind_and_client(
    client_obj, other_client, rm_emp, ops
):
    ex = verified(client_obj, rm_emp, ops, "UTR O1")
    assert refused(lambda: make_item(make_obligation(other_client, rm_emp), ex))  # other client
    assert refused(lambda: make_item(make_obligation(client_obj, rm_emp, CORRECTION), ex))  # kind
    closed = obligation_in("CANCELLED", client_obj, rm_emp)
    assert refused(lambda: make_item(closed, ex))  # closed obligation


def test_the_item_must_copy_its_execution_and_request_exactly(client_obj, rm_emp, rm2_emp, ops):
    ob = make_obligation(client_obj, rm_emp)
    ex = verified(client_obj, rm_emp, ops, "UTR X1")
    for over in (
        {"amount": ex.amount + 1},
        {"execution_date": date(2026, 1, 1)},
        {"reference": "UTR OTHER"},
        {"verified_at": ex.verified_at + SECOND},
        {"frozen_rm": rm2_emp},
    ):
        assert refused(lambda over=over: make_item(ob, ex, **over)), over
    other_request = approved_request(client_obj, rm_emp, ops)
    assert refused(lambda: make_item(ob, ex, request=other_request))
    assert not refused(lambda: make_item(ob, ex))


def test_an_item_starts_pending_and_a_redemption_item_needs_a_verified_execution(
    client_obj, rm_emp, ops
):
    ob = make_obligation(client_obj, rm_emp)
    ex = verified(client_obj, rm_emp, ops, "UTR S1")
    assert refused(lambda: make_item(ob, ex, status="COVERED"))
    recorded = new_execution(approved_request(client_obj, rm_emp, ops), ops, ref="UTR S2")
    assert refused(lambda: make_item(ob, recorded, verified_at=None, basis_at=LONG_AGO))  # RECORDED
    rejected = verified(client_obj, rm_emp, ops, "UTR S3", status="REJECTED")
    assert refused(lambda: make_item(ob, rejected))  # REJECTED
    voided = verified(client_obj, rm_emp, ops, "UTR S4", status="VOIDED")
    assert refused(lambda: make_item(ob, voided))  # VOIDED


def test_item_identity_columns_are_frozen(client_obj, rm_emp, rm2_emp, ops):
    ob = make_obligation(client_obj, rm_emp)
    other_ob = make_obligation(client_obj, rm_emp, CORRECTION)
    ex = verified(client_obj, rm_emp, ops, "UTR F1")
    item = make_item(ob, ex)
    other_ex = verified(client_obj, rm_emp, ops, "UTR F2")
    from apps.crm.models import ProductCategory

    for change in (
        {"obligation": other_ob},
        {"kind": CORRECTION},
        {"execution": other_ex},
        {"request": other_ex.request},
        {"amount": item.amount + 1},
        {"execution_date": date(2026, 1, 1)},
        {"reference": "UTR CHANGED"},
        {"verified_at": item.verified_at + SECOND},
        {"basis_at": LONG_AGO},
        {"frozen_rm": rm2_emp},
        {"product_category": ProductCategory.objects.get(code="PMS")},
        {"created_at": item.created_at + SECOND},
    ):
        assert refused(update(PortfolioUpdateItem, item, **change)), change
    assert not refused(update(PortfolioUpdateItem, item, version=2))  # not an identity column


def test_an_item_cannot_be_deleted(client_obj, rm_emp, ops):
    item = make_item(
        make_obligation(client_obj, rm_emp), verified(client_obj, rm_emp, ops, "UTR D1")
    )
    assert refused(lambda: PortfolioUpdateItem.objects.filter(pk=item.pk).delete())


# --- item: basis time ------------------------------------------------------------------------


def test_the_basis_time_of_a_redemption_item_is_the_verification_time(client_obj, rm_emp, ops):
    ob = make_obligation(client_obj, rm_emp)
    ex = verified(client_obj, rm_emp, ops, "UTR B1")
    for wrong in (ex.verified_at + SECOND, ex.verified_at - MICROSECOND, LONG_AGO):
        assert refused_with(
            lambda wrong=wrong: make_item(ob, ex, basis_at=wrong), "basis time of a redemption item"
        ), wrong
    item = make_item(ob, ex)
    assert item.basis_at == ex.verified_at


def test_the_basis_time_of_a_correction_item_is_the_void_time_not_the_verification_time(
    client_obj, rm_emp, ops
):
    ex, original = _covered_then_voided(client_obj, rm_emp, ops, "UTR B2")
    corr_ob = make_obligation(client_obj, rm_emp, CORRECTION)

    def correction(**over):
        return make_item(
            corr_ob,
            ex,
            kind=CORRECTION,
            original_item=original,
            void_reason="Voided after review",
            **over,
        )

    assert refused_with(
        lambda: correction(basis_at=ex.voided_at - SECOND), "basis time of a correction"
    )  # (verified_at is tested with travel)
    assert refused_with(lambda: correction(basis_at=LONG_AGO), "basis time of a correction")
    assert correction().basis_at == ex.voided_at


# --- item: transitions -----------------------------------------------------------------------


def test_a_review_pointer_without_the_covered_status_is_refused(client_obj, rm_emp, ops):
    item = make_item(
        make_obligation(client_obj, rm_emp), verified(client_obj, rm_emp, ops, "UTR V2")
    )
    review = approved_review(client_obj, ops, [item])
    assert refused(
        update(PortfolioUpdateItem, item, covered_by_review=review, covered_at=timezone.now())
    )
    assert refused(
        update(PortfolioUpdateItem, item, status="COVERED", covered_at=timezone.now())
    )  # covered without a review


def test_an_item_whose_execution_was_voided_cannot_be_covered(client_obj, rm_emp, ops):
    ex = verified(client_obj, rm_emp, ops, "UTR V3")
    item = make_item(make_obligation(client_obj, rm_emp), ex)
    review = approved_review(client_obj, ops, [item])  # declared and approved, then voided
    move_execution(ex, "VOIDED", ops)
    assert refused_with(lambda: cover(item, review), "execution is VERIFIED")


def test_voiding_an_item_needs_a_voided_execution_a_time_and_a_reason(client_obj, rm_emp, ops):
    ex = verified(client_obj, rm_emp, ops, "UTR V4")
    item = make_item(make_obligation(client_obj, rm_emp), ex)
    voided = {"status": "VOIDED", "voided_at": timezone.now(), "void_reason": "Voided upstream"}
    assert refused(update(PortfolioUpdateItem, item, **voided))  # execution still VERIFIED
    move_execution(ex, "VOIDED", ops)
    assert refused(
        update(PortfolioUpdateItem, item, status="VOIDED", voided_at=timezone.now())
    )  # no reason
    assert refused(
        update(
            PortfolioUpdateItem, item, status="VOIDED", void_reason="  ", voided_at=timezone.now()
        )
    )  # blank reason
    assert refused(
        update(PortfolioUpdateItem, item, status="VOIDED", void_reason="Voided upstream")
    )  # no time
    assert not refused(update(PortfolioUpdateItem, item, **voided))


def test_covered_and_voided_items_are_final(client_obj, rm_emp, ops):
    ob = make_obligation(client_obj, rm_emp)
    covered = make_item(ob, verified(client_obj, rm_emp, ops, "UTR W1"))
    cover_properly(client_obj, ops, covered)
    ex = verified(client_obj, rm_emp, ops, "UTR W2")
    voided = make_item(ob, ex)
    move_execution(ex, "VOIDED", ops)
    void_item(voided)
    assert refused(update(PortfolioUpdateItem, covered, covered_by_review=None))
    for item in (covered, voided):
        item.refresh_from_db()
        for new in {"PENDING", "COVERED", "VOIDED"} - {item.status}:
            assert refused(update(PortfolioUpdateItem, item, status=new)), (item.status, new)
        assert refused(update(PortfolioUpdateItem, item, void_reason="Rewritten"))
        assert refused(update(PortfolioUpdateItem, item, voided_at=LONG_AGO))
        assert not refused(update(PortfolioUpdateItem, item, version=item.version + 1))


# --- item: the cover rules (approved, declared, evidenced, latest revision, strictly later) --


def _pending_item(client, rm, ops, ref):
    return make_item(make_obligation(client, rm), verified(client, rm, ops, ref))


def test_only_an_approved_review_can_cover(client_obj, rm_emp, ops):
    item = _pending_item(client_obj, rm_emp, ops, "UTR G1")
    review = make_review(client_obj, ops)
    revision = make_revision(review, ops)
    declare(item, revision, ops)
    at = item.basis_at + SECOND
    submit_revision(revision, ops, at)
    for status in ("DRAFT", "SUBMITTED"):
        PortfolioReview.objects.filter(pk=review.pk).update(
            status=status,
            submitted_by=ops if status != "DRAFT" else None,
            submitted_at=at if status != "DRAFT" else None,
        )
        assert refused_with(lambda: cover(item, review), "APPROVED review"), status
    set_review(review, "APPROVED", ops, at)
    assert not refused(lambda: cover(item, review))


def test_a_review_that_declares_other_items_does_not_cover_this_one(client_obj, rm_emp, ops):
    ob = make_obligation(client_obj, rm_emp)
    declared = make_item(ob, verified(client_obj, rm_emp, ops, "UTR G2"))
    other = make_item(ob, verified(client_obj, rm_emp, ops, "UTR G3"))
    review = approved_review(client_obj, ops, [declared])
    assert refused_with(lambda: cover(other, review), "does not declare this item")
    assert not refused(lambda: cover(declared, review))


def test_a_review_with_no_declaration_at_all_covers_nothing(client_obj, rm_emp, ops):
    item = _pending_item(client_obj, rm_emp, ops, "UTR G4")
    review = make_review(client_obj, ops)
    revision = make_revision(review, ops)
    at = item.basis_at + SECOND
    submit_revision(revision, ops, at)
    set_review(review, "APPROVED", ops, at)
    assert refused_with(lambda: cover(item, review), "does not declare this item")


def test_a_review_without_a_submitted_revision_covers_nothing(client_obj, rm_emp, ops):
    item = _pending_item(client_obj, rm_emp, ops, "UTR G5")
    review = set_review(make_review(client_obj, ops), "APPROVED", ops, item.basis_at + SECOND)
    assert refused_with(lambda: cover(item, review), "no submitted revision")


@pytest.mark.parametrize("redeclared", [False, True])
def test_only_the_latest_submitted_revision_counts_after_a_return(
    client_obj, rm_emp, ops, redeclared
):
    """Returned, revised and resubmitted: the item must be declared AGAIN on the new revision."""
    item = _pending_item(client_obj, rm_emp, ops, "UTR G6")
    review = make_review(client_obj, ops)
    first = make_revision(review, ops)
    declare(item, first, ops)
    submit_revision(first, ops, item.basis_at + SECOND)
    second = make_revision(review, ops, number=2)
    if redeclared:
        declare(item, second, ops, "Updated note after the return")
    at = item.basis_at + 2 * SECOND
    submit_revision(second, ops, at)
    set_review(review, "APPROVED", ops, at)
    result = refused_with(lambda: cover(item, review), "latest submitted revision does not declare")
    assert result is (not redeclared)


@pytest.mark.parametrize(
    "offset, covers",
    [
        (-SECOND, False),
        (-MICROSECOND, False),
        (timedelta(0), False),  # not after: refused
        (MICROSECOND, True),
        (SECOND, True),
    ],
)
def test_the_revision_must_be_submitted_strictly_after_the_basis_time(
    client_obj, rm_emp, ops, offset, covers
):
    item = _pending_item(client_obj, rm_emp, ops, "UTR G7")
    review = approved_review(client_obj, ops, [item], delta=offset)
    if covers:
        assert not refused(lambda: cover(item, review))
    else:
        assert refused_with(lambda: cover(item, review), "strictly after")


def test_a_review_of_another_client_cannot_cover(client_obj, other_client, rm_emp, ops):
    item = _pending_item(client_obj, rm_emp, ops, "UTR G8")
    foreign_item = _pending_item(other_client, rm_emp, ops, "UTR G9")
    foreign_review = approved_review(other_client, ops, [foreign_item])
    assert refused_with(lambda: cover(item, foreign_review), "same client")


def test_an_item_is_covered_once_and_the_review_stays_attached(client_obj, rm_emp, ops):
    item = _pending_item(client_obj, rm_emp, ops, "UTR G10")
    review = cover_properly(client_obj, ops, item)
    item.refresh_from_db()
    assert item.status == "COVERED" and item.covered_by_review_id == review.pk
    assert refused(update(PortfolioUpdateItem, item, covered_by_review=None))


# --- correction items ------------------------------------------------------------------------


def _covered_then_voided(client, rm, ops, ref):
    ob = make_obligation(client, rm)
    ex = verified(client, rm, ops, ref)
    original = make_item(ob, ex)
    cover_properly(client, ops, original)
    move_execution(ex, "VOIDED", ops)
    return ex, original


def test_a_correction_item_refers_to_the_covered_item_and_keeps_the_void_reason(
    client_obj, rm_emp, ops
):
    ex, original = _covered_then_voided(client_obj, rm_emp, ops, "UTR K1")
    correction_ob = make_obligation(client_obj, rm_emp, CORRECTION)

    def correction(**over):
        return make_item(
            correction_ob,
            ex,
            kind=CORRECTION,
            original_item=original,
            void_reason="Voided after review",
            **over,
        )

    assert refused(
        lambda: make_item(correction_ob, ex, kind=CORRECTION, void_reason="Voided after review")
    )  # no original
    assert refused(
        lambda: make_item(correction_ob, ex, kind=CORRECTION, original_item=original)
    )  # no void reason
    assert refused(
        lambda: make_item(
            correction_ob, ex, kind=CORRECTION, original_item=original, void_reason="   "
        )
    )  # blank void reason
    assert refused(lambda: correction(status="VOIDED"))  # starts pending
    item = correction()
    assert item.pk and item.status == "PENDING"
    assert refused(lambda: correction())  # one correction per execution
    assert refused(update(PortfolioUpdateItem, item, void_reason="Rewritten"))  # reason frozen
    assert refused(update(PortfolioUpdateItem, item, status="VOIDED", voided_at=timezone.now()))
    assert refused(update(PortfolioUpdateItem, item, original_item=None))


def test_a_redemption_item_cannot_carry_an_original_item(client_obj, rm_emp, ops):
    ex, original = _covered_then_voided(client_obj, rm_emp, ops, "UTR K2")
    assert refused(
        lambda: make_item(
            make_obligation(client_obj, rm_emp, CORRECTION), ex, original_item=original
        )
    )  # kind REDEMPTION_UPDATE
    other = make_obligation(client_obj, rm_emp, CORRECTION)
    other_ex = verified(client_obj, rm_emp, ops, "UTR K3", status="VOIDED")
    assert refused(
        lambda: make_item(other, other_ex, kind=CORRECTION, original_item=original, void_reason="x")
    )  # the original belongs to another execution


def test_a_correction_needs_a_covered_original_and_a_voided_execution(client_obj, rm_emp, ops):
    ob = make_obligation(client_obj, rm_emp)
    ex = verified(client_obj, rm_emp, ops, "UTR K4")
    pending = make_item(ob, ex)  # not covered
    correction_ob = make_obligation(client_obj, rm_emp, CORRECTION)
    assert refused(
        lambda: make_item(
            correction_ob,
            ex,
            kind=CORRECTION,
            original_item=pending,
            void_reason="Voided after review",
            basis_at=LONG_AGO,
        )
    )


def test_a_correction_item_is_covered_only_while_its_execution_is_voided(client_obj, rm_emp, ops):
    ex, original = _covered_then_voided(client_obj, rm_emp, ops, "UTR K5")
    correction = make_item(
        make_obligation(client_obj, rm_emp, CORRECTION),
        ex,
        kind=CORRECTION,
        original_item=original,
        void_reason="Voided after review",
    )
    review = approved_review(client_obj, ops, [correction])
    assert not refused(lambda: cover(correction, review))
    assert PortfolioUpdateItem.objects.get(pk=correction.pk).status == "COVERED"


def test_travel_a_review_before_the_void_cannot_cover_the_correction(client_obj, rm_emp, ops):
    """verified at T1, covered, a second review submitted at T2, voided at T3 (T1 < T2 < T3):
    the correction item can be covered only by a revision submitted strictly after T3."""
    t1 = datetime(2026, 11, 3, 10, 0, tzinfo=UTC)
    t2, t3 = t1 + timedelta(hours=1), t1 + timedelta(hours=2)
    with time_machine.travel(t1, tick=False):
        ob = make_obligation(client_obj, rm_emp)
        ex = verified(client_obj, rm_emp, ops, "UTR T1")
        original = make_item(ob, ex)
    assert ex.verified_at == t1
    cover_properly(client_obj, ops, original)  # the first review (submitted just after T1)
    with time_machine.travel(t3, tick=False):
        move_execution(ex, "VOIDED", ops)
    assert ex.voided_at == t3
    correction_ob = make_obligation(client_obj, rm_emp, CORRECTION)
    correction = make_item(
        correction_ob,
        ex,
        kind=CORRECTION,
        original_item=original,
        void_reason="Voided after review",
    )
    assert correction.basis_at == t3 and correction.verified_at == t1

    # (a) a review genuinely submitted at T2 (after the verification, before the void) cannot have
    # declared a correction item that did not exist yet: it covers nothing
    early = make_review(client_obj, ops)
    early_revision = make_revision(early, ops)
    submit_revision(early_revision, ops, t2)
    set_review(early, "APPROVED", ops, t2)
    assert refused_with(lambda: cover(correction, early), "does not declare this item")

    # (b) even a revision that declares it but carries a submission time of T2 is refused
    forged = make_review(client_obj, ops)
    forged_revision = make_revision(forged, ops)
    declare(correction, forged_revision, ops)
    submit_revision(forged_revision, ops, t2)
    set_review(forged, "APPROVED", ops, t2)
    assert refused_with(lambda: cover(correction, forged), "strictly after")

    # (c) exactly at the void time is still not after it; a microsecond later is
    at_void = make_review(client_obj, ops)
    at_void_revision = make_revision(at_void, ops)
    declare(correction, at_void_revision, ops)
    submit_revision(at_void_revision, ops, t3)
    set_review(at_void, "APPROVED", ops, t3)
    assert refused_with(lambda: cover(correction, at_void), "strictly after")

    later = make_review(client_obj, ops)
    later_revision = make_revision(later, ops)
    declare(correction, later_revision, ops)
    submit_revision(later_revision, ops, t3 + MICROSECOND)
    set_review(later, "APPROVED", ops, t3 + MICROSECOND)
    assert not refused(lambda: cover(correction, later))


# --- declarations ----------------------------------------------------------------------------


def _draft_and_item(client, rm, ops, ref):
    item = make_item(make_obligation(client, rm), verified(client, rm, ops, ref))
    revision = make_revision(make_review(client, ops), ops)
    return item, revision


def test_a_declaration_is_unique_per_item_and_revision(client_obj, rm_emp, ops):
    item, revision = _draft_and_item(client_obj, rm_emp, ops, "UTR P1")
    declare(item, revision, ops)
    assert refused(lambda: declare(item, revision, ops))
    review = revision.review
    submit_revision(revision, ops, item.basis_at + SECOND)
    second = make_revision(review, ops, number=2)  # a revision after a return
    assert declare(item, second, ops).pk  # the same item again, on the NEW revision


@pytest.mark.parametrize("evidence", ["", "   ", "\t\n"])
def test_a_declaration_needs_a_nonblank_evidence_reference(client_obj, rm_emp, ops, evidence):
    item, revision = _draft_and_item(client_obj, rm_emp, ops, "UTR P2")
    assert refused(lambda: declare(item, revision, ops, evidence))
    assert declare(item, revision, ops, "Mail from client 13 Nov").pk


def test_a_declaration_needs_a_pending_item_and_a_draft_revision_of_the_same_client(
    client_obj, other_client, rm_emp, ops
):
    item, revision = _draft_and_item(client_obj, rm_emp, ops, "UTR P3")
    foreign_review = make_review(other_client, ops)
    foreign = make_revision(foreign_review, ops)
    assert refused(lambda: declare(item, foreign, ops))  # another client's review
    other_ob = make_obligation(other_client, rm_emp)
    covered_item = make_item(other_ob, verified(other_client, rm_emp, ops, "UTR P4"))
    pending_item = make_item(other_ob, verified(other_client, rm_emp, ops, "UTR P5"))
    declare(covered_item, foreign, ops)
    submit_revision(foreign, ops, covered_item.basis_at + SECOND)
    set_review(foreign_review, "APPROVED", ops, covered_item.basis_at + SECOND)
    cover(covered_item, foreign_review)
    assert refused(lambda: declare(covered_item, foreign, ops, "Second note"))  # covered
    assert refused(lambda: declare(covered_item, revision, ops))  # covered, and another client's
    assert refused(lambda: declare(pending_item, foreign, ops))  # a submitted revision
    assert declare(item, revision, ops).pk


def test_a_declaration_changes_only_while_its_revision_is_a_draft(client_obj, rm_emp, ops):
    item, revision = _draft_and_item(client_obj, rm_emp, ops, "UTR P5")
    declaration = declare(item, revision, ops)
    assert not refused(
        update(PortfolioUpdateItemDeclaration, declaration, evidence_reference="Corrected note")
    )
    assert refused(update(PortfolioUpdateItemDeclaration, declaration, declared_by=UserFactory()))
    assert refused(update(PortfolioUpdateItemDeclaration, declaration, declared_at=LONG_AGO))
    submit_revision(revision, ops, item.basis_at + SECOND)
    assert refused_with(
        update(
            PortfolioUpdateItemDeclaration,
            declaration,
            evidence_reference="Edited after submission",
        ),
        "immutable",
    )
    assert refused_with(
        lambda: PortfolioUpdateItemDeclaration.objects.filter(pk=declaration.pk).delete(),
        "cannot be deleted",
    )


def test_a_draft_declaration_can_be_withdrawn(client_obj, rm_emp, ops):
    item, revision = _draft_and_item(client_obj, rm_emp, ops, "UTR P6")
    declaration = declare(item, revision, ops)
    assert not refused(
        lambda: PortfolioUpdateItemDeclaration.objects.filter(pk=declaration.pk).delete()
    )


# --- events ----------------------------------------------------------------------------------


def _event(ob, **extra):
    return PortfolioUpdateEvent.objects.create(obligation=ob, action="obligation.opened", **extra)


def test_events_are_append_only(client_obj, rm_emp, ops):
    ob = make_obligation(client_obj, rm_emp)
    event = _event(ob, actor=ops, reason="Opened", details={"items": 1})
    assert event.pk and _event(ob).actor_id is None  # the scheduled job has no actor
    assert refused(update(PortfolioUpdateEvent, event, reason="Rewritten"))
    assert refused(lambda: PortfolioUpdateEvent.objects.filter(pk=event.pk).delete())
    assert PortfolioUpdateEvent.objects.filter(obligation=ob).count() == 2


def test_a_reminder_stage_is_unique_per_obligation(client_obj, other_client, rm_emp):
    ob, other = make_obligation(client_obj, rm_emp), make_obligation(other_client, rm_emp)
    _event(ob, stage_key="rm:3:2026-11-12")
    assert refused(lambda: _event(ob, stage_key="rm:3:2026-11-12"))
    assert _event(ob, stage_key="esc:1:2026-11-12").pk  # another stage
    assert _event(other, stage_key="rm:3:2026-11-12").pk  # another obligation
    assert _event(ob).pk and _event(ob).pk  # events without a stage repeat freely


# --- truncate protection, installed objects, migration ---------------------------------------


@pytest.mark.parametrize("table", TABLES)
def test_truncate_is_refused(client_obj, rm_emp, table):
    make_obligation(client_obj, rm_emp)
    with connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")  # no pending foreign-key checks
        cur.execute(f"ALTER TABLE {table} ENABLE TRIGGER {table}_no_truncate")
        try:
            assert refused(lambda: cur.execute(f"TRUNCATE {table} CASCADE"))
        finally:
            cur.execute(f"ALTER TABLE {table} DISABLE TRIGGER {table}_no_truncate")


def test_the_new_guards_are_installed():
    with connection.cursor() as cur:
        cur.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname LIKE "
            "'redemptions_pu_%' ORDER BY 1"
        )
        found = {name for (name,) in cur.fetchall()}
    assert found == {
        "redemptions_pu_obligation_guard",
        "redemptions_pu_obligation_no_truncate",
        "redemptions_pu_item_guard",
        "redemptions_pu_item_no_truncate",
        "redemptions_pu_declaration_guard",
        "redemptions_pu_declaration_no_truncate",
        "redemptions_pu_event_no_change",
        "redemptions_pu_event_no_truncate",
    }


def test_no_pending_marker_column_was_added_to_the_client():
    columns = {
        c.name
        for c in connection.introspection.get_table_description(
            connection.cursor(), "clients_client"
        )
    }
    assert not {c for c in columns if "pending" in c or "portfolio_update" in c}


def _executor():
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    return executor


def _tables():
    return set(connection.introspection.table_names())


def test_migration_0004_reverses_and_reapplies_on_the_test_database():
    """Runs inside the test transaction (PostgreSQL DDL is transactional), so the isolated test
    database ends exactly as it started."""
    # The disposable test database derived from the primary one (tests/db_isolation.py), never a
    # protected or application database; the rules and their unit tests are in that module.
    assert_isolated_test_database()
    with connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _executor().migrate([("redemptions", "0003_execution_integrity")])
    assert not set(TABLES) & _tables()
    with connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM pg_proc WHERE proname LIKE 'redemptions_pu_%'")
        assert cur.fetchone()[0] == 0  # no function left behind
    assert "redemptions_request" in _tables()  # the earlier migrations are untouched
    _executor().migrate([("redemptions", "0004_portfolio_update_obligation")])
    assert set(TABLES) <= _tables()
    with connection.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal "
            "AND tgname LIKE 'redemptions_pu_%'"
        )
        assert cur.fetchone()[0] == 8


def test_migration_0004_refuses_to_reverse_once_an_obligation_exists(client_obj, rm_emp):
    make_obligation(client_obj, rm_emp)
    with connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
    with pytest.raises(RuntimeError, match="cannot be reversed"):
        _executor().migrate([("redemptions", "0003_execution_integrity")])
    assert set(TABLES) <= _tables()  # nothing was dropped
    assert PortfolioUpdateObligation.objects.count() == 1
