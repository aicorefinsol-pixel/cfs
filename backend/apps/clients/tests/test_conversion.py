"""Lead -> client conversion (Stage B 1.1/1.2; D-18, D-19, D-20) and client access."""

import json

import pytest
from django.db import DatabaseError, transaction

from apps.audit.models import AuditLog
from apps.clients import conversion
from apps.clients.models import Client, ClientChoice, ClientConversion, ClientEvent, ClientIdCounter
from apps.leads.models import ClosureStatus, Lead, LeadClosureRequest, LeadEvent

pytestmark = pytest.mark.django_db


def test_seeded_choices_are_the_workbook_values():
    types = list(ClientChoice.objects.filter(kind="CLIENT_TYPE").values_list("label", flat=True))
    potential = list(ClientChoice.objects.filter(kind="POTENTIAL").values_list("label", flat=True))
    assert types == ["Retail", "Mass Affluent", "HNI", "HUF", "Corporate", "NRI", "Minor"]
    assert potential == ["High", "Medium", "Low"]


def test_assigned_rm_converts_with_sequential_client_ids(assigned_lead, convert, rm_emp):
    first = convert(assigned_lead(), pan="abcde 1234f", client_type="HNI", potential="HIGH")
    assert first.status_code == 201, first.content
    body = first.json()
    assert body["client_code"] == "CFS-00001" and body["assigned_rm"] == rm_emp.pk
    second = convert(assigned_lead(phone="9876500001"), mobile="9876500001")
    assert second.json()["client_code"] == "CFS-00002"
    client = Client.objects.get(client_code="CFS-00001")
    assert client.pan == "ABCDE1234F" and client.client_type.code == "HNI"
    lead = Lead.objects.get(pk=client.source_lead_id)
    assert lead.stage == "CONVERTED"
    conv = ClientConversion.objects.get(client=client)
    assert conv.submitted_details["pan"] == "XXXXXX234F"
    assert conv.submitted_details["mobile"] == "XXXXXX3210"


def test_converted_lead_leaves_rm_list_and_marketing_default_list(
    assigned_lead, convert, client_for, rm_emp, dm
):
    lead_id = assigned_lead()
    assert convert(lead_id).status_code == 201
    assert client_for(rm_emp.user).get(f"/api/v1/my-leads/{lead_id}/").status_code == 404
    rows = client_for(dm).get("/api/v1/leads/").json()["results"]
    assert lead_id not in [r["id"] for r in rows]
    shown = client_for(dm).get("/api/v1/leads/?include_converted=1").json()["results"]
    assert lead_id in [r["id"] for r in shown]


def test_only_the_current_rm_can_convert(assigned_lead, convert, rm2_emp, dm):
    lead_id = assigned_lead()
    assert convert(lead_id, user=rm2_emp.user).status_code == 404
    assert convert(lead_id, user=dm).status_code == 403
    assert not Client.objects.exists()


def test_stale_version_is_refused_and_counter_unchanged(assigned_lead, client_for, rm_emp):
    lead_id = assigned_lead()
    r = client_for(rm_emp.user).post(
        f"/api/v1/my-leads/{lead_id}/convert/",
        {"version": 99, "name": "A", "mobile": "9876543210"},
        format="json",
    )
    assert r.status_code == 409 and r.json()["code"] == "lead_changed"
    assert ClientIdCounter.objects.get(pk=1).last_number == 0


def test_required_fields_and_pan_format(assigned_lead, convert):
    lead_id = assigned_lead()
    r = convert(lead_id, name="")
    assert r.status_code == 400 and "name" in r.json()["fields"]
    r = convert(lead_id, pan="ABC123")
    assert r.status_code == 400 and "pan" in r.json()["fields"]
    assert ClientIdCounter.objects.get(pk=1).last_number == 0


def test_duplicate_mobile_blocks_with_generic_message_until_admin_override(
    assigned_lead, convert, admin_client
):
    assert convert(assigned_lead()).status_code == 201
    second = assigned_lead(phone="9000000001")
    r = convert(second)  # submits the first client's number
    assert r.status_code == 409 and r.json()["code"] == "duplicate_client_mobile"
    assert "CFS-" not in json.dumps(r.json())  # never names the other client
    ov = admin_client.post(
        f"/api/v1/leads/{second}/duplicate-mobile-override/",
        {"mobile": "+91 98765 43210", "reason": "Shared family number"},
        format="json",
    )
    assert ov.status_code == 201, ov.content
    assert ov.json()["masked_mobile"] == "XXXXXX3210"
    ok = convert(second)
    assert ok.status_code == 201
    assert Client.objects.get(client_code=ok.json()["client_code"]).mobile_override is True
    third = assigned_lead(phone="9000000002")
    assert convert(third).status_code == 409  # the override was single-use and lead-specific


