# ruff: noqa: F401, F811  (shared fixtures are imported, then requested by name)
"""Release B governance (revised scope): D1 one central non-Boss Admin authority, D2 atomic
approval + application, D3 mandatory review version, D4 one terminal decision per review
(clients 0008). D5 (Boss/Admin exclusivity) is deferred: the existing Boss + Admin design is
asserted unchanged here.

Written against the existing Release B fixtures; DB-backed (they need the migrated schema)."""

import importlib
from decimal import Decimal

import pytest
from django.apps import apps as django_apps
from django.contrib.auth.models import Group
from django.db import IntegrityError, connection, transaction

from apps.accounts import roles
from apps.clients import portfolio
from apps.clients.errors import ClientNotAllowed, ReviewStateError
from apps.clients.models import (
    PortfolioChange,
    PortfolioReview,
    PortfolioReviewDecision,
    PortfolioReviewRevision,
)
from apps.clients.tests.test_portfolio_review_workflow import (
    API,
    _decide,
    _line,
    _official,
    _submitted,
    api,
    client_obj,
)
from apps.clients.tests.workflow import final_admin, legacy_recommend
from apps.core.errors import FieldValidationError

pytestmark = pytest.mark.django_db
APPROVE_PERM = "clients.approve_portfolio_review"
M0008 = importlib.import_module("apps.clients.migrations.0008_one_terminal_decision_per_review")
INDEX = "clients_decision_one_terminal_per_review"

INSERT_DECISION = (
    "INSERT INTO clients_portfolio_review_decision (review_id, stage, action, comment, "
    "recommendation, field_comments, observed_portfolio_version, actor_id, created_at) "
    "VALUES (%s, 'ADMIN', %s, 'sql', %s, '{}', 0, %s, now())"
)


# --- D1: one central non-Boss Admin authority -------------------------------------------------


def test_the_central_check_allows_an_admin_and_refuses_every_boss_holder(make_user):
    admin = make_user(roles.ADMIN, email="rb-admin@example.com")
    boss_with_admin = make_user(roles.ADMIN, roles.BOSS, email="rb-boss@example.com")
    boss_only = make_user(roles.BOSS, email="rb-boss-only@example.com")
    assert boss_with_admin.has_perm(APPROVE_PERM)  # inherited through the Admin group
    assert portfolio.holds_final_authority(admin, APPROVE_PERM) is True
    assert portfolio.holds_final_authority(boss_with_admin, APPROVE_PERM) is False
    assert portfolio.holds_final_authority(boss_only, APPROVE_PERM) is False
    assert portfolio.holds_final_authority(None, APPROVE_PERM) is False


def test_a_group_union_cannot_give_a_boss_the_final_authority(make_user):
    union = make_user(roles.ADMIN, roles.BOSS, roles.EMPLOYEE, email="rb-union@example.com")
    assert union.has_perm(APPROVE_PERM)
    assert portfolio.holds_final_authority(union, APPROVE_PERM) is False


def test_every_final_decision_path_uses_the_central_check(api, client_obj, boss):
    review = _submitted(api, client_obj)
    r = PortfolioReview.objects.get(pk=review["id"])
    assert portfolio.can_final_decide(boss, r) is False
    assert _decide(api["boss"], review).status_code == 403
    assert _decide(api["boss_only"], review).status_code == 403
    returned = api["boss"].post(
        f"{API}/reviews/{review['id']}/return/",
        {"reason": "No", "field_comments": {"AUM": "No"}, "version": review["version"]},
        format="json",
    )
    assert returned.status_code == 403
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"
    assert not PortfolioReviewDecision.objects.filter(review_id=review["id"]).exists()


def test_an_authorized_admin_can_approve(api, client_obj):
    review = _submitted(api, client_obj)
    done = _decide(api["admin"], review, "APPROVED", "Matches the statements")
    assert done.status_code == 200 and done.json()["status"] == "APPROVED"


def test_the_boss_recommendation_step_stays_retired(api, client_obj):
    review = _submitted(api, client_obj)
    with pytest.raises(ReviewStateError):
        portfolio.recommend_review(
            actor=final_admin(), review_id=review["id"], version=review["version"], comment="x"
        )
    assert (
        portfolio.can_recommend(final_admin(), PortfolioReview.objects.get(pk=review["id"]))
        is False
    )
    refused = api["admin"].post(
        f"{API}/reviews/{review['id']}/recommend/",
        {"comment": "x", "version": review["version"]},
        format="json",
    )
    assert refused.status_code == 409
    assert (
        api["boss"]
        .post(
            f"{API}/reviews/{review['id']}/recommend/",
            {"comment": "x", "version": review["version"]},
            format="json",
        )
        .status_code
        == 403
    )


# --- D5 deferred: the existing Boss + Admin design is untouched -----------------------------------


