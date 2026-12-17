# ruff: noqa: F401, F811  (shared fixtures are imported, then requested by name)
"""Phase 4 Client Context (31 Oct 2026): the lightweight, read-only history endpoints.

- GET /clients/{id}/portfolio/changes/?limit=N: the latest N approved changes, newest first
  (without `limit` the endpoint is unchanged: every change, oldest first).
- GET /clients/{id}/reviews/?summary=1&limit=N: past reviews, newest first, with no per-review
  capability queries. The scope is the client's own: an RM sees only clients assigned to them,
  and the whole history of such a client whichever RM acted on it."""

from datetime import date, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.accounts import roles
from apps.clients import services
from apps.clients.models import Client, PortfolioChange, PortfolioReview
from apps.clients.tests.workflow import final_admin, set_official
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()
API = "/api/v1/clients"


@pytest.fixture
def client_obj(assigned_lead, convert):
    assert convert(assigned_lead()).status_code == 201
    return Client.objects.get()


def _changes(client, rm_emp, count):
    metrics = ["AUM", "SIP", "INSURANCE_PREMIUM", "LOAN_SANCTIONED", "LOAN_OUTSTANDING"]
    for i in range(count):
        set_official(
            client,
            metrics[i % 5],
            actor=rm_emp.user,
            amount=str(1000 + i),
            as_of_date=TODAY - timedelta(days=count - i),
            frequency="MONTHLY" if metrics[i % 5] == "INSURANCE_PREMIUM" else "",
        )


def _review(client, status, review_date, rm_emp, admin=None):
    extra = {}
    if status in ("SUBMITTED", "RECOMMENDED", "APPROVED", "REJECTED"):
        extra.update(submitted_by=rm_emp.user, submitted_at=timezone.now())
    if status in ("APPROVED", "REJECTED"):
        extra.update(decided_by=admin, decided_at=timezone.now(), decision_remarks="Checked")
    return PortfolioReview.objects.create(
        client=client, review_date=review_date, status=status, created_by=rm_emp.user, **extra
    )


# --- approved change history ------------------------------------------------------------


def test_the_change_history_is_limited_and_newest_first(client_for, rm_emp, client_obj):
    _changes(client_obj, rm_emp, 7)
    c = client_for(rm_emp.user)
    limited = c.get(f"{API}/{client_obj.pk}/portfolio/changes/", {"limit": 3}).json()
    everything = c.get(f"{API}/{client_obj.pk}/portfolio/changes/").json()
    assert len(everything) == 7 and len(limited) == 3
    assert [r["id"] for r in limited] == [r["id"] for r in reversed(everything)][:3]
    assert limited[0]["id"] > limited[1]["id"] > limited[2]["id"]
    assert [r["id"] for r in everything] == sorted(r["id"] for r in everything)  # unchanged
    row = limited[0]
    assert {
        "metric",
        "old_state",
        "new_state",
        "new_amount",
        "new_as_of_date",
        "reason",
        "actor",
        "created_at",
    } <= set(row)


def test_the_limit_is_validated(client_for, rm_emp, client_obj):
    c = client_for(rm_emp.user)
    for bad in ("0", "201", "-1", "x"):
        changes = c.get(f"{API}/{client_obj.pk}/portfolio/changes/", {"limit": bad})
        reviews = c.get(f"{API}/{client_obj.pk}/reviews/", {"summary": 1, "limit": bad})
        assert changes.status_code == 400 and reviews.status_code == 400


# --- past review history ----------------------------------------------------------------


def test_the_review_summary_is_light_limited_and_newest_first(client_for, rm_emp, client_obj):
    admin = final_admin()
    first = _review(client_obj, "APPROVED", TODAY - timedelta(days=90), rm_emp, admin)
    second = _review(client_obj, "REJECTED", TODAY - timedelta(days=30), rm_emp, admin)
    third = _review(client_obj, "SUBMITTED", TODAY - timedelta(days=1), rm_emp)
    c = client_for(rm_emp.user)
    rows = c.get(f"{API}/{client_obj.pk}/reviews/", {"summary": 1}).json()
    assert [r["id"] for r in rows] == [third.pk, second.pk, first.pk]
    assert [
        r["id"] for r in c.get(f"{API}/{client_obj.pk}/reviews/", {"summary": 1, "limit": 2}).json()
    ] == [third.pk, second.pk]
    row = rows[2]
    assert row["status"] == "APPROVED" and row["decision_remarks"] == "Checked"
    assert row["proposer_name"] and row["decided_by_name"] == (admin.get_full_name() or admin.email)
    assert row["revisions_count"] == 0 and row["decided_at"] is not None
    assert "capabilities" not in row and "snapshot" not in row and "can_decide" not in row
    # without `summary` the full list is unchanged
    full = c.get(f"{API}/{client_obj.pk}/reviews/").json()
    assert "capabilities" in full[0] and "snapshot" in full[0]


