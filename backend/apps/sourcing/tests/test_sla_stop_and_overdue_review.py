"""Dec 2026: Not Interested stops the lead's SLA clocks; overdue reasons are reviewed by Admin."""

from datetime import timedelta

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.sourcing import sla_services
from apps.sourcing.models import (
    LeadStageSla,
    SlaOverdueReview,
    SlaOverdueReviewLog,
    SourcedProspect,
    SourcedProspectEvent,
    SourcingCredit,
)

from .conftest import SUBMIT
from .test_workflow import _insurance_started, act, people, ws  # noqa: F401  (people is a fixture)

pytestmark = pytest.mark.django_db
LEADS = "/api/v1/lead-management/"


def _first_touch(pid):
    return LeadStageSla.objects.get(prospect_id=pid, stage="INS_FIRST_TOUCH")


def test_not_interested_needs_a_real_reason_and_changes_nothing_without_it(
    client_for, member, people, ins_type
):
    pid, api, _, _ = _insurance_started(client_for, member, people, ins_type)
    for bad in ("", "   ", "\n\t"):
        r = api.post(
            f"{SUBMIT}{pid}/not-interested/",
            {"version": ws(api, pid)["version"], "reason": bad},
            format="json",
        )
        assert r.status_code == 400 and "reason" in r.json()["fields"], bad
    assert SourcedProspect.objects.get(pk=pid).status != "NOT_INTERESTED"
    assert _first_touch(pid).stopped_at is None


def test_not_interested_stops_the_running_clock_keeps_the_lead_and_is_not_an_overdue_failure(
    client_for, member, people, ins_type
):
    pid, api, _, _ = _insurance_started(client_for, member, people, ins_type)
    row = _first_touch(pid)
    out = act(api, pid, "not-interested", {"reason": "Bought elsewhere"})
    assert out["status"] == "NOT_INTERESTED"
    row.refresh_from_db()
    assert (
        row.stopped_at is not None and row.stop_reason == "Bought elsewhere" and row.stopped_by_id
    )
    assert row.completed_at is None and row.overdue_at is None
    # the clock is no longer an obligation: the overdue job never flags it, even long after the
    # deadline
    assert sla_services.flag_overdue(now=row.due_at + timedelta(days=3)) == {"flagged": 0}
    row.refresh_from_db()
    assert row.overdue_at is None
    d = (
        [s for s in ws(api, pid)["lead"]["slas"] if s["id"] == row.pk][0]
        if "lead" in ws(api, pid)
        else None
    )
    assert d is None or (d["state"] == "STOPPED" and not d["reason_required"])
    assert SourcedProspectEvent.objects.filter(prospect_id=pid, kind="SLA_STOPPED").count() >= 1
    assert SourcedProspectEvent.objects.filter(prospect_id=pid, kind="NOT_INTERESTED").exists()
    assert SourcedProspect.objects.filter(pk=pid).exists()  # never deleted
    assert not SourcingCredit.objects.filter(prospect_id=pid).exists()  # not a conversion
    # an overdue reason is not demanded for a lead that was never late
    r = api.post(f"{LEADS}sla/{row.pk}/reason/", {"reason": "Never late actually"}, format="json")
    assert r.status_code == 409


def test_a_lead_that_was_overdue_keeps_its_overdue_history_after_not_interested(
    client_for, member, people, ins_type
):
    pid, api, _, _ = _insurance_started(client_for, member, people, ins_type)
    row = _first_touch(pid)
    late = row.due_at + timedelta(minutes=10)
    assert sla_services.flag_overdue(now=late) == {"flagged": 1}
    act(api, pid, "not-interested", {"reason": "Not looking now"})
    row.refresh_from_db()
    assert (
        row.overdue_at == late and row.stopped_at is not None
    )  # the fact stays; the clock stopped
    with transaction.atomic():
        d = sla_services.describe(row)
    assert d["state"] == "STOPPED_OVERDUE" and d["overdue_flagged_at"] == late
    # the overdue explanation is still allowed for the historical miss
    sla_services.submit_overdue_reason(
        actor=people["rm"] if False else _holder(row),
        sla_id=row.pk,
        reason="Client unreachable for two days",
    )
    assert SlaOverdueReview.objects.filter(sla=row).count() == 1


def _holder(row):
    row.refresh_from_db()
    return (row.employee or row.prospect.processing_employee).user


def test_the_database_refuses_to_complete_or_unstop_a_stopped_clock(
    client_for, member, people, ins_type
):
    pid, api, _, _ = _insurance_started(client_for, member, people, ins_type)
    row = _first_touch(pid)
    act(api, pid, "not-interested", {"reason": "Not looking now"})
    with pytest.raises(DatabaseError), transaction.atomic():
        LeadStageSla.objects.filter(pk=row.pk).update(completed_at=timezone.now())
    with pytest.raises(DatabaseError), transaction.atomic():
        LeadStageSla.objects.filter(pk=row.pk).update(stopped_at=None)


