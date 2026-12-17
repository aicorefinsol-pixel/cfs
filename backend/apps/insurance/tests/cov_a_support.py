"""Shared fixtures and helpers for the test_cov_a_* files (Insurance coverage tests).

The root tests/conftest.py fixtures (make_member, ins_user, ins_manager, options, ...) are used
unchanged. Records are created through the public API so the same scope rules apply.
"""

from datetime import date, datetime

import pytest
import time_machine

from apps.accounts import roles
from apps.core.timeutils import IST

CLIENTS = "/api/v1/insurance/clients/"
COMPANIES = "/api/v1/insurance/companies/"
POLICIES = "/api/v1/insurance/policies/"
RECEIPTS = "/api/v1/insurance/business-receipts/"
QUEUE = "/api/v1/insurance/rm-business/"
FOLLOWUPS = "/api/v1/insurance/follow-ups/"
OVERVIEW = "/api/v1/insurance/follow-ups/overview/"
UNASSIGNED = "/api/v1/insurance/unassigned-clients/"

TODAY = date(2026, 11, 10)


def at(day: date, hour=9, minute=0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)


@pytest.fixture
def frozen_today():
    with time_machine.travel(datetime(2026, 11, 10, 12, 0, tzinfo=IST), tick=False):
        yield TODAY


@pytest.fixture
def outsider(make_member):
    """A login with an active employee but NO Insurance role."""
    return make_member("outsider@example.com", held=(roles.EMPLOYEE,))


@pytest.fixture
def mgr_company(manager_client):
    response = manager_client.post(
        COMPANIES,
        {
            "name": "Star Health",
            "portal_name": "Star portal",
            "portal_url": "https://s.example.com",
        },
        format="json",
    )
    assert response.status_code == 201, response.content
    return response.json()


@pytest.fixture
def make_mgr_client(manager_client):
    """A client owned by the Insurance Manager (the acting employee by default)."""

    def _make(api=None, **overrides):
        body = {
            "name": "Kavita Sharma",
            "mobile": "98765 43210",
            "email": "kavita@example.com",
            "address": "12 MI Road, Jaipur",
            "remarks": "",
        }
        body.update(overrides)
        response = (api or manager_client).post(CLIENTS, body, format="json")
        assert response.status_code == 201, response.content
        return response.json()

    return _make


@pytest.fixture
def make_mgr_policy(manager_client, mgr_company, options):
    def _make(client, **overrides):
        api = overrides.pop("_api", None) or manager_client
        body = {
            "client": client["id"],
            "company": mgr_company["id"],
            "insurance_type": options["health"].pk,
            "policy_number": "SH/2026/0001",
            "premium_amount": "24,000",
            "premium_frequency": "ANNUAL",
            "sum_insured": "5,00,000",
            "start_date": "2026-01-01",
            "expiry_date": "2026-12-31",
        }
        body.update(overrides)
        if body["premium_frequency"] != "SINGLE":
            body.setdefault(
                "renewal_date", body["expiry_date"]
            )  # Dec 2026: mandatory for new recurring policies
        response = api.post(POLICIES, body, format="json")
        assert response.status_code == 201, response.content
        return response.json()

    return _make
