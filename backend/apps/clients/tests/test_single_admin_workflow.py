# ruff: noqa: F401, F811  (shared fixtures are imported, then requested by name)
"""Single-Admin Portfolio Review (31 Oct 2026): RM submits -> any authorized Admin ACCEPTs or
RETURNs for changes. No Recommend step; no REJECT for new reviews; reviews already RECOMMENDED
stay actionable; every submission, decision and suggestion is kept."""

from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from apps.clients import portfolio
from apps.clients.models import (
    PortfolioChange,
    PortfolioReview,
    PortfolioReviewDecision,
    PortfolioReviewRevision,
)
from apps.clients.tests.test_portfolio_review_workflow import (
    API,
    TODAY,
    _decide,
    _detail,
    _line,
    _official,
    _open,
    _save,
    _submit,
    _submitted,
    api,
    client_obj,
)
from apps.clients.tests.workflow import final_admin, legacy_recommend

pytestmark = pytest.mark.django_db


def _return(c, review, reason="Please correct", comments=None, **extra):
    body = {"reason": reason, "version": review["version"], **extra}
    if comments is not None:
        body["field_comments"] = comments
    return c.post(f"{API}/reviews/{review['id']}/return/", body, format="json")


def _two_lines(api, client_obj):
    return _submitted(
        api,
        client_obj,
        _line("AUM", state="KNOWN", amount="2500"),
        _line("SIP", state="KNOWN", amount="300"),
    )


# --- ACCEPT ----------------------------------------------------------------------------------


def test_accept_goes_straight_from_submitted_and_applies_the_approved_values(api, client_obj):
    review = _two_lines(api, client_obj)
    before = PortfolioChange.objects.filter(client=client_obj).count()
    done = _decide(api["admin"], review, "APPROVED", "Matches the statements")
    assert done.status_code == 200 and done.json()["status"] == "APPROVED"
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("2500.00"))
    assert _official(client_obj)["SIP"] == ("KNOWN", Decimal("300.00"))
    assert PortfolioChange.objects.filter(client=client_obj).count() == before + 2
    decisions = list(PortfolioReviewDecision.objects.filter(review_id=review["id"]))
    assert [(d.stage, d.action, d.comment) for d in decisions] == [
        ("ADMIN", "APPROVE", "Matches the statements")
    ]
    assert PortfolioReview.objects.get(pk=review["id"]).decision_remarks


def test_accept_needs_a_reason(api, client_obj):
    review = _submitted(api, client_obj)
    r = _decide(api["admin"], review, "APPROVED", "  ")
    assert r.status_code == 400 and "remarks" in r.json()["fields"]
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("1000.00"))


def test_reject_is_not_available_for_a_submitted_review(api, client_obj):
    review = _submitted(api, client_obj)
    r = _decide(api["admin"], review, "REJECTED", "No")
    assert r.status_code == 409
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"


def test_the_recommend_step_is_gone_from_the_capabilities(api, client_obj):
    review = _submitted(api, client_obj)
    caps = _detail(api["admin"], review["id"])["capabilities"]
    assert caps["can_recommend"] is False
    assert caps["can_accept"] and caps["can_return"] and not caps["is_legacy_recommended"]
    rm = _detail(api["rm"], review["id"])["capabilities"]
    assert not (rm["can_accept"] or rm["can_return"] or rm["can_final_decide"])


# --- RETURN FOR CHANGES -------------------------------------------------------------------------


def test_return_needs_a_reason_and_at_least_one_metric_suggestion(api, client_obj):
    review = _two_lines(api, client_obj)
    no_reason = _return(api["admin"], review, reason=" ", comments={"AUM": "Use the CAS"})
    assert no_reason.status_code == 400 and "reason" in no_reason.json()["fields"]
    for comments in (None, {}, {"AUM": "   "}):
        r = _return(api["admin"], review, comments=comments)
        assert r.status_code == 400 and "field_comments" in r.json()["fields"], comments
    assert _return(api["admin"], review, comments={"NOT_A_METRIC": "x"}).status_code == 400
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"
    assert not PortfolioReviewDecision.objects.filter(review_id=review["id"]).exists()


