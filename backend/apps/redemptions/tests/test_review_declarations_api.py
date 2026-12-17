"""Package 8: the RM declares redemption items on a portfolio-review draft over HTTP.

The API only admits the caller and calls `declare_items` / `withdraw_declaration`; these tests check
what the API adds (flag, visibility, privacy-safe state, error codes) and that the business rules
hold end to end: a declaration never covers an item, only the Admin's approval of a round
submitted strictly after the redemption does, and a correction round declares afresh.

Every API client is created inside `at()` so its session is valid at the story's own clock."""

import json

import pytest
from django.utils import timezone

from apps.clients import portfolio
from apps.clients.models import PortfolioChange, PortfolioReview, PortfolioValue
from apps.redemptions.models import PortfolioUpdateItem, PortfolioUpdateItemDeclaration
from apps.redemptions.tests.pu_helpers import approve as admin_approve
from apps.redemptions.tests.pu_helpers import at, line, return_review, revise, submit
from apps.redemptions.tests.test_operational_api import (  # noqa: F401  (fixtures and helpers)
    _verified,
    enabled,
    hr_user,
    plain_user,
    readers,
)
from apps.redemptions.tests.test_privacy_event_history import FORBIDDEN_KEYS, keys_of

pytestmark = pytest.mark.django_db
RV = "/api/v1/redemptions/reviews"
ITEM_KEYS = {
    "id",
    "kind",
    "status",
    "product_category",
    "execution_date",
    "amount",
    "reference",
    "declared",
    "evidence_reference",
}
STATE_KEYS = {"review_status", "stage", "can_declare", "items"}


@pytest.fixture
def api(client_for):
    return client_for


@pytest.fixture
def story(api, rm_emp, ops_a, ops_b, ops_c, kyc_client):
    """A verified execution at the story clock (hour 0): one PENDING redemption item."""
    with at(0):
        _verified(api, rm_emp, (ops_a, ops_b, ops_c), kyc_client, ref="UTR DECL-1")
    return PortfolioUpdateItem.objects.get()


def new_review(rm_emp, kyc_client):
    return portfolio.create_review(
        actor=rm_emp.user, client_id=kyc_client.pk, review_date=timezone.localdate()
    )


def declare(c, review, item, evidence="Client call note 21 Nov"):
    return c.post(
        f"{RV}/{review.pk}/declare/",
        {"declarations": [{"item": item.pk, "evidence_reference": evidence}]},
        format="json",
    )


def withdraw(c, review, item):
    return c.post(f"{RV}/{review.pk}/withdraw/", {"item": item.pk}, format="json")


def save_and_submit(rm_user, review, **line_over):
    draft = review.revisions.get(status="DRAFT")
    portfolio.save_draft(
        actor=rm_user, review_id=review.pk, version=draft.version, lines=[line(**line_over)]
    )
    review.refresh_from_db()
    return submit(rm_user, review)


def test_the_rm_sees_the_eligible_item_declares_it_and_withdraws_it(api, rm_emp, kyc_client, story):
    with at(1):
        review = new_review(rm_emp, kyc_client)
        c = api(rm_emp.user)
        body = c.get(f"{RV}/{review.pk}/items/").json()
        assert set(body) == STATE_KEYS
        assert (body["review_status"], body["stage"], body["can_declare"]) == (
            "DRAFT",
            "DRAFT",
            True,
        )
        assert len(body["items"]) == 1 and set(body["items"][0]) == ITEM_KEYS
        row = body["items"][0]
        assert (row["id"], row["status"], row["declared"], row["evidence_reference"]) == (
            story.pk,
            "PENDING",
            False,
            "",
        )
        assert (
            row["kind"],
            row["product_category"],
            row["amount"],
            row["reference"],
            row["execution_date"],
        ) == ("REDEMPTION_UPDATE", "LUMPSUM_MF", "40000.00", "UTR DECL-1", "2026-11-20")
        done = declare(c, review, story).json()
        assert done["items"][0]["declared"] is True
        assert done["items"][0]["evidence_reference"] == "Client call note 21 Nov"
        story.refresh_from_db()
        assert story.status == "PENDING"  # a declaration never covers an item
        again = declare(c, review, story, "Updated evidence").json()  # same item again: updates
        assert again["items"][0]["evidence_reference"] == "Updated evidence"
        assert PortfolioUpdateItemDeclaration.objects.count() == 1  # no duplicate declaration
        back = withdraw(c, review, story).json()
        assert back["items"][0]["declared"] is False
        assert back["items"][0]["evidence_reference"] == ""
        assert PortfolioUpdateItemDeclaration.objects.count() == 0
        nothing = withdraw(c, review, story)
        assert nothing.status_code == 400 and "item" in nothing.json()["fields"]
    detail = api(rm_emp.user).get(f"/api/v1/portfolio-updates/{story.obligation_id}/")
    events = [e["action"] for e in detail.json()["events"]]
    assert events.count("pu.item_declared") == 2 and "pu.declaration_withdrawn" in events