def test_boss_and_admin_stay_a_valid_combination(make_user):
    assert (roles.BOSS, roles.ADMIN) not in roles.EXCLUSIVE_ROLE_PAIRS
    assert (roles.ADMIN, roles.BOSS) not in roles.EXCLUSIVE_ROLE_PAIRS
    boss = make_user(roles.ADMIN, roles.BOSS, email="rb-both@example.com")
    assert sorted(boss.role_names) == sorted([roles.ADMIN, roles.BOSS])
    assert boss.has_perm(roles.PERM_MANAGE_BOSS_ROLE)  # Boss's own grant
    assert boss.has_perm(APPROVE_PERM)  # ... and the Admin-inherited one, kept as designed


# --- D3: the review version is mandatory --------------------------------------------------------


@pytest.mark.parametrize("bad", [None, True, "3", 2.5])
def test_the_service_refuses_a_missing_or_malformed_version_on_decide(api, client_obj, bad):
    review = _submitted(api, client_obj)
    with pytest.raises(FieldValidationError) as refused:
        portfolio.decide_review(
            actor=final_admin(),
            review_id=review["id"],
            decision="APPROVED",
            remarks="ok",
            version=bad,
        )
    assert "version" in refused.value.fields
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"
    assert not PortfolioReviewDecision.objects.filter(review_id=review["id"]).exists()


def test_the_service_refuses_an_omitted_version_on_decide(api, client_obj):
    review = _submitted(api, client_obj)
    with pytest.raises(TypeError):
        portfolio.decide_review(
            actor=final_admin(), review_id=review["id"], decision="APPROVED", remarks="ok"
        )


def test_the_service_refuses_a_null_version_on_return(api, client_obj):
    review = _submitted(api, client_obj)
    with pytest.raises(FieldValidationError) as refused:
        portfolio.return_review(
            actor=final_admin(),
            review_id=review["id"],
            version=None,
            reason="r",
            field_comments={"AUM": "c"},
        )
    assert "version" in refused.value.fields
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"


def test_the_api_refuses_a_missing_or_null_version(api, client_obj):
    review = _submitted(api, client_obj)
    url = f"{API}/reviews/{review['id']}/decide/"
    missing = api["admin"].post(url, {"decision": "APPROVED", "remarks": "ok"}, format="json")
    null = api["admin"].post(
        url, {"decision": "APPROVED", "remarks": "ok", "version": None}, format="json"
    )
    assert missing.status_code == 400 and "version" in missing.json()["fields"]
    assert null.status_code == 400 and "version" in null.json()["fields"]
    returned = api["admin"].post(
        f"{API}/reviews/{review['id']}/return/",
        {"reason": "r", "field_comments": {"AUM": "c"}},
        format="json",
    )
    assert returned.status_code == 400 and "version" in returned.json()["fields"]
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"


def test_a_stale_review_version_is_a_409_and_the_current_one_is_accepted(api, client_obj):
    review = _submitted(api, client_obj)
    stale = _decide(api["admin"], {**review, "version": review["version"] - 1})
    assert stale.status_code == 409
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"
    assert _decide(api["admin"], review).status_code == 200


def test_a_new_proposal_records_the_portfolio_version_it_was_compared_with(api, client_obj):
    review = _submitted(api, client_obj)
    revision = PortfolioReviewRevision.objects.get(review_id=review["id"], status="SUBMITTED")
    assert revision.base_portfolio_version is not None
    assert revision.base_portfolio_version == portfolio.portfolio_version(client_obj)


def test_a_portfolio_that_moved_since_submission_is_refused_with_409(api, client_obj, rm_emp):
    from apps.clients.tests.test_portfolio_review_workflow import TODAY
    from apps.clients.tests.workflow import set_official

    review = _submitted(api, client_obj)
    set_official(client_obj, "SIP", actor=rm_emp.user, amount="10", as_of_date=TODAY)
    refused = _decide(api["admin"], review)
    assert refused.status_code == 409 and refused.json()["code"] == "portfolio_stale"
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("1000.00"))


# --- D2: approval and application are one transaction -------------------------------------------


def test_a_failing_redemption_hook_rolls_the_whole_approval_back(api, client_obj, monkeypatch):
    from apps.redemptions import portfolio_updates

    review = _submitted(api, client_obj)
    before = PortfolioChange.objects.filter(client=client_obj).count()

    def failing(**kwargs):
        raise RuntimeError("simulated redemption hook failure")

    monkeypatch.setattr(portfolio_updates, "on_review_approved", failing)
    with pytest.raises(RuntimeError):
        portfolio.decide_review(
            actor=final_admin(),
            review_id=review["id"],
            decision="APPROVED",
            remarks="ok",
            version=review["version"],
        )
    monkeypatch.undo()
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"
    assert _official(client_obj) == {"AUM": ("KNOWN", Decimal("1000.00"))}
    assert PortfolioChange.objects.filter(client=client_obj).count() == before
    assert not PortfolioReviewDecision.objects.filter(review_id=review["id"]).exists()
    assert not PortfolioReview.objects.get(pk=review["id"]).snapshot.exists()


def test_an_approval_commits_the_decision_status_and_values_together(api, client_obj):
    review = _submitted(api, client_obj)
    assert _decide(api["admin"], review).status_code == 200
    stored = PortfolioReview.objects.get(pk=review["id"])
    assert stored.status == "APPROVED" and stored.decided_at is not None
    assert (
        PortfolioReviewDecision.objects.filter(review_id=review["id"], action="APPROVE").count()
        == 1
    )
    assert _official(client_obj)["AUM"] == ("KNOWN", Decimal("2500.00"))


