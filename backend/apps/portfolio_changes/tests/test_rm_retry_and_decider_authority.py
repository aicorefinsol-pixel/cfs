"""Package 3 final corrections: the RM's Retry path (never the Operations page) and the cancellation
decider authority enforced by the database as well as by the service."""

from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.clients.errors import ClientNotAllowed, ClientNotFound, ReviewStateError
from apps.clients.models import PortfolioReview
from apps.core.errors import FieldValidationError
from apps.portfolio_changes import operations, product_changes
from apps.portfolio_changes.errors import ChangesNotFound
from apps.portfolio_changes.models import ProductChangeTask, TaskCancellationRequest
from apps.portfolio_changes.tests.p3_fixtures import *  # noqa: F401,F403
from apps.portfolio_changes.tests.p3_fixtures import execute, open_review, run
from apps.portfolio_changes.tests.test_cancellation_and_retry import (  # noqa: F401
    cancelled,
    decide,
    request_cancel,
    task,
)
from apps.portfolio_changes.tests.test_sip_and_loan_corrections import sip_client  # noqa: F401

pytestmark = pytest.mark.django_db
API = "/api/v1"


# --- the RM's retry path (service)
# -----------------------------------------------------------------------------


def test_the_rm_retries_a_cancelled_task_through_a_new_review_and_a_new_admin_approval(
    task,  # noqa: F811
    ops1,
    ops2,
    admin1,
    admin2,
    rm_user,
    sip_client,  # noqa: F811
):
    original = cancelled(task, ops1, admin2)
    original_state = (
        original.status,
        original.version,
        original.line_id,
        original.portfolio_review_id,
    )
    assert product_changes.can_retry(rm_user, original)
    review = product_changes.start_retry(
        actor=rm_user, task_id=original.pk
    )  # no open review: a normal one is created
    assert (
        review.status == "DRAFT"
        and review.client_id == sip_client.pk
        and review.created_by_id == rm_user.pk
    )
    assert review.pk != original.portfolio_review_id
    draft = review.revisions.get(status="DRAFT")
    (line,) = draft.product_lines.all()
    assert line.retry_of_task_id == original.pk
    assert not ProductChangeTask.objects.filter(retry_of=original).exists()  # nothing yet: no task

    # the RM corrects the section before submitting (the amount), keeping the retry link
    sections = [
        {
            "area": line.area,
            "product_id": line.product_id,
            "category_id": line.category_id,
            "amount": "2500.00",
            "reason": "Corrected before the retry",
            "evidence_reference": "Note 2",
            "retry_of_task_id": original.pk,
        }
    ]
    product_changes.save_draft(
        actor=rm_user, review_id=review.pk, revision_version=draft.version, sections=sections
    )
    review.refresh_from_db()
    product_changes.submit(actor=rm_user, review_id=review.pk, review_version=review.version)
    review.refresh_from_db()
    assert (
        review.status == "SUBMITTED"
        and not ProductChangeTask.objects.filter(retry_of=original).exists()
    )
    assert not operations.can_execute(rm_user)  # the RM never gets execution permissions

    product_changes.accept_all(
        actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
    )
    fresh = ProductChangeTask.objects.get(
        retry_of=original
    )  # only now, after the new Admin approval
    assert (
        fresh.status == "PENDING"
        and fresh.pk != original.pk
        and fresh.portfolio_review_id == review.pk
    )
    assert fresh.line.amount == Decimal("2500.00")
    original.refresh_from_db()
    assert (
        original.status,
        original.version,
        original.line_id,
        original.portfolio_review_id,
    ) == original_state
    assert original.status == "CANCELLED"  # never reactivated
    assert (
        TaskCancellationRequest.objects.filter(task=original, status="APPROVED").count() == 1
    )  # history kept
    assert not product_changes.can_retry(rm_user, original)  # a live retry exists now
    execute(ops2, fresh, identifier_value="F-RETRY-1", executed_amount="2500.00")
    fresh.refresh_from_db()
    assert fresh.status == "EXECUTED"


def test_the_retry_reuses_the_rms_open_draft_instead_of_a_second_review(
    task,  # noqa: F811
    ops1,
    admin2,
    rm_user,
    sip_client,  # noqa: F811
):
    original = cancelled(task, ops1, admin2)
    existing = open_review(rm_user, sip_client)
    review = product_changes.start_retry(actor=rm_user, task_id=original.pk)
    assert review.pk == existing.pk
    assert PortfolioReview.objects.filter(client=sip_client, status__in=["DRAFT"]).count() == 1
    with pytest.raises(FieldValidationError):  # not twice
        product_changes.start_retry(actor=rm_user, task_id=original.pk)