def _count_queries(c, url, params):
    with CaptureQueriesContext(connection) as ctx:
        assert c.get(url, params).status_code == 200
    return len(ctx)


def test_the_history_queries_do_not_grow_with_the_amount_of_history(client_for, rm_emp, client_obj):
    admin = final_admin()
    c = client_for(rm_emp.user)
    reviews_url = f"{API}/{client_obj.pk}/reviews/"
    changes_url = f"{API}/{client_obj.pk}/portfolio/changes/"
    _review(client_obj, "APPROVED", TODAY - timedelta(days=200), rm_emp, admin)
    _changes(client_obj, rm_emp, 2)
    small_reviews = _count_queries(c, reviews_url, {"summary": 1})
    small_changes = _count_queries(c, changes_url, {"limit": 50})
    for i in range(12):
        _review(
            client_obj,
            "APPROVED" if i % 2 else "REJECTED",
            TODAY - timedelta(days=i),
            rm_emp,
            admin,
        )
    _changes(client_obj, rm_emp, 20)
    assert _count_queries(c, reviews_url, {"summary": 1}) == small_reviews
    assert _count_queries(c, changes_url, {"limit": 50}) == small_changes


# --- scope ------------------------------------------------------------------------------


def test_an_rm_cannot_read_the_history_of_a_client_that_is_not_theirs(
    client_for, rm_emp, rm2_emp, client_obj
):
    _changes(client_obj, rm_emp, 2)
    _review(client_obj, "SUBMITTED", TODAY, rm_emp)
    other = client_for(rm2_emp.user)
    assert other.get(f"{API}/{client_obj.pk}/portfolio/changes/", {"limit": 5}).status_code == 404
    assert other.get(f"{API}/{client_obj.pk}/reviews/", {"summary": 1}).status_code == 404


def test_the_new_rm_sees_the_clients_whole_approved_history_after_a_reassignment(
    client_for, rm_emp, rm2_emp, client_obj, admin_user
):
    _changes(client_obj, rm_emp, 3)
    _review(client_obj, "APPROVED", TODAY - timedelta(days=60), rm_emp, final_admin())
    services.reassign(
        actor=admin_user, client_id=client_obj.pk, rm_id=rm2_emp.pk, reason="Territory change"
    )
    new_rm = client_for(rm2_emp.user)
    changes = new_rm.get(f"{API}/{client_obj.pk}/portfolio/changes/", {"limit": 50}).json()
    assert len(changes) == 3
    assert len(new_rm.get(f"{API}/{client_obj.pk}/reviews/", {"summary": 1}).json()) == 1
    # the previous RM no longer holds the client
    old_rm = client_for(rm_emp.user)
    assert old_rm.get(f"{API}/{client_obj.pk}/portfolio/changes/").status_code == 404


def test_a_kyc_only_reader_and_anonymous_users_are_refused(
    client_for, api_client, make_user, client_obj
):
    user = make_user(roles.EMPLOYEE, email="ops-kyc3@example.com")
    EmployeeFactory(user=user, email=user.email, department=Department.objects.get(code="OPS"))
    c = client_for(user)
    assert c.get(f"{API}/{client_obj.pk}/portfolio/changes/").status_code == 403
    assert c.get(f"{API}/{client_obj.pk}/reviews/", {"summary": 1}).status_code == 403
    assert api_client.get(f"{API}/{client_obj.pk}/reviews/", {"summary": 1}).status_code in (
        401,
        403,
    )


def test_the_history_endpoints_change_nothing(client_for, rm_emp, client_obj):
    _changes(client_obj, rm_emp, 2)
    _review(client_obj, "SUBMITTED", TODAY, rm_emp)
    before = (list(PortfolioChange.objects.values()), list(PortfolioReview.objects.values()))
    c = client_for(rm_emp.user)
    c.get(f"{API}/{client_obj.pk}/portfolio/changes/", {"limit": 50})
    c.get(f"{API}/{client_obj.pk}/reviews/", {"summary": 1, "limit": 10})
    after = (list(PortfolioChange.objects.values()), list(PortfolioReview.objects.values()))
    assert after == before
    assert c.post(f"{API}/{client_obj.pk}/portfolio/changes/", {}, format="json").status_code == 405
