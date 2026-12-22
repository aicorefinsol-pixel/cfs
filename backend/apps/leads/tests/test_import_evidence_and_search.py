"""18 Oct lead changes: bulk import (preview / all-or-nothing commit), denial evidence on
closure requests (D-12/D-16), search alias + converted filter, campaign / received_at, masked
lead history, call back-dating bounds."""

import io
import json
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.leads.models import Lead, LeadEvent, LeadOriginalSource

pytestmark = pytest.mark.django_db
CSV_HEADER = "Name,Organization Name,Mobile,Email,City,Source,Campaign,Received\n"


def _upload(text, name="leads.csv"):
    return SimpleUploadedFile(name, text.encode("utf-8"), content_type="text/csv")


def test_import_preview_writes_nothing_and_commit_creates_valid_rows(client_for, dm, make_lead):
    make_lead(phone="9000000099")
    body = (
        CSV_HEADER
        + "Asha,Org Ltd,9000000001,asha@example.com,Jaipur,Meta Ads,Diwali,2026-10-10\n"
        + "Bina,Org Ltd,9000000001,,Jaipur,META_ADS,,\n"  # duplicate in file
        + "Chetan,Org Ltd,9000000099,,Jaipur,Google Ads,,\n"  # duplicate of existing lead
        + ",Org Ltd,9000000003,,Jaipur,META_ADS,,\n"  # missing name
        + "Dev,Org Ltd,abc,,Jaipur,META_ADS,,\n"  # bad phone
        + "Esha,Org Ltd,9000000004,,Jaipur,Billboard,,\n"  # bad source
        + '=HYPERLINK("x"),Org Ltd,9000000005,,Jaipur,WEBSITE,,\n'
    )
    c = client_for(dm)
    before = Lead.objects.count()
    preview = c.post("/api/v1/leads/import/preview/", {"file": _upload(body)}, format="multipart")
    assert preview.status_code == 200, preview.content
    statuses = [r["status"] for r in preview.json()["rows"]]
    assert statuses == [
        "OK",
        "DUPLICATE_IN_FILE",
        "DUPLICATE_EXISTING",
        "ERROR",
        "ERROR",
        "ERROR",
        "OK",
    ]
    assert Lead.objects.count() == before
    commit = c.post("/api/v1/leads/import/commit/", {"file": _upload(body)}, format="multipart")
    assert commit.status_code == 201
    assert len(commit.json()["created"]) == 2
    asha = Lead.objects.get(name="Asha")
    assert asha.original_source.campaign == "Diwali" and asha.received_at is not None
    audit = AuditLog.objects.get(action="lead.import_committed")
    assert audit.new_value["created"] == 2
    assert "Asha" not in json.dumps(audit.new_value)


def test_import_is_dme_only_and_limits_file_types(client_for, rm_emp, dm):
    assert (
        client_for(rm_emp.user)
        .post("/api/v1/leads/import/preview/", {"file": _upload(CSV_HEADER)}, format="multipart")
        .status_code
        == 403
    )
    bad = client_for(dm).post(
        "/api/v1/leads/import/preview/",
        {"file": _upload("x", name="leads.txt")},
        format="multipart",
    )
    assert bad.status_code == 400
    missing = client_for(dm).post(
        "/api/v1/leads/import/preview/", {"file": _upload("Name,City\nA,B\n")}, format="multipart"
    )
    assert missing.status_code == 400 and "phone" in json.dumps(missing.json())


def test_xlsx_import(client_for, dm):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Name", "Phone", "Source", "Organization Name"])
    ws.append(["Farah", "9000000011", "Walk-in", "Farah Traders"])
    buf = io.BytesIO()
    wb.save(buf)
    upload = SimpleUploadedFile("leads.xlsx", buf.getvalue())
    r = client_for(dm).post("/api/v1/leads/import/commit/", {"file": upload}, format="multipart")
    assert r.status_code == 201 and len(r.json()["created"]) == 1
    assert LeadOriginalSource.objects.get(lead__name="Farah").source_code == "WALK_IN"


def test_closure_request_requires_denial_evidence(client_for, rm_emp, make_lead, dm):
    lead = make_lead()
    c = client_for(dm)
    version = c.get(f"/api/v1/leads/{lead['id']}/").json()["version"]
    c.post(
        f"/api/v1/leads/{lead['id']}/assign/", {"rm": rm_emp.pk, "version": version}, format="json"
    )
    rm = client_for(rm_emp.user)
    url = f"/api/v1/my-leads/{lead['id']}/closure-request/"
    r = rm.post(url, {"reason": "Not interested"}, format="json")
    assert r.status_code == 400 and "evidence_kind" in r.json()["fields"]
    r = rm.post(
        url,
        {"reason": "Not interested", "evidence_kind": "CALL_RECORDING", "evidence_ref": " "},
        format="json",
    )
    assert r.status_code == 400 and "evidence_ref" in r.json()["fields"]
    ok = rm.post(
        url,
        {
            "reason": "Not interested",
            "evidence_kind": "CALL_RECORDING",
            "evidence_ref": "REC-2026-10-18-01",
        },
        format="json",
    )
    assert ok.status_code == 201
    queue = c.get("/api/v1/leads/closure-requests/").json()
    rows = queue.get("results", queue)
    assert rows[0]["evidence_kind"] == "CALL_RECORDING"
    v = c.get(f"/api/v1/leads/{lead['id']}/").json()["version"]
    c.post(
        f"/api/v1/leads/{lead['id']}/closure/decide/",
        {"decision": "APPROVE", "version": v, "note": "Recording heard"},
        format="json",
    )
    assert Lead.objects.get(pk=lead["id"]).do_not_contact is True


def test_search_param_alias_and_campaign(client_for, dm, make_lead):
    make_lead(name="Kavya Sharma", phone="9000000021", campaign="Navratri")
    make_lead(name="Other Person", phone="9000000022")
    c = client_for(dm)
    for key in ("q", "search"):
        rows = c.get(f"/api/v1/leads/?{key}=Kavya").json()["results"]
        assert [r["name"] for r in rows] == ["Kavya Sharma"]
    detail = c.get(f"/api/v1/leads/{rows[0]['id']}/").json()
    assert detail["source"]["campaign"] == "Navratri"


def test_lead_history_masks_phone_and_email(dm, make_lead):
    lead = make_lead(phone="9876501234", email="private@example.com")
    text = json.dumps(list(LeadEvent.objects.filter(lead_id=lead["id"]).values("changes")))
    text += json.dumps(
        list(AuditLog.objects.filter(entity_type="lead").values("new_value")), default=str
    )
    assert "9876501234" not in text and "private@example.com" not in text


def test_call_backdating_is_bounded(client_for, rm_emp, make_lead, dm):
    lead = make_lead()
    c = client_for(dm)
    version = c.get(f"/api/v1/leads/{lead['id']}/").json()["version"]
    c.post(
        f"/api/v1/leads/{lead['id']}/assign/", {"rm": rm_emp.pk, "version": version}, format="json"
    )
    rm = client_for(rm_emp.user)
    old = (timezone.now() - timedelta(hours=30)).isoformat()
    r = rm.post(
        f"/api/v1/my-leads/{lead['id']}/calls/",
        {"outcome": "NO_ANSWER", "called_at": old},
        format="json",
    )
    assert r.status_code == 400
