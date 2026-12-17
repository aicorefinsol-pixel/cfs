"""Release B (30 Oct 2026): portfolio governance workflow.

Admin-only workflow (30 Oct 2026, clients 0007 / accounts 0020): the proposer (RM, or a non-Boss
Admin) drafts and submits -> a non-Boss Admin recommends or returns -> a non-Boss Admin (the same
one may) approves, returns or rejects. The Boss has no authority, even with inherited Admin
rights. Official values change only at the final approval, all at once, and only while the
official portfolio is still the one the proposal was compared with. Every rule is checked through
the API and the service, and the database guards with real SQL."""

from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.clients import portfolio
from apps.clients.models import (
    Client,
    PortfolioChange,
    PortfolioProposalLine,
    PortfolioReview,
    PortfolioReviewDecision,
    PortfolioReviewRevision,
    PortfolioValue,
)
from apps.clients.tests.workflow import final_admin, set_official
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()
API = "/api/v1/clients"


@pytest.fixture
def client_obj(assigned_lead, convert, rm_emp):
    assert convert(assigned_lead()).status_code == 201
    client = Client.objects.get()
    set_official(client, "AUM", actor=rm_emp.user, amount="1000", as_of_date=TODAY)
    return client


@pytest.fixture
def api(client_for, rm_emp, boss, admin_user, make_user):
    return {
        "rm": client_for(rm_emp.user),
        "boss": client_for(boss),
        "admin": client_for(admin_user),
        "boss_only": client_for(make_user(roles.BOSS, email="boss-only@example.com")),
    }


def _line(metric, reason="Statement received", **kw):
    return {"metric": metric, "as_of_date": TODAY.isoformat(), "reason": reason, **kw}


def _detail(c, rid):
    return c.get(f"{API}/reviews/{rid}/").json()


def _open(c, client):
    r = c.post(f"{API}/{client.pk}/reviews/", {"review_date": TODAY.isoformat()}, format="json")
    assert r.status_code == 201, r.content
    return _detail(c, r.json()["id"])


def _draft_version(review):
    return [x for x in review["revisions"] if x["status"] == "DRAFT"][0]["version"]


def _save(c, review, *lines, **extra):
    return c.put(
        f"{API}/reviews/{review['id']}/draft/",
        {"version": _draft_version(review), "lines": list(lines), **extra},
        format="json",
    )


def _submit(c, review):
    return c.post(
        f"{API}/reviews/{review['id']}/submit/", {"version": review["version"]}, format="json"
    )


def _submitted(api, client, *lines):
    review = _open(api["rm"], client)
    saved = _save(api["rm"], review, *(lines or (_line("AUM", state="KNOWN", amount="2500"),)))
    assert saved.status_code == 200, saved.content
    sub = _submit(api["rm"], saved.json())
    assert sub.status_code == 200, sub.content
    return _detail(api["rm"], review["id"])


def _recommend(api, review, who="admin"):
    """The recommend step is retired. For tests of reviews that were already RECOMMENDED when the
    single-Admin workflow arrived (legacy data) this puts a review into that state; any other
    caller meets the real API (403 for an RM / Boss, 409 for an Admin)."""
    if who != "admin":
        return api[who].post(
            f"{API}/reviews/{review['id']}/recommend/",
            {"comment": "x", "version": review["version"]},
            format="json",
        )
    from django.contrib.auth import get_user_model

    from apps.clients.models import PortfolioReview
    from apps.clients.tests.workflow import legacy_recommend

    legacy_recommend(
        PortfolioReview.objects.get(pk=review["id"]),
        get_user_model().objects.get(pk=api["admin"].session["_auth_user_id"]),
    )
    detail = api["admin"].get(f"{API}/reviews/{review['id']}/")

    class _Done:
        status_code = detail.status_code
        content = detail.content

        @staticmethod
        def json():
            return detail.json()

    return _Done


def _decide(c, review, decision="APPROVED", remarks="Approved"):
    return c.post(
        f"{API}/reviews/{review['id']}/decide/",
        {"decision": decision, "remarks": remarks, "version": review["version"]},
        format="json",
    )


def _official(client):
    return {v.metric: (v.state, v.amount) for v in PortfolioValue.objects.filter(client=client)}


# --- 1-6: the proposer's draft and submission ------------------------------------------------


