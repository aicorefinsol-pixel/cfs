"""A full KRA month (the seeded RM_KRA v1 plan, December 2026) with verified Insurance business
whose Insurance work is still pending: calculation, review, finalization and the stored history
never depend on that work, and completing it later changes no figure.

Setup reuses test_kra_rm_items_engine / test_rm_plan_end_to_end (plan activation, SIP month)."""
# ruff: noqa: F811  (the shared `people` fixture is imported, then requested by name)

import uuid
from datetime import date

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.clients import conversion
from apps.clients import intake as add_client
from apps.crm import services as crm
from apps.crm import transaction_intake
from apps.crm.tests.intake_support import department_member, fresh, restrict
from apps.insurance import work
from apps.insurance.models import InsuranceWorkItem
from apps.leads import services as leads
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.performance import kra_engine, review_services
from apps.performance.models import MonthlyPerformance
from apps.performance.services import PerformanceError
from apps.verification.tests.support import complete_kyc, department_verifier

from .test_kra_rm_items_engine import _calc, _finalize, _sip
from .test_rm_plan_end_to_end import _activate_rm_plan, at, ist, people  # noqa: F401

pytestmark = pytest.mark.django_db
FIELDS = ("actual_value", "target_value", "achievement_pct", "auto_points", "final_points", "score")


def _insurance_business(people):
    """One verified Insurance transaction of the RM; its Insurance work has no reviewer yet."""
    rm, dm = people["rm"], people["dm"]
    with at(2026, 12, 1, 11, 0):
        lead = leads.create_lead(
            actor=dm, data={"name": "H", "phone": "9500000077", "source": "REFERRAL"}
        )
        lead = leads.assign_lead(actor=dm, lead_id=lead.pk, rm_id=rm.pk, version=lead.version)
        client = conversion.convert(
            actor=rm.user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": "H", "mobile": "9500000077"},
        )
    with at(2026, 12, 3, 12, 0):
        complete_kyc(client)
        txn = crm.submit_transaction(
            actor=rm.user,
            client_id=client.pk,
            product_category="HEALTH_INS",
            transaction_date=date(2026, 12, 3),
            amount="24000",
            frequency="ANNUAL",
            external_ref="HI-KRA-1",
        )
        crm.decide_transaction(
            actor=department_verifier("INS"),
            txn_id=txn.pk,
            version=1,
            decision="VERIFIED",
            evidence_ref="Insurer portal",
        )
    return txn


def _reviewer(make_user):
    user = make_user(roles.EMPLOYEE, roles.INSURANCE, email="kra.reviewer@example.com")
    EmployeeFactory(
        user=user,
        email=user.email,
        full_name="Kra Reviewer",
        department=Department.objects.get(code="INS"),
    )
    return user


def _figures(record):
    record = MonthlyPerformance.objects.get(pk=record.pk)
    return {
        "scores": {
            s.kpi.code: tuple(getattr(s, f) for f in FIELDS)
            for s in record.kpi_scores.select_related("kpi")
        },
        "total": (record.scaled_total, record.band_name),
    }


def _prepared(people):
    _activate_rm_plan(people)
    _sip(people, "200000")
    txn = _insurance_business(people)
    item = InsuranceWorkItem.objects.get(business_transaction=txn)
    assert item.status == "PENDING" and item.attention == "NO_REVIEWER"
    return txn, item


def test_pending_insurance_work_does_not_change_or_block_the_month(people):
    _, item = _prepared(people)
    record = _calc(people)
    figures = _figures(record)
    assert figures["scores"]["RM_R03"][0] == 24000  # the verified transaction counts as before
    r01 = figures["scores"]["RM_R01"]
    assert (r01[0], r01[1], r01[2]) == (200000, 200000, 100)  # the existing expected R01 result
    assert kra_engine.finalization_blockers(record) == []

    finalized = _finalize(people, record)
    assert finalized.status == "FINALIZED"
    assert InsuranceWorkItem.objects.get(pk=item.pk).status == "PENDING"  # still waiting
    assert _figures(finalized) == figures


def test_completing_the_work_later_changes_no_figure_and_not_the_finalized_snapshot(
    people, make_user
):
    txn, item = _prepared(people)
    pending = _figures(_calc(people))

    reviewer = _reviewer(make_user)
    work.sweep()
    item.refresh_from_db()
    assert item.assignee.user_id == reviewer.pk
    work.create_record(actor=reviewer, item_id=item.pk, version=item.version, note="")
    assert InsuranceWorkItem.objects.get(pk=item.pk).status == "VERIFIED"

    assert _figures(_calc(people)) == pending  # recalculated with the work completed
    finalized = _finalize(people, _calc(people))
    assert _figures(finalized) == pending


