"""The URL configuration loads (a schema decorator once sat on the Data-Blind permission class and
stopped every API request), and the two Data-Blind acknowledgement endpoints keep their behaviour:
404 for everyone who may see KRA information, a month-identity-only answer for a Digital Marketing
holder, one 404 for a month that is missing, someone else's or not finalized."""

import pytest
from django.urls import reverse

from apps.accounts import roles
from apps.crm.tests.conftest import (  # shared CRM fixtures
    assign,
    assigned_lead,
    client_obj,
    convert,
    dm,
    make_lead,
    payload,
    rm2_emp,
    rm_emp,
)
from apps.crm.tests.intake_support import RESTRICTION_KINDS, restrict
from apps.performance.api import policy_views

__all__ = [
    "assign",
    "assigned_lead",
    "client_obj",
    "convert",
    "dm",
    "make_lead",
    "payload",
    "rm2_emp",
    "rm_emp",
]

pytestmark = pytest.mark.django_db
PENDING = "performance-my-kra-blind-pending"
ACK = "performance-my-kra-blind-acknowledge"


def test_the_root_url_configuration_imports_and_resolves_the_routes():
    assert reverse(PENDING) == "/api/v1/performance/my/kra-acknowledgements/"
    assert reverse(ACK, args=[5]) == "/api/v1/performance/my/kra-acknowledgements/5/"


def test_schema_metadata_sits_on_the_views_and_never_on_the_permission_class():
    assert not hasattr(policy_views._DataBlindOnly, "http_method_names")  # a permission, not a view
    for view in (policy_views.DataBlindPendingView, policy_views.DataBlindAcknowledgeView):
        assert hasattr(view, "http_method_names")


def test_everyone_who_may_see_kra_information_gets_404(rm_emp, client_for):
    api = client_for(rm_emp.user)
    assert api.get(reverse(PENDING)).status_code == 404
    assert api.post(reverse(ACK, args=[1])).status_code == 404


@pytest.mark.parametrize("how", RESTRICTION_KINDS + ("superuser",))
def test_a_digital_marketing_holder_gets_month_identities_only(how, rm_emp, client_for):
    api = client_for(restrict(rm_emp.user, how))
    response = api.get(reverse(PENDING))
    assert response.status_code == 200, response.content
    assert response.json() == []  # no finalized month yet; only id / year / month would appear


@pytest.mark.parametrize("how", RESTRICTION_KINDS)
def test_a_missing_or_foreign_month_is_one_404_for_a_restricted_holder(how, rm_emp, client_for):
    api = client_for(restrict(rm_emp.user, how))
    assert api.post(reverse(ACK, args=[987654])).status_code == 404


def test_an_anonymous_caller_is_refused(api_client):
    assert api_client.get(reverse(PENDING)).status_code in (401, 403)


AGGREGATES = (
    "reports/",
    "reports/export/csv/",
    "reports/export/excel/",
    "months/",
    "months/export/csv/",
    "months/export/excel/",
    "annual/",
    "my/kra-months/",
    "my/annual/",
    "daily/me/",
    "daily/employees/",
)


@pytest.mark.parametrize("how", RESTRICTION_KINDS)
def test_a_restricted_viewer_gets_no_kra_aggregate_at_all(how, make_user, client_for):
    clear = client_for(make_user(roles.ADMIN, email="clear.reader@example.com"))
    blocked = client_for(restrict(make_user(roles.ADMIN, email="blind.reader@example.com"), how))
    for path in AGGREGATES:
        url = f"/api/v1/performance/{path}"
        response = blocked.get(url)
        assert response.status_code == 403, (path, response.status_code)
        # one answer that names no reason, count or person
        assert response.json() == {
            "code": "summary_unavailable",
            "message": "This summary is not available.",
            "fields": {},
        }, path
        control = clear.get(url)
        assert b"summary_unavailable" not in getattr(control, "content", b""), path
