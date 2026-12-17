"""Package 3: Accept All and a rebaseline never race, and a rebaseline waits for pending Operations
tasks. (The real two-connection versions are in test_zz_changes_concurrency.py.)"""

from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.portfolio_changes import product_changes
from apps.portfolio_changes.errors import ChangesNotAllowed, ChangesStale
from apps.portfolio_changes.models import ProductChangeTask
from apps.portfolio_changes.tests.p3_fixtures import *  # noqa: F401,F403
from apps.portfolio_changes.tests.p3_fixtures import (
    TODAY,
    draft_and_submit,
    execute,
    open_review,
    section,
)
from apps.portfolio_changes.tests.test_sip_and_loan_corrections import (  # noqa: F401
    sip_client,
    sip_task,
)
from apps.portfolio_holdings import services as holdings_services
from apps.portfolio_holdings.context import content_actor
from apps.portfolio_holdings.errors import BaselineStateError
from apps.portfolio_holdings.models import BaselineSnapshot
from apps.portfolio_holdings.tests.conftest import (
    add_evidence,
    add_line,
    move,
    new_snapshot,
    settle,
)

pytestmark = pytest.mark.django_db


def pending_rebaseline(maker, client, product):
    base = BaselineSnapshot.objects.get(client=client, status="VERIFIED")
    successor = new_snapshot(maker, client, kind="REBASELINE", supersedes=base, as_of=TODAY)
    with content_actor(maker):
        line = add_line(
            successor,
            product,
            "NEW-1",
            kind="FOLIO",
            basis="DISPLAY_VALUE",
            reported=Decimal("10.00"),
        )
    add_evidence(maker, line=line)
    successor = move(successor, maker, "PENDING", "Submitted")
    settle()
    successor.refresh_from_db()
    return base, successor


def submitted_review(rm_user, client, category):
    return draft_and_submit(
        rm_user,
        open_review(rm_user, client),
        [
            section(
                "SIP_MONTHLY",
                manual_product_name="New SIP Fund",
                category_id=category.pk,
                amount="1000.00",
            )
        ],
    )


def test_a_review_submitted_against_a_replaced_baseline_cannot_be_accepted(
    changes_on,
    rm_user,
    admin1,
    maker,
    verifier,
    other_ops,
    sip_client,  # noqa: F811
    category,
    product,
):
    review = submitted_review(rm_user, sip_client, category)
    assert review.revisions.get().product_lines.get().baseline_snapshot_id  # frozen at submission
    base, successor = pending_rebaseline(maker, sip_client, product)
    move(successor, verifier, "VERIFIED", "Checked", verified_digest=successor.content_digest)
    move(base, other_ops, "SUPERSEDED", "Replaced")
    settle()
    with pytest.raises(ChangesStale) as caught:
        product_changes.accept_all(
            actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
        )
    assert "Reject All" in str(caught.value)  # clear and actionable
    review.refresh_from_db()
    assert (
        review.status == "SUBMITTED" and not review.decisions.exists()
    )  # nothing partially approved
    assert not ProductChangeTask.objects.exists()  # and no task was created
    product_changes.reject_all(
        actor=admin1, review_id=review.pk, review_version=review.version, reason="Baseline replaced"
    )


def test_a_pending_task_blocks_a_rebaseline_in_the_service_and_in_the_database(
    changes_on,
    rm_user,
    admin1,
    ops1,
    maker,
    verifier,
    sip_client,  # noqa: F811
    category,
    product,
):
    task = sip_task(
        rm_user, admin1, sip_client, category, product_id=product.pk
    )  # approved, PENDING
    base, successor = pending_rebaseline(maker, sip_client, product)
    with pytest.raises(BaselineStateError) as caught:
        holdings_services.verify(
            actor=verifier,
            snapshot_id=successor.pk,
            version=successor.version,
            seen_digest=successor.content_digest,
            reason="Checked",
        )
    assert "executed" in str(caught.value) and "independent review" in str(caught.value)
    with (
        pytest.raises(DatabaseError) as db,
        transaction.atomic(),
    ):  # the database refuses a direct statement too
        move(successor, verifier, "VERIFIED", "Checked", verified_digest=successor.content_digest)
    assert "Operations tasks" in str(db.value)
    successor.refresh_from_db()
    base.refresh_from_db()
    assert (successor.status, base.status) == ("PENDING", "VERIFIED")
    execute(ops1, task, identifier_value="F-SIP-9", executed_amount="500.00")  # resolved ...
    holdings_services.verify(  # ... and the rebaseline is allowed
        actor=verifier,
        snapshot_id=successor.pk,
        version=successor.version,
        seen_digest=successor.content_digest,
        reason="Checked",
    )
    successor.refresh_from_db()
    assert successor.status == "VERIFIED"


def test_an_executed_task_does_not_block_while_its_independent_review_is_pending(
    changes_on,
    rm_user,
    admin1,
    ops1,
    maker,
    verifier,
    sip_client,  # noqa: F811
    category,
    product,
):
    task = sip_task(rm_user, admin1, sip_client, category, product_id=product.pk)
    execute(ops1, task, identifier_value="F-SIP-9", executed_amount="500.00")
    task.refresh_from_db()
    assert task.status == "EXECUTED" and task.review.status == "PENDING"  # separate states
    _, successor = pending_rebaseline(maker, sip_client, product)
    holdings_services.verify(
        actor=verifier,
        snapshot_id=successor.pk,
        version=successor.version,
        seen_digest=successor.content_digest,
        reason="Checked",
    )
    successor.refresh_from_db()
    assert successor.status == "VERIFIED"


def test_the_admin_and_boss_exclusions_are_unchanged(
    changes_on,
    rm_user,
    admin1,
    boss_admin,
    ops_admin,
    sip_client,  # noqa: F811
    category,
    product,
):
    task = sip_task(rm_user, admin1, sip_client, category, product_id=product.pk)
    for outsider in (admin1, boss_admin, ops_admin):
        with pytest.raises(ChangesNotAllowed):
            execute(outsider, task, identifier_value="F-X", executed_amount="1.00")