def test_a_finalized_month_keeps_its_figures_when_insurance_work_is_revoked_or_returned(
    people, make_user
):
    from apps.insurance.models import InsuranceCrmLink

    txn, item = _prepared(people)
    reviewer = _reviewer(make_user)
    work.sweep()
    item.refresh_from_db()
    work.create_record(actor=reviewer, item_id=item.pk, version=item.version, note="")
    finalized = _finalize(people, _calc(people))
    snapshot = _figures(finalized)
    link = InsuranceCrmLink.objects.get()
    work.revoke_link(actor=reviewer, link_id=link.pk, reason="Wrong person")
    assert _figures(finalized) == snapshot
    assert MonthlyPerformance.objects.get(pk=finalized.pk).status == "FINALIZED"


# --- deferred-check intake against a finalized month ---------------------------------------------


def _late_proposal(people, client):
    """The RM, now holding Digital Marketing access, proposes December Insurance business."""
    user = restrict(people["rm"].user, "direct")
    with at(2026, 12, 20, 12, 0):
        return transaction_intake.submit_intake(
            actor=fresh(user),
            client_id=client.pk,
            idempotency_key=str(uuid.uuid4()),
            product_category="HEALTH_INS",
            transaction_date=date(2026, 12, 10),
            amount="12000",
            frequency="ANNUAL",
            external_ref="HI-KRA-LATE",
        )


def _accept(reviewer, intake):
    return transaction_intake.decide_intake(
        actor=fresh(reviewer),
        intake_id=intake.pk,
        version=intake.version,
        decision="ACCEPT",
        evidence_checked=True,
        evidence_ref="Insurer log 7",
    )


def _row(record):
    return MonthlyPerformance.objects.get(pk=record.pk)


def test_an_intake_accepted_after_finalization_counts_only_after_reopen_and_recalculation(
    people, make_user
):
    txn, _ = _prepared(people)
    intake = _late_proposal(people, txn.client)
    record = _calc(people)
    assert _figures(record)["scores"]["RM_R03"][0] == 24000  # waiting business counts nowhere
    assert kra_engine.finalization_blockers(record) == []
    finalized = _finalize(people, record)
    snapshot = _figures(finalized)

    reviewer = department_member(make_user, "INS", "late.intake@example.com")
    with at(2027, 1, 6, 12, 0):
        accepted = _accept(reviewer, intake)
    assert accepted.status == "ACCEPTED"
    assert accepted.business_transaction.status == "VERIFIED"
    assert accepted.business_transaction.transaction_date == date(2026, 12, 10)

    # nothing changes by itself, and a finalized month cannot be recalculated
    assert (_row(finalized).status, _figures(finalized)) == ("FINALIZED", snapshot)
    with pytest.raises(PerformanceError):
        _calc(people, now=(2027, 1, 7, 9, 0))
    assert _figures(finalized) == snapshot

    hr = people["hr"]
    row = _row(finalized)
    total_before = str(row.final_total)
    reopened = review_services.reopen(
        actor=hr, performance=row, version=row.version, reason="Business accepted afterwards"
    )
    assert _figures(reopened) == snapshot  # reopening alone changes no figure
    history = AuditLog.objects.get(action="performance.kra_reopened")
    assert history.old_value["final_total"] == total_before
    assert "RM_R03" in history.old_value["kpis"]
    kept = (history.old_value, history.new_value)

    row = _row(reopened)
    recalculated = review_services.return_for_recalculation(
        actor=hr,
        performance=row,
        version=row.version,
        reason="Recalculate with the accepted business",
        now=ist(2027, 1, 7, 9, 0),
    )
    assert _figures(recalculated)["scores"]["RM_R03"][0] == 36000
    again = _finalize(people, _row(recalculated))
    assert (again.status, _figures(again)["scores"]["RM_R03"][0]) == ("FINALIZED", 36000)
    history.refresh_from_db()
    assert (history.old_value, history.new_value) == kept  # the earlier figures stay on record


def test_a_client_added_after_the_month_closed_changes_none_of_its_figures(people):
    _prepared(people)
    finalized = _finalize(people, _calc(people))
    snapshot = _figures(finalized)
    with at(2027, 1, 6, 12, 0):
        add_client.add_own_client(
            actor=fresh(people["rm"].user),
            data={
                "name": "Added Later",
                "mobile": "9500000555",
                "acquisition_source": "SELF_GENERATED",
                "idempotency_key": str(uuid.uuid4()),
            },
        )
    assert _figures(finalized) == snapshot

    hr = people["hr"]
    row = _row(finalized)
    reopened = review_services.reopen(
        actor=hr, performance=row, version=row.version, reason="Check after a later entry"
    )
    row = _row(reopened)
    recalculated = review_services.return_for_recalculation(
        actor=hr,
        performance=row,
        version=row.version,
        reason="Recalculate",
        now=ist(2027, 1, 7, 9, 0),
    )
    after = _figures(recalculated)
    for code in ("RM_R07", "RM_R10"):
        assert after["scores"][code] == snapshot["scores"][code]
    assert after == snapshot
