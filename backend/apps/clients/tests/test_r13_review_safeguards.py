# ruff: noqa: F401, F811  (the shared `people` fixture is imported, then requested by name)
"""R13 safeguards (29 Oct 2026): review-date bounds at creation, and no review may change a
FINALIZED KRA month - refused at creation and re-checked at approval, following R13's own
attribution (the RM who held the client, active, at that month's cutoff). Delayed approval of a
review dated in a month that is NOT finalized still counts (existing R13 policy)."""

from datetime import date
from fractions import Fraction

import pytest

from apps.accounts import roles
from apps.clients import portfolio
from apps.clients import services as client_services
from apps.clients.errors import ReviewMonthFinalized, ReviewStateError
from apps.clients.models import ClientEvent, PortfolioReview
from apps.clients.tests.workflow import final_admin, recommend_and_decide, submit_unchanged
from apps.core.errors import FieldValidationError
from apps.crm import dashboards
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.performance import metrics, services
from apps.performance import review_services as review
from apps.performance.models import PerformanceStatus
from apps.performance.tests.test_rm_metrics import _client
from apps.performance.tests.test_rm_plan_end_to_end import _activate_rm_plan, at, ist, people

pytestmark = pytest.mark.django_db


def _create(people, client, review_date):
    return portfolio.create_review(
        actor=people["rm"].user, client_id=client.pk, review_date=review_date
    )


def _date_error(people, client, review_date):
    with pytest.raises(FieldValidationError) as exc:
        _create(people, client, review_date)
    return " ".join(exc.value.fields["review_date"])


def _approved(people, client, review_date, when):
    with at(*when):
        r = _create(people, client, review_date)
        r = submit_unchanged(people["rm"].user, r)
        # Release B: the Boss recommends, a non-Boss Admin approves.
        return recommend_and_decide(r, boss=people["boss"])


def _second_rm(make_user, email="rm2@example.com"):
    return EmployeeFactory(
        user=make_user(roles.RELATIONSHIP_MANAGER, email=email),
        full_name="Second RM",
        department=Department.objects.get(code="RM"),
    )


def _finalize_december(people, employee):
    record = services.calculate_month(
        actor=None, employee=employee, year=2026, month=12, now=ist(2027, 1, 2, 9, 0)
    )
    with at(2027, 1, 2, 10, 0):
        record = review.submit(actor=people["hr"], performance=record, version=record.version)
        record = review.finalize(actor=people["hr"], performance=record, version=record.version)
    assert record.status == PerformanceStatus.FINALIZED
    return record


# --- A1: date bounds -----------------------------------------------------------------------------


def test_today_and_exactly_seven_days_back_are_accepted(people):
    client = _client(people, "9130000001", when=(2026, 9, 1, 10, 0))
    with at(2026, 11, 20, 10, 0):
        first = _create(people, client, date(2026, 11, 20))
    assert first.review_date == date(2026, 11, 20)
    other = _client(people, "9130000002", when=(2026, 9, 1, 10, 0))
    with at(2026, 11, 20, 10, 0):
        week = _create(people, other, date(2026, 11, 13))  # today - 7 days, inclusive
    assert week.review_date == date(2026, 11, 13)


def test_eight_days_back_and_future_dates_are_refused(people):
    client = _client(people, "9130000003", when=(2026, 9, 1, 10, 0))
    with at(2026, 11, 20, 10, 0):
        assert "at most 7 days back" in _date_error(people, client, date(2026, 11, 12))
        assert "not in the future" in _date_error(people, client, date(2026, 11, 21))
        assert "Give the review date" in _date_error(people, client, None)
    assert not PortfolioReview.objects.filter(client=client).exists()
    assert not ClientEvent.objects.filter(client=client, action="review.created").exists()


def test_the_backdate_window_is_a_setting(people, settings):
    settings.PORTFOLIO_REVIEW_MAX_BACKDATE_DAYS = 2
    client = _client(people, "9130000004", when=(2026, 9, 1, 10, 0))
    with at(2026, 11, 20, 10, 0):
        assert "at most 2 days back" in _date_error(people, client, date(2026, 11, 17))
        assert _create(people, client, date(2026, 11, 18)).review_date == date(2026, 11, 18)


