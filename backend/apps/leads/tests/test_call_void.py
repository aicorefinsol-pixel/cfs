"""Item I (23 Oct 2026): auditable duplicate-call correction.

POST /api/v1/my-leads/<lead>/calls/<call>/void/ {duplicate_of, reason}. Only the RM who
logged BOTH calls, while the lead is assigned to them; append-only; never in a KRA month that
is under review or finalized; the call stays in the history marked as voided."""

from datetime import date, datetime, timedelta

import pytest
import time_machine
from django.db import DatabaseError, connection, transaction

from apps.audit.models import AuditLog
from apps.core.timeutils import IST
from apps.leads.models import LeadCall, LeadCallCorrection, LeadEvent

pytestmark = pytest.mark.django_db
NOW = datetime(2026, 11, 3, 11, 0, tzinfo=IST)


@pytest.fixture
def assign(dm, client_for):
    def _assign(lead_id, emp):
        c = client_for(dm)
        version = c.get(f"/api/v1/leads/{lead_id}/").json()["version"]
        r = c.post(
            f"/api/v1/leads/{lead_id}/assign/",
            {"rm": emp.pk, "version": version, "reason": "Workload"},
            format="json",
        )
        assert r.status_code == 200, r.content

    return _assign


@pytest.fixture
def lead_with_calls(make_lead, assign, rm_emp, client_for):
    with time_machine.travel(NOW - timedelta(hours=1), tick=False):
        lead = make_lead()["id"]
        assign(lead, rm_emp)
    ids = []
    for minutes in (0, 1):
        with time_machine.travel(NOW + timedelta(minutes=minutes), tick=False):
            r = client_for(rm_emp.user).post(
                f"/api/v1/my-leads/{lead}/calls/", {"outcome": "NO_ANSWER"}, format="json"
            )
            assert r.status_code == 201, r.content
            ids.append(r.json()["id"])
    return lead, ids[0], ids[1]


def _void(client, lead, call, original, reason="Same call entered twice"):
    with time_machine.travel(NOW + timedelta(minutes=5), tick=False):
        return client.post(
            f"/api/v1/my-leads/{lead}/calls/{call}/void/",
            {"duplicate_of": original, "reason": reason},
            format="json",
        )


def test_the_logger_voids_a_duplicate_and_it_stays_in_the_history(
    lead_with_calls, rm_emp, client_for
):
    lead, first, dup = lead_with_calls
    r = _void(client_for(rm_emp.user), lead, dup, first)
    assert r.status_code == 201, r.content
    body = r.json()
    assert body["id"] == dup and body["voided"] and body["duplicate_of"] == first
    assert body["void_reason"] == "Same call entered twice" and body["logged_by"] == "You"
    history = client_for(rm_emp.user).get(f"/api/v1/my-leads/{lead}/").json()["call_history"]
    assert {h["id"]: h["voided"] for h in history} == {first: False, dup: True}
    assert LeadCall.objects.filter(lead_id=lead).count() == 2  # nothing deleted
    assert AuditLog.objects.filter(action="lead.call_voided", entity_id=lead).count() == 1
    assert LeadEvent.objects.filter(lead_id=lead, action="CALL_VOIDED").exists()


def test_validation(lead_with_calls, rm_emp, client_for):
    lead, first, dup = lead_with_calls
    c = client_for(rm_emp.user)
    assert _void(c, lead, dup, first, reason="dup").status_code == 400  # too short
    r = _void(c, lead, first, dup)  # original later
    assert r.status_code == 400 and "duplicate_of" in r.json()["fields"]
    assert _void(c, lead, dup, dup).status_code == 400  # itself
    assert _void(c, lead, dup, 999999).status_code == 400  # not this lead
    assert _void(c, lead, 999999, first).status_code == 404  # no such call
    assert _void(c, lead, dup, first).status_code == 201
    again = _void(c, lead, dup, first)
    assert again.status_code == 409 and again.json()["code"] == "call_already_voided"
    # A voided call cannot be the original of another correction.
    assert LeadCallCorrection.objects.count() == 1


def test_only_the_logger_and_only_the_current_rm(
    lead_with_calls, rm_emp, rm2_emp, assign, dm, client_for
):
    lead, first, dup = lead_with_calls
    # Another RM cannot see the lead at all (404) ...
    assert _void(client_for(rm2_emp.user), lead, dup, first).status_code == 404
    # ... Marketing has no work_own_leads (403) ...
    assert _void(client_for(dm), lead, dup, first).status_code == 403
    # ... and after reassignment the new RM still cannot void the first RM's calls.
    with time_machine.travel(NOW + timedelta(minutes=3), tick=False):
        assign(lead, rm2_emp)
    r = _void(client_for(rm2_emp.user), lead, dup, first)
    assert r.status_code == 403
    assert _void(client_for(rm_emp.user), lead, dup, first).status_code == 404  # not theirs now
    assert LeadCallCorrection.objects.count() == 0


def test_a_locked_kra_month_is_refused(lead_with_calls, rm_emp, client_for):
    from apps.performance.models import KPIWeightVersion, MonthlyPerformance

    lead, first, dup = lead_with_calls
    MonthlyPerformance.objects.create(
        employee=rm_emp,
        year=2026,
        month=11,
        period_start=date(2026, 11, 1),
        period_end=date(2026, 11, 30),
        status="UNDER_REVIEW",
        calculation_model="KRA_POINTS",
        weight_version=KPIWeightVersion.objects.get(configuration="RM_KRA", version=1),
    )
    r = _void(client_for(rm_emp.user), lead, dup, first)
    assert r.status_code == 409 and r.json()["code"] == "kra_month_locked"


def test_corrections_are_append_only(lead_with_calls, rm_emp, client_for):
    lead, first, dup = lead_with_calls
    assert _void(client_for(rm_emp.user), lead, dup, first).status_code == 201
    row = LeadCallCorrection.objects.get()
    for statement in (
        "UPDATE leads_call_correction SET reason = 'changed' WHERE id = %s",
        "DELETE FROM leads_call_correction WHERE id = %s",
    ):
        with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
            cur.execute(statement, [row.pk])
