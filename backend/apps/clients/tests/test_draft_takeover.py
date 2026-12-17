# ruff: noqa: F401, F811  (shared fixtures are imported, then requested by name)
"""Tier 1 draft takeover (31 Oct 2026; no schema change).

A DRAFT proposal is changed by its creator while the creator still holds the client; after a
reassignment the client's current assigned RM takes it over. `created_by` is never rewritten;
the takeover is recorded once as a ClientEvent + audit row, a reassignment flags the client's open
reviews, and everyone on the proposer side (creator, takeover editor, submitter) stays barred from
recommending or deciding. SUBMITTED / RECOMMENDED reviews are never editable this way."""

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.clients import portfolio, services
from apps.clients.models import ClientEvent, PortfolioReview, PortfolioReviewRevision
from apps.clients.tests.test_portfolio_review_workflow import (
    API,
    TODAY,
    _detail,
    _line,
    _open,
    _save,
    _submit,
    client_obj,
)
from apps.clients.tests.workflow import final_admin
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db
TAKEN = "review.draft_taken_over"
PENDING = "review.handover_pending"


@pytest.fixture
def rm3_emp(make_user):
    user = make_user(roles.RELATIONSHIP_MANAGER, email="rm3@example.com")
    return EmployeeFactory(user=user, full_name="Rita RM")


@pytest.fixture
def who(client_for, rm_emp, rm2_emp, rm3_emp, admin_user):
    return {
        "rm1": client_for(rm_emp.user),
        "rm2": client_for(rm2_emp.user),
        "rm3": client_for(rm3_emp.user),
        "admin": client_for(admin_user),
    }


def _reassign(admin_user, client, rm):
    return services.reassign(
        actor=admin_user, client_id=client.pk, rm_id=rm.pk, reason="Territory change"
    )


def _draft(who, client, *, by="rm1"):
    review = _open(who[by], client)
    return _detail(who[by], review["id"])


def _can_edit(c, review_id) -> bool:
    """False also when the caller cannot see the review at all (404)."""
    response = c.get(f"{API}/reviews/{review_id}/")
    return response.status_code == 200 and response.json()["capabilities"]["can_edit_draft"]


def _put_draft(c, review_id, version=1):
    """A direct PUT, for reviews that no longer have a DRAFT revision to read a version from."""
    return c.put(
        f"{API}/reviews/{review_id}/draft/",
        {"version": version, "lines": [_line_aum()]},
        format="json",
    )


def _line_aum():
    return _line("AUM", state="KNOWN", amount="2500")


def _events(action, review_id=None):
    qs = ClientEvent.objects.filter(action=action)
    if review_id is not None:
        qs = qs.filter(changes__review=review_id)
    return qs


# --- ownership --------------------------------------------------------------------------------


def test_the_creator_keeps_the_draft_while_still_assigned(who, client_obj, rm_emp, rm2_emp):
    review = _draft(who, client_obj)
    assert _can_edit(who["rm1"], review["id"])
    assert not _can_edit(who["rm2"], review["id"])  # not assigned, not the creator
    assert _save(who["rm1"], review, _line_aum()).status_code == 200
    assert _events(TAKEN).count() == 0


def test_the_new_assigned_rm_takes_over_an_orphaned_draft(
    who, client_obj, rm_emp, rm2_emp, admin_user
):
    review = _draft(who, client_obj)
    _reassign(admin_user, client_obj, rm2_emp)
    assert _can_edit(who["rm2"], review["id"])
    detail = _detail(who["rm2"], review["id"])
    saved = _save(who["rm2"], detail, _line_aum())
    assert saved.status_code == 200, saved.content
    assert PortfolioReview.objects.get(pk=review["id"]).created_by_id == rm_emp.user_id
    revision = PortfolioReviewRevision.objects.get(review_id=review["id"])
    assert revision.created_by_id == rm_emp.user_id  # never rewritten


def test_the_previous_rm_cannot_edit_or_see_the_draft_after_the_reassignment(
    who, client_obj, rm2_emp, admin_user
):
    review = _draft(who, client_obj)
    _reassign(admin_user, client_obj, rm2_emp)
    assert who["rm1"].get(f"{API}/reviews/{review['id']}/").status_code == 404
    refused = _save(who["rm1"], review, _line_aum())
    assert refused.status_code in (403, 404)
    assert PortfolioReviewRevision.objects.get(review_id=review["id"]).lines.count() == 0


def test_another_rm_can_neither_see_nor_edit_the_draft(who, client_obj, rm2_emp, admin_user):
    review = _draft(who, client_obj)
    _reassign(admin_user, client_obj, rm2_emp)
    assert who["rm3"].get(f"{API}/reviews/{review['id']}/").status_code == 404
    assert _save(who["rm3"], review, _line_aum()).status_code in (403, 404)