def test_evidence_duplicates_and_unknown_items_are_refused_with_400(api, rm_emp, kyc_client, story):
    with at(1):
        review = new_review(rm_emp, kyc_client)
        c = api(rm_emp.user)
        for evidence in ("", "   "):
            res = declare(c, review, story, evidence)
            assert res.status_code == 400, evidence
            assert "declarations.0.evidence_reference" in res.json()["fields"]
        twice = c.post(
            f"{RV}/{review.pk}/declare/",
            {
                "declarations": [
                    {"item": story.pk, "evidence_reference": "a"},
                    {"item": story.pk, "evidence_reference": "b"},
                ]
            },
            format="json",
        )
        assert twice.status_code == 400 and "declarations.1.item" in twice.json()["fields"]
        none = c.post(f"{RV}/{review.pk}/declare/", {"declarations": []}, format="json")
        assert none.status_code == 400 and "declarations" in none.json()["fields"]
        unknown = c.post(
            f"{RV}/{review.pk}/declare/",
            {"declarations": [{"item": 987654, "evidence_reference": "a"}]},
            format="json",
        )
        assert unknown.status_code == 400
        bad = c.post(
            f"{RV}/{review.pk}/declare/",
            {"declarations": [{"item": "x", "evidence_reference": "a"}]},
            format="json",
        )
        assert bad.status_code == 400
        assert PortfolioUpdateItemDeclaration.objects.count() == 0


def test_only_the_drafting_rm_can_change_declarations_and_nobody_else_leaks(
    api,
    rm_emp,
    rm2_emp,
    ops_a,
    hr_user,  # noqa: F811
    plain_user,  # noqa: F811
    readers,  # noqa: F811
    kyc_client,
    story,
):
    with at(1):
        review = new_review(rm_emp, kyc_client)
        outsiders = {"rm2": rm2_emp.user, "hr": hr_user, "plain": plain_user}
        for name, user in outsiders.items():  # cannot even see the review: the existing 404
            c = api(user)
            assert c.get(f"{RV}/{review.pk}/items/").status_code == 404, name
            assert declare(c, review, story).status_code == 404, name
            assert withdraw(c, review, story).status_code == 404, name
        # holders of clients.view_all_clients may read, never act
        for name, user in readers.items():
            c = api(user)
            body = c.get(f"{RV}/{review.pk}/items/")
            assert body.status_code == 200, name
            assert body.json()["can_declare"] is False, name
            assert declare(c, review, story).status_code == 403, name
            assert withdraw(c, review, story).status_code == 403, name
        handler = api(ops_a)  # an Operations handler holds no RM or reader role here
        assert declare(handler, review, story).status_code == 403
        assert PortfolioUpdateItemDeclaration.objects.count() == 0
        res = declare(api(rm_emp.user), review, story)
        assert res.status_code == 200


def test_responses_carry_no_internal_ids(api, rm_emp, readers, kyc_client, story):  # noqa: F811
    with at(1):
        review = new_review(rm_emp, kyc_client)
        mine = api(rm_emp.user)
        bodies = [
            mine.get(f"{RV}/{review.pk}/items/").json(),
            declare(mine, review, story).json(),
            withdraw(mine, review, story).json(),
        ]
        for user in readers.values():
            bodies.append(api(user).get(f"{RV}/{review.pk}/items/").json())
        for body in bodies:
            assert not (FORBIDDEN_KEYS & set(keys_of(body)))
            assert set(body) == STATE_KEYS and all(set(i) == ITEM_KEYS for i in body["items"])
            assert "revision" not in json.dumps(body) and "review" not in set(keys_of(body))


def test_a_submitted_round_cannot_be_changed_but_stays_visible_to_readers(
    api,
    rm_emp,
    readers,  # noqa: F811
    kyc_client,
    story,
):
    with at(1):
        review = new_review(rm_emp, kyc_client)
        mine = api(rm_emp.user)
        declare(mine, review, story)
    with at(2):
        save_and_submit(rm_emp.user, review)
    with at(3):
        mine = api(rm_emp.user)
        body = mine.get(f"{RV}/{review.pk}/items/").json()
        assert (body["review_status"], body["stage"], body["can_declare"]) == (
            "SUBMITTED",
            "SUBMITTED",
            False,
        )
        assert body["items"][0]["declared"] and body["items"][0]["status"] == "PENDING"
        assert declare(mine, review, story, "late edit").status_code == 409
        assert withdraw(mine, review, story).status_code == 409
        assert PortfolioUpdateItemDeclaration.objects.get().evidence_reference == (
            "Client call note 21 Nov"
        )  # the submitted round is untouched
        for user in readers.values():  # the Admin sees what the RM declared, with its evidence
            seen = api(user).get(f"{RV}/{review.pk}/items/").json()
            assert seen["items"][0]["declared"] and seen["items"][0]["evidence_reference"]


