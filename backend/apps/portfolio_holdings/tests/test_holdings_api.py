"""Package 2: the verified-holdings read API - the flag, the access matrix, client visibility, the
three-state contract, and data minimisation. Database tests (PostgreSQL)."""

from decimal import Decimal

import pytest

from apps.accounts import roles
from apps.clients.models import PortfolioChange, PortfolioValue
from apps.portfolio_holdings.api.serializers import check_contract
from apps.portfolio_holdings.tests.conftest import (
    add_evidence,
    add_line,
    add_mandate,
    move,
    new_snapshot,
    settle,
    submitted,
    submitted_product,
)

pytestmark = pytest.mark.django_db


def url(client):
    return f"/api/v1/clients/{client.pk}/holdings/"


def verify(snapshot, verifier):
    snapshot.refresh_from_db()
    move(snapshot, verifier, "VERIFIED", "Checked", verified_digest=snapshot.content_digest)
    settle()


@pytest.fixture
def rm_user(rm_client):
    return rm_client.assigned_rm.user


@pytest.fixture
def mis_user(make_user):
    return make_user(roles.MIS_EXECUTIVE, email="holdings-mis@example.com")


@pytest.fixture
def hr_user(make_user):
    return make_user(roles.HR, email="holdings-hr@example.com")


# --- the flag -------------------------------------------------------------------------------------


def test_every_answer_is_404_while_the_baseline_flag_is_off(
    client_for, rm_user, admin_user, rm_client
):
    for who in (rm_user, admin_user):
        assert client_for(who).get(url(rm_client)).status_code == 404


@pytest.mark.parametrize("value", ["true", 1, "1"])
def test_only_the_boolean_true_opens_the_endpoint(
    settings, client_for, admin_user, rm_client, value
):
    settings.PORTFOLIO_BASELINE_ENABLED = value
    assert client_for(admin_user).get(url(rm_client)).status_code == 404


# --- who may read, and which clients they may see
# ------------------------------------------------------------


def test_the_assigned_rm_admin_and_boss_may_read(
    baseline_on, client_for, rm_user, admin_user, boss_admin, rm_client
):
    for who in (rm_user, admin_user, boss_admin):
        response = client_for(who).get(url(rm_client))
        assert response.status_code == 200, who
        assert response.json()["state"] == "BASELINE_PENDING"


def test_an_rm_cannot_read_a_client_assigned_to_someone_else(
    baseline_on, client_for, rm_user, second_client
):
    assert client_for(rm_user).get(url(second_client)).status_code == 404  # not their client


def test_mis_hr_and_department_only_readers_never_receive_holdings(
    baseline_on, client_for, mis_user, hr_user, maker, rm_client
):
    """MIS has no explicit authorization (none exists), HR is not a client reader, and an Operations
    (KYC) employee is a department-only reader: all answer 403 and nothing is read for them."""
    for who in (mis_user, hr_user, maker):
        response = client_for(who).get(url(rm_client))
        assert response.status_code == 403, who
        assert "state" not in response.json() and "rows" not in response.json()


def test_an_anonymous_caller_is_refused(baseline_on, api_client, rm_client):
    assert api_client.get(url(rm_client)).status_code in (401, 403)


def test_the_endpoint_is_read_only(baseline_on, client_for, admin_user, rm_client):
    client = client_for(admin_user)
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)(url(rm_client), {}, format="json").status_code == 405


def test_an_unknown_client_is_404(baseline_on, client_for, admin_user):
    assert client_for(admin_user).get("/api/v1/clients/999999/holdings/").status_code == 404


# --- the three states
# -----------------------------------------------------------------------------------------


def test_baseline_pending_is_null_rows_never_zero_even_with_an_unverified_snapshot(
    baseline_on, client_for, admin_user, maker, rm_client, product
):
    snapshot, _, _ = submitted(maker, rm_client, product)  # PENDING: not verified
    body = client_for(admin_user).get(url(rm_client)).json()
    assert body == {
        "state": "BASELINE_PENDING",
        "rows": None,
        "baseline": None,
        "sip_mandates": None,
        "sip_monthly": None,
        "totals": None,
    }
    assert snapshot.status == "PENDING"


def test_verified_holdings_returns_product_rows_with_exact_amounts_and_no_lot_or_unit_fields(
    baseline_on, client_for, admin_user, maker, verifier, rm_client, product
):
    snapshot, _ = submitted_product(maker, rm_client, product)
    verify(snapshot, verifier)
    body = client_for(admin_user).get(url(rm_client)).json()
    assert body["state"] == "VERIFIED_HOLDINGS"
    (row,) = body["rows"]
    assert row["value"] == "1500.00" and row["product"]["code"] == product.code
    assert not {"lot", "units", "holding_basis"} & set(row)  # a product-level row only
    assert (row["asset_class"], row["value_kind"]) == ("INVESTMENT", "CURRENT_VALUE")
    assert body["totals"] == {
        "investments": "1500.00",
        "liabilities": "0.00",
        "loans_sanctioned": "0.00",
        "investments_without_amount": 0,
        "liabilities_without_amount": 0,
        "loans_sanctioned_without_amount": 0,
    }
    assert body["baseline"]["provenance"] == "COMPLETE" and body["baseline"]["kind"] == "INITIAL"