def test_01_02_the_rm_creates_and_edits_their_draft_without_touching_official_values(
    api, client_obj
):
    before = _official(client_obj)
    review = _open(api["rm"], client_obj)
    assert review["status"] == "DRAFT" and review["capabilities"]["can_edit_draft"]
    first = _save(api["rm"], review, _line("AUM", state="KNOWN", amount="2000"))
    assert first.status_code == 200, first.content
    second = _save(
        api["rm"],
        first.json(),
        _line("SIP", state="KNOWN", amount="5000"),
        _line("AUM", state="KNOWN", amount="2200", evidence_reference="CAS Oct"),
    )
    assert second.status_code == 200
    lines = {x["metric"]: x for x in second.json()["revisions"][0]["lines"]}
    assert set(lines) == {"AUM", "SIP"} and lines["AUM"]["evidence_reference"] == "CAS Oct"
    stale = _save(api["rm"], first.json(), _line("AUM", state="KNOWN", amount="1"))
    assert stale.status_code == 409  # the draft moved on since that screen
    assert _official(client_obj) == before


def test_03_another_rm_can_neither_see_nor_edit_the_proposal(api, client_obj, client_for, rm2_emp):
    review = _open(api["rm"], client_obj)
    other = client_for(rm2_emp.user)
    assert other.get(f"{API}/reviews/{review['id']}/").status_code == 404
    r = other.put(
        f"{API}/reviews/{review['id']}/draft/",
        {"version": 1, "lines": [_line("AUM", state="KNOWN", amount="9")]},
        format="json",
    )
    assert r.status_code == 404


def test_04_every_changed_metric_needs_its_own_reason(api, client_obj):
    review = _open(api["rm"], client_obj)
    r = _save(
        api["rm"],
        review,
        _line("AUM", state="KNOWN", amount="5"),
        _line("SIP", reason="  ", state="UNKNOWN"),
    )
    assert r.status_code == 400 and "lines.SIP.reason" in r.json()["fields"]


def test_a_submission_needs_a_change_or_an_explicit_confirmation(api, client_obj):
    review = _open(api["rm"], client_obj)
    r = _submit(api["rm"], review)
    assert r.status_code == 400 and "lines" in r.json()["fields"]
    same = _save(api["rm"], review, _line("AUM", state="KNOWN", amount="1000"))
    r = _submit(api["rm"], same.json())  # identical to the official value: not a change
    assert r.status_code == 400 and "lines.AUM.state" in r.json()["fields"]
    both = _save(api["rm"], same.json(), _line("SIP", state="UNKNOWN"), confirms_no_change=True)
    assert both.status_code == 400


def test_05_06_a_submitted_revision_is_frozen_and_official_values_are_unchanged(api, client_obj):
    before = _official(client_obj)
    review = _submitted(api, client_obj, _line("AUM", state="KNOWN", amount="2500"))
    revision = review["revisions"][0]
    assert revision["status"] == "SUBMITTED" and revision["base_portfolio_version"] > 0
    line = revision["lines"][0]
    assert (line["old_state"], line["old_amount"], line["new_amount"]) == (
        "KNOWN",
        "1000.00",
        "2500.00",
    )
    assert _official(client_obj) == before
    again = api["rm"].put(
        f"{API}/reviews/{review['id']}/draft/",
        {"version": revision["version"], "lines": [_line("AUM", state="KNOWN", amount="1")]},
        format="json",
    )
    assert again.status_code == 409
    # The database refuses any change to the submitted revision or its lines.
    rev = PortfolioReviewRevision.objects.get(pk=revision["id"])
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioReviewRevision.objects.filter(pk=rev.pk).update(notes="edited")
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioProposalLine.objects.filter(revision=rev).update(new_amount=Decimal("1"))
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioProposalLine.objects.filter(revision=rev).delete()
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioProposalLine.objects.create(
            revision=rev, metric="SIP", new_state="UNKNOWN", new_as_of_date=TODAY, reason="x"
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioReviewRevision.objects.filter(pk=rev.pk).delete()


def test_the_direct_put_never_changes_an_official_value(api, client_obj):
    before = list(PortfolioChange.objects.filter(client=client_obj).values_list("pk"))
    for who in ("rm", "admin"):
        r = api[who].put(
            f"{API}/{client_obj.pk}/portfolio/AUM/",
            {"as_of_date": TODAY.isoformat(), "reason": "x", "state": "KNOWN", "amount": "999999"},
            format="json",
        )
        assert r.status_code == 409 and r.json()["code"] == "portfolio_change_requires_review"
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("1000.00"))
    assert list(PortfolioChange.objects.filter(client=client_obj).values_list("pk")) == before