def test_only_the_admin_approval_covers_and_a_fresh_declaration_is_needed_after_a_return(
    api, rm_emp, admin_user, kyc_client, story
):
    with at(1):
        review = new_review(rm_emp, kyc_client)
        declare(api(rm_emp.user), review, story)
    with at(2):
        save_and_submit(rm_emp.user, review)
    story.refresh_from_db()
    assert story.status == "PENDING"  # submitting is not covering
    with at(3):
        return_review(review)
    with at(4):
        mine = api(rm_emp.user)
        returned = mine.get(f"{RV}/{review.pk}/items/").json()
        assert returned["review_status"] == "RETURNED" and returned["can_declare"] is False
        assert declare(mine, review, story).status_code == 409  # no draft until a correction starts
        revise(rm_emp.user, review)
        fresh = mine.get(f"{RV}/{review.pk}/items/").json()
        assert fresh["stage"] == "DRAFT" and fresh["can_declare"] is True
        assert fresh["items"][0]["declared"] is False  # not carried from the earlier round
        assert fresh["items"][0]["evidence_reference"] == ""
    with at(5):
        review.refresh_from_db()
        save_and_submit(rm_emp.user, review)  # resubmitted WITHOUT a fresh declaration
    with at(6):
        admin_approve(review, admin_user)
    story.refresh_from_db()
    assert story.status == "PENDING" and story.covered_by_review_id is None  # not covered
    with at(7):
        second = new_review(rm_emp, kyc_client)
        mine = api(rm_emp.user)
        assert declare(mine, second, story).status_code == 200
        save_and_submit(rm_emp.user, second, amount="4400000.00")
        story.refresh_from_db()
        assert story.status == "PENDING"  # still not covered until the Admin approves
    with at(8):
        admin_approve(second, admin_user)
        story.refresh_from_db()
        assert (story.status, story.covered_by_review_id) == ("COVERED", second.pk)
        after = api(rm_emp.user).get(f"{RV}/{second.pk}/items/").json()
        assert after["review_status"] == "APPROVED"
        assert after["items"][0]["status"] == "COVERED" and after["items"][0]["declared"]
        third = new_review(rm_emp, kyc_client)  # a covered item is no longer offered or declarable
        assert api(rm_emp.user).get(f"{RV}/{third.pk}/items/").json()["items"] == []
        assert declare(api(rm_emp.user), third, story).status_code == 400
    assert PortfolioReview.objects.filter(status="APPROVED").count() == 2
    assert PortfolioChange.objects.count() == 2  # only the approved reviews changed the portfolio
    assert [p.metric for p in PortfolioValue.objects.all()] == ["AUM"]


def test_a_round_submitted_at_the_instant_of_the_redemption_does_not_cover(
    api, rm_emp, admin_user, ops_a, ops_b, ops_c, kyc_client
):
    with at(0):  # verification and submission share one instant: not strictly after
        _verified(api, rm_emp, (ops_a, ops_b, ops_c), kyc_client, ref="UTR DECL-T")
        item = PortfolioUpdateItem.objects.get()
        review = new_review(rm_emp, kyc_client)
        assert declare(api(rm_emp.user), review, item).status_code == 200
        save_and_submit(rm_emp.user, review)
    with at(1):
        admin_approve(review, admin_user)
    item.refresh_from_db()
    assert item.status == "PENDING"
    events = [e.action for e in item.obligation.events.all()]
    assert "pu.item_not_covered" in events and "pu.item_covered" not in events


def test_the_endpoints_do_not_exist_while_the_flag_is_off(api, settings, rm_emp, kyc_client, story):
    with at(1):
        review = new_review(rm_emp, kyc_client)
        settings.REDEMPTIONS_ENABLED = False
        c = api(rm_emp.user)
        assert c.get(f"{RV}/{review.pk}/items/").status_code == 404
        assert declare(c, review, story).status_code == 404
        assert withdraw(c, review, story).status_code == 404
        assert PortfolioUpdateItemDeclaration.objects.count() == 0