# --- overdue reason -> Admin review -------------------------------------------------------------


def _overdue(client_for, member, people, ins_type):
    pid, api, _, _ = _insurance_started(client_for, member, people, ins_type)
    row = _first_touch(pid)
    late = row.due_at + timedelta(minutes=15)
    sla_services.flag_overdue(now=late)
    row.refresh_from_db()
    return pid, api, row, _holder(row)


def test_a_submitted_reason_creates_exactly_one_pending_review_and_admin_sees_it(
    client_for, member, people, ins_type, admin_user
):
    pid, api, row, holder = _overdue(client_for, member, people, ins_type)
    sla_services.submit_overdue_reason(actor=holder, sla_id=row.pk, reason="Client was travelling")
    sla_services.flag_overdue(now=row.due_at + timedelta(days=1))  # processing the event again
    rv = SlaOverdueReview.objects.get(sla=row)
    assert (
        rv.status == "PENDING_REVIEW" and SlaOverdueReviewLog.objects.filter(review=rv).count() == 1
    )
    adm = client_for(admin_user)
    case = adm.get(f"{LEADS}sla/{row.pk}/case/").json()
    assert case["review_status"] == "PENDING_REVIEW" and case["lead_id"] == pid
    assert (
        case["reason"]["text"] == "Client was travelling"
        and case["source"]
        and "overdue_seconds" in case
    )
    assert [r["review_status"] for r in adm.get(f"{LEADS}overdue/").json()["results"]] == [
        "PENDING_REVIEW"
    ]
    assert client_for(people["source"]).get(f"{LEADS}sla/{row.pk}/case/").status_code == 403


def test_admin_decisions_never_rewrite_the_sla_and_the_trail_is_complete(
    client_for, member, people, ins_type, admin_user
):
    pid, api, row, holder = _overdue(client_for, member, people, ins_type)
    sla_services.submit_overdue_reason(actor=holder, sla_id=row.pk, reason="Client was travelling")
    adm, emp = client_for(admin_user), client_for(holder)
    url = f"{LEADS}sla/{row.pk}/review/"
    # the employee cannot review; a rejection / clarification needs a comment
    assert emp.post(url, {"decision": "ACCEPT"}, format="json").status_code == 403
    assert adm.post(url, {"decision": "REJECT", "comment": ""}, format="json").status_code == 400
    assert (
        adm.post(
            url, {"decision": "REQUEST_CLARIFICATION", "comment": "Which days?"}, format="json"
        ).status_code
        == 200
    )
    assert SlaOverdueReview.objects.get(sla=row).status == "CLARIFICATION_REQUIRED"
    # Admin cannot decide again until the employee answers
    assert adm.post(url, {"decision": "ACCEPT"}, format="json").status_code == 409
    assert (
        emp.post(f"{LEADS}sla/{row.pk}/respond/", {"response": "x"}, format="json").status_code
        == 400
    )
    assert (
        emp.post(
            f"{LEADS}sla/{row.pk}/respond/",
            {"response": "12 and 13 Dec, travelling"},
            format="json",
        ).status_code
        == 200
    )
    assert SlaOverdueReview.objects.get(sla=row).status == "PENDING_REVIEW"
    assert (
        adm.post(
            url, {"decision": "REJECT", "comment": "Not acceptable"}, format="json"
        ).status_code
        == 200
    )
    assert (
        emp.post(
            f"{LEADS}sla/{row.pk}/respond/", {"response": "Sorry, will not recur"}, format="json"
        ).status_code
        == 200
    )
    assert (
        adm.post(url, {"decision": "ACCEPT", "comment": "Noted"}, format="json").status_code == 200
    )
    assert (
        adm.post(url, {"decision": "REJECT", "comment": "late change"}, format="json").status_code
        == 409
    )  # final
    rv = SlaOverdueReview.objects.get(sla=row)
    kinds = list(rv.log.values_list("kind", flat=True))
    assert kinds == [
        "SUBMITTED",
        "CLARIFICATION_REQUESTED",
        "EMPLOYEE_RESPONSE",
        "REJECTED",
        "EMPLOYEE_RESPONSE",
        "ACCEPTED",
    ]
    assert rv.status == "ACCEPTED" and rv.reviewed_by == admin_user
    # accountability only: the clock, the overdue fact and the deadline are exactly as before
    before = (row.due_at, row.overdue_at, row.completed_at, row.met)
    row.refresh_from_db()
    assert (
        row.due_at,
        row.overdue_at,
        row.completed_at,
        row.met,
    ) == before and row.overdue_at is not None
    d = sla_services.describe(row)
    assert d["state"] == "OVERDUE" and d["review"]["status"] == "ACCEPTED"
    # the review log is append-only in the database
    with pytest.raises(DatabaseError), transaction.atomic():
        SlaOverdueReviewLog.objects.filter(review=rv).update(comment="edited")
