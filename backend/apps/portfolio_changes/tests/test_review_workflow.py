"""Package 3, part 1: the RM review sections, Nothing Changes, whole-review Accept All / Reject All,
the correction chain, task creation and the protection of holdings and official metrics."""

from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.clients import portfolio as cp
from apps.clients.errors import ClientNotAllowed, ReviewStateError
from apps.clients.models import PortfolioChange, PortfolioReview, PortfolioValue
from apps.core.errors import FieldValidationError
from apps.crm.models import ProductCategory
from apps.portfolio_changes import flags, product_changes
from apps.portfolio_changes.errors import ChangesNotFound, ChangesStale
from apps.portfolio_changes.models import (
    ChangeArea,
    InvestmentProduct,
    ProductChangeLine,
    ProductChangeTask,
)
from apps.portfolio_changes.tests.p3_fixtures import *  # noqa: F401,F403
from apps.portfolio_changes.tests.p3_fixtures import (
    approved_review,
    draft_and_submit,
    open_review,
    section,
)
from apps.portfolio_holdings import selectors as holdings

pytestmark = pytest.mark.django_db


def lump(holdings_client, category, **over):
    client, positions = holdings_client
    return section(
        "LUMP_SUM",
        existing_position_id=positions["F-1001"].pk,
        manual_product_name="Example Growth Fund",
        category_id=category.pk,
        amount="50000.00",
        **over,
    )


# --- the approved areas
# ----------------------------------------------------------------------------------


def test_exactly_the_five_approved_areas_and_no_aum():
    assert [label for _, label in ChangeArea.choices] == [
        "Lump Sum",
        "SIP (Monthly)",
        "Insurance Premium / Cover",
        "Loan Sanctioned",
        "Loan Outstanding",
    ]
    assert "AUM" not in ChangeArea.values and not [v for v in ChangeArea.values if "AUM" in v]


def test_the_workflow_does_not_exist_while_a_flag_is_off(settings, rm_user, rm_client):
    settings.PORTFOLIO_BASELINE_ENABLED = True
    settings.PORTFOLIO_CHANGES_ENABLED = False  # changes flag alone off
    assert not flags.switching_enabled()
    review = cp.create_review(actor=rm_user, client_id=rm_client.pk, review_date=cp.date.today())
    with pytest.raises(ChangesNotFound):
        product_changes.save_draft(
            actor=rm_user, review_id=review.pk, revision_version=1, sections=[]
        )


# --- sections -------------------------------------------------------------------------------------


def test_a_section_with_an_existing_holding_a_manual_product_and_an_optional_amount(
    changes_on, rm_user, holdings_client, category
):
    client, positions = holdings_client
    masters = InvestmentProduct.objects.count()
    review = draft_and_submit(
        rm_user,
        open_review(rm_user, client),
        [
            lump(holdings_client, category),
            section("SIP_MONTHLY", manual_product_name="Brand New Fund", category_id=category.pk),
        ],
    )
    first, second = ProductChangeLine.objects.filter(revision__review=review).order_by("id")
    assert (first.existing_position_id, first.manual_product_name, first.amount) == (
        positions["F-1001"].pk,
        "Example Growth Fund",
        Decimal("50000.00"),
    )
    assert (
        second.existing_position_id is None and second.amount is None
    )  # No Existing Product; amount optional
    assert first.existing_entry_id and first.existing_amount == Decimal(
        "100000.00"
    )  # frozen at submit
    assert (
        InvestmentProduct.objects.count() == masters
    )  # a manual name never creates a Product Master record


def test_a_central_product_must_match_its_own_category(
    changes_on, rm_user, holdings_client, category, product
):
    other = ProductCategory.objects.create(code="OTHER_CAT", name="Other")
    review = open_review(rm_user, holdings_client[0])
    draft = review.revisions.get()
    with pytest.raises(FieldValidationError) as caught:
        product_changes.save_draft(
            actor=rm_user,
            review_id=review.pk,
            revision_version=draft.version,
            sections=[section(product_id=product.pk, category_id=other.pk)],
        )
    assert "sections.0.category_id" in caught.value.fields
    product_changes.save_draft(
        actor=rm_user,
        review_id=review.pk,
        revision_version=draft.version,
        sections=[section(product_id=product.pk, category_id=product.category_id)],
    )