def test_a_date_before_onboarding_is_refused(people):
    client = _client(people, "9130000005", when=(2026, 11, 18, 10, 0))  # onboarded 18 Nov IST
    with at(2026, 11, 20, 10, 0):
        assert "before the client was onboarded" in _date_error(people, client, date(2026, 11, 17))
        assert _create(people, client, date(2026, 11, 18)).review_date == date(2026, 11, 18)


def test_a_date_before_the_latest_approved_review_is_refused_equal_is_allowed(people):
    client = _client(people, "9130000006", when=(2026, 9, 1, 10, 0))
    _approved(people, client, date(2026, 11, 16), (2026, 11, 18, 10, 0))
    with at(2026, 11, 20, 10, 0):
        assert "before the latest approved review" in _date_error(
            people, client, date(2026, 11, 15)
        )
        same = _create(people, client, date(2026, 11, 16))  # not earlier: allowed
    assert same.review_date == date(2026, 11, 16)


def test_draft_submitted_and_rejected_reviews_do_not_set_the_boundary(people):
    client = _client(people, "9130000007", when=(2026, 9, 1, 10, 0))
    with at(2026, 11, 19, 10, 0):
        later = _create(people, client, date(2026, 11, 19))
        later = submit_unchanged(people["rm"].user, later)
    with at(2026, 11, 20, 10, 0):
        # SUBMITTED (open): the one-open-review rule answers, never a date-boundary error.
        with pytest.raises(ReviewStateError):
            _create(people, client, date(2026, 11, 14))
        recommend_and_decide(
            later, boss=people["boss"], decision="REJECTED", remarks="Statement missing"
        )
        earlier = _create(people, client, date(2026, 11, 14))  # REJECTED does not bound
    assert earlier.review_date == date(2026, 11, 14)


# --- A2 / A3: finalized KRA months -------------------------------------------------------------


def test_a_review_dated_in_a_finalized_month_of_the_clients_rm_is_refused(people):
    _activate_rm_plan(people)
    client = _client(people, "9130000010", when=(2026, 11, 25, 10, 0))
    _finalize_december(people, people["rm"])
    with at(2027, 1, 5, 10, 0), pytest.raises(ReviewMonthFinalized):
        _create(people, client, date(2026, 12, 30))
    assert not PortfolioReview.objects.filter(client=client).exists()
    with at(2027, 1, 5, 10, 0):  # a January date is unaffected
        assert _create(people, client, date(2027, 1, 2)).status == "DRAFT"


def test_a_finalized_month_of_an_unrelated_rm_does_not_block(people, make_user):
    _activate_rm_plan(people)
    other = _second_rm(make_user)
    client = _client(people, "9130000011", when=(2026, 11, 25, 10, 0))
    _finalize_december(people, other)
    with at(2027, 1, 5, 10, 0):
        assert _create(people, client, date(2026, 12, 30)).review_date == date(2026, 12, 30)


def test_the_rm_who_held_the_client_at_the_cutoff_decides_not_the_current_owner(people, make_user):
    _activate_rm_plan(people)
    other = _second_rm(make_user)
    held = _client(people, "9130000012", when=(2026, 11, 25, 10, 0))  # rm at the Dec cutoff
    moved_in = _client(people, "9130000013", when=(2026, 11, 25, 10, 0))
    with at(2026, 12, 10, 10, 0):  # before the cutoff: `moved_in` belongs to `other` in Dec
        moved_in = client_services.reassign(
            actor=people["boss"], client_id=moved_in.pk, rm_id=other.pk, reason="Territory change"
        )
    _finalize_december(people, people["rm"])
    with at(2027, 1, 3, 10, 0):  # after the cutoff the owners swap
        client_services.reassign(
            actor=people["boss"], client_id=held.pk, rm_id=other.pk, reason="Territory change"
        )
        client_services.reassign(
            actor=people["boss"],
            client_id=moved_in.pk,
            rm_id=people["rm"].pk,
            reason="Territory change back",
        )
    with at(2027, 1, 5, 10, 0):
        with pytest.raises(ReviewMonthFinalized):  # `rm` held it at the finalized cutoff
            portfolio.create_review(
                actor=other.user, client_id=held.pk, review_date=date(2026, 12, 30)
            )
        ok = _create(people, moved_in, date(2026, 12, 30))  # `other` held it; not finalized
    assert ok.review_date == date(2026, 12, 30)