# --- 7-12: the Admin recommendation stage -----------------------------------------------------


def test_07_09_10_the_admin_sees_and_accepts_directly_applying_the_values(api, client_obj):
    review = _submitted(api, client_obj)
    queue = api["admin"].get(f"{API}/reviews/queue/").json()["results"]
    assert [r["id"] for r in queue] == [review["id"]]
    caps = queue[0]["capabilities"]
    assert caps["can_recommend"] is False and caps["can_accept"] is True
    assert caps["can_return"] is True and caps["can_final_decide"] is True
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("1000.00"))  # nothing before accept
    done = _decide(api["admin"], review)
    assert done.status_code == 200 and done.json()["status"] == "APPROVED"
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("2500.00"))
    decision = PortfolioReviewDecision.objects.get(review_id=review["id"])
    assert (decision.stage, decision.action) == ("ADMIN", "APPROVE")
    assert api["admin"].get(f"{API}/reviews/queue/").json()["results"] == []


def test_the_admin_queue_holds_submitted_and_recommended_and_can_be_filtered(api, client_obj):
    submitted = _submitted(api, client_obj)
    both = api["admin"].get(f"{API}/reviews/queue/").json()["results"]
    assert [(r["id"], r["status"]) for r in both] == [(submitted["id"], "SUBMITTED")]
    _recommend(api, submitted)
    for wanted, expect in (
        ("SUBMITTED", []),
        ("RECOMMENDED", [submitted["id"]]),
        ("", [submitted["id"]]),
    ):
        got = api["admin"].get(f"{API}/reviews/queue/", {"status": wanted} if wanted else {})
        assert [r["id"] for r in got.json()["results"]] == expect


def test_08_the_boss_never_proposes_so_never_reviews_their_own(api, client_obj):
    r = api["boss"].post(
        f"{API}/{client_obj.pk}/reviews/", {"review_date": TODAY.isoformat()}, format="json"
    )
    assert r.status_code == 403


def test_11_12_the_admin_returns_with_a_reason_and_a_correction(api, client_obj):
    review = _submitted(api, client_obj)
    url = f"{API}/reviews/{review['id']}/return/"
    missing = api["admin"].post(
        url,
        {"reason": "Wrong", "field_comments": {"AUM": " "}, "version": review["version"]},
        format="json",
    )
    assert missing.status_code == 400 and "field_comments" in missing.json()["fields"]
    no_reason = api["admin"].post(
        url,
        {"reason": " ", "field_comments": {"AUM": "Fix it"}, "version": review["version"]},
        format="json",
    )
    assert no_reason.status_code == 400 and "reason" in no_reason.json()["fields"]
    r = api["admin"].post(
        url,
        {
            "reason": "Amount does not match the CAS",
            "field_comments": {"AUM": "Should be 2,450"},
            "version": review["version"],
        },
        format="json",
    )
    assert r.status_code == 200 and r.json()["status"] == "RETURNED"
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("1000.00"))
    decision = r.json()["decisions"][0]
    assert decision["field_comments"] == {"AUM": "Should be 2,450"}
    assert decision["stage"] == "ADMIN"


# --- 13-16: correction and history -------------------------------------------------------------


def test_13_to_16_the_rm_corrects_resubmits_and_every_round_is_kept(api, client_obj):
    review = _submitted(api, client_obj, _line("AUM", state="KNOWN", amount="2500"))
    api["admin"].post(
        f"{API}/reviews/{review['id']}/return/",
        {
            "reason": "Wrong amount",
            "field_comments": {"AUM": "Use the CAS"},
            "version": review["version"],
        },
        format="json",
    )
    returned = _detail(api["rm"], review["id"])
    assert returned["capabilities"]["can_revise"]
    revised = api["rm"].post(
        f"{API}/reviews/{review['id']}/revise/", {"version": returned["version"]}, format="json"
    )
    assert revised.status_code == 200, revised.content
    body = revised.json()
    assert [r["status"] for r in body["revisions"]] == ["SUBMITTED", "DRAFT"]
    assert body["revisions"][1]["lines"][0]["new_amount"] == "2500.00"  # prefilled
    saved = _save(
        api["rm"], body, _line("AUM", "Corrected from the CAS", state="KNOWN", amount="2450")
    )
    resub = _submit(api["rm"], saved.json())
    assert resub.status_code == 200 and resub.json()["status"] == "SUBMITTED"
    full = _detail(api["admin"], review["id"])
    assert [r["number"] for r in full["revisions"]] == [1, 2]
    assert full["revisions"][0]["lines"][0]["new_amount"] == "2500.00"  # never overwritten
    assert full["revisions"][1]["lines"][0]["reason"] == "Corrected from the CAS"
    assert [d["action"] for d in full["decisions"]] == ["RETURN"]
    assert full["decisions"][0]["field_comments"] == {"AUM": "Use the CAS"}