# --- D4: one terminal decision per review -------------------------------------------------------


def test_a_second_decision_on_a_decided_review_is_refused(api, client_obj):
    review = _submitted(api, client_obj)
    assert _decide(api["admin"], review).status_code == 200
    again = _decide(api["admin"], {**review, "version": review["version"] + 1})
    assert again.status_code == 409
    assert (
        PortfolioReviewDecision.objects.filter(
            review_id=review["id"], action__in=["APPROVE", "REJECT"]
        ).count()
        == 1
    )


def test_an_approved_review_cannot_then_be_rejected(api, client_obj):
    review = _submitted(api, client_obj)
    assert _decide(api["admin"], review).status_code == 200
    stored = PortfolioReview.objects.get(pk=review["id"])
    with pytest.raises(ReviewStateError):
        portfolio.decide_review(
            actor=final_admin("rb-second@example.com"),
            review_id=review["id"],
            decision="REJECTED",
            remarks="no",
            version=stored.version,
        )
    assert PortfolioReview.objects.get(pk=review["id"]).status == "APPROVED"


@pytest.mark.parametrize("second", ["APPROVE", "REJECT"])
def test_the_database_refuses_a_second_terminal_decision_by_sql(api, client_obj, second):
    review = _submitted(api, client_obj)
    assert _decide(api["admin"], review).status_code == 200
    other = final_admin("rb-sql@example.com")
    with pytest.raises(IntegrityError), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(INSERT_DECISION, [review["id"], second, "", other.pk])
    assert (
        PortfolioReviewDecision.objects.filter(
            review_id=review["id"], action__in=["APPROVE", "REJECT"]
        ).count()
        == 1
    )


def test_the_database_refuses_a_second_terminal_decision_by_the_orm(api, client_obj):
    review = _submitted(api, client_obj)
    assert _decide(api["admin"], review).status_code == 200
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioReviewDecision.objects.create(
            review_id=review["id"],
            stage="ADMIN",
            action="REJECT",
            comment="orm",
            observed_portfolio_version=0,
            actor=final_admin("rb-orm@example.com"),
        )


def test_return_decisions_are_not_terminal_and_stay_unlimited(api, client_obj):
    review = _submitted(api, client_obj)
    admin = final_admin("rb-return@example.com")
    for n in range(3):
        with connection.cursor() as cursor:
            cursor.execute(INSERT_DECISION, [review["id"], "RETURN", f"fix {n}", admin.pk])
    assert (
        PortfolioReviewDecision.objects.filter(review_id=review["id"], action="RETURN").count() == 3
    )


def test_the_terminal_index_is_partial_unique_on_the_review(api, client_obj):
    with connection.cursor() as cursor:
        cursor.execute("SELECT indexdef FROM pg_indexes WHERE indexname = %s", [INDEX])
        (definition,) = cursor.fetchone()
    assert "UNIQUE" in definition and "(review_id)" in definition
    assert "APPROVE" in definition and "REJECT" in definition and "RECOMMEND" not in definition


# --- D4 migration precheck ------------------------------------------------------------------------


def _drop_index_for_the_test():
    with connection.cursor() as cursor:
        cursor.execute(f"DROP INDEX {INDEX}")  # rolled back with the test transaction


def test_the_precheck_passes_when_no_review_has_two_terminal_decisions(api, client_obj):
    _decide(api["admin"], _submitted(api, client_obj))
    M0008.precheck(django_apps, None)  # no exception
    assert (
        M0008.duplicate_terminal_reviews(
            django_apps.get_model("clients", "PortfolioReviewDecision")
        )
        == []
    )


def test_the_precheck_aborts_safely_on_existing_duplicate_terminal_decisions(api, client_obj):
    review = _submitted(api, client_obj)
    assert _decide(api["admin"], review).status_code == 200
    _drop_index_for_the_test()
    other = final_admin("rb-dup@example.com")
    with connection.cursor() as cursor:
        cursor.execute(INSERT_DECISION, [review["id"], "REJECT", "", other.pk])
    before = list(
        PortfolioReviewDecision.objects.filter(review_id=review["id"])
        .order_by("id")
        .values_list("id", "action", "comment")
    )
    with pytest.raises(RuntimeError, match=f"review {review['id']} \\(2 terminal decisions\\)"):
        M0008.precheck(django_apps, None)
    after = list(
        PortfolioReviewDecision.objects.filter(review_id=review["id"])
        .order_by("id")
        .values_list("id", "action", "comment")
    )
    assert after == before  # read-only: nothing deleted, rewritten or merged
    assert PortfolioReview.objects.get(pk=review["id"]).status == "APPROVED"


def test_the_reverse_of_0008_has_no_data_step():
    ops = M0008.Migration.operations
    assert ops[0].reverse_code.__name__ == "noop"  # the precheck does nothing on reverse
    assert ops[1].__class__.__name__ == "AddConstraint"  # reverse = drop that one index only