def test_inactive_category_missing_reason_and_evidence_are_refused(
    changes_on, rm_user, holdings_client, category
):
    review = open_review(rm_user, holdings_client[0])
    version = review.revisions.get().version
    category.is_active = False
    category.save()
    with pytest.raises(FieldValidationError) as caught:
        product_changes.save_draft(
            actor=rm_user,
            review_id=review.pk,
            revision_version=version,
            sections=[
                section(
                    manual_product_name="X Fund",
                    category_id=category.pk,
                    reason=" ",
                    evidence_reference="",
                )
            ],
        )
    assert {"sections.0.category_id", "sections.0.reason", "sections.0.evidence_reference"} <= set(
        caught.value.fields
    )


def test_a_holding_of_another_asset_class_or_client_and_duplicates_are_refused(
    changes_on, rm_user, holdings_client, category
):
    client, positions = holdings_client
    review = open_review(rm_user, client)
    version = review.revisions.get().version
    for bad in (
        section(
            "LOAN_OUTSTANDING",
            existing_position_id=positions["F-1001"].pk,
            manual_product_name="Loan Co",
            category_id=category.pk,
        ),  # investment holding, loan area
    ):
        with pytest.raises(FieldValidationError):
            product_changes.save_draft(
                actor=rm_user, review_id=review.pk, revision_version=version, sections=[bad]
            )
    twice = [lump(holdings_client, category), lump(holdings_client, category)]
    with pytest.raises(FieldValidationError) as caught:
        product_changes.save_draft(
            actor=rm_user, review_id=review.pk, revision_version=version, sections=twice
        )
    assert "sections.1.existing_position_id" in caught.value.fields


def test_the_same_area_can_appear_twice_and_a_stale_screen_is_refused(
    changes_on, rm_user, holdings_client, category
):
    review = open_review(rm_user, holdings_client[0])
    draft = review.revisions.get()
    sections = [
        section("SIP_MONTHLY", manual_product_name="A Fund", category_id=category.pk),
        section("SIP_MONTHLY", manual_product_name="B Fund", category_id=category.pk),
    ]
    product_changes.save_draft(
        actor=rm_user, review_id=review.pk, revision_version=draft.version, sections=sections
    )
    assert draft.product_lines.count() == 2
    from apps.clients.errors import ClientVersionConflict

    with pytest.raises(ClientVersionConflict):
        product_changes.save_draft(
            actor=rm_user, review_id=review.pk, revision_version=draft.version, sections=sections
        )


# --- Nothing Changes ------------------------------------------------------------------------------


def test_nothing_changes_needs_a_reason_and_cannot_be_combined_with_sections(
    changes_on, rm_user, holdings_client, category
):
    review = open_review(rm_user, holdings_client[0])
    version = review.revisions.get().version
    with pytest.raises(FieldValidationError):
        product_changes.save_draft(
            actor=rm_user,
            review_id=review.pk,
            revision_version=version,
            sections=[lump(holdings_client, category)],
            confirms_no_change=True,
        )
    product_changes.save_draft(
        actor=rm_user,
        review_id=review.pk,
        revision_version=version,
        sections=[],
        confirms_no_change=True,
    )
    review.refresh_from_db()
    with pytest.raises(FieldValidationError) as caught:  # no reason given
        product_changes.submit(actor=rm_user, review_id=review.pk, review_version=review.version)
    assert "notes" in caught.value.fields
    draft = review.revisions.get()
    product_changes.save_draft(
        actor=rm_user,
        review_id=review.pk,
        revision_version=draft.version,
        sections=[],
        confirms_no_change=True,
        notes="Portfolio reviewed; the client wants no change",
    )
    review.refresh_from_db()
    product_changes.submit(actor=rm_user, review_id=review.pk, review_version=review.version)


def test_an_accepted_nothing_changes_review_is_approved_with_no_tasks(
    changes_on, rm_user, admin1, holdings_client
):
    client, _ = holdings_client
    review = open_review(rm_user, client)
    review = draft_and_submit(
        rm_user, review, [], confirms_no_change=True, notes="No change needed"
    )
    product_changes.accept_all(
        actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
    )
    review.refresh_from_db()
    assert review.status == "APPROVED" and not ProductChangeTask.objects.exists()