def test_an_unavailable_amount_is_null_in_the_response_never_zero(
    baseline_on, client_for, admin_user, maker, verifier, rm_client, product
):
    snapshot, _ = submitted_product(maker, rm_client, product, reported=None)
    verify(snapshot, verifier)
    body = client_for(admin_user).get(url(rm_client)).json()
    assert body["rows"][0]["value"] is None
    assert (
        body["totals"]["investments"] == "0.00"
        and body["totals"]["investments_without_amount"] == 1
    )


def test_loans_are_liabilities_and_are_not_added_to_investments(
    baseline_on, client_for, admin_user, maker, verifier, rm_client, product
):
    snapshot = new_snapshot(maker, rm_client)
    add_line(
        snapshot,
        product,
        "ACC-1",
        kind="ACCOUNT",
        basis="DISPLAY_VALUE",
        reported=Decimal("1000.00"),
    )
    add_line(
        snapshot, product, "LOAN-1", kind="LOAN", basis="DISPLAY_VALUE", reported=Decimal("400.00")
    )
    snapshot = move(snapshot, maker, "PENDING", "Submitted")
    settle()
    verify(snapshot, verifier)
    body = client_for(admin_user).get(url(rm_client)).json()
    assert (body["totals"]["investments"], body["totals"]["liabilities"]) == ("1000.00", "400.00")
    assert [r["asset_class"] for r in body["rows"]] == [
        "INVESTMENT",
        "LIABILITY",
    ]  # liabilities last


def test_a_sip_mandate_is_listed_separately_and_is_not_a_holding(
    baseline_on, client_for, admin_user, maker, verifier, rm_client, product
):
    snapshot = new_snapshot(maker, rm_client)
    add_evidence(maker, mandate_line=add_mandate(snapshot, product, reference="UMRN-API-1"))
    snapshot = move(snapshot, maker, "PENDING", "Submitted")
    settle()
    verify(snapshot, verifier)
    body = client_for(admin_user).get(url(rm_client)).json()
    assert body["rows"] == [] and body["totals"]["investments"] == "0.00"
    assert [(m["mandate_reference"], m["monthly_amount"]) for m in body["sip_mandates"]] == [
        ("UMRN-API-1", "5000.00")
    ]


def test_verified_zero_is_an_empty_list_and_distinct_from_pending(
    baseline_on, client_for, admin_user, maker, verifier, rm_client
):
    from apps.portfolio_holdings import services
    from apps.portfolio_holdings.tests.conftest import YESTERDAY

    snapshot = services.create_draft(
        actor=maker, client_id=rm_client.pk, source_as_of_date=YESTERDAY, reason="Opened"
    )
    services.declare_no_holdings(actor=maker, snapshot_id=snapshot.pk, reference="Nil statement")
    snapshot = services.submit(actor=maker, snapshot_id=snapshot.pk, version=1, reason="Ready")
    settle()
    services.verify(
        actor=verifier,
        snapshot_id=snapshot.pk,
        version=snapshot.version,
        seen_digest=snapshot.content_digest,
        reason="Confirmed",
    )
    settle()
    body = client_for(admin_user).get(url(rm_client)).json()
    assert body["state"] == "VERIFIED_ZERO" and body["rows"] == []
    assert body["baseline"] is not None and body["totals"] == {
        "investments": "0.00",
        "liabilities": "0.00",
        "loans_sanctioned": "0.00",
        "investments_without_amount": 0,
        "liabilities_without_amount": 0,
        "loans_sanctioned_without_amount": 0,
    }


# --- the contract is checked, and the official metric data stays intact
# -------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {
            "state": "BASELINE_PENDING",
            "rows": [],
            "baseline": None,
            "totals": None,
        },  # pending as zero
        {"state": "BASELINE_PENDING", "rows": None, "baseline": {"x": 1}, "totals": None},
        {"state": "VERIFIED_ZERO", "rows": None, "baseline": {"x": 1}, "totals": None},
        {"state": "VERIFIED_ZERO", "rows": [], "baseline": None, "totals": None},
        {"state": "VERIFIED_HOLDINGS", "rows": None, "baseline": {"x": 1}, "totals": None},
        {"state": "SOMETHING_ELSE", "rows": [], "baseline": None, "totals": None},
    ],
)
def test_a_payload_that_breaks_the_three_state_contract_is_refused(payload):
    with pytest.raises(ValueError):
        check_contract(payload)


def test_reading_holdings_never_changes_the_official_metric_tables(
    baseline_on, client_for, admin_user, maker, verifier, rm_client, product
):
    snapshot, _, _ = submitted(maker, rm_client, product)
    verify(snapshot, verifier)
    before = (PortfolioValue.objects.count(), PortfolioChange.objects.count())
    assert client_for(admin_user).get(url(rm_client)).status_code == 200
    assert (PortfolioValue.objects.count(), PortfolioChange.objects.count()) == before
