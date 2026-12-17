"""Fixtures for the Insurance Client Master / policy tests (2 Nov 2026). The parent
tests/conftest.py fixtures (make_member, ins_user, ins_client, options, make_prospect) are
inherited unchanged."""

from datetime import datetime

import pytest
import time_machine

from apps.accounts import roles
from apps.core.timeutils import IST

from .support import CLIENTS, COMPANIES, POLICIES, PROSPECTS, TODAY


@pytest.fixture
def frozen_today():
    """10 Nov 2026, 12:00 IST (timezone.localdate() is IST: TIME_ZONE = Asia/Kolkata)."""
    with time_machine.travel(datetime(2026, 11, 10, 12, 0, tzinfo=IST), tick=False):
        yield TODAY


@pytest.fixture
def company(ins_client):
    response = ins_client.post(
        COMPANIES,
        {
            "name": "Star Health",
            "portal_name": "Star portal",
            "portal_url": "https://partners.example.com/login",
        },
        format="json",
    )
    assert response.status_code == 201, response.content
    return response.json()


@pytest.fixture
def make_client(ins_client):
    def _make(**overrides):
        body = {
            "name": "Kavita Sharma",
            "mobile": "98765 43210",
            "email": "kavita@example.com",
            "address": "12 MI Road, Jaipur",
            "remarks": "Existing health customer",
        }
        body.update(overrides)
        response = ins_client.post(CLIENTS, body, format="json")
        assert response.status_code == 201, response.content
        return response.json()

    return _make


@pytest.fixture
def make_policy(ins_client, company, options):
    def _make(client, **overrides):
        body = {
            "client": client["id"],
            "company": company["id"],
            "insurance_type": options["health"].pk,
            "policy_number": "SH/2026/0001",
            "premium_amount": "24,000",
            "premium_frequency": "ANNUAL",
            "sum_insured": "5,00,000",
            "start_date": "2026-01-01",
            "expiry_date": "2026-12-31",
        }
        legacy = overrides.pop("legacy_no_renewal_date", False)
        body.update(overrides)
        if body["premium_frequency"] != "SINGLE":
            # Dec 2026: a new recurring policy must carry its contractual renewal date; the fixture
            # default is the expiry date (the same date the cycle used before it was mandatory).
            body.setdefault("renewal_date", body["expiry_date"])
        response = ins_client.post(POLICIES, body, format="json")
        assert response.status_code == 201, response.content
        created = response.json()
        if legacy:
            # a LEGACY record: created before the date became mandatory, so it has none (never
            # guessed)
            from apps.insurance.models import InsurancePolicyTerm

            InsurancePolicyTerm.objects.filter(pk=created["current_term"]["id"]).update(
                renewal_date=None, renewal_anchor_day=None, renewal_date_basis=""
            )
            created = ins_client.get(f"{POLICIES}{created['id']}/").json()
        return created

    return _make


@pytest.fixture
def converted_prospect(ins_client, make_prospect):
    """A prospect moved to CONVERTED through the existing prospect API."""

    def _make(**overrides):
        prospect = make_prospect(**overrides)
        response = ins_client.patch(
            f"{PROSPECTS}{prospect['id']}/",
            {"version": prospect["version"], "status": "CONVERTED"},
            format="json",
        )
        assert response.status_code == 200, response.content
        return response.json()

    return _make


@pytest.fixture
def ins_user(make_member):
    """The acting user of these tests is an Insurance Manager (Insurance role + manager role).
    Assigned-only scope still applies to a manager (own records only); the manager role is what
    lets the acting user hand records to colleagues, as the friend's original fixtures assumed.
    Tests about ordinary (non-manager) behaviour use `plain_user` / `plain_client`."""
    return make_member(held=(roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER))


@pytest.fixture
def other_manager(make_member, ops_department):
    """Another Insurance Manager, filed under Operations: may assign records and give a
    verifier access to one, and is never an Insurance verifier."""
    return make_member(
        "ins.other.manager@example.com",
        held=(roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER),
        department=ops_department,
    )


@pytest.fixture
def plain_user(make_member):
    """An ordinary Insurance user (no manager role)."""
    return make_member("ins.plain@example.com", full_name="Plain Insurance")


@pytest.fixture
def plain_client(client_for, plain_user):
    return client_for(plain_user)


@pytest.fixture
def share_via_policy(make_policy):
    """Give `user` visibility of `client` THROUGH a policy they are responsible for (assigned-only
    scope: a client is visible to the holder of one of its policies, without being its owner)."""
    counter = iter(range(1, 1000))

    def _share(client, user):
        return make_policy(
            client,
            policy_number=f"SHARE/{client['id']}/{next(counter)}",
            responsible_employee=user.employee.pk,
        )

    return _share