def test_a_review_already_in_progress_blocks_the_retry_with_guidance(
    task,  # noqa: F811
    ops1,
    admin2,
    rm_user,
    sip_client,  # noqa: F811
    category,
    product,
):
    from apps.portfolio_changes.tests.p3_fixtures import draft_and_submit, section

    original = cancelled(task, ops1, admin2)
    draft_and_submit(
        rm_user,
        open_review(rm_user, sip_client),
        [section("SIP_MONTHLY", product_id=product.pk, category_id=category.pk, amount="100.00")],
    )
    with pytest.raises(ReviewStateError) as caught:
        product_changes.start_retry(actor=rm_user, task_id=original.pk)
    assert "already has a review in progress" in str(caught.value)


def test_nobody_but_the_clients_rm_can_start_a_retry(
    task,  # noqa: F811
    ops1,
    ops2,
    admin2,
    boss_admin,
    ops_admin,
    rm_user,
    make_user,
):
    from apps.accounts import roles
    from apps.org.models import Department
    from apps.org.tests.factories import EmployeeFactory

    original = cancelled(task, ops1, admin2)
    other_rm = make_user(roles.RELATIONSHIP_MANAGER, email="p3-rm-intruder@example.com")
    EmployeeFactory(
        user=other_rm, email=other_rm.email, department=Department.objects.get(code="RM")
    )
    for outsider in (ops1, ops2, ops_admin):
        assert not product_changes.can_retry(outsider, original)
        with pytest.raises((ClientNotFound, ClientNotAllowed, ChangesNotFound)):
            product_changes.start_retry(actor=outsider, task_id=original.pk)
    for outsider in (boss_admin, other_rm):
        assert not product_changes.can_retry(outsider, original)
        with pytest.raises((ClientNotFound, ClientNotAllowed, ChangesNotFound)):
            product_changes.start_retry(actor=outsider, task_id=original.pk)
    assert not PortfolioReview.objects.filter(
        created_by__in=[ops1, ops2, boss_admin, other_rm]
    ).exists()
    assert not ProductChangeTask.objects.filter(retry_of=original).exists()


def test_only_a_cancelled_task_can_be_retried_and_nothing_is_created_for_a_pending_one(
    task,  # noqa: F811
    rm_user,
):
    assert not product_changes.can_retry(rm_user, task)
    with pytest.raises(FieldValidationError):
        product_changes.start_retry(actor=rm_user, task_id=task.pk)
    assert not PortfolioReview.objects.exclude(pk=task.portfolio_review_id).exists()


# --- the RM's retry path (API)
# ---------------------------------------------------------------------------------


