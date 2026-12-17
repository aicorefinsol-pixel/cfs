"""N7 (27 Oct 2026): informational KRA governance indicators - pending decisions, what a
recalculation now would change, and transactions changed after finalization. Never blocking,
never writing; finalize behaviour is unchanged."""

from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.clients import conversion
from apps.crm import services as crm
from apps.leads import services as leads
from apps.performance import governance, review_services, services
from apps.performance.models import MonthlyPerformance
from apps.performance.tests.test_rm_plan_end_to_end import (  # noqa: F401 (shared fixture)
    _activate_rm_plan,
    at,
    ist,
    people,
)
from apps.verification.tests.support import complete_kyc

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def december(people):  # noqa: F811 (shared fixture)
    """An RM's December: one verified SIP, one still waiting, calculated on 2 January."""
    _activate_rm_plan(people)
    rm, dm, mis = people["rm"], people["dm"], people["mis"]
    with at(2026, 12, 1, 10, 0):
        lead = leads.create_lead(
            actor=dm, data={"name": "C", "phone": "9000000001", "source": "REFERRAL"}
        )
        lead = leads.assign_lead(actor=dm, lead_id=lead.pk, rm_id=rm.pk, version=lead.version)
        client = conversion.convert(
            actor=rm.user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": "C", "mobile": "9000000001"},
        )
    complete_kyc(client)  # P1 (27 Oct 2026): the KYC gate at verification
    with at(2026, 12, 2, 12, 0):
        counted = crm.submit_transaction(
            actor=rm.user,
            client_id=client.pk,
            product_category="SIP",
            transaction_date=date(2026, 12, 2),
            amount="200000",
            frequency="MONTHLY",
            external_ref="SIP-1",
        )
        crm.decide_transaction(
            actor=mis, txn_id=counted.pk, version=1, decision="VERIFIED", evidence_ref="RTA"
        )
        waiting = crm.submit_transaction(
            actor=rm.user,
            client_id=client.pk,
            product_category="SIP",
            transaction_date=date(2026, 12, 2),
            amount="50000",
            frequency="MONTHLY",
            external_ref="SIP-2",
        )
    record = services.calculate_month(
        actor=None, employee=rm, year=2026, month=12, now=ist(2027, 1, 2, 9, 0)
    )
    return {
        "month": MonthlyPerformance.objects.get(pk=record.pk),
        "counted": counted,
        "waiting": waiting,
    }


def test_pending_decisions_are_listed(december):
    with at(2027, 1, 2, 10, 0):
        found = governance.month_governance(december["month"])
    pending = {row["kind"]: row for row in found["pending_items"]}
    assert pending["TRANSACTION_UNVERIFIED"]["ids"] == [december["waiting"].pk]


def test_a_recalculation_now_is_compared_without_writing(december, people):  # noqa: F811
    month = december["month"]
    with at(2027, 1, 2, 10, 0):
        before = governance.source_changes(month)
    assert before["checked"] and before["changes"] == []

    with at(2027, 1, 3, 11, 0):
        crm.decide_transaction(
            actor=people["mis"],
            txn_id=december["waiting"].pk,
            version=1,
            decision="VERIFIED",
            evidence_ref="RTA",
        )
    stored = MonthlyPerformance.objects.get(pk=month.pk)
    with at(2027, 1, 3, 12, 0), CaptureQueriesContext(connection) as queries:
        after = governance.source_changes(stored)
    changes = {c["component"]: c for c in after["changes"]}
    r01 = next(c for c in after["changes"] if c["stored_actual"] == D("200000.0000"))
    assert r01["current_actual"] == D("250000.0000"), changes
    writes = [
        q["sql"]
        for q in queries.captured_queries
        if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
    ]
    assert writes == []
    unchanged = MonthlyPerformance.objects.get(pk=month.pk)
    assert (unchanged.version, unchanged.final_total) == (stored.version, stored.final_total)


def test_changes_after_finalization_are_flagged(december, people):  # noqa: F811
    month = december["month"]
    MonthlyPerformance.objects.filter(pk=month.pk).update(  # finalized on 5 January (test state)
        status="FINALIZED", finalized_at=ist(2027, 1, 5, 9, 0)
    )
    with at(2027, 1, 6, 10, 0):
        crm.reverse_transaction(
            actor=people["mis"],
            txn_id=december["counted"].pk,
            version=crm.BusinessTransaction.objects.get(pk=december["counted"].pk).version,
            reason="Mandate bounced",
        )
        crm.decide_transaction(
            actor=people["mis"],
            txn_id=december["waiting"].pk,
            version=1,
            decision="VERIFIED",
            evidence_ref="RTA",
        )
    found = governance.month_governance(MonthlyPerformance.objects.get(pk=month.pk))
    flagged = {
        (r["kind"], r["transaction_id"], r["status"]) for r in found["post_finalize_changes"]
    }
    assert flagged == {
        ("COUNTED_NO_LONGER_VERIFIED", december["counted"].pk, "REVERSED"),
        ("VERIFIED_AFTER_FINALIZATION", december["waiting"].pk, "VERIFIED"),
    }
    assert found["source_changes"]["checked"] is False  # finalized months are not re-evaluated


def test_the_api_is_read_only_for_kra_readers(
    december,
    people,  # noqa: F811 (shared fixture)
    client_for,
    make_user,
):
    from apps.accounts import roles

    url = f"/api/v1/performance/months/{december['month'].pk}/governance/"
    with at(2027, 1, 2, 10, 0):
        ok = client_for(people["hr"]).get(url)
        assert ok.status_code == 200, ok.content
        assert ok.json()["pending_items"][0]["kind"] == "TRANSACTION_UNVERIFIED"
        assert client_for(people["rm"].user).get(url).status_code == 403
        assert (
            client_for(make_user(roles.MIS_EXECUTIVE, email="mis2@example.com"))
            .get(url)
            .status_code
            == 403
        )
        assert client_for(people["hr"]).post(url, {}, format="json").status_code in (403, 405)


def test_finalize_is_not_blocked_by_pending_items(december):
    """N7-1 is a warning only: the finalize blockers are exactly the engine's, unchanged."""
    from apps.performance import kra_engine

    blockers = review_services.blockers(december["month"])
    assert [b["kind"] for b in blockers] == [
        b["kind"] for b in kra_engine.finalization_blockers(december["month"])
    ]
    assert all(b["kind"] != "TRANSACTION_UNVERIFIED" for b in blockers)


def test_the_comparison_uses_the_plan_a_recalculation_would_use(december, monkeypatch):
    """Independent review: compare with what calculate_kra_month would really do (it resolves
    the plan on the month's last day), not with the plan stored on the month."""
    from apps.performance import config_services

    def no_plan(employee, day):
        return config_services.PlanResolution(
            state=config_services.ResolutionState.NO_PLAN, reason="No plan applies."
        )

    monkeypatch.setattr(config_services, "resolve_plan", no_plan)
    with at(2027, 1, 2, 10, 0):
        found = governance.source_changes(december["month"])
    assert found["checked"] is False and "No plan applies." in found["reason"]