# --- 17-24: the Admin final decision -----------------------------------------------------------


def test_17_18_the_admin_approval_applies_every_change_at_once(api, client_obj):
    review = _submitted(
        api,
        client_obj,
        _line("AUM", state="KNOWN", amount="2500"),
        _line("INSURANCE_PREMIUM", state="KNOWN", amount="1000", frequency="MONTHLY"),
        _line("SIP", state="NOT_APPLICABLE"),
    )
    rec = _recommend(api, review).json()
    ok = _decide(api["admin"], rec)
    assert ok.status_code == 200 and ok.json()["status"] == "APPROVED"
    official = _official(client_obj)
    assert official["AUM"] == ("KNOWN", Decimal("2500.00"))
    assert official["INSURANCE_PREMIUM"] == ("KNOWN", Decimal("12000.00"))
    assert official["SIP"] == ("NOT_APPLICABLE", None)
    changes = PortfolioChange.objects.filter(client=client_obj).order_by("id")
    assert [c.reason for c in changes][-3:] == ["Statement received"] * 3
    assert (
        PortfolioReviewDecision.objects.filter(review_id=review["id"], action="APPROVE").count()
        == 1
    )


def test_a_failure_while_applying_rolls_everything_back(api, client_obj, monkeypatch):
    review = _submitted(
        api,
        client_obj,
        _line("AUM", state="KNOWN", amount="2500"),
        _line("SIP", state="KNOWN", amount="300"),
    )
    rec = _recommend(api, review).json()
    real = portfolio._apply_value

    def failing(**kw):
        if kw["metric"] == "SIP":
            raise RuntimeError("simulated failure on the second metric")
        return real(**kw)

    monkeypatch.setattr(portfolio, "_apply_value", failing)
    with pytest.raises(RuntimeError):
        portfolio.decide_review(
            actor=final_admin(),
            review_id=review["id"],
            decision="APPROVED",
            remarks="ok",
            version=rec["version"],
        )
    assert _official(client_obj) == {"AUM": ("KNOWN", Decimal("1000.00"))}
    assert PortfolioReview.objects.get(pk=review["id"]).status == "RECOMMENDED"


def test_19_20_rejection_and_return_by_the_admin_change_nothing(api, client_obj):
    review = _submitted(api, client_obj)
    rec = _recommend(api, review).json()
    returned = api["admin"].post(
        f"{API}/reviews/{review['id']}/return/",
        {
            "reason": "Needs the statement",
            "field_comments": {"AUM": "Attach it"},
            "version": rec["version"],
        },
        format="json",
    )
    assert returned.status_code == 200 and returned.json()["status"] == "RETURNED"
    assert returned.json()["decisions"][-1]["stage"] == "ADMIN"
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("1000.00"))
    revised = (
        api["rm"]
        .post(
            f"{API}/reviews/{review['id']}/revise/",
            {"version": returned.json()["version"]},
            format="json",
        )
        .json()
    )
    _submit(api["rm"], revised)
    again = _recommend(api, _detail(api["rm"], review["id"])).json()
    rejected = _decide(api["admin"], again, "REJECTED", "Not supported by evidence")
    assert rejected.status_code == 200 and rejected.json()["status"] == "REJECTED"
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("1000.00"))


def test_21_a_boss_cannot_final_approve_even_with_inherited_admin_rights(api, client_obj, boss):
    assert boss.has_perm("clients.approve_portfolio_review")  # inherited through Admin
    review = _submitted(api, client_obj)
    rec = _recommend(api, review).json()
    r = _decide(api["boss"], rec)
    assert r.status_code == 403
    assert PortfolioReview.objects.get(pk=review["id"]).status == "RECOMMENDED"
    # ... and the database refuses an Admin-stage decision row written for a Boss holder.
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioReviewDecision.objects.create(
            review_id=review["id"],
            stage="ADMIN",
            action="APPROVE",
            comment="sql",
            observed_portfolio_version=0,
            actor=boss,
        )


