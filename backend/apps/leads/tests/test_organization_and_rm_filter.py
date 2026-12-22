"""19 Dec 2026: Organization Name is mandatory on a new marketing lead (blank refused by the API);
the Lead Management RM filter uses the real assigned_rm relationship, pages and combines."""

import pytest

from apps.accounts import roles
from apps.leads import services

pytestmark = pytest.mark.django_db
URL = "/api/v1/leads/"


def _body(**kw):
    body = {
        "name": "Asha Verma",
        "organization_name": "Verma Exports",
        "phone": "9829011100",
        "source": "META_ADS",
    }
    body.update(kw)
    return body


@pytest.fixture
def dm(make_user):
    return make_user(roles.DIGITAL_MARKETING_EXECUTIVE, email="dm.org@example.com")


@pytest.mark.parametrize("blank", [None, "", "  "])
def test_a_new_lead_without_an_organization_is_refused(dm, client_for, blank):
    body = _body()
    if blank is None:
        body.pop("organization_name")
    else:
        body["organization_name"] = blank
    r = client_for(dm).post(URL, body, format="json")
    assert r.status_code == 400
    assert "organization_name" in r.json()["fields"]


def test_a_new_lead_keeps_its_organization(dm, client_for):
    r = client_for(dm).post(URL, _body(), format="json")
    assert r.status_code == 201, r.content
    assert r.json()["organization_name"] == "Verma Exports"


def test_rm_filter_uses_the_assignment_and_pages(dm, client_for, make_user):
    from apps.org.models import Employee
    from apps.org.tests.factories import EmployeeFactory

    rms = []
    for n in (1, 2):
        u = make_user(roles.RELATIONSHIP_MANAGER, email=f"rmf{n}@example.com")
        EmployeeFactory(user=u, email=u.email, full_name=f"RM {n}")
        rms.append(Employee.objects.get(user=u))
    mine = []
    for i, label in enumerate(("Alpha", "Bravo", "Charlie")):
        lead = services.create_lead(
            actor=dm,
            data={
                "name": label,
                "organization_name": "Org",
                "phone": f"98290111{i:02d}",
                "source": "META_ADS",
            },
        )
        lead = services.assign_lead(
            actor=dm, lead_id=lead.pk, rm_id=rms[0 if i < 2 else 1].pk, version=lead.version
        )
        mine.append(lead.pk)
    api = client_for(dm)
    r = api.get(URL, {"assigned_rm": rms[0].pk})
    assert r.status_code == 200
    assert sorted(x["id"] for x in r.json()["results"]) == sorted(mine[:2])
    assert r.json()["count"] == 2
    both = api.get(URL, {"assigned_rm": rms[0].pk, "q": "Bravo"}).json()
    assert [x["id"] for x in both["results"]] == [mine[1]]
    assert api.get(URL, {"assigned_rm": rms[1].pk, "q": "Alpha"}).json()["count"] == 0


def test_a_user_without_the_view_permission_cannot_use_the_filter(make_user, client_for):
    rm = make_user(roles.RELATIONSHIP_MANAGER, email="rm.nofilter@example.com")
    assert client_for(rm).get(URL, {"assigned_rm": 1}).status_code == 403
