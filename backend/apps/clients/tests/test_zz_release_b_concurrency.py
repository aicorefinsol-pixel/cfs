"""Release B (D4): concurrent final decisions on one review and the database backstop.

Real concurrent transactions need committed data, so these tests use
django_db(transaction=True, serialized_rollback=True) with the same module fixture as
test_zz_round3_conversion_concurrency.py (it empties the database first and restores the seeded
migration data afterwards). A barrier makes the threads act together. Test-only."""

import threading

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.accounts import roles
from apps.clients import conversion, portfolio
from apps.clients.models import PortfolioReview, PortfolioReviewDecision
from apps.core.errors import ConflictError
from apps.leads import services as leads
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

INSERT_DECISION = (
    "INSERT INTO clients_portfolio_review_decision (review_id, stage, action, comment, "
    "recommendation, field_comments, observed_portfolio_version, actor_id, created_at) "
    "VALUES (%s, 'ADMIN', %s, 'race', '', '{}', 0, %s, now())"
)


@pytest.fixture(scope="module", autouse=True)
def _start_from_an_empty_database(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        call_command(
            "flush",
            interactive=False,
            inhibit_post_migrate=True,
            reset_sequences=False,
            verbosity=0,
        )
    yield
    with django_db_blocker.unblock():
        call_command(
            "flush",
            interactive=False,
            inhibit_post_migrate=True,
            reset_sequences=False,
            verbosity=0,
        )
        seeded = getattr(connection, "_test_serialized_contents", None)
        if seeded:
            connection.creation.deserialize_db_from_string(seeded)
        else:
            call_command("flush", interactive=False, reset_sequences=False, verbosity=0)


@pytest.fixture
def submitted(make_user):
    """A SUBMITTED review (one proposed change) plus three non-involved Admins."""
    dm = make_user(roles.DIGITAL_MARKETING_EXECUTIVE, email="rb-conc-dm@example.com")
    rm = EmployeeFactory(
        user=make_user(roles.RELATIONSHIP_MANAGER, email="rb-conc-rm@example.com"),
        department=Department.objects.get(code="RM"),
        full_name="RB Conc RM",
    )
    lead = leads.create_lead(
        actor=dm, data={"name": "RB Lead", "phone": "9000033333", "source": "REFERRAL"}
    )
    lead = leads.assign_lead(actor=dm, lead_id=lead.pk, rm_id=rm.pk, version=lead.version)
    client = conversion.convert(
        actor=rm.user,
        lead_id=lead.pk,
        version=lead.version,
        data={"name": "RB Client", "mobile": "9000033333"},
    )
    today = timezone.localdate()
    review = portfolio.create_review(actor=rm.user, client_id=client.pk, review_date=today)
    draft = review.revisions.get()
    portfolio.save_draft(
        actor=rm.user,
        review_id=review.pk,
        version=draft.version,
        lines=[
            {
                "metric": "AUM",
                "state": "KNOWN",
                "amount": "2500",
                "as_of_date": today,
                "reason": "Statement received",
            }
        ],
    )
    review.refresh_from_db()
    review = portfolio.submit_review(actor=rm.user, review_id=review.pk, version=review.version)
    admins = [make_user(roles.ADMIN, email=f"rb-conc-admin{n}@example.com") for n in range(3)]
    return review, admins


def _together(jobs):
    barrier = threading.Barrier(len(jobs), timeout=20)
    results = []

    def run(job):
        try:
            barrier.wait()
            results.append(job())
        except Exception as error:  # noqa: BLE001 - reported by the assertions
            results.append(error)
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(job,)) for job in jobs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    return results


def _terminal(review):
    return PortfolioReviewDecision.objects.filter(
        review_id=review.pk, action__in=["APPROVE", "REJECT"]
    )


def test_two_admins_approving_at_once_give_exactly_one_decision(submitted):
    review, (admin_a, admin_b, _) = submitted

    def approve(admin):
        return lambda: portfolio.decide_review(
            actor=admin,
            review_id=review.pk,
            decision="APPROVED",
            remarks="ok",
            version=review.version,
        )

    results = _together([approve(admin_a), approve(admin_b)])
    winners = [r for r in results if isinstance(r, PortfolioReview)]
    losers = [r for r in results if not isinstance(r, PortfolioReview)]
    assert len(winners) == 1 and len(losers) == 1, results
    assert isinstance(losers[0], ConflictError), losers
    assert _terminal(review).count() == 1
    assert PortfolioReview.objects.get(pk=review.pk).status == "APPROVED"


def test_an_approval_and_a_return_at_once_leave_one_outcome(submitted):
    review, (admin_a, admin_b, _) = submitted

    def approve():
        return portfolio.decide_review(
            actor=admin_a,
            review_id=review.pk,
            decision="APPROVED",
            remarks="ok",
            version=review.version,
        )

    def send_back():
        return portfolio.return_review(
            actor=admin_b,
            review_id=review.pk,
            version=review.version,
            reason="fix",
            field_comments={"AUM": "recheck"},
        )

    results = _together([approve, send_back])
    done = [r for r in results if isinstance(r, PortfolioReview)]
    assert len(done) == 1, results
    stored = PortfolioReview.objects.get(pk=review.pk)
    assert stored.status in ("APPROVED", "RETURNED")
    decisions = list(PortfolioReviewDecision.objects.filter(review_id=review.pk))
    assert len(decisions) == 1  # the loser wrote nothing
    assert (stored.status == "APPROVED") == (decisions[0].action == "APPROVE")


def test_two_direct_terminal_inserts_at_once_only_one_wins_in_the_database(submitted):
    review, (admin_a, admin_b, _) = submitted

    def insert(admin, action):
        def work():
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(INSERT_DECISION, [review.pk, action, admin.pk])
            return "ok"

        return work

    results = _together([insert(admin_a, "APPROVE"), insert(admin_b, "REJECT")])
    assert sorted(r if isinstance(r, str) else "error" for r in results) == ["error", "ok"], results
    assert any(isinstance(r, IntegrityError) for r in results), results
    assert _terminal(review).count() == 1