def test_the_api_retry_path_for_the_rm_and_the_denials(
    task,  # noqa: F811
    ops1,
    ops2,
    admin1,
    admin2,
    boss_admin,
    rm_user,
    client_for,
):
    original = cancelled(task, ops1, admin2)
    review_url = f"{API}/portfolio-reviews/{original.portfolio_review_id}/changes/"
    rm = client_for(rm_user)
    body = rm.get(review_url).json()
    (summary,) = body["tasks"]
    assert summary["status"] == "CANCELLED" and summary["can_retry"] is True
    assert summary["cancellation"]["reason"] and summary["cancellation"]["decision_note"]
    assert "can_execute" not in summary  # the review page carries no Operations controls
    # the RM never reaches the Operations task page or an execution
    assert rm.get(f"{API}/portfolio-tasks/{original.pk}/").status_code == 403
    assert rm.get(f"{API}/portfolio-tasks/").status_code == 403
    assert rm.post(
        f"{API}/portfolio-tasks/{original.pk}/execute/", {}, format="json"
    ).status_code in (400, 403)
    for denied in (ops1, boss_admin):
        assert client_for(denied).post(
            f"{API}/portfolio-tasks/{original.pk}/retry/"
        ).status_code in (403, 404)
    assert not ProductChangeTask.objects.filter(retry_of=original).exists()

    started = rm.post(f"{API}/portfolio-tasks/{original.pk}/retry/")
    assert started.status_code == 200, started.content
    data = started.json()
    new_review = data["review_id"]
    assert new_review != original.portfolio_review_id and data["changes"]["status"] == "DRAFT"
    (section_,) = data["changes"]["current_revision"]["sections"]
    assert section_["retry_of_task_id"] == original.pk and data["changes"]["tasks"] == []
    assert rm.post(f"{API}/portfolio-tasks/{original.pk}/retry/").status_code == 400  # not twice
    changes = f"{API}/portfolio-reviews/{new_review}/changes/"
    current = rm.get(changes).json()
    sub = rm.post(changes + "submit/", {"review_version": current["review_version"]}, format="json")
    assert sub.status_code == 200, sub.content
    assert (
        rm.post(
            f"{API}/portfolio-reviews/{new_review}/accept-all/",
            {"review_version": sub.json()["review_version"], "remarks": "x"},
            format="json",
        ).status_code
        == 403
    )  # the RM never approves
    done = client_for(admin1).post(
        f"{API}/portfolio-reviews/{new_review}/accept-all/",
        {"review_version": sub.json()["review_version"], "remarks": "Approved again"},
        format="json",
    )
    assert done.status_code == 200, done.content
    fresh = ProductChangeTask.objects.get(retry_of=original)
    assert fresh.status == "PENDING" and fresh.portfolio_review_id == new_review
    original.refresh_from_db()
    assert original.status == "CANCELLED"
    after = rm.get(review_url).json()["tasks"][0]
    assert after["can_retry"] is False and after["retried_by"] == [
        {"id": fresh.pk, "status": "PENDING"}
    ]


# --- the cancellation decider authority, in the database
# ---------------------------------------------------------


DECIDE_SQL = (
    "UPDATE portfolio_changes_cancellation SET status='APPROVED', decided_by_id=%s, "
    "decided_at=now(), "
    "decision_note='Agreed', version=version+1 WHERE id=%s"
)


def test_the_database_refuses_a_decider_without_the_approval_permission_or_the_admin_role(
    task,  # noqa: F811
    ops1,
    ops2,
    admin2,
    boss_admin,
    rm_user,
):
    request = request_cancel(ops1, task)
    for outsider in (ops2, rm_user, boss_admin, ops1):  # not Admin / Boss holder / the requester
        with pytest.raises(DatabaseError), transaction.atomic():
            run(DECIDE_SQL, [outsider.pk, request.pk])
    # an Admin whose group no longer carries clients.approve_portfolio_review is refused too
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        run(
            "DELETE FROM auth_group_permissions WHERE permission_id IN (SELECT p.id FROM "
            "auth_permission p "
            "JOIN django_content_type ct ON ct.id = p.content_type_id "
            "WHERE ct.app_label = 'clients' AND p.codename = 'approve_portfolio_review')"
        )
        run(DECIDE_SQL, [admin2.pk, request.pk])
    assert "approve_portfolio_review" in str(caught.value)
    request.refresh_from_db()
    assert request.status == "PENDING"
    # the authorized, uninvolved Admin succeeds with the same direct statement (a rolled-back
    # transaction above
    # changed no permission anywhere)
    with transaction.atomic():
        run(DECIDE_SQL, [admin2.pk, request.pk])
        run(
            "UPDATE portfolio_changes_task SET status='CANCELLED', version=version+1 WHERE id=%s",
            [task.pk],
        )
    request.refresh_from_db()
    task.refresh_from_db()
    assert (request.status, task.status) == ("APPROVED", "CANCELLED")


# --- audit follow-ups
# --------------------------------------------------------------------------------------------


def test_an_admin_who_owns_a_draft_cannot_create_a_retry_by_any_path(
    task,  # noqa: F811
    ops1,
    admin2,
    rm_user,
    sip_client,  # noqa: F811
    ops_admin,
):
    from apps.clients import portfolio as cp
    from apps.core.timeutils import now_ist

    original = cancelled(task, ops1, admin2)
    admin_review = cp.create_review(
        actor=admin2, client_id=sip_client.pk, review_date=now_ist().date()
    )
    with pytest.raises(ClientNotAllowed):  # the add-section path
        product_changes.add_retry_section(
            actor=admin2, review_id=admin_review.pk, task_id=original.pk
        )
    draft = admin_review.revisions.get(status="DRAFT")
    raw = {
        "area": "SIP_MONTHLY",
        "product_id": original.line.product_id,
        "category_id": original.line.category_id,
        "amount": "2000.00",
        "reason": "x",
        "evidence_reference": "y",
        "retry_of_task_id": original.pk,
    }
    with pytest.raises(ClientNotAllowed):  # the draft-save path
        product_changes.save_draft(
            actor=admin2, review_id=admin_review.pk, revision_version=draft.version, sections=[raw]
        )
    assert (
        not draft.product_lines.exists()
        and not ProductChangeTask.objects.filter(retry_of=original).exists()
    )


