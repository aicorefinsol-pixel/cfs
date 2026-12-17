"""Quotation Working: a real, mandatory file attachment replaces the free-text evidence
reference."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection

from apps.sourcing.models import InsuranceQuotation, QuotationAttachment, SourcedProspectEvent

from .conftest import SUBMIT, quote_pdf
from .test_workflow import (  # noqa: F401  (people is a fixture)
    _insurance_started,
    earlier,
    people,
    ws,
)

pytestmark = pytest.mark.django_db
Q = "/api/v1/lead-management/{pid}/quotations/"


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)


def _ready(client_for, member, people, ins_type):
    pid, api, mgr_api, _ = _insurance_started(client_for, member, people, ins_type)
    api.post(
        f"{SUBMIT}{pid}/contacts/",
        {"contacted_at": earlier(), "outcome": "INTERESTED", "notes": "Wants term cover"},
        format="json",
    )
    return pid, api


def _post(api, pid, **extra):
    body = {"version": ws(api, pid)["version"], "insurer": "HDFC Life", "premium": "42000", **extra}
    return api.post(Q.format(pid=pid), body, format="multipart")


def test_quotation_without_a_file_is_refused_and_writes_nothing(
    client_for, member, people, ins_type
):
    pid, api = _ready(client_for, member, people, ins_type)
    r = _post(api, pid)
    assert r.status_code == 400, r.content
    assert "file" in r.json().get("fields", {}), r.json()
    assert InsuranceQuotation.objects.count() == 0 and QuotationAttachment.objects.count() == 0
    # JSON with only the old evidence reference is not a way around it
    r = api.post(
        Q.format(pid=pid),
        {
            "version": ws(api, pid)["version"],
            "insurer": "HDFC",
            "premium": "1000",
            "evidence_ref": "see email",
        },
        format="json",
    )
    assert r.status_code == 400, r.content
    assert InsuranceQuotation.objects.count() == 0


@pytest.mark.parametrize(
    "name,payload",
    [
        ("quote.exe", b"MZ\x90\x00"),
        ("quote.pdf", b"this is not a pdf"),
        ("empty.pdf", b""),
    ],
)
def test_bad_files_are_refused(client_for, member, people, ins_type, name, payload):
    pid, api = _ready(client_for, member, people, ins_type)
    r = _post(api, pid, file=SimpleUploadedFile(name, payload))
    assert r.status_code == 400, r.content
    assert InsuranceQuotation.objects.count() == 0


def test_oversize_file_is_refused(client_for, member, people, ins_type):
    pid, api = _ready(client_for, member, people, ins_type)
    big = SimpleUploadedFile("big.pdf", b"%PDF-1.4\n" + b"0" * (10 * 1024 * 1024 + 1))
    r = _post(api, pid, file=big)
    assert r.status_code == 400, r.content
    assert InsuranceQuotation.objects.count() == 0


def test_valid_file_is_stored_with_metadata_history_and_authorised_download(
    client_for, member, people, ins_type
):
    pid, api = _ready(client_for, member, people, ins_type)
    r = _post(api, pid, file=quote_pdf("HDFC term quote.pdf"))
    assert r.status_code == 200, r.content
    q = r.json()["lead"]["quotations"][0]
    assert (
        q["attachment"]["filename"] == "HDFC term quote.pdf" and q["attachment"]["size_bytes"] > 0
    )
    att = QuotationAttachment.objects.get()
    assert att.quotation_id == q["id"] and len(att.sha256) == 64 and att.uploaded_by_id
    # history: the quotation event and the audit record carry the file
    assert SourcedProspectEvent.objects.filter(prospect_id=pid, kind="QUOTATION").exists()
    # the processor downloads the same bytes, as an attachment
    d = api.get(f"/api/v1/lead-management/{pid}/quotations/{q['id']}/attachment/")
    assert d.status_code == 200 and b"".join(d.streaming_content).startswith(b"%PDF-")
    assert "attachment" in d["Content-Disposition"]
    # the lead's creator can see the lead, so may download; an unrelated employee may not
    assert (
        client_for(people["source"])
        .get(f"/api/v1/lead-management/{pid}/quotations/{q['id']}/attachment/")
        .status_code
        == 200
    )
    stranger = member("OPS", name="Stranger Ops")
    assert (
        client_for(stranger)
        .get(f"/api/v1/lead-management/{pid}/quotations/{q['id']}/attachment/")
        .status_code
        == 404
    )
    from rest_framework.test import APIClient

    assert APIClient().get(
        f"/api/v1/lead-management/{pid}/quotations/{q['id']}/attachment/"
    ).status_code in (401, 403)


def test_a_revision_needs_its_own_file_and_reason(client_for, member, people, ins_type):
    pid, api = _ready(client_for, member, people, ins_type)
    q1 = _post(api, pid, file=quote_pdf()).json()["lead"]["quotations"][0]
    api.post(
        f"/api/v1/lead-management/{pid}/quotation-decision/",
        {
            "version": ws(api, pid)["version"],
            "quotation": q1["id"],
            "decision": "REVISE",
            "note": "Wants lower premium",
        },
        format="json",
    )
    r = _post(api, pid, revision_reason="Lower premium")
    assert r.status_code == 400 and "file" in r.json().get("fields", {}), r.content
    r = _post(api, pid, revision_reason="Lower premium", file=quote_pdf("v2.pdf"))
    assert r.status_code == 200, r.content
    quotes = r.json()["lead"]["quotations"]
    assert [x["attachment"]["filename"] for x in quotes] == ["quotation.pdf", "v2.pdf"]
    assert QuotationAttachment.objects.count() == 2


def test_legacy_quotation_without_a_file_still_renders_and_decides(
    client_for, member, people, ins_type
):
    pid, api = _ready(client_for, member, people, ins_type)
    q = _post(api, pid, file=quote_pdf()).json()["lead"]["quotations"][0]
    # simulate a quotation made before this change: no attachment row, only the old text reference
    with connection.cursor() as c:
        c.execute("SET CONSTRAINTS ALL IMMEDIATE")
        c.execute(
            "ALTER TABLE sourcing_quotation_attachment DISABLE "
            "TRIGGER sourcing_quotation_attachment_guard"
        )
        c.execute("DELETE FROM sourcing_quotation_attachment")
        c.execute(
            "ALTER TABLE sourcing_quotation_attachment ENABLE "
            "TRIGGER sourcing_quotation_attachment_guard"
        )
    InsuranceQuotation.objects.filter(pk=q["id"]).update(evidence_ref="legacy-ref-77")
    lead = ws(api, pid)["lead"]
    assert (
        lead["quotations"][0]["attachment"] is None
        and lead["quotations"][0]["evidence_ref"] == "legacy-ref-77"
    )
    assert (
        api.get(f"/api/v1/lead-management/{pid}/quotations/{q['id']}/attachment/").status_code
        == 404
    )
    r = api.post(
        f"/api/v1/lead-management/{pid}/quotation-decision/",
        {"version": ws(api, pid)["version"], "quotation": q["id"], "decision": "ACCEPTED"},
        format="json",
    )
    assert r.status_code == 200, r.content


def test_attachment_rows_are_insert_only(client_for, member, people, ins_type):
    pid, api = _ready(client_for, member, people, ins_type)
    _post(api, pid, file=quote_pdf())
    from django.db import transaction
    from django.db.utils import DatabaseError

    att = QuotationAttachment.objects.get()
    with pytest.raises(DatabaseError), transaction.atomic():
        QuotationAttachment.objects.filter(pk=att.pk).update(original_filename="tampered.pdf")
    with pytest.raises(DatabaseError), transaction.atomic():
        QuotationAttachment.objects.filter(pk=att.pk).delete()