def test_22_the_rm_never_decides_or_recommends(api, client_obj):
    review = _submitted(api, client_obj)
    assert _recommend(api, review, who="rm").status_code == 403
    assert _decide(api["rm"], review).status_code == 403


def test_the_admin_can_accept_a_submitted_review_without_any_recommendation(api, client_obj):
    review = _submitted(api, client_obj)
    assert _decide(api["admin"], review).status_code == 200
    assert not PortfolioReviewDecision.objects.filter(
        review_id=review["id"], action="RECOMMEND"
    ).exists()


def test_the_recommend_step_is_retired_for_new_reviews(api, client_obj):
    review = _submitted(api, client_obj)
    r = api["admin"].post(
        f"{API}/reviews/{review['id']}/recommend/",
        {"comment": "ok", "version": review["version"]},
        format="json",
    )
    assert r.status_code == 409
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"
    assert not PortfolioReviewDecision.objects.filter(review_id=review["id"]).exists()


def test_23_an_admin_never_decides_their_own_proposal(client_obj, client_for, admin_user):
    proposer = client_for(admin_user)  # an Admin proposes (manage_all_clients)
    other = client_for(final_admin())
    review = _open(proposer, client_obj)
    saved = _save(proposer, review, _line("AUM", state="KNOWN", amount="1500"))
    _submit(proposer, saved.json())
    version = _detail(proposer, review["id"])["version"]
    assert _decide(proposer, _detail(proposer, review["id"])).status_code == 403
    assert (
        proposer.post(
            f"{API}/reviews/{review['id']}/return/",
            {"reason": "x", "field_comments": {"AUM": "y"}, "version": version},
            format="json",
        ).status_code
        == 403
    )
    rec = _detail(other, review["id"])
    with pytest.raises(IntegrityError), transaction.atomic():  # the database agrees
        PortfolioReviewDecision.objects.create(
            review_id=review["id"],
            stage="ADMIN",
            action="APPROVE",
            comment="sql",
            observed_portfolio_version=0,
            actor=admin_user,
        )
    assert _decide(other, rec).status_code == 200


def test_24_25_a_stale_proposal_is_never_applied(api, client_obj, rm_emp):
    review = _submitted(api, client_obj, _line("AUM", state="KNOWN", amount="2500"))
    rec = _recommend(api, review).json()
    # Another authorized change reaches the official portfolio meanwhile.
    set_official(client_obj, "SIP", actor=rm_emp.user, amount="700", as_of_date=TODAY)
    assert _detail(api["admin"], review["id"])["stale"] is True
    r = _decide(api["admin"], rec)
    assert r.status_code == 409 and r.json()["code"] == "portfolio_stale"
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("1000.00"))  # nothing applied
    assert PortfolioReview.objects.get(pk=review["id"]).status == "RECOMMENDED"
    # Returned, corrected against the current official values and approved.
    ret = (
        api["admin"]
        .post(
            f"{API}/reviews/{review['id']}/return/",
            {
                "reason": "Portfolio changed",
                "field_comments": {"AUM": "Compare again"},
                "version": rec["version"],
            },
            format="json",
        )
        .json()
    )
    revised = (
        api["rm"]
        .post(f"{API}/reviews/{review['id']}/revise/", {"version": ret["version"]}, format="json")
        .json()
    )
    _submit(api["rm"], revised)
    rec = _detail(api["rm"], review["id"])
    assert _decide(api["admin"], rec).status_code == 200
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("2500.00"))
    assert _official(client_obj)["SIP"] == ("KNOWN", Decimal("700.00"))  # not overwritten


def test_decisions_are_append_only_and_never_truncated(api, client_obj):
    review = _submitted(api, client_obj)
    _recommend(api, review)
    decision = PortfolioReviewDecision.objects.get(review_id=review["id"])
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioReviewDecision.objects.filter(pk=decision.pk).update(comment="edited")
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioReviewDecision.objects.filter(pk=decision.pk).delete()
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        for table in (
            "clients_portfolio_review_decision",
            "clients_portfolio_proposal_line",
            "clients_portfolio_review_revision",
        ):
            cursor.execute(f"ALTER TABLE {table} ENABLE TRIGGER {table}_no_truncate")
            with pytest.raises(IntegrityError), transaction.atomic():
                cursor.execute(f"TRUNCATE {table} CASCADE")
            cursor.execute(f"ALTER TABLE {table} DISABLE TRIGGER {table}_no_truncate")
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")


