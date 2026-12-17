"""Filter audit regression: employee dropdowns (Tasks assignee, Operations Monitor, Command Center,
employee-form manager picker) must see every employee, not only the first default page of 25.
The frontend now asks for page_size=200; this proves the API honours it and that the default
page is still 25 (so the frontend must ask explicitly)."""

import pytest

from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db


def test_default_page_holds_25_and_page_size_200_returns_all(hr_client, dept):
    for _ in range(30):
        EmployeeFactory(department=dept("OPS"), is_active=True)
    default = hr_client.get("/api/v1/employees/", {"is_active": "true"}).json()
    assert len(default["results"]) == 25
    assert default["count"] >= 30
    full = hr_client.get("/api/v1/employees/", {"is_active": "true", "page_size": 200}).json()
    assert len(full["results"]) == default["count"]
    assert full["next"] is None
