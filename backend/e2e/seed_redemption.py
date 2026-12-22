"""Seed ONE deterministic set of E2E users and one KYC-completed client for the Redemption browser
test (frontend/e2e/redemption.spec.ts). Run once, after `migrate`, against a throw-away database:

    DJANGO_SETTINGS_MODULE=config.settings.e2e DATABASE_URL=postgres://.../cfs_ops_e2e \
        python e2e/seed_redemption.py

It reuses the application's own API for the business data (lead -> assignment -> conversion, exactly
like the backend tests) and the test factories for users, and it refuses to run unless the database
name contains "e2e", so it can never touch a development, staging or production database. The
client is a made-up name; no real customer data is used.
"""

import os
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.e2e")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402

DATABASE = settings.DATABASES["default"]["NAME"]
if "e2e" not in str(DATABASE):
    sys.exit(f"Refusing to seed database {DATABASE!r}: its name must contain 'e2e'.")

from django.contrib.auth.models import Permission  # noqa: E402
from django.test import Client as HttpClient  # noqa: E402

from apps.accounts import roles  # noqa: E402
from apps.accounts.models import User  # noqa: E402
from apps.accounts.tests.factories import UserFactory  # noqa: E402
from apps.clients.models import Client  # noqa: E402
from apps.org.models import Department  # noqa: E402
from apps.org.tests.factories import EmployeeFactory  # noqa: E402
from apps.verification.tests.support import complete_kyc  # noqa: E402

PASSWORD = os.environ.get("E2E_PASSWORD", "Ledger-E2E-Redemption-2026")
CLIENT_NAME = "E2E Client Alpha"
LEAD_PERMISSIONS = [
    "create_lead",
    "edit_lead_details",
    "override_duplicate",
    "import_leads",
    "assign_lead",
    "decide_closure",
    "view_all_leads",
    "view_lead_source",
]
# email -> (full name, roles, department code or None). Operations members are eligible handlers;
# the RMs are originators; MIS and Admin hold clients.view_all_clients and no department. The Boss
# role is retired: this user keeps only the legacy group, which holds no permission, to prove it
# gets no access.
PEOPLE = {
    "e2e.admin@example.com": ("E2E Admin", [roles.ADMIN], None),
    "e2e.boss@example.com": ("E2E Boss", [roles.BOSS], None),
    "e2e.mis@example.com": ("E2E MIS", [roles.MIS_EXECUTIVE], None),
    "e2e.ops1@example.com": ("E2E Ops One", [roles.EMPLOYEE], "OPS"),
    "e2e.ops2@example.com": ("E2E Ops Two", [roles.EMPLOYEE], "OPS"),
    "e2e.ops3@example.com": ("E2E Ops Three", [roles.EMPLOYEE], "OPS"),
    "e2e.rm1@example.com": ("E2E RM One", [roles.RELATIONSHIP_MANAGER], "RM"),
    "e2e.rm2@example.com": ("E2E RM Two", [roles.RELATIONSHIP_MANAGER], "RM"),
    "e2e.hr@example.com": ("E2E HR", [roles.HR], "HR"),
    "e2e.plain@example.com": ("E2E Employee", [roles.EMPLOYEE], "INS"),
}


def make_people():
    from django.contrib.auth.models import Group

    employees = {}
    for email, (full_name, role_names, dept) in PEOPLE.items():
        first, _, last = full_name.partition(" ")
        user = UserFactory(email=email, first_name=first, last_name=last, password=PASSWORD)
        user.groups.set(Group.objects.filter(name__in=role_names))
        # every named group must exist, or the access checks would prove nothing
        assert user.groups.count() == len(role_names), (email, role_names)
        if dept:
            employees[email] = EmployeeFactory(
                user=user,
                email=email,
                full_name=full_name,
                department=Department.objects.get(code=dept),
            )
    marketing = UserFactory(
        email="e2e.dm@example.com", first_name="E2E", last_name="Marketing", password=PASSWORD
    )
    marketing.user_permissions.set(
        Permission.objects.filter(content_type__app_label="leads", codename__in=LEAD_PERMISSIONS)
    )
    return marketing, employees


def make_client(marketing, rm_employee):
    """Lead -> assigned to the RM -> converted by the RM, through the real API (no shortcuts)."""
    desk = HttpClient(HTTP_HOST="localhost")
    desk.force_login(marketing)
    lead = desk.post(
        "/api/v1/leads/",
        {
            "name": CLIENT_NAME,
            "organization_name": "E2E Organization Alpha",
            "phone": "+91 90000 00001",
            "source": "META_ADS",
            "source_detail": "E2E seed",
            "email": "e2e.client@example.com",
            "city": "Jaipur",
        },
        content_type="application/json",
    )
    assert lead.status_code == 201, lead.content
    lead_id = lead.json()["id"]
    version = desk.get(f"/api/v1/leads/{lead_id}/").json()["version"]
    assigned = desk.post(
        f"/api/v1/leads/{lead_id}/assign/",
        {"rm": rm_employee.pk, "version": version},
        content_type="application/json",
    )
    assert assigned.status_code == 200, assigned.content
    rm = HttpClient(HTTP_HOST="localhost")
    rm.force_login(rm_employee.user)
    prefill = rm.get(f"/api/v1/my-leads/{lead_id}/convert-prefill/")
    converted = rm.post(
        f"/api/v1/my-leads/{lead_id}/convert/",
        {
            "version": prefill.json()["version"] if prefill.status_code == 200 else 1,
            "name": CLIENT_NAME,
            "mobile": "+91 90000 00001",
        },
        content_type="application/json",
    )
    assert converted.status_code == 201, converted.content
    return complete_kyc(Client.objects.get(name=CLIENT_NAME))


def main():
    if User.objects.filter(email="e2e.admin@example.com").exists():
        print("E2E data already seeded; nothing to do.")
        return
    marketing, employees = make_people()
    client = make_client(marketing, employees["e2e.rm1@example.com"])
    print(
        f"Seeded {len(PEOPLE) + 1} users and client {client.client_code} ({client.name}) "
        f"in database {DATABASE}."
    )


if __name__ == "__main__":
    main()