def test_29_each_step_is_audited(api, client_obj):
    review = _submitted(api, client_obj)
    _decide(api["admin"], review)
    actions = set(
        AuditLog.objects.filter(entity_type="client", entity_id=str(client_obj.pk)).values_list(
            "action", flat=True
        )
    )
    assert {
        "client.review_created",
        "client.review_draft_saved",
        "client.review_submitted",
        "client.review_approved",
        "client.portfolio_updated",
    } <= actions


def test_28_kyc_only_readers_never_see_a_review(api, client_obj, make_user, client_for):
    review = _open(api["rm"], client_obj)
    user = make_user(roles.EMPLOYEE, email="ops-kyc2@example.com")
    EmployeeFactory(user=user, email=user.email, department=Department.objects.get(code="OPS"))
    assert client_for(user).get(f"{API}/reviews/{review['id']}/").status_code == 403


def test_33_the_kyc_gate_still_applies_to_every_submission(api, client_obj, settings):
    settings.KYC_GATE_STAGES = ["PORTFOLIO_REVIEW_SUBMIT"]
    review = _open(api["rm"], client_obj)
    saved = _save(api["rm"], review, _line("AUM", state="KNOWN", amount="2500"))
    r = _submit(api["rm"], saved.json())
    assert r.status_code == 409 and r.json()["code"] == "kyc_not_verified"


def test_legacy_submitted_reviews_go_through_the_admin_stages_and_apply_nothing(
    api, client_obj, rm_emp
):
    """A review submitted before Release B (no revision) is recommended and decided like any
    other; it proposes nothing, so the approval applies nothing."""
    legacy = PortfolioReview.objects.create(
        client=client_obj, review_date=TODAY, created_by=rm_emp.user
    )
    PortfolioReview.objects.filter(pk=legacy.pk).update(
        status="SUBMITTED", submitted_by=rm_emp.user, submitted_at=timezone.now(), version=2
    )
    review = _detail(api["admin"], legacy.pk)
    rec = _recommend(api, review)
    assert rec.status_code == 200, rec.content
    ok = _decide(api["admin"], rec.json())
    assert ok.status_code == 200 and ok.json()["status"] == "APPROVED"
    assert _official(client_obj) == {"AUM": ("KNOWN", Decimal("1000.00"))}


def test_the_0006_reverse_refuses_while_workflow_history_exists(api, client_obj):
    import importlib

    from django.apps import apps as django_apps

    m0006 = importlib.import_module("apps.clients.migrations.0006_portfolio_review_workflow")
    m0006.refuse_losing_history(django_apps, None)  # nothing yet: allowed
    _open(api["rm"], client_obj)  # one DRAFT revision
    with pytest.raises(RuntimeError, match="1 revision"):
        m0006.refuse_losing_history(django_apps, None)


# --- Admin-only workflow: the same Admin, the Boss excluded, history kept ----------------------


def test_a_legacy_recommended_review_is_finally_approved_by_the_same_admin(api, client_obj):
    review = _submitted(api, client_obj, _line("AUM", state="KNOWN", amount="2500"))
    rec = _recommend(api, review)
    assert rec.status_code == 200 and rec.json()["status"] == "RECOMMENDED"
    done = _decide(api["admin"], rec.json())  # the very same Admin
    assert done.status_code == 200 and done.json()["status"] == "APPROVED"
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("2500.00"))
    decisions = PortfolioReviewDecision.objects.filter(review_id=review["id"]).order_by("id")
    assert [(d.stage, d.action) for d in decisions] == [
        ("ADMIN", "RECOMMEND"),
        ("ADMIN", "APPROVE"),
    ]
    assert decisions[0].actor_id == decisions[1].actor_id


@pytest.mark.parametrize("who", ["boss_only", "boss"])
def test_a_boss_has_no_portfolio_review_authority_alone_or_with_admin(api, client_obj, who):
    """`boss_only` holds just the Boss role; `boss` holds Boss + Admin (inherits every Admin
    permission). Both are refused on every workflow action and on the queue."""
    review = _submitted(api, client_obj)
    boss = api[who]
    assert boss.get(f"{API}/reviews/queue/").status_code == 403
    assert _recommend(api, review, who=who).status_code == 403
    assert (
        boss.post(
            f"{API}/reviews/{review['id']}/return/",
            {"reason": "No", "field_comments": {"AUM": "No"}, "version": review["version"]},
            format="json",
        ).status_code
        == 403
    )
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"
    rec = _recommend(api, review).json()  # a real Admin recommends
    assert _decide(boss, rec).status_code == 403
    assert _decide(boss, rec, "REJECTED", "No").status_code == 403
    assert (
        boss.post(
            f"{API}/reviews/{review['id']}/return/",
            {"reason": "No", "field_comments": {"AUM": "No"}, "version": rec["version"]},
            format="json",
        ).status_code
        == 403
    )
    assert PortfolioReview.objects.get(pk=review["id"]).status == "RECOMMENDED"
    assert (
        not PortfolioReviewDecision.objects.filter(review_id=review["id"])
        .exclude(action="RECOMMEND")
        .exists()
    )


