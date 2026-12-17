"""CRM activities, opportunities, IAP register and verified transactions (WS4/WS5, D-26)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.clients.models import Client
from apps.crm.models import BusinessTransaction, RmActivity
from apps.tasks.models import Task
from apps.verification.tests.support import complete_kyc

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()


def _activity(c, client, **body):
    return c.post(
        "/api/v1/crm/activities/",
        {"client": client.pk, "kind": "PHONE_CALL", **body},
        format="json",
    )


def test_rm_logs_activities_only_for_own_clients(client_for, rm_emp, rm2_emp, client_obj):
    assert _activity(client_for(rm_emp.user), client_obj).status_code == 201
    assert _activity(client_for(rm2_emp.user), client_obj).status_code == 404
    assert not Task.objects.exists()  # isolation: CRM creates no task


def test_meeting_needs_mode_purpose_outcome(client_for, rm_emp, client_obj):
    rm = client_for(rm_emp.user)
    r = _activity(rm, client_obj, kind="MEETING_EXISTING")
    assert r.status_code == 400 and {"purpose"} <= set(r.json()["fields"])
    ok = _activity(
        rm,
        client_obj,
        kind="MEETING_EXISTING",
        mode="IN_PERSON",
        purpose="Review",
        outcome="Agreed SIP top-up",
    )
    assert ok.status_code == 201 and ok.json()["is_meeting"] is True


def test_activity_backdating_bounds_and_append_only(client_for, rm_emp, client_obj):
    rm = client_for(rm_emp.user)
    old = (timezone.now() - timedelta(days=8)).isoformat()
    assert _activity(rm, client_obj, occurred_at=old).status_code == 400
    future = (timezone.now() + timedelta(hours=1)).isoformat()
    assert _activity(rm, client_obj, occurred_at=future).status_code == 400
    act = _activity(rm, client_obj).json()
    with pytest.raises(DatabaseError), transaction.atomic():
        RmActivity.objects.filter(pk=act["id"]).update(notes="edited")
    fix = _activity(rm, client_obj, corrects=act["id"], notes="corrected")
    assert fix.status_code == 201
    assert _activity(rm, client_obj, corrects=act["id"]).status_code == 400  # once only


def _txn(c, client, **body):
    # K2 (28 Oct 2026): business is submitted only for a client whose KYC is COMPLETED.
    if Client.objects.get(pk=client.pk).kyc_status != "COMPLETED":
        complete_kyc(client)
    data = {
        "client": client.pk,
        "product_category": "LUMPSUM_MF",
        "transaction_date": TODAY.isoformat(),
        "amount": "500000",
        "external_ref": "FOLIO-1",
    }
    data.update(body)
    return c.post("/api/v1/crm/transactions/", data, format="json")


def test_transaction_verification_workflow(client_for, rm_emp, client_obj, mis, admin_client):
    rm = client_for(rm_emp.user)
    txn = _txn(rm, client_obj)
    assert txn.status_code == 201 and txn.json()["status"] == "SUBMITTED"
    assert txn.json()["counts_for_kpi"] is False
    assert _txn(rm, client_obj).status_code == 409  # same folio + category
    tid = txn.json()["id"]
    assert (
        rm.post(
            f"/api/v1/crm/transactions/{tid}/decide/",
            {"version": 1, "decision": "VERIFIED", "evidence_ref": "RTA"},
            format="json",
        ).status_code
        == 403
    )
    complete_kyc(client_obj)  # P1 (27 Oct 2026): KYC gate at verification
    no_evidence = client_for(mis).post(
        f"/api/v1/crm/transactions/{tid}/decide/",
        {"version": 1, "decision": "VERIFIED"},
        format="json",
    )
    assert no_evidence.status_code == 400
    ok = client_for(mis).post(
        f"/api/v1/crm/transactions/{tid}/decide/",
        {"version": 1, "decision": "VERIFIED", "evidence_ref": "RTA report 18-Oct"},
        format="json",
    )
    assert ok.status_code == 200 and ok.json()["counts_for_kpi"] is True
    with pytest.raises(DatabaseError), transaction.atomic():
        BusinessTransaction.objects.filter(pk=tid).update(amount=Decimal("1"))
    com = client_for(mis).post(
        f"/api/v1/crm/transactions/{tid}/commission/",
        {"version": 2, "credited": "2500.00"},
        format="json",
    )
    assert com.status_code == 200 and com.json()["commission_credited"] == "2500.00"
    rev = client_for(mis).post(
        f"/api/v1/crm/transactions/{tid}/reversal/",
        {"version": 3, "reason": "Cheque bounced"},
        format="json",
    )
    assert rev.status_code == 200 and rev.json()["status"] == "REVERSED"


def test_insurance_is_annualised_and_sip_must_be_monthly(client_for, rm_emp, client_obj):
    rm = client_for(rm_emp.user)
    sip = _txn(rm, client_obj, product_category="SIP", amount="5000", external_ref="SIP-1")
    assert sip.status_code == 400
    sip = _txn(
        rm,
        client_obj,
        product_category="SIP",
        amount="5000",
        frequency="MONTHLY",
        external_ref="SIP-1",
    )
    assert sip.status_code == 201 and sip.json()["annualized_amount"] == "60000.00"
    ins = _txn(
        rm,
        client_obj,
        product_category="HEALTH_INS",
        amount="10000",
        frequency="QUARTERLY",
        external_ref="POL-1",
    )
    assert ins.json()["annualized_amount"] == "40000.00"


def test_verifier_cannot_verify_own_submission(make_user, client_for, client_obj, rm_emp):
    from apps.accounts import roles
    from apps.crm import services
    from apps.crm.models import BusinessTransaction

    rm = client_for(rm_emp.user)
    tid = _txn(rm, client_obj).json()["id"]
    from django.contrib.auth.models import Group

    # Defence in depth: even a (forbidden, exclusive-pair) RM + MIS account cannot verify the
    # transaction it submitted / is credited with.
    rm_emp.user.groups.add(Group.objects.get(name=roles.MIS_EXECUTIVE))
    hybrid = type(rm_emp.user).objects.get(pk=rm_emp.user.pk)
    with pytest.raises(services.CrmNotAllowed):
        services.decide_transaction(
            actor=hybrid, txn_id=tid, version=1, decision="VERIFIED", evidence_ref="x"
        )
    assert BusinessTransaction.objects.get(pk=tid).status == "SUBMITTED"


def test_opportunity_and_iap_flow(client_for, rm_emp, client_obj):
    rm = client_for(rm_emp.user)
    opp = rm.post(
        "/api/v1/crm/opportunities/",
        {"client": client_obj.pk, "product_category": "PMS", "potential_value": "2500000"},
        format="json",
    )
    assert opp.status_code == 201
    lost = rm.post(
        f"/api/v1/crm/opportunities/{opp.json()['id']}/close/",
        {"version": 1, "stage": "LOST"},
        format="json",
    )
    assert lost.status_code == 400  # reason required
    won = rm.post(
        f"/api/v1/crm/opportunities/{opp.json()['id']}/close/",
        {"version": 1, "stage": "WON"},
        format="json",
    )
    assert won.status_code == 200 and won.json()["stage"] == "WON"
    iap = rm.post(
        "/api/v1/crm/iaps/", {"company": "Acme Hospital", "iap_type": "HOSPITAL"}, format="json"
    )
    assert iap.status_code == 201
    session = rm.post(
        f"/api/v1/crm/iaps/{iap.json()['id']}/sessions/",
        {
            "held_on": TODAY.isoformat(),
            "attendee_count": 4,
            "attendance_evidence_ref": "SHEET-1",
            "lead_list_evidence_ref": "LIST-1",
        },
        format="json",
    )
    assert session.status_code == 201 and session.json()["counts_for_kpi"] is False  # < 5
    five = rm.post(
        f"/api/v1/crm/iaps/{iap.json()['id']}/sessions/",
        {
            "held_on": TODAY.isoformat(),
            "attendee_count": 5,
            "attendance_evidence_ref": "SHEET-2",
            "lead_list_evidence_ref": "LIST-2",
        },
        format="json",
    )
    assert five.json()["counts_for_kpi"] is True


def test_dashboards_scope(client_for, rm_emp, boss, dm, client_obj):
    me = client_for(rm_emp.user).get(
        f"/api/v1/crm/dashboard/me/?year={TODAY.year}&month={TODAY.month}"
    )
    assert me.status_code == 200
    codes = [m["code"] for m in me.json()["metrics"]]
    assert codes == [f"RM_R{n:02d}" for n in range(1, 17)]
    assert (
        client_for(rm_emp.user)
        .get(f"/api/v1/crm/dashboard/rms/?year={TODAY.year}&month={TODAY.month}")
        .status_code
        == 403
    )
    overview = client_for(boss).get(
        f"/api/v1/crm/dashboard/rms/?year={TODAY.year}&month={TODAY.month}"
    )
    assert overview.status_code == 200 and len(overview.json()) == 1
    assert client_for(dm).get("/api/v1/crm/transactions/").status_code == 403