# --- Admin: Accept All / Reject All
# -------------------------------------------------------------------------


def test_accept_all_creates_one_task_per_section_and_changes_no_holding_or_official_metric(
    changes_on, rm_user, admin1, holdings_client, category
):
    client, positions = holdings_client
    before_rows = holdings.holdings_for_client(client)
    values, changes = PortfolioValue.objects.count(), PortfolioChange.objects.count()
    review = approved_review(
        rm_user,
        admin1,
        client,
        [
            lump(holdings_client, category),
            section("SIP_MONTHLY", manual_product_name="B Fund", category_id=category.pk),
        ],
    )
    assert review.status == "APPROVED" and review.decided_by_id == admin1.pk
    tasks = ProductChangeTask.objects.filter(portfolio_review=review)
    assert tasks.count() == 2 and all(t.status == "PENDING" for t in tasks)
    assert (
        holdings.holdings_for_client(client) == before_rows
    )  # recommendation + approval never touch holdings
    assert (PortfolioValue.objects.count(), PortfolioChange.objects.count()) == (values, changes)
    assert not review.snapshot.exists()  # no official-values snapshot is written either
    decision = review.decisions.get()
    assert decision.action == "APPROVE" and decision.actor_id == admin1.pk


def test_accept_all_is_atomic(changes_on, rm_user, admin1, holdings_client, category, monkeypatch):
    client, _ = holdings_client
    review = draft_and_submit(
        rm_user,
        open_review(rm_user, client),
        [
            section("SIP_MONTHLY", manual_product_name="A Fund", category_id=category.pk),
            section("SIP_MONTHLY", manual_product_name="B Fund", category_id=category.pk),
        ],
    )
    real = ProductChangeTask.objects.create
    calls = []

    def flaky(**kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise DatabaseError("boom")
        return real(**kwargs)

    monkeypatch.setattr(ProductChangeTask.objects, "create", flaky)
    with pytest.raises(DatabaseError), transaction.atomic():
        product_changes.accept_all(
            actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
        )
    review.refresh_from_db()
    assert review.status == "SUBMITTED" and not review.decisions.exists()
    assert not ProductChangeTask.objects.exists()


def test_only_an_authorized_uninvolved_non_boss_admin_decides(
    changes_on, rm_user, admin1, boss_admin, holdings_client, category
):
    client, _ = holdings_client
    review = draft_and_submit(
        rm_user,
        open_review(rm_user, client),
        [section("SIP_MONTHLY", manual_product_name="A Fund", category_id=category.pk)],
    )
    for outsider in (rm_user, boss_admin):
        with pytest.raises(ClientNotAllowed):
            product_changes.accept_all(
                actor=outsider, review_id=review.pk, review_version=review.version, remarks="x"
            )
        with pytest.raises(ClientNotAllowed):
            product_changes.reject_all(
                actor=outsider, review_id=review.pk, review_version=review.version, reason="x"
            )
    with pytest.raises(FieldValidationError):
        product_changes.accept_all(
            actor=admin1, review_id=review.pk, review_version=review.version, remarks=" "
        )


def test_reject_all_keeps_the_chain_preserves_the_revision_and_allows_resubmission(
    changes_on, rm_user, admin1, holdings_client, category
):
    client, _ = holdings_client
    review = draft_and_submit(
        rm_user,
        open_review(rm_user, client),
        [section("SIP_MONTHLY", manual_product_name="A Fund", category_id=category.pk)],
    )
    with pytest.raises(FieldValidationError):  # the reason is mandatory
        product_changes.reject_all(
            actor=admin1, review_id=review.pk, review_version=review.version, reason=""
        )
    first_revision = review.revisions.get()
    product_changes.reject_all(
        actor=admin1,
        review_id=review.pk,
        review_version=review.version,
        reason="Amount missing proof",
    )
    review.refresh_from_db()
    assert review.status == "RETURNED" and review.decided_by_id is None  # never APPROVED or counted
    assert not ProductChangeTask.objects.exists()
    decision = review.decisions.get()
    assert decision.action == "RETURN" and decision.comment == "Amount missing proof"
    # the rejected revision is immutable (database trigger) ...
    line = first_revision.product_lines.get()
    line.reason = "edited"
    with pytest.raises(DatabaseError), transaction.atomic():
        line.save()
    # ... and the RM corrects it in the NEXT revision of the SAME review
    second = product_changes.revise(
        actor=rm_user, review_id=review.pk, review_version=review.version
    )
    assert (second.number, second.review_id) == (2, review.pk) and second.product_lines.count() == 1
    review.refresh_from_db()
    product_changes.save_draft(
        actor=rm_user,
        review_id=review.pk,
        revision_version=second.version,
        sections=[
            section(
                "SIP_MONTHLY",
                manual_product_name="A Fund",
                category_id=category.pk,
                evidence_reference="Proof 7",
            )
        ],
    )
    review.refresh_from_db()
    product_changes.submit(actor=rm_user, review_id=review.pk, review_version=review.version)
    review.refresh_from_db()
    product_changes.accept_all(
        actor=admin1, review_id=review.pk, review_version=review.version, remarks="Fine now"
    )
    review.refresh_from_db()
    assert (
        review.status == "APPROVED" and PortfolioReview.objects.filter(client=client).count() == 1
    )
    assert ProductChangeTask.objects.filter(portfolio_review=review).count() == 1
    assert first_revision.product_lines.get().reason != "edited"


def test_accept_all_refuses_when_the_holdings_changed_since_submission(
    changes_on, rm_user, admin1, holdings_client, category, ops1, monkeypatch
):
    client, positions = holdings_client
    review = draft_and_submit(
        rm_user, open_review(rm_user, client), [lump(holdings_client, category)]
    )
    from apps.portfolio_holdings.models import LedgerEntry

    entry = LedgerEntry.objects.get(position=positions["F-1001"])
    monkeypatch.setattr(
        product_changes,
        "_current_entry",
        lambda c, pid, kind=None: None if pid == entry.position_id else entry,
    )
    with pytest.raises(ChangesStale):
        product_changes.accept_all(
            actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
        )


def test_the_legacy_metric_paths_never_decide_a_product_proposal(
    changes_on, rm_user, admin1, holdings_client, category
):
    client, _ = holdings_client
    review = draft_and_submit(
        rm_user,
        open_review(rm_user, client),
        [section("SIP_MONTHLY", manual_product_name="A Fund", category_id=category.pk)],
    )
    with pytest.raises(ReviewStateError):
        cp.decide_review(
            actor=admin1,
            review_id=review.pk,
            decision="APPROVED",
            version=review.version,
            remarks="x",
        )
    with pytest.raises(ReviewStateError):
        cp.return_review(
            actor=admin1,
            review_id=review.pk,
            version=review.version,
            reason="x",
            field_comments={"AUM": "x"},
        )
    review.refresh_from_db()
    assert review.status == "SUBMITTED"


def test_a_legacy_metric_review_still_works_as_before_when_no_product_section_exists(
    changes_on, rm_user, admin1, rm_client
):
    review = cp.create_review(actor=rm_user, client_id=rm_client.pk, review_date=cp.date.today())
    cp.save_draft(actor=rm_user, review_id=review.pk, version=1, lines=[], confirms_no_change=True)
    review.refresh_from_db()
    cp.submit_review(actor=rm_user, review_id=review.pk, version=review.version)
    review.refresh_from_db()
    cp.decide_review(
        actor=admin1, review_id=review.pk, decision="APPROVED", version=review.version, remarks="OK"
    )
    review.refresh_from_db()
    assert review.status == "APPROVED"


def test_a_section_cannot_be_changed_after_submission_by_raw_sql(
    changes_on, rm_user, holdings_client, category
):
    from apps.portfolio_changes.tests.p3_fixtures import run

    client, _ = holdings_client
    review = draft_and_submit(
        rm_user,
        open_review(rm_user, client),
        [section("SIP_MONTHLY", manual_product_name="A Fund", category_id=category.pk)],
    )
    line = ProductChangeLine.objects.get(revision__review=review)
    with pytest.raises(DatabaseError), transaction.atomic():
        run("UPDATE portfolio_changes_line SET reason = 'x' WHERE id = %s", [line.pk])
    with pytest.raises(DatabaseError), transaction.atomic():
        run("DELETE FROM portfolio_changes_line WHERE id = %s", [line.pk])
    with pytest.raises(DatabaseError), transaction.atomic():
        run("TRUNCATE portfolio_changes_line CASCADE")
