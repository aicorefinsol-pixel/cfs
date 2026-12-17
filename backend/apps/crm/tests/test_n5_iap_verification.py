"""N5 (27 Oct 2026): HR verifies or rejects (with a reason) the evidence of RM IAP sessions, once;
the RM may file one correction of a rejected session; whether a decision changes R12 is the
IAP_R12_COUNTING setting (default FILED = no change); and the KYC gate exists but is off unless
KYC_GATE_STAGES names a stage."""

import itertools
from datetime import date, datetime

import pytest
import time_machine
from django.core.exceptions import ImproperlyConfigured
from django.db import DatabaseError, transaction
from django.test import override_settings
from django.utils import timezone

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.clients import kyc_gate
from apps.clients.models import Client
from apps.core.timeutils import IST
from apps.crm import dashboards
from apps.crm import services as crm
from apps.crm.models import IapSession, IapSessionDecision
from apps.org.tests.factories import EmployeeFactory
from apps.performance import metrics
from apps.verification.tests.support import complete_kyc

pytestmark = pytest.mark.django_db
REVIEW = "/api/v1/crm/iap-sessions/review/"
_REFS = itertools.count(1)


def at(*parts):
    return time_machine.travel(datetime(*parts, tzinfo=IST), tick=False)


@pytest.fixture
def hr(make_user):
    return make_user(roles.HR, email="hr-iap@example.com")


@pytest.fixture
def iap(rm_emp):
    with at(2026, 11, 2, 10, 0):
        return crm.create_iap(actor=rm_emp.user, company="Acme")


def _session(
    rm_emp, iap, held=date(2026, 11, 3), filed=(2026, 11, 4, 10, 0), attendees=6, corrects=None
):
    with at(*filed):
        return crm.record_iap_session(
            actor=rm_emp.user,
            iap_id=iap.pk,
            held_on=held,
            attendee_count=attendees,
            attendance_evidence_ref="Sheet",
            lead_list_evidence_ref="Leads",
            corrects=corrects,
        )


def _decide(api, session, decision, reason=""):
    return api.post(
        f"/api/v1/crm/iap-sessions/{session.pk}/decide/",
        {"decision": decision, "reason": reason},
        format="json",
    )


def _r12(rm_emp, now=(2026, 12, 1, 9, 0)):
    with at(*now):
        return metrics.compute("RM_R12", dashboards.month_context(rm_emp, 2026, 11))


# --- HR decisions ---------------------------------------------------------------------------


def test_hr_verifies_a_session_once_and_it_leaves_the_queue(hr, rm_emp, iap, client_for):
    session = _session(rm_emp, iap)
    api = client_for(hr)
    assert [row["id"] for row in api.get(REVIEW).json()["results"]] == [session.pk]
    response = _decide(api, session, "VERIFIED")
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["decision"] == "VERIFIED" and body["company"] == "Acme" and body["rm_name"]
    assert api.get(REVIEW).json()["results"] == []
    assert [r["id"] for r in api.get(f"{REVIEW}?state=decided").json()["results"]] == [session.pk]
    again = _decide(api, session, "REJECTED", "Changed my mind")
    assert again.status_code == 409 and again.json()["code"] == "iap_already_decided"
    assert IapSessionDecision.objects.get(session=session).decision == "VERIFIED"
    assert AuditLog.objects.filter(
        action="crm.iap_session_verified", entity_id=str(iap.pk)
    ).exists()


def test_a_rejection_needs_a_reason(hr, rm_emp, iap, client_for):
    session = _session(rm_emp, iap)
    api = client_for(hr)
    short = _decide(api, session, "REJECTED", "  no ")
    assert short.status_code == 400 and "reason" in short.json()["fields"]
    assert not IapSessionDecision.objects.exists()
    ok = _decide(api, session, "REJECTED", "Attendance sheet unsigned")
    assert ok.status_code == 200 and ok.json()["decision_reason"] == "Attendance sheet unsigned"


def test_the_database_refuses_a_reasonless_rejection_and_any_change(hr, rm_emp, iap):
    session = _session(rm_emp, iap)
    with pytest.raises(DatabaseError), transaction.atomic():
        IapSessionDecision.objects.create(
            session=session, decision="REJECTED", reason="", decided_by=hr
        )
    decision = IapSessionDecision.objects.create(
        session=session, decision="VERIFIED", decided_by=hr
    )
    with pytest.raises(DatabaseError), transaction.atomic():  # append-only
        IapSessionDecision.objects.filter(pk=decision.pk).update(decision="REJECTED", reason="x")
    with pytest.raises(DatabaseError), transaction.atomic():
        IapSessionDecision.objects.filter(pk=decision.pk).delete()