def test_saved_lead_mobile_is_checked_too(assigned_lead, convert):
    assert convert(assigned_lead()).status_code == 201  # client owns 9876543210
    # a second lead saved with the SAME number (allowed for leads with the DME override)
    other = assigned_lead(override_reason="Same family, second enquiry")
    r = convert(other, mobile="9111111111")  # a different submitted number
    assert r.status_code == 409 and r.json()["code"] == "duplicate_client_mobile"


def test_duplicate_pan_is_never_overridable(assigned_lead, convert):
    assert convert(assigned_lead(), pan="ABCDE1234F").status_code == 201
    r = convert(assigned_lead(phone="9222222222"), mobile="9222222222", pan="abcde1234f")
    assert r.status_code == 409 and r.json()["code"] == "duplicate_client_pan"


def test_pending_closure_is_cancelled_not_rejected(assigned_lead, convert, client_for, rm_emp, dm):
    lead_id = assigned_lead()
    asked = client_for(rm_emp.user).post(
        f"/api/v1/my-leads/{lead_id}/closure-request/",
        {"reason": "Client said not now", "evidence_kind": "MESSAGE", "evidence_ref": "WA-1"},
        format="json",
    )
    assert asked.status_code == 201, asked.content
    assert convert(lead_id).status_code == 201
    req = LeadClosureRequest.objects.get(lead_id=lead_id)
    assert req.status == ClosureStatus.CANCELLED and req.decided_by == rm_emp.user
    assert "CFS-00001" in req.decision_note
    queue = client_for(dm).get("/api/v1/leads/closure-requests/").json()
    assert lead_id not in [
        r["lead"]["id"] if isinstance(r.get("lead"), dict) else r.get("lead_id", r.get("id"))
        for r in queue.get("results", queue)
    ]


def test_history_rows_are_masked_and_append_only(assigned_lead, convert):
    convert(assigned_lead(), pan="ABCDE1234F", email="asha@example.com")
    client = Client.objects.get()
    text = json.dumps(list(AuditLog.objects.values("old_value", "new_value")), default=str)
    text += json.dumps(list(ClientEvent.objects.values("changes")), default=str)
    text += json.dumps(list(LeadEvent.objects.values("changes")), default=str)
    assert "ABCDE1234F" not in text and "9876543210" not in text
    event = ClientEvent.objects.filter(client=client).first()
    with pytest.raises(DatabaseError), transaction.atomic():
        ClientEvent.objects.filter(pk=event.pk).update(reason="changed")
    with pytest.raises(DatabaseError), transaction.atomic():
        Client.objects.filter(pk=client.pk).delete()
    with pytest.raises(DatabaseError), transaction.atomic():
        Client.objects.filter(pk=client.pk).update(client_code="CFS-99999")


def test_audit_scrubber_masks_a_raw_pan():
    from apps.audit.scrub import scrub

    assert scrub({"pan": "ABCDE1234F", "nested": {"pan_number": "ABCDE1234F"}}) == {
        "pan": "XXXXXX234F",
        "nested": {"pan_number": "XXXXXX234F"},
    }
    assert scrub({"pan": "XXXXXX234F"}) == {"pan": "XXXXXX234F"}