def test_an_admin_created_draft_is_never_taken_over_by_the_rm(who, client_obj, rm2_emp, admin_user):
    review = _draft(who, client_obj, by="admin")  # an Admin may propose (manage_all_clients)
    _reassign(admin_user, client_obj, rm2_emp)
    assert not _can_edit(who["rm2"], review["id"])
    assert _save(who["rm2"], review, _line_aum()).status_code == 403
    assert _can_edit(who["admin"], review["id"])
    assert _events(TAKEN).count() == 0


def test_the_creator_regains_the_draft_when_the_client_comes_back(
    who, client_obj, rm_emp, rm2_emp, admin_user
):
    review = _draft(who, client_obj)
    _reassign(admin_user, client_obj, rm2_emp)
    assert _save(who["rm2"], _detail(who["rm2"], review["id"]), _line_aum()).status_code == 200
    _reassign(admin_user, client_obj, rm_emp)
    assert _can_edit(who["rm1"], review["id"])
    assert not _can_edit(who["rm2"], review["id"])
    assert who["rm2"].get(f"{API}/reviews/{review['id']}/").status_code == 404


# --- events and audit --------------------------------------------------------------------------


def test_the_takeover_is_recorded_exactly_once_with_old_and_new_user(
    who, client_obj, rm_emp, rm2_emp, admin_user
):
    review = _draft(who, client_obj)
    _reassign(admin_user, client_obj, rm2_emp)
    assert _events(TAKEN).count() == 0  # nothing yet: the takeover is the first EDIT
    detail = _detail(who["rm2"], review["id"])
    first = _save(who["rm2"], detail, _line_aum())
    second = _save(
        who["rm2"], first.json(), _line("AUM", "Corrected", state="KNOWN", amount="2600")
    )
    assert second.status_code == 200, second.content
    submitted = _submit(who["rm2"], _detail(who["rm2"], review["id"]))
    assert submitted.status_code == 200, submitted.content
    events = _events(TAKEN, review["id"])
    assert events.count() == 1
    changes = events.get().changes
    assert (changes["old_user"], changes["new_user"], changes["created_by"]) == (
        rm_emp.user_id,
        rm2_emp.user_id,
        rm_emp.user_id,
    )
    assert events.get().actor_id == rm2_emp.user_id
    audit = AuditLog.objects.filter(action="client.review_draft_taken_over")
    assert audit.count() == 1
    assert audit.get().new_value["new_user"] == rm2_emp.user_id


def test_a_reassignment_records_handover_pending_for_open_reviews_only(
    who, client_obj, rm_emp, rm2_emp, admin_user
):
    draft = _draft(who, client_obj)
    from django.utils import timezone

    PortfolioReview.objects.create(  # a closed review: no handover event
        client=client_obj,
        review_date=TODAY,
        status="APPROVED",
        created_by=rm_emp.user,
        submitted_by=rm_emp.user,
        submitted_at=timezone.now(),
        decided_by=final_admin(),
        decided_at=timezone.now(),
        decision_remarks="ok",
    )
    _reassign(admin_user, client_obj, rm2_emp)
    events = _events(PENDING)
    assert events.count() == 1
    changes = events.get().changes
    assert changes["review"] == draft["id"]
    assert (changes["status"], changes["needs_takeover"]) == ("DRAFT", True)
    assert (changes["from_rm"], changes["to_rm"]) == (rm_emp.pk, rm2_emp.pk)
    assert events.get().actor_id == admin_user.pk
    assert AuditLog.objects.filter(action="client.review_handover_pending").count() == 1
    assert PortfolioReview.objects.get(pk=draft["id"]).status == "DRAFT"  # nothing else changed


# --- proposer-side restrictions ----------------------------------------------------------------


def test_everyone_on_the_proposer_side_stays_barred_from_deciding(
    who, client_obj, rm_emp, rm2_emp, admin_user
):
    review = _draft(who, client_obj)
    _reassign(admin_user, client_obj, rm2_emp)
    detail = _detail(who["rm2"], review["id"])
    _save(who["rm2"], detail, _line_aum())
    obj = PortfolioReview.objects.get(pk=review["id"])
    # The takeover editor is on the proposer side as soon as they have edited, even unsubmitted.
    assert portfolio._involved(rm2_emp.user, obj) is True
    assert portfolio._involved(rm_emp.user, obj) is True
    submitted = _submit(who["rm2"], _detail(who["rm2"], review["id"]))
    assert submitted.status_code == 200
    body = {"comment": "ok", "version": submitted.json()["version"]}
    for name in ("rm1", "rm2"):
        assert (
            who[name]
            .post(
                f"{API}/reviews/{review['id']}/return/",
                {"reason": "x", "field_comments": {"AUM": "y"}, "version": body["version"]},
                format="json",
            )
            .status_code
            == 403
        )
        assert (
            who[name]
            .post(
                f"{API}/reviews/{review['id']}/decide/",
                {"decision": "APPROVED", "remarks": "ok", "version": body["version"]},
                format="json",
            )
            .status_code
            == 403
        )
    assert final_admin() is not None


