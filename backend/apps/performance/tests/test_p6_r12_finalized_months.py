"""P6 (owner decision, 27 Oct 2026): EXCLUDE_REJECTED stays the interim R12 mode, the
VERIFIED_ONLY shadow is reviewed on the configured date, and a later (approved) mode switch never
recalculates a finalized KRA month retroactively."""

from datetime import date

import pytest
from django.test import override_settings

from apps.crm import services as crm
from apps.performance import governance, services
from apps.performance.models import MonthlyComponentResult, MonthlyPerformance
from apps.performance.services import PerformanceError
from apps.performance.tests.test_rm_plan_end_to_end import (  # noqa: F401 (shared fixture)
    _activate_rm_plan,
    at,
    ist,
    people,
)

pytestmark = pytest.mark.django_db
APPROVED_SWITCH = {
    "mode": "VERIFIED_ONLY",
    "approved_by": "Boss",
    "approved_on": "2027-01-10",
    "impact_review": "Impact review document (test)",
}


def _r12(month):
    return MonthlyComponentResult.objects.filter(
        kpi_score__monthly_performance=month, metric_detail__has_key="shadow_verified_only"
    ).get()


@pytest.fixture
def december(people):  # noqa: F811 (shared fixture)
    """Two on-time December IAP sessions of the RM; HR rejects one. Calculated on 2 January."""
    _activate_rm_plan(people)
    rm, hr = people["rm"], people["hr"]
    with at(2026, 12, 1, 10, 0):
        iap = crm.create_iap(actor=rm.user, company="Acme")
    with at(2026, 12, 3, 19, 0):
        kept = crm.record_iap_session(
            actor=rm.user,
            iap_id=iap.pk,
            held_on=date(2026, 12, 3),
            attendee_count=12,
            attendance_evidence_ref="Sheet 1",
            lead_list_evidence_ref="Leads 1",
        )
        rejected = crm.record_iap_session(
            actor=rm.user,
            iap_id=iap.pk,
            held_on=date(2026, 12, 3),
            attendee_count=9,
            attendance_evidence_ref="Sheet 2",
            lead_list_evidence_ref="Leads 2",
        )
    with at(2026, 12, 10, 10, 0):
        crm.decide_iap_session(
            actor=hr, session_id=rejected.pk, decision="REJECTED", reason="Lead list missing"
        )
    record = services.calculate_month(
        actor=None, employee=rm, year=2026, month=12, now=ist(2027, 1, 2, 9, 0)
    )
    return {
        "month": MonthlyPerformance.objects.get(pk=record.pk),
        "kept": kept,
        "rejected": rejected,
    }


def test_the_reviewer_sees_the_interim_mode_the_shadow_and_the_review_date(december):
    with at(2027, 1, 2, 10, 0):
        shadow = governance.month_governance(december["month"])["r12_shadow"]
    assert shadow["mode"] == "EXCLUDE_REJECTED"
    assert (shadow["count"], shadow["verified_only_count"]) == (1, 0)  # nothing verified yet
    assert shadow["review_due_on"] == "2026-11-30"


def test_an_approved_switch_never_recalculates_a_finalized_month(december):
    month = december["month"]
    stored = _r12(month)
    assert stored.metric_detail["counting_mode"] == "EXCLUDE_REJECTED"
    MonthlyPerformance.objects.filter(pk=month.pk).update(  # finalized on 5 January (test state)
        status="FINALIZED", finalized_at=ist(2027, 1, 5, 9, 0)
    )
    with override_settings(IAP_R12_COUNTING="VERIFIED_ONLY", IAP_R12_MODE_APPROVAL=APPROVED_SWITCH):
        with pytest.raises(PerformanceError):
            services.calculate_month(
                actor=None, employee=month.employee, year=2026, month=12, now=ist(2027, 1, 11, 9, 0)
            )
        found = governance.month_governance(MonthlyPerformance.objects.get(pk=month.pk))
    after = _r12(month)
    assert (after.pk, after.metric_detail, after.actual_value) == (
        stored.pk,
        stored.metric_detail,
        stored.actual_value,
    )
    assert found["r12_shadow"]["mode"] == "EXCLUDE_REJECTED"  # the stored mode, not the new one
    assert found["source_changes"]["checked"] is False