def test_a_retry_of_a_retry_never_leaves_two_live_tasks_for_one_recommendation(
    task,  # noqa: F811
    ops1,
    ops2,
    admin1,
    admin2,
    rm_user,
    sip_client,  # noqa: F811
):
    original = cancelled(task, ops1, admin2)
    review = product_changes.start_retry(actor=rm_user, task_id=original.pk)
    product_changes.submit(actor=rm_user, review_id=review.pk, review_version=review.version)
    review.refresh_from_db()
    product_changes.accept_all(
        actor=admin1, review_id=review.pk, review_version=review.version, remarks="OK"
    )
    second = ProductChangeTask.objects.get(retry_of=original)
    decide(admin2, request_cancel(ops1, second))
    second.refresh_from_db()
    assert second.status == "CANCELLED"
    assert not product_changes.can_retry(
        rm_user, original
    )  # already retried, even though that retry is cancelled
    assert product_changes.can_retry(
        rm_user, second
    )  # the latest cancelled task is what is retried next
    with pytest.raises(FieldValidationError):
        product_changes.start_retry(actor=rm_user, task_id=original.pk)


def test_a_retry_that_no_longer_fits_the_product_master_is_refused_cleanly_and_saves_nothing(
    task,  # noqa: F811
    ops1,
    admin2,
    rm_user,
    sip_client,  # noqa: F811
    product,
):
    original = cancelled(task, ops1, admin2)
    before = PortfolioReview.objects.count()
    with transaction.atomic():
        run("SET LOCAL session_replication_role = replica")
        run("UPDATE portfolio_changes_product SET is_active = false WHERE id = %s", [product.pk])
        run("SET LOCAL session_replication_role = origin")
        with pytest.raises(FieldValidationError) as caught:
            product_changes.start_retry(actor=rm_user, task_id=original.pk)
        assert "no longer be retried" in str(caught.value.fields)
        assert PortfolioReview.objects.count() == before  # no half-made review
        transaction.set_rollback(True)


def test_the_rm_adds_a_retry_section_to_an_open_review_through_the_api(
    task,  # noqa: F811
    ops1,
    admin2,
    boss_admin,
    rm_user,
    sip_client,  # noqa: F811
    client_for,
):
    original = cancelled(task, ops1, admin2)
    review = open_review(rm_user, sip_client)
    url = f"{API}/portfolio-reviews/{review.pk}/changes/retry/"
    rm = client_for(rm_user)
    for bad in ("7", True, None, 1.5, [7]):  # the task id is a whole number
        refused = rm.post(url, {"task_id": bad}, format="json")
        assert refused.status_code == 400 and "task_id" in refused.json()["fields"]
    assert rm.post(url, {}, format="json").status_code == 400
    unknown = rm.post(
        url, {"task_id": 999999}, format="json"
    )  # not a cancelled task of this client
    assert unknown.status_code == 400 and "task_id" in unknown.json()["fields"]
    for outsider in (boss_admin, admin2):  # only the client's RM edits the draft
        assert (
            client_for(outsider).post(url, {"task_id": original.pk}, format="json").status_code
            == 403
        )
    assert not review.revisions.get(status="DRAFT").product_lines.exists()

    added = rm.post(url, {"task_id": original.pk}, format="json")
    assert added.status_code == 200, added.content
    payload = added.json()
    (retry_section,) = payload["current_revision"]["sections"]
    assert retry_section["retry_of_task_id"] == original.pk
    assert payload["status"] == "DRAFT" and payload["tasks"] == []  # only a recommendation
    assert not ProductChangeTask.objects.filter(retry_of=original).exists()
    again = rm.post(url, {"task_id": original.pk}, format="json")  # not twice
    assert again.status_code == 400 and "task_id" in again.json()["fields"]
    missing = f"{API}/portfolio-reviews/999999/changes/retry/"
    assert rm.post(missing, {"task_id": original.pk}, format="json").status_code == 404
