"""Round 3 (WS-C, C2): object-level permission (IDOR) boundaries across clients, portfolio,
reviews, CRM and incentives.

Every request below is made by a second Relationship Manager who holds the same role and
permissions as the owner but does not own the client. Each must be refused (404 = the object is
outside the caller's scope, 403 = the action is outside the caller's role) and must change
nothing. Test-only; no production code is exercised differently."""

from datetime import date

import pytest
from django.utils import timezone

from apps.clients.models import Client, PortfolioChange, PortfolioReview, PortfolioValue
from apps.crm.models import BusinessTransaction, Opportunity, RmActivity
from apps.incentives import services as incentives
from apps.incentives.models import IncentivePlan, IncentiveStatement

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()
REFUSED = (403, 404)


@pytest.fixture
def owned(client_for, rm_emp, client_obj):
    """The owner RM records a portfolio value, a draft review and an open opportunity."""
    from apps.clients.tests.workflow import set_official

    rm = client_for(rm_emp.user)
    # Release B (30 Oct 2026): official values change only through an approved proposal; the
    # starting value is set up directly (test infrastructure).
    set_official(
        client_obj,
        "AUM",
        actor=rm_emp.user,
        amount="1000",
        as_of_date=TODAY,
        reason="Statement received",
    )
    review = rm.post(
        f"/api/v1/clients/{client_obj.pk}/reviews/",
        {"review_date": TODAY.isoformat(), "notes": "Q4"},
        format="json",
    )
    assert review.status_code == 201, review.content
    opp = rm.post(
        "/api/v1/crm/opportunities/",
        {"client": client_obj.pk, "product_category": "PMS", "potential_value": "2500000"},
        format="json",
    )
    assert opp.status_code == 201, opp.content
    return review.json(), opp.json()


def _snapshot(client):
    client.refresh_from_db()
    return (
        client.version,
        client.name,
        client.assigned_rm_id,
        PortfolioChange.objects.filter(client=client).count(),
        list(PortfolioValue.objects.filter(client=client).values_list("metric", "amount")),
        list(PortfolioReview.objects.filter(client=client).values_list("status", "version")),
        list(Opportunity.objects.filter(client=client).values_list("stage", "version")),
        RmActivity.objects.filter(client=client).count(),
        BusinessTransaction.objects.filter(client=client).count(),
    )


