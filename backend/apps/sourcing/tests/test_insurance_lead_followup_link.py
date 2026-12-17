"""Dec 2026: CFS Lead follow-ups appear in the Insurance follow-up workspace (one record, two
views)."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts import roles
from apps.sourcing.models import SourcingFollowUp

from .test_workflow import SUBMIT, _insurance_started, act, people, ws  # noqa: F401

pytestmark = pytest.mark.django_db
OVERVIEW = "/api/v1/insurance/follow-ups/overview/"


def _lead_rows(api, **params):
    r = api.get(OVERVIEW, {"page_size": 200, **params})
    assert r.status_code == 200, r.content
    return [x for x in r.json()["results"] if x["source"] == "CFS_LEAD"]


def _schedule(api, pid, when):
    r = api.post(
        f"{SUBMIT}{pid}/contacts/",
        {
            "contacted_at": timezone.now() - timedelta(minutes=1),
            "mode": "CALL",
            "outcome": "INTERESTED",
            "notes": "Call back",
            "next_followup_at": when,
        },
        format="json",
    )
    assert r.status_code in (200, 201), r.content


def test_a_lead_follow_up_is_listed_once_for_the_assigned_insurance_employee_and_linked_to_the_lead(
    client_for, member, people, ins_type
):
    pid, api, mgr, manager = _insurance_started(client_for, member, people, ins_type)
    _schedule(api, pid, timezone.now() + timedelta(days=2))
    fu = SourcingFollowUp.objects.get(prospect_id=pid, status="PENDING")
    rows = _lead_rows(api)
    assert [r["record_id"] for r in rows] == [fu.pk]  # exactly one row, no duplicate record
    row = rows[0]
    assert row["link"] == {"kind": "lead", "id": pid} and row["reference"] == f"LD-{pid:06d}"
    assert row["state"] == "OPEN" and row["timing"] == "UPCOMING" and row["assigned_to_name"]
    assert SourcingFollowUp.objects.filter(prospect_id=pid).count() == 1  # nothing was copied


def test_other_insurance_employees_do_not_see_it(client_for, member, people, ins_type):
    pid, api, mgr, manager = _insurance_started(client_for, member, people, ins_type)
    _schedule(api, pid, timezone.now() + timedelta(days=2))
    stranger = member("INS", held=(roles.EMPLOYEE, roles.INSURANCE), name="Other Processor")
    assert _lead_rows(client_for(stranger)) == []
    # source filter works and the other sources stay untouched
    assert len(_lead_rows(api, source="lead")) == 1


def test_changes_made_in_the_lead_workspace_show_in_the_insurance_view(
    client_for, member, people, ins_type
):
    pid, api, mgr, manager = _insurance_started(client_for, member, people, ins_type)
    _schedule(api, pid, timezone.now() + timedelta(days=2))
    fu = SourcingFollowUp.objects.get(prospect_id=pid, status="PENDING")
    r = api.post(
        f"/api/v1/sourcing/followups/{fu.pk}/complete/",
        {"outcome": "Spoke, will decide"},
        format="json",
    )
    assert r.status_code == 200, r.content
    assert _lead_rows(api) == []  # no longer open
    done = _lead_rows(api, status="done")
    assert [x["record_id"] for x in done] == [fu.pk] and done[0]["state"] == "DONE"
    assert done[0]["outcome_label"] == "Spoke, will decide"


def test_not_interested_cancels_the_pending_lead_follow_up_in_both_places(
    client_for, member, people, ins_type
):
    pid, api, mgr, manager = _insurance_started(client_for, member, people, ins_type)
    _schedule(api, pid, timezone.now() + timedelta(days=2))
    act(api, pid, "not-interested", {"reason": "Bought elsewhere"})
    assert _lead_rows(api) == []
    assert [x["state"] for x in _lead_rows(api, status="cancelled")] == ["CANCELLED"]