def test_counter_rolls_back_with_a_failed_conversion(assigned_lead, rm_emp, monkeypatch):
    lead_id = assigned_lead()
    lead = Lead.objects.get(pk=lead_id)

    def boom(**kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(conversion.lead_services, "mark_converted", boom)
    with pytest.raises(RuntimeError):
        conversion.convert(
            actor=rm_emp.user,
            lead_id=lead_id,
            version=lead.version,
            data={"name": "A", "mobile": "9876543210"},
        )
    assert ClientIdCounter.objects.get(pk=1).last_number == 0
    assert not Client.objects.exists()


# --- access -----------------------------------------------------------------------------------


def test_client_scope_rm_own_admin_all_masked_for_mis(
    assigned_lead, convert, client_for, rm_emp, rm2_emp, admin_client, mis, dm
):
    convert(assigned_lead(), pan="ABCDE1234F")
    client = Client.objects.get()
    own = client_for(rm_emp.user).get(f"/api/v1/clients/{client.pk}/")
    assert own.status_code == 200 and own.json()["pan"] == "ABCDE1234F"
    assert client_for(rm2_emp.user).get(f"/api/v1/clients/{client.pk}/").status_code == 404
    assert admin_client.get(f"/api/v1/clients/{client.pk}/").json()["pan"] == "ABCDE1234F"
    masked = client_for(mis).get(f"/api/v1/clients/{client.pk}/").json()
    assert masked["pan"] == "XXXXXX234F" and masked["mobile"] == "XXXXXX3210"
    assert client_for(dm).get("/api/v1/clients/").status_code == 403
    listing = client_for(rm2_emp.user).get("/api/v1/clients/").json()
    assert listing["count"] == 0


def test_rm_edits_details_but_not_mobile_or_pan(
    assigned_lead, convert, client_for, rm_emp, admin_client
):
    convert(assigned_lead())
    client = Client.objects.get()
    rm = client_for(rm_emp.user)
    ok = rm.patch(
        f"/api/v1/clients/{client.pk}/",
        {"version": 1, "city": "Ajmer", "client_type": "NRI"},
        format="json",
    )
    assert ok.status_code == 200 and ok.json()["city"] == "Ajmer"
    refused = rm.patch(
        f"/api/v1/clients/{client.pk}/", {"version": 2, "pan": "ABCDE1234F"}, format="json"
    )
    assert refused.status_code == 403
    admin = admin_client.patch(
        f"/api/v1/clients/{client.pk}/",
        {"version": 2, "pan": "ABCDE1234F", "reason": "KYC copy"},
        format="json",
    )
    assert admin.status_code == 200


def test_reassign_moves_access_and_keeps_history(
    assigned_lead, convert, client_for, rm_emp, rm2_emp, admin_client
):
    convert(assigned_lead())
    client = Client.objects.get()
    r = admin_client.post(
        f"/api/v1/clients/{client.pk}/reassign/",
        {"rm": rm2_emp.pk, "reason": "Territory change", "version": client.version},  # N3
        format="json",
    )
    assert r.status_code == 200
    assert client_for(rm_emp.user).get(f"/api/v1/clients/{client.pk}/").status_code == 404
    assert client_for(rm2_emp.user).get(f"/api/v1/clients/{client.pk}/").status_code == 200
    assert client.assignments.count() == 2
    history = client_for(rm2_emp.user).get(f"/api/v1/clients/{client.pk}/history/").json()
    assert [h["action"] for h in history] == ["client.converted", "client.reassigned"]
    assert CANARY_NOT_IN(history)


def CANARY_NOT_IN(payload):
    from apps.leads.tests.conftest import CANARY

    return CANARY not in json.dumps(payload)


def test_deactivate_keeps_rm_read_only(assigned_lead, convert, client_for, rm_emp, admin_client):
    convert(assigned_lead())
    client = Client.objects.get()
    assert (
        admin_client.post(
            f"/api/v1/clients/{client.pk}/deactivate/",
            {"reason": "Moved abroad", "version": client.version},  # N3: version required
            format="json",
        ).status_code
        == 200
    )
    rm = client_for(rm_emp.user)
    assert rm.get(f"/api/v1/clients/{client.pk}/").status_code == 200
    r = rm.patch(f"/api/v1/clients/{client.pk}/", {"version": 2, "city": "X"}, format="json")
    assert r.status_code in (403, 409)


def test_kyc_recorded_by_mis_only(assigned_lead, convert, client_for, rm_emp, mis):
    convert(assigned_lead())
    client = Client.objects.get()
    assert (
        client_for(rm_emp.user)
        .post(
            f"/api/v1/clients/{client.pk}/kyc/",
            {"status": "COMPLETED", "completed_on": "2026-10-01"},
            format="json",
        )
        .status_code
        == 403
    )
    r = client_for(mis).post(
        f"/api/v1/clients/{client.pk}/kyc/",
        {"status": "COMPLETED", "completed_on": "2026-10-01", "version": client.version},  # N3
        format="json",
    )
    assert r.status_code == 200 and r.json()["kyc_status"] == "COMPLETED"