# --- statuses ------------------------------------------------------------------------------------


def test_submitted_reviews_do_not_become_editable_through_the_takeover(
    who, client_obj, rm2_emp, admin_user
):
    review = _draft(who, client_obj)
    saved = _save(who["rm1"], review, _line_aum())
    assert _submit(who["rm1"], saved.json()).status_code == 200
    _reassign(admin_user, client_obj, rm2_emp)
    assert not _can_edit(who["rm2"], review["id"])
    refused = _put_draft(who["rm2"], review["id"])
    assert refused.status_code == 409  # review_state
    assert _events(TAKEN).count() == 0
    pending = _events(PENDING).get().changes
    assert (pending["status"], pending["needs_takeover"]) == ("SUBMITTED", False)


def test_recommended_reviews_do_not_become_editable_through_the_takeover(
    who, client_obj, rm2_emp, admin_user
):
    review = _draft(who, client_obj)
    saved = _save(who["rm1"], review, _line_aum())
    _submit(who["rm1"], saved.json())
    from apps.clients.tests.workflow import legacy_recommend

    legacy_recommend(PortfolioReview.objects.get(pk=review["id"]), final_admin())
    _reassign(admin_user, client_obj, rm2_emp)
    assert not _can_edit(who["rm2"], review["id"])
    assert _put_draft(who["rm2"], review["id"]).status_code == 409


def test_a_returned_review_can_still_be_corrected_by_the_new_rm(
    who, client_obj, rm_emp, rm2_emp, admin_user
):
    review = _draft(who, client_obj)
    saved = _save(who["rm1"], review, _line_aum())
    submitted = _submit(who["rm1"], saved.json())
    returned = who["admin"].post(
        f"{API}/reviews/{review['id']}/return/",
        {
            "reason": "Wrong amount",
            "field_comments": {"AUM": "Use the CAS"},
            "version": submitted.json()["version"],
        },
        format="json",
    )
    assert returned.status_code == 200, returned.content
    _reassign(admin_user, client_obj, rm2_emp)
    detail = _detail(who["rm2"], review["id"])
    assert detail["capabilities"]["can_revise"]
    revised = who["rm2"].post(
        f"{API}/reviews/{review['id']}/revise/", {"version": detail["version"]}, format="json"
    )
    assert revised.status_code == 200, revised.content
    draft = [r for r in revised.json()["revisions"] if r["status"] == "DRAFT"][0]
    assert draft["created_by"]  # the new RM owns the correction from the start
    assert (
        PortfolioReviewRevision.objects.get(review_id=review["id"], status="DRAFT").created_by_id
        == rm2_emp.user_id
    )
    assert _events(TAKEN).count() == 0  # the creator of this draft IS the new RM
    saved_again = _save(
        who["rm2"], revised.json(), _line("AUM", "Fixed", state="KNOWN", amount="2450")
    )
    assert saved_again.status_code == 200
    assert _submit(who["rm2"], saved_again.json()).status_code == 200


def test_an_orphaned_correction_draft_is_taken_over_too(
    who, client_obj, rm_emp, rm2_emp, admin_user
):
    review = _draft(who, client_obj)
    saved = _save(who["rm1"], review, _line_aum())
    submitted = _submit(who["rm1"], saved.json())
    who["admin"].post(
        f"{API}/reviews/{review['id']}/return/",
        {
            "reason": "Wrong amount",
            "field_comments": {"AUM": "Use the CAS"},
            "version": submitted.json()["version"],
        },
        format="json",
    )
    detail = _detail(who["rm1"], review["id"])
    revised = who["rm1"].post(
        f"{API}/reviews/{review['id']}/revise/", {"version": detail["version"]}, format="json"
    )
    assert revised.status_code == 200, revised.content
    _reassign(admin_user, client_obj, rm2_emp)
    assert _can_edit(who["rm2"], review["id"])
    detail = _detail(who["rm2"], review["id"])
    assert (
        _save(who["rm2"], detail, _line("AUM", "Fixed", state="KNOWN", amount="2450")).status_code
        == 200
    )
    assert _events(TAKEN, review["id"]).count() == 1


def test_the_one_open_review_rule_still_blocks_a_second_review(
    who, client_obj, rm2_emp, admin_user
):
    _draft(who, client_obj)
    _reassign(admin_user, client_obj, rm2_emp)
    second = who["rm2"].post(
        f"{API}/{client_obj.pk}/reviews/", {"review_date": TODAY.isoformat()}, format="json"
    )
    assert second.status_code == 409
    assert PortfolioReview.objects.filter(client=client_obj).count() == 1
