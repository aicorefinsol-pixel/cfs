"""L-02 (18 Oct, round 2): the lead CAMPAIGN is source information (approved C-1) - visible to the
Digital Marketing Executive and Admin only. It never reaches an RM or HR: not in the RM's lead
screens, not through the marketing endpoints, not in the audit log HR can read, and not in the
client created from the lead."""

import pytest

from apps.accounts import roles

pytestmark = pytest.mark.django_db
CAMPAIGN = "ZZCAMP-CANARY-NAVRATRI"


@pytest.fixture
def lead(make_lead, dm, client_for, rm_emp):
    created = make_lead(campaign=CAMPAIGN)
    c = client_for(dm)
    version = c.get(f"/api/v1/leads/{created['id']}/").json()["version"]
    r = c.post(
        f"/api/v1/leads/{created['id']}/assign/",
        {"rm": rm_emp.pk, "version": version},
        format="json",
    )
    assert r.status_code == 200, r.content
    return created["id"]


def _clean(response):
    text = response.content.decode()
    assert CAMPAIGN not in text and '"campaign"' not in text, text[:400]


def test_the_dme_and_admin_see_the_campaign(lead, dm, client_for, make_user):
    admin = make_user(roles.ADMIN, email="admin2@example.com")
    for user in (dm, admin):
        detail = client_for(user).get(f"/api/v1/leads/{lead}/")
        assert detail.status_code == 200
        assert detail.json()["source"]["campaign"] == CAMPAIGN  # positive control


def test_the_rm_never_receives_the_campaign(lead, rm_emp, client_for):
    rm = client_for(rm_emp.user)
    for url in ("/api/v1/my-leads/", f"/api/v1/my-leads/{lead}/", "/api/v1/my-leads/follow-ups/"):
        response = rm.get(url)
        assert response.status_code == 200, (url, response.content)
        _clean(response)
    for url in ("/api/v1/leads/", f"/api/v1/leads/{lead}/"):  # marketing endpoints: refused
        response = rm.get(url)
        assert response.status_code in (403, 404)
        _clean(response)


def test_hr_never_receives_the_campaign(lead, client_for, make_user):
    hr = client_for(make_user(roles.HR, email="hr@example.com"))
    for url in ("/api/v1/leads/", f"/api/v1/leads/{lead}/"):
        response = hr.get(url)
        assert response.status_code in (403, 404)
        _clean(response)
    audit = hr.get("/api/v1/audit-log/", {"page_size": 200})
    assert audit.status_code == 200
    _clean(audit)  # lead rows are hidden from HR (A-3) and the snapshot never carries it


def test_the_client_created_from_the_lead_carries_no_campaign(lead, rm_emp, client_for, make_user):
    rm = client_for(rm_emp.user)
    prefill = rm.get(f"/api/v1/my-leads/{lead}/convert-prefill/")
    assert prefill.status_code == 200
    _clean(prefill)
    converted = rm.post(
        f"/api/v1/my-leads/{lead}/convert/",
        {"version": prefill.json()["version"], "name": "Asha Verma", "mobile": "+91 98765 43210"},
        format="json",
    )
    assert converted.status_code == 201, converted.content
    _clean(converted)
    client_id = converted.json()["id"]
    admin = client_for(make_user(roles.ADMIN, email="admin3@example.com"))
    for viewer in (rm, admin):  # not even Admin: the source is never copied to the client
        for url in (f"/api/v1/clients/{client_id}/", f"/api/v1/clients/{client_id}/history/"):
            response = viewer.get(url)
            assert response.status_code == 200, (url, response.content)
            _clean(response)