@pytest.mark.parametrize(
    "role",
    [roles.RELATIONSHIP_MANAGER, roles.MIS_EXECUTIVE, roles.ADMIN, roles.BOSS, roles.EMPLOYEE],
)
def test_only_hr_decides(role, make_user, rm_emp, iap, client_for):
    session = _session(rm_emp, iap)
    api = client_for(make_user(role, email="not-hr@example.com"))
    assert api.get(REVIEW).status_code == 403
    assert _decide(api, session, "VERIFIED").status_code == 403
    assert not IapSessionDecision.objects.exists()


def test_nobody_decides_their_own_session(make_user, client_for):
    both = make_user(roles.RELATIONSHIP_MANAGER, roles.HR, email="rm-and-hr@example.com")
    employee = EmployeeFactory(user=both, email=both.email)
    with at(2026, 11, 2, 10, 0):
        own_iap = crm.create_iap(actor=both, company="Own Co")
    session = _session(employee, own_iap)
    response = _decide(client_for(both), session, "VERIFIED")
    assert response.status_code == 403
    assert not IapSessionDecision.objects.exists()


# --- corrections ----------------------------------------------------------------------------


def _post_session(api, iap, **extra):
    return api.post(
        f"/api/v1/crm/iaps/{iap.pk}/sessions/",
        {
            "held_on": "2026-11-03",
            "attendee_count": 7,
            "attendance_evidence_ref": "Signed sheet",
            "lead_list_evidence_ref": "Leads v2",
            **extra,
        },
        format="json",
    )


def test_the_rm_corrects_a_rejected_session_once(hr, rm_emp, iap, client_for):
    rejected = _session(rm_emp, iap)
    verified = _session(rm_emp, iap, held=date(2026, 11, 5), filed=(2026, 11, 5, 18, 0))
    hr_api, rm_api = client_for(hr), client_for(rm_emp.user)
    _decide(hr_api, rejected, "REJECTED", "Attendance sheet unsigned")
    _decide(hr_api, verified, "VERIFIED")

    assert _post_session(rm_api, iap, corrects=verified.pk).status_code == 400  # not rejected
    with at(2026, 11, 10, 11, 0):
        made = _post_session(rm_api, iap, corrects=rejected.pk)
    assert made.status_code == 201, made.content
    assert made.json()["corrects"] == rejected.pk
    again = _post_session(rm_api, iap, corrects=rejected.pk)
    assert again.status_code == 409 and again.json()["code"] == "iap_already_corrected"
    listed = rm_api.get("/api/v1/crm/iaps/").json()["results"]
    sessions = {s["id"]: s for s in next(i for i in listed if i["id"] == iap.pk)["sessions"]}
    assert sessions[rejected.pk]["corrected_by"] == made.json()["id"]
    assert sessions[rejected.pk]["counts_for_kpi"] is False  # replaced by its correction


def test_a_correction_keeps_the_date_and_is_never_corrected_again(hr, rm_emp, iap, client_for):
    """Independent review: a new date could count the session in another month, and a chain of
    corrections would keep the first filing time forever."""
    rejected = _session(rm_emp, iap)
    hr_api, rm_api = client_for(hr), client_for(rm_emp.user)
    _decide(hr_api, rejected, "REJECTED", "Attendance sheet unsigned")
    with at(2026, 11, 10, 10, 0):
        moved = _post_session(rm_api, iap, corrects=rejected.pk, held_on="2026-11-04")
    assert moved.status_code == 400 and "held_on" in moved.json()["fields"]
    with at(2026, 11, 10, 11, 0):
        made = _post_session(rm_api, iap, corrects=rejected.pk)
    assert made.status_code == 201
    correction = IapSession.objects.get(pk=made.json()["id"])
    _decide(hr_api, correction, "REJECTED", "Still unsigned")
    with at(2026, 11, 10, 11, 30):
        again = _post_session(rm_api, iap, corrects=correction.pk)
    assert again.status_code == 400 and "corrects" in again.json()["fields"]


def test_a_correction_must_belong_to_the_same_iap(hr, rm_emp, iap, client_for):
    rejected = _session(rm_emp, iap)
    _decide(client_for(hr), rejected, "REJECTED", "Wrong lead list")
    with at(2026, 11, 2, 10, 0):
        other = crm.create_iap(actor=rm_emp.user, company="Other Co")
    response = _post_session(client_for(rm_emp.user), other, corrects=rejected.pk)
    assert response.status_code == 400 and "corrects" in response.json()["fields"]


# --- R12 counting modes ---------------------------------------------------------------------