def test_return_needs_no_comment_for_a_metric_that_needs_no_correction(api, client_obj):
    review = _two_lines(api, client_obj)
    r = _return(api["admin"], review, comments={"AUM": "Use the CAS value", "SIP": ""})
    assert r.status_code == 200 and r.json()["status"] == "RETURNED"
    decision = PortfolioReviewDecision.objects.get(review_id=review["id"])
    assert decision.field_comments == {"AUM": "Use the CAS value"}  # SIP: nothing to say
    assert decision.recommendation  # the summary the database requires is filled in
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("1000.00"))  # nothing applied


def test_the_rm_sees_the_reason_and_the_metric_suggestions(api, client_obj):
    review = _two_lines(api, client_obj)
    _return(
        api["admin"], review, reason="Amount does not match", comments={"AUM": "Should be 2,450"}
    )
    seen = _detail(api["rm"], review["id"])
    last = seen["decisions"][-1]
    assert (last["action"], last["comment"]) == ("RETURN", "Amount does not match")
    assert last["field_comments"] == {"AUM": "Should be 2,450"}
    assert seen["capabilities"]["can_revise"]


def test_a_returned_review_is_corrected_resubmitted_and_any_admin_may_decide_it(
    api, client_obj, client_for
):
    review = _two_lines(api, client_obj)
    returned = _return(api["admin"], review, comments={"AUM": "Use the CAS"}).json()
    revised = (
        api["rm"]
        .post(
            f"{API}/reviews/{review['id']}/revise/", {"version": returned["version"]}, format="json"
        )
        .json()
    )
    saved = _save(
        api["rm"],
        revised,
        _line("AUM", "Corrected from the CAS", state="KNOWN", amount="2450"),
        _line("SIP", state="KNOWN", amount="300"),
    )
    assert _submit(api["rm"], saved.json()).status_code == 200
    resubmitted = _detail(api["rm"], review["id"])
    assert resubmitted["status"] == "SUBMITTED"
    other = client_for(final_admin())  # NOT the Admin who returned it
    assert other.get(f"{API}/reviews/{review['id']}/").json()["capabilities"]["can_accept"]
    done = _decide(other, resubmitted, "APPROVED", "Corrected as suggested")
    assert done.status_code == 200 and done.json()["status"] == "APPROVED"
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("2450.00"))  # only the corrected value


def test_every_revision_decision_and_suggestion_is_kept(api, client_obj):
    review = _two_lines(api, client_obj)
    returned = _return(
        api["admin"], review, reason="Round 1", comments={"AUM": "Use the CAS"}
    ).json()
    revised = (
        api["rm"]
        .post(
            f"{API}/reviews/{review['id']}/revise/", {"version": returned["version"]}, format="json"
        )
        .json()
    )
    saved = _save(api["rm"], revised, _line("AUM", "Fixed", state="KNOWN", amount="2450"))
    _submit(api["rm"], saved.json())
    second = _return(
        api["admin"],
        _detail(api["rm"], review["id"]),
        reason="Round 2",
        comments={"AUM": "Still off"},
    ).json()
    full = _detail(api["admin"], second["id"])
    assert [r["number"] for r in full["revisions"]] == [1, 2]
    assert full["revisions"][0]["lines"][0]["new_amount"] == "2500.00"  # never overwritten
    assert [(d["action"], d["comment"]) for d in full["decisions"]] == [
        ("RETURN", "Round 1"),
        ("RETURN", "Round 2"),
    ]
    first = PortfolioReviewDecision.objects.filter(review_id=review["id"]).order_by("id").first()
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioReviewDecision.objects.filter(pk=first.pk).update(comment="rewritten")
    revision = PortfolioReviewRevision.objects.filter(review_id=review["id"]).order_by("number")[0]
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioReviewRevision.objects.filter(pk=revision.pk).update(notes="rewritten")


# --- legacy reviews -------------------------------------------------------------------------------