def test_the_boss_group_has_no_portfolio_review_permission_but_admin_has_both():
    from django.contrib.auth.models import Group

    boss = set(
        Group.objects.get(name=roles.BOSS).permissions.values_list(
            "content_type__app_label", "codename"
        )
    )
    admin = set(
        Group.objects.get(name=roles.ADMIN).permissions.values_list(
            "content_type__app_label", "codename"
        )
    )
    for codename in ("recommend_portfolio_review", "approve_portfolio_review"):
        assert ("clients", codename) not in boss
        assert ("clients", codename) in admin


def test_the_service_refuses_a_boss_holder_directly(api, client_obj, boss):
    from apps.clients.errors import ClientNotAllowed

    review = _submitted(api, client_obj)
    r = PortfolioReview.objects.get(pk=review["id"])
    with pytest.raises(ClientNotAllowed):
        portfolio.decide_review(
            actor=boss, review_id=r.pk, decision="APPROVED", remarks="x", version=r.version
        )
    with pytest.raises(ClientNotAllowed):
        portfolio.return_review(
            actor=boss, review_id=r.pk, version=r.version, reason="x", field_comments={"AUM": "y"}
        )
    assert portfolio.can_recommend(boss, r) is False
    assert portfolio.can_final_decide(boss, r) is False


def test_the_database_refuses_a_boss_holder_and_a_new_boss_stage_decision(api, client_obj, boss):
    review = _submitted(api, client_obj)
    for stage, action in (("ADMIN", "RECOMMEND"), ("ADMIN", "APPROVE"), ("BOSS", "RECOMMEND")):
        with pytest.raises(IntegrityError), transaction.atomic():
            PortfolioReviewDecision.objects.create(
                review_id=review["id"],
                stage=stage,
                action=action,
                comment="sql",
                observed_portfolio_version=0,
                actor=boss,
            )
    # A non-Boss Admin cannot write a NEW BOSS-stage row either (BOSS-stage rows are history).
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioReviewDecision.objects.create(
            review_id=review["id"],
            stage="BOSS",
            action="RECOMMEND",
            comment="sql",
            observed_portfolio_version=0,
            actor=final_admin(),
        )
    assert not PortfolioReviewDecision.objects.filter(review_id=review["id"]).exists()


def test_historical_boss_stage_decisions_stay_readable_untouched_and_append_only(
    api, client_obj, boss
):
    """A review recommended by the Boss before the Admin-only workflow: its BOSS-stage row is
    shown as it was, is never changed by the new flow, and the Admin finishes the review."""
    review = _submitted(api, client_obj, _line("AUM", state="KNOWN", amount="2500"))
    table = "clients_portfolio_review_decision"
    guard = "clients_portfolio_decision_guard"
    with connection.cursor() as cursor:  # re-create the pre-0007 history inside this test only
        cursor.execute(f"ALTER TABLE {table} DISABLE TRIGGER {guard}")
        old = PortfolioReviewDecision.objects.create(
            review_id=review["id"],
            revision=PortfolioReviewRevision.objects.get(
                review_id=review["id"], status="SUBMITTED"
            ),
            stage="BOSS",
            action="RECOMMEND",
            comment="Boss: matches the statement",
            observed_portfolio_version=7,
            actor=boss,
        )
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")  # settle the FK checks before the DDL
        cursor.execute(f"ALTER TABLE {table} ENABLE TRIGGER {guard}")
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")
    PortfolioReview.objects.filter(pk=review["id"]).update(
        status="RECOMMENDED", version=review["version"] + 1
    )
    snapshot = PortfolioReviewDecision.objects.values().get(pk=old.pk)

    detail = _detail(api["admin"], review["id"])
    assert [(d["stage"], d["action"], d["comment"]) for d in detail["decisions"]] == [
        ("BOSS", "RECOMMEND", "Boss: matches the statement")
    ]
    done = _decide(api["admin"], detail)
    assert done.status_code == 200 and done.json()["status"] == "APPROVED"
    final = _detail(api["admin"], review["id"])
    assert [(d["stage"], d["action"]) for d in final["decisions"]] == [
        ("BOSS", "RECOMMEND"),
        ("ADMIN", "APPROVE"),
    ]
    assert PortfolioReviewDecision.objects.values().get(pk=old.pk) == snapshot  # untouched
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioReviewDecision.objects.filter(pk=old.pk).update(comment="edited")
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioReviewDecision.objects.filter(pk=old.pk).delete()