def test_a_client_inactive_at_the_cutoff_is_not_in_the_finalized_month(people):
    _activate_rm_plan(people)
    client = _client(people, "9130000014", when=(2026, 11, 25, 10, 0))
    with at(2026, 12, 5, 10, 0):
        client = client_services.set_active(
            actor=people["boss"], client_id=client.pk, active=False, reason="Client paused"
        )
    _finalize_december(people, people["rm"])
    with at(2027, 1, 3, 10, 0):
        client_services.set_active(
            actor=people["boss"], client_id=client.pk, active=True, reason="Client is back"
        )
    with at(2027, 1, 5, 10, 0):
        assert _create(people, client, date(2026, 12, 30)).review_date == date(2026, 12, 30)


def test_approval_is_rechecked_and_rejection_stays_possible(people):
    _activate_rm_plan(people)
    client = _client(people, "9130000015", when=(2026, 11, 25, 10, 0))
    with at(2027, 1, 1, 8, 0):  # created and submitted before December is finalized
        r = _create(people, client, date(2026, 12, 31))
        r = submit_unchanged(people["rm"].user, r)
    _finalize_december(people, people["rm"])
    with at(2027, 1, 3, 10, 0):
        # Single-Admin workflow: accepting is refused for a finalized month; nothing changes.
        events_before = ClientEvent.objects.filter(client=client).count()
        with pytest.raises(ReviewMonthFinalized):
            portfolio.decide_review(
                actor=final_admin(),
                review_id=r.pk,
                decision="APPROVED",
                remarks="Fine",
                version=r.version,
            )
        r.refresh_from_db()
        assert r.status == "SUBMITTED" and r.decided_at is None
        assert ClientEvent.objects.filter(client=client).count() == events_before
        # A review recommended before the single-Admin workflow can still be rejected.
        rejected = recommend_and_decide(r, decision="REJECTED", remarks="Month already closed")
    assert rejected.status == "REJECTED"


def test_a_delayed_approval_in_a_month_that_is_not_finalized_still_counts(people):
    _activate_rm_plan(people)
    client = _client(people, "9130000016", when=(2026, 9, 1, 10, 0))  # due 1 Dec
    with at(2026, 12, 30, 10, 0):
        r = _create(people, client, date(2026, 12, 30))
        r = submit_unchanged(people["rm"].user, r)
    services.calculate_month(
        actor=None, employee=people["rm"], year=2026, month=12, now=ist(2027, 1, 2, 9, 0)
    )  # CALCULATED, not finalized
    with at(2027, 1, 12, 10, 0):
        approved = recommend_and_decide(r, boss=people["boss"])
        value = metrics.compute("RM_R13", dashboards.month_context(people["rm"], 2026, 12))
    assert approved.status == "APPROVED"
    assert value.actual == Fraction(100) and value.detail["reviewed_client_ids"] == [client.pk]


def test_the_guard_names_the_finalized_month_of_the_review_date_only(people):
    """The guard returns the finalized KRA record that measures R13 for the review's month."""
    from apps.performance.models import MonthlyKPIScore

    _activate_rm_plan(people)
    client = _client(people, "9130000017", when=(2026, 11, 25, 10, 0))
    record = _finalize_december(people, people["rm"])
    assert MonthlyKPIScore.objects.filter(
        monthly_performance=record, kpi__metric_code="RM_R13"
    ).exists()
    from apps.performance.r13_guard import finalized_r13_month

    with at(2027, 1, 5, 10, 0):
        assert finalized_r13_month(client, date(2026, 12, 30)) == record
        assert finalized_r13_month(client, date(2026, 11, 30)) is None  # Nov not calculated