def test_a_review_already_recommended_can_still_be_accepted(api, client_obj):
    review = _two_lines(api, client_obj)
    legacy_recommend(PortfolioReview.objects.get(pk=review["id"]), final_admin())
    current = _detail(api["admin"], review["id"])
    assert current["status"] == "RECOMMENDED"
    assert current["capabilities"]["is_legacy_recommended"]
    done = _decide(api["admin"], current, "APPROVED", "Confirmed")
    assert done.status_code == 200 and done.json()["status"] == "APPROVED"
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("2500.00"))
    assert [
        d.action
        for d in PortfolioReviewDecision.objects.filter(review_id=review["id"]).order_by("id")
    ] == ["RECOMMEND", "APPROVE"]  # history preserved


def test_a_review_already_recommended_can_still_be_returned_with_suggestions(api, client_obj):
    review = _two_lines(api, client_obj)
    legacy_recommend(PortfolioReview.objects.get(pk=review["id"]), final_admin())
    current = _detail(api["admin"], review["id"])
    assert _return(api["admin"], current, comments={}).status_code == 400
    assert _return(api["admin"], current, comments={"SIP": "Check"}).status_code == 200


def test_historical_rejected_reviews_are_left_as_they_are(api, client_obj):
    review = _submitted(api, client_obj)
    legacy_recommend(PortfolioReview.objects.get(pk=review["id"]), final_admin())
    current = _detail(api["admin"], review["id"])
    assert _decide(api["admin"], current, "REJECTED", "Not supported").status_code == 200
    rejected = PortfolioReview.objects.get(pk=review["id"])
    assert rejected.status == "REJECTED"
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("1000.00"))
    assert PortfolioReviewDecision.objects.filter(review_id=review["id"]).count() == 2
    assert _decide(api["admin"], _detail(api["admin"], review["id"])).status_code == 409


# --- integrity ------------------------------------------------------------------------------------


def test_the_proposer_cannot_accept_or_return_their_own_proposal(
    client_obj, client_for, admin_user
):
    proposer = client_for(admin_user)
    review = _open(proposer, client_obj)
    saved = _save(proposer, review, _line("AUM", state="KNOWN", amount="1500"))
    _submit(proposer, saved.json())
    current = _detail(proposer, review["id"])
    assert not current["capabilities"]["can_accept"]
    assert _decide(proposer, current).status_code == 403
    assert _return(proposer, current, comments={"AUM": "x"}).status_code == 403
    assert _decide(client_for(final_admin()), current).status_code == 200  # another Admin can


def test_accept_is_refused_when_the_official_portfolio_moved(api, client_obj, rm_emp):
    from apps.clients.tests.workflow import set_official

    review = _two_lines(api, client_obj)
    set_official(
        client_obj,
        "INSURANCE_PREMIUM",
        actor=rm_emp.user,
        amount="900",
        as_of_date=TODAY,
        frequency="MONTHLY",
    )
    r = _decide(api["admin"], review)
    assert r.status_code == 409 and r.json()["code"] == "portfolio_stale"
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("1000.00"))


def test_accept_is_atomic_when_applying_fails(api, client_obj, monkeypatch):
    review = _two_lines(api, client_obj)
    real = portfolio._apply_value

    def failing(**kw):
        if kw["metric"] == "SIP":
            raise RuntimeError("simulated")
        return real(**kw)

    monkeypatch.setattr(portfolio, "_apply_value", failing)
    with pytest.raises(RuntimeError):
        portfolio.decide_review(
            actor=final_admin(),
            review_id=review["id"],
            decision="APPROVED",
            remarks="ok",
            version=review["version"],
        )
    monkeypatch.undo()
    assert _official(client_obj) == {"AUM": ("KNOWN", Decimal("1000.00"))}
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"
    assert not PortfolioReviewDecision.objects.filter(review_id=review["id"]).exists()


def test_boss_and_rm_cannot_accept_or_return(api, client_obj):
    review = _submitted(api, client_obj)
    for who in ("rm", "boss", "boss_only"):
        assert _decide(api[who], review).status_code == 403, who
        assert _return(api[who], review, comments={"AUM": "x"}).status_code == 403, who
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"


def test_a_stale_version_is_refused_for_accept_and_return(api, client_obj):
    review = _submitted(api, client_obj)
    stale = {**review, "version": review["version"] - 1}
    assert _decide(api["admin"], stale).status_code == 409
    assert _return(api["admin"], stale, comments={"AUM": "x"}).status_code == 409