def test_recommendation_return_and_rejection_reasons_stay_mandatory(api, client_obj):
    review = _submitted(api, client_obj)
    rec = _recommend(api, review).json()
    no_note = _decide(api["admin"], rec, "APPROVED", " ")
    assert no_note.status_code == 400 and "remarks" in no_note.json()["fields"]
    no_reason = _decide(api["admin"], rec, "REJECTED", "")
    assert no_reason.status_code == 400 and "remarks" in no_reason.json()["fields"]
    assert PortfolioReview.objects.get(pk=review["id"]).status == "RECOMMENDED"


def test_a_submitted_revision_and_its_lines_stay_immutable(api, client_obj):
    review = _submitted(api, client_obj, _line("AUM", state="KNOWN", amount="2500"))
    _recommend(api, review)
    revision = PortfolioReviewRevision.objects.get(review_id=review["id"])
    line = PortfolioProposalLine.objects.get(revision=revision)
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioReviewRevision.objects.filter(pk=revision.pk).update(notes="edited")
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioReviewRevision.objects.filter(pk=revision.pk).delete()
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioProposalLine.objects.filter(pk=line.pk).update(reason="edited")
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioProposalLine.objects.filter(pk=line.pk).delete()


def test_the_final_snapshot_is_written_with_the_approval_and_only_with_it(
    api, client_obj, monkeypatch
):
    review = _submitted(
        api,
        client_obj,
        _line("AUM", state="KNOWN", amount="2500"),
        _line("SIP", state="KNOWN", amount="300"),
    )
    rec = _recommend(api, review).json()
    assert PortfolioReview.objects.get(pk=review["id"]).snapshot.count() == 0
    real = portfolio._apply_value

    def failing(**kw):
        if kw["metric"] == "SIP":
            raise RuntimeError("simulated failure")
        return real(**kw)

    monkeypatch.setattr(portfolio, "_apply_value", failing)
    with pytest.raises(RuntimeError):
        portfolio.decide_review(
            actor=final_admin(),
            review_id=review["id"],
            decision="APPROVED",
            remarks="ok",
            version=rec["version"],
        )
    assert PortfolioReview.objects.get(pk=review["id"]).snapshot.count() == 0  # rolled back
    monkeypatch.undo()
    assert _decide(api["admin"], rec).status_code == 200
    snap = {x.metric: x.amount for x in PortfolioReview.objects.get(pk=review["id"]).snapshot.all()}
    assert snap["AUM"] == Decimal("2500.00") and snap["SIP"] == Decimal("300.00")


def test_a_stale_version_is_refused_at_every_admin_step(api, client_obj):
    review = _submitted(api, client_obj)
    stale = _decide(api["admin"], {**review, "version": review["version"] - 1})
    assert stale.status_code == 409
    rec = _recommend(api, review).json()
    assert (
        api["admin"]
        .post(
            f"{API}/reviews/{review['id']}/decide/",
            {"decision": "APPROVED", "remarks": "ok", "version": rec["version"] - 1},
            format="json",
        )
        .status_code
        == 409
    )
    assert (
        api["admin"]
        .post(
            f"{API}/reviews/{review['id']}/return/",
            {"reason": "r", "field_comments": {"AUM": "c"}, "version": rec["version"] - 1},
            format="json",
        )
        .status_code
        == 409
    )


def test_the_0007_reverse_refuses_while_admin_recommendations_exist(api, client_obj):
    import importlib

    from django.apps import apps as django_apps

    m0007 = importlib.import_module("apps.clients.migrations.0007_admin_only_portfolio_review")
    m0007.refuse_losing_history(django_apps, None)  # nothing yet: allowed
    _recommend(api, _submitted(api, client_obj))
    with pytest.raises(RuntimeError, match="1 ADMIN-stage RECOMMEND"):
        m0007.refuse_losing_history(django_apps, None)
