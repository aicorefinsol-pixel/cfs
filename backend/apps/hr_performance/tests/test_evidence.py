import os

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.core.errors import ConflictError, FieldValidationError
from apps.hr_performance import services
from apps.hr_performance.errors import HrPerfNotFound
from apps.hr_performance.models import Evidence
from apps.tasks.models import TaskAttachment

pytestmark = pytest.mark.django_db
BASE = "/api/v1/hr-performance"


def _draft(hr, period):
    return services.open_draft(hr, period[0], period[1])


def test_valid_file_stored_privately_with_generated_name(hr, period, upload, private_media):
    draft = _draft(hr, period)
    ev = services.add_evidence(hr, draft.pk, upload("../../etc/passwd.pdf"))
    assert ev.original_filename.endswith(".pdf")
    assert ".." not in ev.file.name and "passwd" not in ev.file.name
    assert ev.file.name.startswith("hr-performance-evidence/")
    assert os.path.exists(os.path.join(settings.MEDIA_ROOT, ev.file.name))
    assert len(ev.sha256) == 64 and ev.size_bytes > 0
    assert TaskAttachment.objects.count() == 0  # never in the task attachment table
    from django.urls import Resolver404, resolve

    with pytest.raises(Resolver404):  # nothing routes the stored file: no public media URL
        resolve("/" + ev.file.name)
    with pytest.raises(Resolver404):
        resolve(settings.MEDIA_URL + ev.file.name)


@pytest.mark.parametrize(
    "name,content",
    [
        ("evil.exe", b"MZ\x90\x00"),
        ("fake.pdf", b"not really a pdf at all"),
        ("page.html", b"<html></html>"),
        ("empty.pdf", b""),
    ],
)
def test_bad_files_refused(hr, period, private_media, name, content):
    draft = _draft(hr, period)
    with pytest.raises(FieldValidationError):
        services.add_evidence(hr, draft.pk, SimpleUploadedFile(name, content))
    assert Evidence.objects.count() == 0


def test_oversize_refused(hr, period, private_media):
    draft = _draft(hr, period)
    big = b"%PDF-1.7\n" + b"0" * (10 * 1024 * 1024 + 1)
    with pytest.raises(FieldValidationError):
        services.add_evidence(hr, draft.pk, SimpleUploadedFile("big.pdf", big))


def test_download_authorization(client_for, submitted, hr, hr_two, verifier, boss, make_user):
    from apps.accounts import roles

    ev = submitted.evidence.first()
    url = f"{BASE}/evidence/{ev.pk}/download/"
    for user in (hr, verifier, boss):
        r = client_for(user).get(url)
        assert r.status_code == 200, user.email
        assert "attachment" in r["Content-Disposition"]
        assert r["X-Content-Type-Options"] == "nosniff"
        assert b"".join(r.streaming_content).startswith(b"%PDF")
    assert client_for(hr_two).get(url).status_code == 404  # another HR cannot read it
    assert client_for(make_user(roles.EMPLOYEE, email="x@example.com")).get(url).status_code == 403
    assert client_for(hr_two).get(f"{BASE}/evidence/999999/download/").status_code == 404


def test_removed_evidence_hidden_from_hr_kept_for_admin(
    hr, period, upload, private_media, verifier
):
    draft = _draft(hr, period)
    ev = services.add_evidence(hr, draft.pk, upload())
    services.remove_evidence(hr, ev.pk)
    ev.refresh_from_db()
    assert ev.removed and os.path.exists(os.path.join(settings.MEDIA_ROOT, ev.file.name))
    with pytest.raises(HrPerfNotFound):
        services.get_evidence_for_download(hr, ev.pk)
    with pytest.raises(HrPerfNotFound):  # a working draft is private to HR
        services.get_evidence_for_download(verifier, ev.pk)
    services.update_notes(hr, draft.pk, "No IAP could be held this month: audit week.")
    services.submit(hr, draft.pk)
    assert (
        services.get_evidence_for_download(verifier, ev.pk).pk == ev.pk
    )  # kept for the audit trail


def test_evidence_cannot_change_after_submit(hr, submitted, upload):
    with pytest.raises(ConflictError):
        services.add_evidence(hr, submitted.pk, upload("late.pdf"))
    ev = submitted.evidence.first()
    with pytest.raises(ConflictError):
        services.remove_evidence(hr, ev.pk)


def test_evidence_must_belong_to_own_entry(hr, period, upload, private_media, entry_data, hr_two):
    draft = _draft(hr, period)
    entry = services.add_entry(hr, draft.pk, entry_data)
    other = services.open_draft(hr_two, period[0], period[1])
    with pytest.raises(FieldValidationError):
        services.add_evidence(hr_two, other.pk, upload(), entry_id=entry.pk)
