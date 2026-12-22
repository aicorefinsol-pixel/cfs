import pytest
from django.contrib.auth.models import Permission

from apps.accounts import roles
from apps.org.tests.factories import EmployeeFactory

CANARY = "ZZSRC-CANARY"


@pytest.fixture
def dm(make_user):
    user = make_user(email="dm@example.com")
    permission_codenames = [
        "create_lead",
        "edit_lead_details",
        "override_duplicate",
        "import_leads",
        "assign_lead",
        "decide_closure",
        "view_all_leads",
        "view_lead_source",
    ]
    permissions = Permission.objects.filter(
        content_type__app_label="leads",
        codename__in=permission_codenames,
    )
    user.user_permissions.set(permissions)
    return user


@pytest.fixture
def rm_emp(make_user):
    user = make_user(roles.RELATIONSHIP_MANAGER, email="rm1@example.com")
    return EmployeeFactory(user=user, full_name="Ravi RM")


@pytest.fixture
def rm2_emp(make_user):
    user = make_user(roles.RELATIONSHIP_MANAGER, email="rm2@example.com")
    return EmployeeFactory(user=user, full_name="Rina RM")


@pytest.fixture
def payload():
    def _p(**kw):
        base = {
            "name": "Asha Verma",
            "organization_name": "Verma Exports",
            "phone": "+91 98765 43210",
            "source": "META_ADS",
            "source_detail": CANARY,
            "email": "asha@example.com",
            "city": "Jaipur",
        }
        base.update(kw)
        return base

    return _p


@pytest.fixture
def make_lead(dm, client_for, payload):
    def _make(**kw):
        r = client_for(dm).post("/api/v1/leads/", payload(**kw), format="json")
        assert r.status_code == 201, r.content
        return r.json()

    return _make
