# ruff: noqa: E501, F811
"""21 Dec 2026 - read-only KPI scoring status on the RM pipeline item. No new score rules: the
statuses mirror RM_R08 (calls), RM_R11 (client meetings logged as activities) and the absence of
any proposal KPI. Nothing is created by reading it."""

from datetime import datetime

import pytest
import time_machine

from apps.core.timeutils import IST
from apps.crm.models import RmActivity, RmAppointment
from apps.crm.tests.conftest import rm2_emp  # noqa: F401

pytestmark = pytest.mark.django_db
P = "/api/v1/crm/pipeline/"
NOW = (2026, 11, 2, 9, 0)


def at(*parts):
    return time_machine.travel(datetime(*parts, tzinfo=IST), tick=False)


def iso(*parts):
    return datetime(*parts, tzinfo=IST).isoformat()


@pytest.fixture
def item(assigned_lead, client_for, rm_emp):
    lead_id = assigned_lead()
    r = client_for(rm_emp.user).post(P + "interested/", {"lead": lead_id}, format="json")
    return r.json()["id"], lead_id


def test_call_counts_once_and_reading_creates_nothing(item, client_for, rm_emp):
    opp, _ = item
    api = client_for(rm_emp.user)
    if True:
        r = api.post(
            f"{P}{opp}/call/", {"outcome": "CONNECTED_INTERESTED", "notes": "spoke"}, format="json"
        )
        assert r.status_code in (200, 201), r.content
        before = (RmActivity.objects.count(), RmAppointment.objects.count())
        d = api.get(f"{P}{opp}/scoring/")
    assert d.status_code == 200, d.content
    j = d.json()
    assert j["official"] is False
    assert [c["status"] for c in j["calls"]["items"]] == ["COUNTED"]
    assert j["calls"]["items"][0]["metric"] == "RM_R08"
    assert before == (RmActivity.objects.count(), RmAppointment.objects.count())


def test_lead_meeting_held_has_no_kpi_rule_and_planned_earns_nothing(item, client_for, rm_emp):
    opp, _ = item
    api = client_for(rm_emp.user)
    body = {
        "starts_at": iso(2026, 11, 3, 11, 0),
        "ends_at": iso(2026, 11, 3, 12, 0),
        "purpose": "Discuss",
        "mode": "IN_PERSON",
    }
    with at(*NOW):
        b = api.post(f"{P}{opp}/meetings/", body, format="json")
        assert b.status_code == 201, b.content
        j = api.get(f"{P}{opp}/scoring/").json()
    assert j["meetings"]["items"][0]["score_status"] == "PLANNED"
    appt = RmAppointment.objects.get()
    with at(2026, 11, 3, 12, 30):
        r = api.post(f"{P}{opp}/meetings/{appt.pk}/held/", {"version": appt.version}, format="json")
        assert r.status_code == 200, r.content
        j = api.get(f"{P}{opp}/scoring/").json()
    assert j["meetings"]["items"][0]["score_status"] == "NO_KPI_RULE"
    assert RmActivity.objects.count() == 0


def test_proposals_report_no_kpi_and_scoring_is_owner_only(item, client_for, rm_emp, rm2_emp):
    opp, _ = item
    with at(*NOW):
        j = client_for(rm_emp.user).get(f"{P}{opp}/scoring/").json()
        other = client_for(rm2_emp.user).get(f"{P}{opp}/scoring/")
    assert j["proposals"]["configured"] is False
    assert (
        "no points" in j["proposals"]["reason"].lower()
        or "earn no points" in j["proposals"]["reason"].lower()
    )
    assert other.status_code == 404
