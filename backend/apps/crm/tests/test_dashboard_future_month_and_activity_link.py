"""23 Oct 2026: item K (a month that has not started answers 200 with period_state FUTURE and
no metrics, instead of a 400) and item A (an activity logged through the API can be linked to
one of the client's opportunities; only that opportunity is refreshed)."""

from datetime import datetime

import pytest
import time_machine

from apps.core.timeutils import IST
from apps.crm.models import Opportunity

pytestmark = pytest.mark.django_db
NOW = datetime(2026, 11, 10, 11, 0, tzinfo=IST)


@pytest.fixture
def boss_viewer(make_user):
    from apps.accounts import roles

    return make_user(roles.ADMIN, roles.BOSS, email="boss-dash@example.com")


def test_the_rm_dashboard_answers_a_future_month_without_an_error(client_for, rm_emp):
    with time_machine.travel(NOW, tick=False):
        c = client_for(rm_emp.user)
        future = c.get("/api/v1/crm/dashboard/me/?year=2026&month=12")
        current = c.get("/api/v1/crm/dashboard/me/?year=2026&month=11")
        past = c.get("/api/v1/crm/dashboard/me/?year=2026&month=10")
        far = c.get("/api/v1/crm/dashboard/me/?year=2030&month=1")
        invalid = c.get("/api/v1/crm/dashboard/me/?year=2026&month=13")
    assert future.status_code == 200, future.content  # was 400 (calendar range)
    assert future.json()["period_state"] == "FUTURE" and future.json()["metrics"] == []
    assert far.status_code == 200 and far.json()["period_state"] == "FUTURE"
    assert current.json()["period_state"] == "CURRENT" and len(current.json()["metrics"]) == 16
    assert past.json()["period_state"] == "CLOSED"
    assert invalid.status_code == 400  # input validation is unchanged


def test_the_rm_overview_answers_a_future_month_without_an_error(client_for, rm_emp, boss_viewer):
    with time_machine.travel(NOW, tick=False):
        r = client_for(boss_viewer).get("/api/v1/crm/dashboard/rms/?year=2027&month=1")
    assert r.status_code == 200, r.content
    assert all(row["period_state"] == "FUTURE" and row["metrics"] == [] for row in r.json())


def test_an_activity_links_one_opportunity_through_the_api(client_for, rm_emp, client_obj):
    rm = client_for(rm_emp.user)
    opps = []
    for category in ("SIP", "PMS"):
        r = rm.post(
            "/api/v1/crm/opportunities/",
            {"client": client_obj.pk, "product_category": category},
            format="json",
        )
        assert r.status_code == 201, r.content
        opps.append(r.json()["id"])
    plain = rm.post(
        "/api/v1/crm/activities/", {"client": client_obj.pk, "kind": "PHONE_CALL"}, format="json"
    )
    assert plain.status_code == 201 and plain.json()["opportunity"] is None
    assert set(
        Opportunity.objects.filter(pk__in=opps).values_list("last_activity_at", flat=True)
    ) == {None}
    linked = rm.post(
        "/api/v1/crm/activities/",
        {"client": client_obj.pk, "kind": "PHONE_CALL", "opportunity": opps[0]},
        format="json",
    )
    assert linked.status_code == 201 and linked.json()["opportunity"] == opps[0]
    touched = dict(Opportunity.objects.filter(pk__in=opps).values_list("pk", "last_activity_at"))
    assert touched[opps[0]] is not None and touched[opps[1]] is None
    # The open-opportunity list the activity dialog uses.
    listed = rm.get(f"/api/v1/crm/opportunities/?client={client_obj.pk}&stage=OPEN").json()
    assert sorted(o["id"] for o in listed["results"]) == sorted(opps)


def test_an_activity_cannot_link_an_unknown_opportunity(client_for, rm_emp, client_obj):
    r = client_for(rm_emp.user).post(
        "/api/v1/crm/activities/",
        {"client": client_obj.pk, "kind": "PHONE_CALL", "opportunity": 999999},
        format="json",
    )
    assert r.status_code == 400 and "opportunity" in r.json()["fields"]