def test_another_rm_can_neither_read_nor_change_a_client(client_for, rm2_emp, client_obj, owned):
    review, opp = owned
    other = client_for(rm2_emp.user)
    before = _snapshot(client_obj)
    pk = client_obj.pk
    reads = {
        "detail": other.get(f"/api/v1/clients/{pk}/"),
        "history": other.get(f"/api/v1/clients/{pk}/history/"),
        "portfolio": other.get(f"/api/v1/clients/{pk}/portfolio/"),
        "portfolio changes": other.get(f"/api/v1/clients/{pk}/portfolio/changes/"),
        "reviews": other.get(f"/api/v1/clients/{pk}/reviews/"),
    }
    writes = {
        "edit": other.patch(
            f"/api/v1/clients/{pk}/",
            {"version": client_obj.version, "name": "Hijacked"},
            format="json",
        ),
        "kyc": other.post(
            f"/api/v1/clients/{pk}/kyc/",
            {"version": client_obj.version, "kyc_status": "VERIFIED"},
            format="json",
        ),
        "portfolio put": other.put(
            f"/api/v1/clients/{pk}/portfolio/AUM/",
            {"as_of_date": TODAY.isoformat(), "reason": "x", "state": "KNOWN", "amount": "999999"},
            format="json",
        ),
        "review create": other.post(
            f"/api/v1/clients/{pk}/reviews/", {"review_date": TODAY.isoformat()}, format="json"
        ),
        "review submit": other.post(
            f"/api/v1/clients/reviews/{review['id']}/submit/",
            {"version": review["version"]},
            format="json",
        ),
        "review decide": other.post(
            f"/api/v1/clients/reviews/{review['id']}/decide/",
            {"decision": "APPROVED", "remarks": "x"},
            format="json",
        ),
        "reassign": other.post(
            f"/api/v1/clients/{pk}/reassign/",
            {"version": client_obj.version, "rm": rm2_emp.pk, "reason": "mine now"},
            format="json",
        ),
        "deactivate": other.post(
            f"/api/v1/clients/{pk}/deactivate/",
            {"version": client_obj.version, "reason": "x"},
            format="json",
        ),
        "activity": other.post(
            "/api/v1/crm/activities/", {"client": pk, "kind": "PHONE_CALL"}, format="json"
        ),
        "opportunity": other.post(
            "/api/v1/crm/opportunities/",
            {"client": pk, "product_category": "PMS", "potential_value": "100"},
            format="json",
        ),
        "opportunity close": other.post(
            f"/api/v1/crm/opportunities/{opp['id']}/close/",
            {"version": opp["version"], "stage": "WON"},
            format="json",
        ),
        "transaction": other.post(
            "/api/v1/crm/transactions/",
            {
                "client": pk,
                "product_category": "LUMPSUM_MF",
                "transaction_date": TODAY.isoformat(),
                "amount": "500000",
                "external_ref": "FOLIO-X",
            },
            format="json",
        ),
    }
    leaked = {
        k: r.status_code for k, r in {**reads, **writes}.items() if r.status_code not in REFUSED
    }
    assert leaked == {}, leaked
    assert _snapshot(client_obj) == before
    # the client list and the opportunity list never show the other RM's client
    assert other.get("/api/v1/clients/").json()["count"] == 0
    listed = other.get("/api/v1/crm/opportunities/").json()
    rows = listed["results"] if isinstance(listed, dict) else listed
    assert [r for r in rows if r.get("client") == pk] == []


def test_the_owner_still_can(client_for, rm_emp, client_obj, owned):
    """Control: the same requests by the owner succeed, so the refusals above are scoping."""
    review, opp = owned
    rm = client_for(rm_emp.user)
    assert rm.get(f"/api/v1/clients/{client_obj.pk}/history/").status_code == 200
    assert (
        rm.post(
            f"/api/v1/clients/reviews/{review['id']}/submit/",
            {"version": review["version"], "confirms_no_change": True},
            format="json",
        ).status_code
        == 200
    )
    assert (
        rm.post(
            f"/api/v1/crm/opportunities/{opp['id']}/close/",
            {"version": opp["version"], "stage": "WON"},
            format="json",
        ).status_code
        == 200
    )


@pytest.fixture
def statement(boss, rm_emp):
    plan = IncentivePlan.objects.get(code="RM_INCENTIVE")
    incentives.confirm_plan_values(actor=boss, plan_id=plan.pk, note="approved for the test")
    incentives.activate_plan(actor=boss, plan_id=plan.pk)
    return incentives.calculate(actor=boss, employee_id=rm_emp.pk, year=2026, month=12)


def test_incentive_statements_are_scoped_and_rms_cannot_act_on_them(
    client_for, rm_emp, rm2_emp, statement
):
    before = IncentiveStatement.objects.values_list("status", "version").get(pk=statement.pk)
    for user in (rm_emp.user, rm2_emp.user):  # neither the owner nor another RM may act
        c = client_for(user)
        for action, body in (
            ("approve", {"version": statement.version}),
            ("hold", {"version": statement.version, "reason": "x"}),
            (
                "pay",
                {
                    "version": statement.version,
                    "paid_on": date(2027, 1, 5).isoformat(),
                    "payment_ref": "NEFT-X",
                },
            ),
        ):
            r = c.post(
                f"/api/v1/incentives/statements/{statement.pk}/{action}/", body, format="json"
            )
            assert r.status_code in REFUSED, (user.email, action, r.status_code)
    listed = client_for(rm2_emp.user).get("/api/v1/incentives/statements/").json()
    assert listed["count"] == 0
    assert (
        IncentiveStatement.objects.values_list("status", "version").get(pk=statement.pk) == before
    )
    assert Client.objects.count() == 0  # nothing else was created on the way