@pytest.fixture
def decided(hr, rm_emp, iap):
    """Three on-time sessions in November: one verified, one rejected, one undecided."""
    ok = _session(rm_emp, iap, held=date(2026, 11, 3), filed=(2026, 11, 4, 10, 0))
    bad = _session(rm_emp, iap, held=date(2026, 11, 5), filed=(2026, 11, 5, 18, 0))
    _session(rm_emp, iap, held=date(2026, 11, 9), filed=(2026, 11, 9, 19, 0))
    with at(2026, 11, 20, 10, 0):
        crm.decide_iap_session(actor=hr, session_id=ok.pk, decision="VERIFIED")
        crm.decide_iap_session(
            actor=hr, session_id=bad.pk, decision="REJECTED", reason="Lead list missing"
        )
    return {"verified": ok, "rejected": bad}


@pytest.mark.parametrize(
    "mode, expected", [("FILED", 3), ("EXCLUDE_REJECTED", 2), ("VERIFIED_ONLY", 1)]
)
def test_r12_counting_modes(mode, expected, decided, rm_emp):
    with override_settings(IAP_R12_COUNTING=mode):
        assert _r12(rm_emp).actual == expected


def test_the_interim_default_excludes_rejected_and_shows_the_shadow(decided, rm_emp):
    """P1 (owner instruction, 27 Oct 2026): interim EXCLUDE_REJECTED; VERIFIED_ONLY is
    reported next to it as a shadow comparison and never changes the actual."""
    value = _r12(rm_emp)
    assert value.actual == 2 and value.detail["counting_mode"] == "EXCLUDE_REJECTED"
    assert value.detail["shadow_verified_only"] == {
        "count": 1,
        "session_ids": [decided["verified"].pk],
    }
    assert decided["rejected"].pk not in value.detail["counted_session_ids"]


def test_a_correction_counts_once_with_the_original_filing_time(decided, rm_emp, iap):
    rejected = decided["rejected"]
    # filed 10 days after the session: late on its own, on time through the original's filing
    _session(rm_emp, iap, held=rejected.held_on, filed=(2026, 11, 15, 10, 0), corrects=rejected.pk)
    for mode, expected in (("FILED", 3), ("EXCLUDE_REJECTED", 3), ("VERIFIED_ONLY", 1)):
        with override_settings(IAP_R12_COUNTING=mode):
            value = _r12(rm_emp)
            assert value.actual == expected, mode
            assert rejected.pk not in value.detail["counted_session_ids"]


@override_settings(IAP_R12_COUNTING="FILED")  # isolates the cutoff rule from HR's decision
def test_a_correction_filed_after_the_cutoff_does_not_replace_the_original(decided, rm_emp, iap):
    rejected = decided["rejected"]
    _session(rm_emp, iap, held=rejected.held_on, filed=(2026, 12, 3, 10, 0), corrects=rejected.pk)
    value = _r12(rm_emp, now=(2026, 12, 5, 9, 0))  # November's cutoff is before the correction
    assert rejected.pk in value.detail["counted_session_ids"] and value.actual == 3


@override_settings(IAP_R12_COUNTING="SOMETHING_ELSE")
def test_an_unknown_mode_is_a_configuration_error(decided, rm_emp):
    with pytest.raises(ImproperlyConfigured):
        _r12(rm_emp)


# --- KYC gate -------------------------------------------------------------------------------


def _submit(rm_emp, client):
    return crm.submit_transaction(
        actor=rm_emp.user,
        client_id=client.pk,
        product_category="SIP",
        transaction_date=timezone.localdate(),
        amount=5000,
        frequency="MONTHLY",
        external_ref=f"KYC-{next(_REFS)}",
    )


def test_the_kyc_gate_blocks_submission_and_verification_by_default(
    client_obj, rm_emp, mis, client_for
):
    """P1 (27 Oct 2026) gated verification; K2 (owner approval, 28 Oct 2026) replaces "submission
    stays open": KYC_GATE_STAGES = ["TRANSACTION_SUBMIT", "TRANSACTION_VERIFY"], with no override.
    Business is refused until KYC is completed; business whose client's KYC went back to pending
    cannot be verified; a rejection is not a verification and stays possible."""
    assert Client.objects.get(pk=client_obj.pk).kyc_status != "COMPLETED"
    assert kyc_gate.gated_stages() == frozenset({"TRANSACTION_SUBMIT", "TRANSACTION_VERIFY"})
    with pytest.raises(kyc_gate.KycNotVerified):
        _submit(rm_emp, client_obj)
    complete_kyc(client_obj)
    txn = _submit(rm_emp, client_obj)
    assert txn.status == "SUBMITTED"
    Client.objects.filter(pk=client_obj.pk).update(kyc_status="PENDING", kyc_completed_on=None)
    api = client_for(mis)
    listed = next(
        r for r in api.get("/api/v1/crm/transactions/").json()["results"] if r["id"] == txn.pk
    )
    assert listed["verify_blocked_reason"] and listed["client_kyc_status"] != "COMPLETED"
    refused = api.post(
        f"/api/v1/crm/transactions/{txn.pk}/decide/",
        {"version": txn.version, "decision": "VERIFIED", "evidence_ref": "RTA"},
        format="json",
    )
    assert refused.status_code == 409 and refused.json()["code"] == "kyc_not_verified"
    assert crm.BusinessTransaction.objects.get(pk=txn.pk).status == "SUBMITTED"
    complete_kyc(client_obj)
    listed = next(
        r for r in api.get("/api/v1/crm/transactions/").json()["results"] if r["id"] == txn.pk
    )
    assert listed["verify_blocked_reason"] is None
    ok = api.post(
        f"/api/v1/crm/transactions/{txn.pk}/decide/",
        {"version": txn.version, "decision": "VERIFIED", "evidence_ref": "RTA"},
        format="json",
    )
    assert ok.status_code == 200 and ok.json()["status"] == "VERIFIED"


