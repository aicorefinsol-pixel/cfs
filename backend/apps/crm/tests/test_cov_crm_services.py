"""CRM write services (apps.crm.services) called directly: the refusals of activity logging,
opportunities, the IAP register and HR's session decisions, and the version / state / input
checks of transaction submission, verification, reversal and commission. Every refusal leaves the
stored record as it was; every accepted change is audited."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.errors import ConflictError, FieldValidationError
from apps.crm import services as crm
from apps.crm.models import (
    BusinessTransaction,
    IapEngagement,
    IapSession,
    IapStep,
    Opportunity,
    RmActivity,
)
from apps.verification.tests.support import complete_kyc

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()


@pytest.fixture
def hr(make_user):
    return make_user(roles.HR, email="hr-cov@example.com")


def _log(rm_emp, client, **kw):
    kw.setdefault("kind", "PHONE_CALL")
    return crm.log_activity(actor=rm_emp.user, client_id=client.pk, **kw)


# --- activities --------------------------------------------------------------------------------


def test_only_a_user_with_an_employee_record_and_the_work_permission_logs(hr, client_obj):
    with pytest.raises(crm.CrmNotAllowed) as err:
        crm.log_activity(actor=hr, client_id=client_obj.pk, kind="PHONE_CALL")
    assert err.value.code == "permission_denied"
    assert not RmActivity.objects.exists()


@pytest.mark.parametrize(
    "change, field",
    [
        ({"kind": "TELEPATHY"}, "kind"),
        ({"occurred_at": datetime(2026, 1, 1, 10, 0)}, "occurred_at"),  # naive
        ({"kind": "MEETING_EXISTING", "purpose": "x" * 301, "outcome": "ok"}, "purpose"),
        ({"kind": "MEETING_EXISTING", "purpose": "Review", "outcome": "ok"}, "mode"),
        (
            {"kind": "MEETING_EXISTING", "purpose": "R", "outcome": "ok", "mode": "SEMAPHORE"},
            "mode",
        ),
        ({"next_followup_at": timezone.now() - timedelta(hours=1)}, "next_followup_at"),
        ({"opportunity_id": 999999}, "opportunity"),
        ({"location": "y" * 201}, "location"),
    ],
)
def test_invalid_activities_are_refused(rm_emp, client_obj, change, field):
    body = {"kind": "PHONE_CALL", **change}
    with pytest.raises(FieldValidationError) as err:
        _log(rm_emp, client_obj, **body)
    assert field in err.value.fields
    assert not RmActivity.objects.exists()


def test_counted_meetings_are_in_person_or_video_only(rm_emp, client_obj):
    video = _log(
        rm_emp,
        client_obj,
        kind="MEETING_EXISTING",
        mode="VIDEO",
        purpose="Review",
        outcome="Agreed",
    )
    phone_meeting = _log(
        rm_emp,
        client_obj,
        kind="MEETING_EXISTING",
        mode="TELEPHONIC",
        purpose="Review",
        outcome="Agreed",
    )
    call = _log(rm_emp, client_obj, mode="VIDEO")  # a call keeps no meeting mode
    assert call.mode == ""
    assert [crm.is_counted_meeting(a) for a in (video, phone_meeting, call)] == [
        True,
        False,
        False,
    ]


def test_an_activity_on_an_open_opportunity_moves_its_last_activity(rm_emp, client_obj):
    opp = crm.create_opportunity(
        actor=rm_emp.user, product_category="LUMPSUM_MF", client_id=client_obj.pk
    )
    act = _log(rm_emp, client_obj, opportunity_id=opp.pk)
    assert Opportunity.objects.get(pk=opp.pk).last_activity_at == act.logged_at


# --- opportunities -----------------------------------------------------------------------------


def test_create_opportunity_input_rules(rm_emp, client_obj):
    with pytest.raises(FieldValidationError) as neither:
        crm.create_opportunity(actor=rm_emp.user, product_category="LUMPSUM_MF")
    assert "client" in neither.value.fields
    with pytest.raises(FieldValidationError):
        crm.create_opportunity(
            actor=rm_emp.user, product_category="LUMPSUM_MF", client_id=client_obj.pk, lead_id=1
        )
    with pytest.raises(FieldValidationError) as category:
        crm.create_opportunity(actor=rm_emp.user, product_category="GOLD", client_id=client_obj.pk)
    assert "product_category" in category.value.fields
    with pytest.raises(crm.CrmNotFound):
        crm.create_opportunity(actor=rm_emp.user, product_category="LUMPSUM_MF", lead_id=999999)
    for value, message in (
        ("abc", "Enter an amount in rupees."),
        ("-1", "Enter a non-negative amount with at most 2 decimals."),
        ("1.234", "Enter a non-negative amount with at most 2 decimals."),
        ("99999999999999999", "Enter a non-negative amount with at most 2 decimals."),
    ):
        with pytest.raises(FieldValidationError) as err:
            crm.create_opportunity(
                actor=rm_emp.user,
                product_category="LUMPSUM_MF",
                client_id=client_obj.pk,
                potential_value=value,
            )
        assert err.value.fields == {"potential_value": [message]}, value
    assert not Opportunity.objects.exists()
    zero = crm.create_opportunity(
        actor=rm_emp.user,
        product_category="LUMPSUM_MF",
        client_id=client_obj.pk,
        potential_value="0",
    )
    assert zero.potential_value == Decimal("0")
    row = AuditLog.objects.get(action="crm.opportunity_created")
    assert row.new_value["potential_value"] == "0" and row.new_value["lead"] is None


def test_close_opportunity_checks_version_state_and_stage(rm_emp, client_obj):
    opp = crm.create_opportunity(
        actor=rm_emp.user, product_category="LUMPSUM_MF", client_id=client_obj.pk
    )
    with pytest.raises(ConflictError) as stale:
        crm.close_opportunity(actor=rm_emp.user, opportunity_id=opp.pk, version=5, stage="WON")
    assert stale.value.code == "version_conflict"
    with pytest.raises(FieldValidationError) as stage:
        crm.close_opportunity(actor=rm_emp.user, opportunity_id=opp.pk, version=1, stage="OPEN")
    assert stage.value.fields == {"stage": ["Choose WON or LOST."]}
    with pytest.raises(FieldValidationError) as reason:
        crm.close_opportunity(actor=rm_emp.user, opportunity_id=opp.pk, version=1, stage="LOST")
    assert "reason" in reason.value.fields
    won = crm.close_opportunity(actor=rm_emp.user, opportunity_id=opp.pk, version=1, stage="WON")
    assert (won.stage, won.version) == ("WON", 2) and won.closed_at is not None
    with pytest.raises(crm.CrmStateError):
        crm.close_opportunity(actor=rm_emp.user, opportunity_id=opp.pk, version=2, stage="LOST")
    with pytest.raises(crm.CrmNotFound):
        crm.close_opportunity(actor=rm_emp.user, opportunity_id=999999, version=1, stage="WON")


# --- IAP register ------------------------------------------------------------------------------


@pytest.fixture
def iap(rm_emp):
    return crm.create_iap(
        actor=rm_emp.user,
        company="  Acme Hospital  ",
        iap_type="OTHER",
        staff_strength=200,
        contact_name="",
        unknown_field="ignored",
    )


def test_create_iap_keeps_only_known_filled_fields(iap):
    stored = IapEngagement.objects.get(pk=iap.pk)
    assert stored.company == "Acme Hospital" and stored.staff_strength == 200
    assert stored.contact_name == "" and stored.current_step == IapStep.IDENTIFIED


def test_advance_iap_steps_and_its_refusals(rm_emp, rm2_emp, iap):
    with pytest.raises(crm.CrmNotFound):
        crm.advance_iap(actor=rm2_emp.user, iap_id=iap.pk, version=1, step=IapStep.CONTACTED)
    with pytest.raises(ConflictError) as stale:
        crm.advance_iap(actor=rm_emp.user, iap_id=iap.pk, version=4, step=IapStep.CONTACTED)
    assert stale.value.code == "version_conflict"
    for bad in (IapStep.IDENTIFIED, "TELEPORTED"):  # same step, unknown step
        with pytest.raises(FieldValidationError) as err:
            crm.advance_iap(actor=rm_emp.user, iap_id=iap.pk, version=1, step=bad)
        assert err.value.fields == {"step": ["Choose a different valid step."]}
    moved = crm.advance_iap(
        actor=rm_emp.user, iap_id=iap.pk, version=1, step=IapStep.CONTACTED, note=" Called HR "
    )
    assert (moved.current_step, moved.version) == (IapStep.CONTACTED, 2)
    change = moved.step_changes.order_by("-id").first()
    assert (change.old_step, change.new_step, change.note) == (
        "IDENTIFIED",
        "CONTACTED",
        "Called HR",
    )
    row = AuditLog.objects.get(action="crm.iap_step_changed")
    assert row.old_value == {"step": "IDENTIFIED"} and row.new_value == {"step": "CONTACTED"}
    dropped = crm.advance_iap(actor=rm_emp.user, iap_id=iap.pk, version=2, step=IapStep.DROPPED)
    with pytest.raises(crm.CrmStateError) as err:
        crm.advance_iap(
            actor=rm_emp.user, iap_id=iap.pk, version=dropped.version, step=IapStep.MEETING
        )
    assert "dropped" in err.value.message


def _session(rm_emp, iap, **kw):
    body = {
        "held_on": TODAY,
        "attendee_count": 10,
        "attendance_evidence_ref": "Sheet",
        "lead_list_evidence_ref": "Leads",
        **kw,
    }
    return crm.record_iap_session(actor=rm_emp.user, iap_id=iap.pk, **body)


def test_a_session_needs_a_head_count(rm_emp, iap):
    for count in (None, -1):
        with pytest.raises(FieldValidationError) as err:
            _session(rm_emp, iap, attendee_count=count)
        assert "attendee_count" in err.value.fields
    assert not IapSession.objects.exists()


def test_hr_decisions_are_permission_checked_and_validated(rm_emp, iap, hr):
    session = _session(rm_emp, iap)
    with pytest.raises(crm.CrmNotAllowed):
        crm.decide_iap_session(actor=rm_emp.user, session_id=session.pk, decision="VERIFIED")
    with pytest.raises(crm.CrmNotFound):
        crm.decide_iap_session(actor=hr, session_id=999999, decision="VERIFIED")
    with pytest.raises(FieldValidationError) as decision:
        crm.decide_iap_session(actor=hr, session_id=session.pk, decision="MAYBE")
    assert "decision" in decision.value.fields
    decided = crm.decide_iap_session(actor=hr, session_id=session.pk, decision="VERIFIED")
    assert decided.decision.decision == "VERIFIED" and decided.decision.decided_by == hr


def test_r12_counting_rejects_an_unknown_mode(rm_emp, iap, settings):
    from django.core.exceptions import ImproperlyConfigured

    session = _session(rm_emp, iap)
    with pytest.raises(ImproperlyConfigured):
        crm.iap_session_counts(session, mode="EVERYTHING")
    settings.IAP_R12_COUNTING = "SOMETIMES"
    with pytest.raises(ImproperlyConfigured):
        crm.iap_r12_mode()
    assert crm.iap_session_counts(session, mode="FILED") is True  # 10 >= 5, filed in time
    assert crm.iap_session_counts(session, mode="VERIFIED_ONLY") is False  # not verified yet


# --- business transactions -----------------------------------------------------------------------


def _submit(rm_emp, client, **kw):
    complete_kyc(client)
    body = {
        "product_category": "LUMPSUM_MF",
        "transaction_date": TODAY,
        "amount": "25000",
        "external_ref": "FOLIO-COV",
        **kw,
    }
    return crm.submit_transaction(actor=rm_emp.user, client_id=client.pk, **body)


@pytest.mark.parametrize(
    "change, field",
    [
        ({"transaction_date": None}, "transaction_date"),
        ({"transaction_date": TODAY + timedelta(days=1)}, "transaction_date"),
        ({"frequency": "HOURLY"}, "frequency"),
        ({"product_category": "GOLD"}, "product_category"),
        ({"amount": "0"}, "amount"),
        ({"external_ref": " "}, "external_ref"),
        ({"opportunity_id": 999999}, "opportunity"),
        ({"commission_estimate": "-5"}, "commission_estimate"),
        ({"description": "d" * 301}, "description"),
    ],
)
def test_invalid_submissions_are_refused(rm_emp, client_obj, change, field):
    with pytest.raises(FieldValidationError) as err:
        _submit(rm_emp, client_obj, **change)
    assert field in err.value.fields
    assert not BusinessTransaction.objects.exists()


def test_a_submission_may_name_the_clients_opportunity_and_an_estimate(rm_emp, client_obj):
    opp = crm.create_opportunity(
        actor=rm_emp.user, product_category="LUMPSUM_MF", client_id=client_obj.pk
    )
    txn = _submit(rm_emp, client_obj, opportunity_id=opp.pk, commission_estimate="120.50")
    assert txn.opportunity_id == opp.pk and txn.commission_estimate == Decimal("120.50")
    assert txn.annualized_amount == Decimal("25000.00") and txn.status == "SUBMITTED"


@pytest.fixture
def submitted(rm_emp, client_obj):
    return _submit(rm_emp, client_obj)


def test_decide_checks_existence_version_and_the_decision(submitted, mis):
    with pytest.raises(crm.CrmNotFound):
        crm.decide_transaction(actor=mis, txn_id=999999, version=1, decision="VERIFIED")
    with pytest.raises(ConflictError) as stale:
        crm.decide_transaction(
            actor=mis, txn_id=submitted.pk, version=7, decision="VERIFIED", evidence_ref="RTA"
        )
    assert stale.value.code == "version_conflict"
    with pytest.raises(FieldValidationError) as decision:
        crm.decide_transaction(actor=mis, txn_id=submitted.pk, version=1, decision="MAYBE")
    assert decision.value.fields == {"decision": ["Choose VERIFIED or REJECTED."]}
    with pytest.raises(FieldValidationError) as note:
        crm.decide_transaction(actor=mis, txn_id=submitted.pk, version=1, decision="REJECTED")
    assert "note" in note.value.fields
    assert BusinessTransaction.objects.get(pk=submitted.pk).status == "SUBMITTED"
    rejected = crm.decide_transaction(
        actor=mis, txn_id=submitted.pk, version=1, decision="REJECTED", note=" Wrong folio "
    )
    assert (rejected.status, rejected.decision_note, rejected.version) == (
        "REJECTED",
        "Wrong folio",
        2,
    )
    row = AuditLog.objects.get(action="crm.transaction_rejected")
    assert row.new_value == {"status": "REJECTED", "evidence_ref": "", "note": "Wrong folio"}
    with pytest.raises(crm.CrmStateError):  # decided once
        crm.decide_transaction(
            actor=mis, txn_id=submitted.pk, version=2, decision="VERIFIED", evidence_ref="RTA"
        )
    # a rejected transaction is neither reversed nor given a commission
    with pytest.raises(crm.CrmStateError):
        crm.reverse_transaction(actor=mis, txn_id=submitted.pk, version=2, reason="x")
    with pytest.raises(crm.CrmStateError):
        crm.record_commission(actor=mis, txn_id=submitted.pk, version=2, credited="10")


def test_reversal_and_commission_check_version_and_input(submitted, mis):
    verified = crm.decide_transaction(
        actor=mis, txn_id=submitted.pk, version=1, decision="VERIFIED", evidence_ref="RTA"
    )
    with pytest.raises(ConflictError) as stale_rev:
        crm.reverse_transaction(actor=mis, txn_id=verified.pk, version=1, reason="Bounced")
    assert stale_rev.value.code == "version_conflict"
    with pytest.raises(FieldValidationError) as reason:
        crm.reverse_transaction(actor=mis, txn_id=verified.pk, version=2, reason="  ")
    assert "reason" in reason.value.fields
    with pytest.raises(ConflictError) as stale_com:
        crm.record_commission(actor=mis, txn_id=verified.pk, version=1, credited="10")
    assert stale_com.value.code == "version_conflict"
    with pytest.raises(FieldValidationError) as credited:
        crm.record_commission(actor=mis, txn_id=verified.pk, version=2, credited="ten")
    assert "credited" in credited.value.fields
    first = crm.record_commission(actor=mis, txn_id=verified.pk, version=2, credited="0")
    second = crm.record_commission(actor=mis, txn_id=verified.pk, version=3, credited="99.50")
    assert second.commission_credited == Decimal("99.50") and second.version == 4
    rows = AuditLog.objects.filter(action="crm.commission_recorded").order_by("id")
    assert [r.old_value["commission_credited"] for r in rows] == [None, "0.00"]
    assert first.commission_recorded_by == mis
    stored = BusinessTransaction.objects.get(pk=submitted.pk)
    assert stored.status == "VERIFIED" and stored.reversal_reason == ""


def test_annualized_amount_uses_the_frequency_multiplier():
    assert crm.annualized(Decimal("1000"), "MONTHLY") == Decimal("12000.00")
    assert crm.annualized(Decimal("1000"), "ONE_TIME") == Decimal("1000.00")


def test_an_iap_session_filed_two_days_late_does_not_count(rm_emp, iap):
    import time_machine

    from apps.core.timeutils import IST

    with time_machine.travel(datetime(2026, 11, 10, 9, 0, tzinfo=IST), tick=False):
        late = _session(rm_emp, iap, held_on=date(2026, 11, 7), attendance_evidence_ref="Late")
        on_time = _session(rm_emp, iap, held_on=date(2026, 11, 9), attendance_evidence_ref="Ok")
    assert crm.iap_session_counts(late, mode="FILED") is False
    assert crm.iap_session_counts(on_time, mode="FILED") is True