def test_a_portfolio_review_submission_is_not_gated_by_default(client_obj, rm_emp, client_for):
    rm = client_for(rm_emp.user)
    review = rm.post(
        f"/api/v1/clients/{client_obj.pk}/reviews/",
        {"review_date": str(timezone.localdate())},
        format="json",
    )
    sub = rm.post(
        f"/api/v1/clients/reviews/{review.json()['id']}/submit/",
        {"version": 1, "confirms_no_change": True},  # Release B: explicit no-change
        format="json",
    )
    assert sub.status_code == 200


@override_settings(KYC_GATE_STAGES=["TRANSACTION_SUBMIT"])
def test_a_gated_submission_waits_for_kyc(client_obj, rm_emp, client_for):
    response = client_for(rm_emp.user).post(
        "/api/v1/crm/transactions/",
        {
            "client": client_obj.pk,
            "product_category": "SIP",
            "transaction_date": str(timezone.localdate()),
            "amount": "5000",
            "frequency": "MONTHLY",
            "external_ref": "GATED-1",
        },
        format="json",
    )
    assert response.status_code == 409 and response.json()["code"] == "kyc_not_verified"
    Client.objects.filter(pk=client_obj.pk).update(kyc_status="COMPLETED")
    assert _submit(rm_emp, Client.objects.get(pk=client_obj.pk)).status == "SUBMITTED"


def test_a_gated_verification_waits_for_kyc(client_obj, rm_emp, mis):
    with override_settings(KYC_GATE_STAGES=["TRANSACTION_VERIFY"]):  # the verify gate alone
        txn = _submit(rm_emp, client_obj)
    with (
        override_settings(KYC_GATE_STAGES=["TRANSACTION_VERIFY"]),
        pytest.raises(kyc_gate.KycNotVerified),
    ):
        crm.decide_transaction(
            actor=mis, txn_id=txn.pk, version=txn.version, decision="VERIFIED", evidence_ref="RTA"
        )
    with override_settings(KYC_GATE_STAGES=["TRANSACTION_VERIFY"]):  # a rejection is not gated
        assert (
            crm.decide_transaction(
                actor=mis, txn_id=txn.pk, version=txn.version, decision="REJECTED", note="Duplicate"
            ).status
            == "REJECTED"
        )


@override_settings(KYC_GATE_STAGES=["PORTFOLIO_REVIEW_SUBMIT"])
def test_a_gated_review_submission_waits_for_kyc(client_obj, rm_emp, client_for):
    rm = client_for(rm_emp.user)
    review = rm.post(
        f"/api/v1/clients/{client_obj.pk}/reviews/",
        {"review_date": str(timezone.localdate())},
        format="json",
    )
    assert review.status_code == 201  # drafting is never gated
    sub = rm.post(
        f"/api/v1/clients/reviews/{review.json()['id']}/submit/", {"version": 1}, format="json"
    )
    assert sub.status_code == 409 and sub.json()["code"] == "kyc_not_verified"


@override_settings(KYC_GATE_STAGES=["CONVERSION"])
def test_an_unknown_gate_stage_is_a_configuration_error():
    with pytest.raises(ImproperlyConfigured):
        kyc_gate.gated_stages()


# --- migration crm 0004 ---------------------------------------------------------------------


def test_the_migration_reverse_refuses_while_decisions_exist(hr, rm_emp, iap):
    import importlib

    from django.apps import apps as django_apps

    refuse = importlib.import_module(
        "apps.crm.migrations.0004_iap_session_decisions"
    ).refuse_reverse_with_data
    refuse(django_apps, None)  # nothing recorded yet: the reverse may run
    session = _session(rm_emp, iap)
    crm.decide_iap_session(actor=hr, session_id=session.pk, decision="VERIFIED")
    with pytest.raises(RuntimeError, match="cannot be reversed"):
        refuse(django_apps, None)
