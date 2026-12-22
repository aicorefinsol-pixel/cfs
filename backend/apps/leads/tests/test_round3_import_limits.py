"""Round 3 (WS-C, C5): lead import limits at their exact boundaries - 1,000 data rows, 2 MB,
file types, unreadable files and XLSX - through the real preview / commit endpoints. A refused
file writes nothing (no lead, no audit entry). Test-only."""

import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.audit.models import AuditLog
from apps.leads import imports
from apps.leads.models import Lead

pytestmark = pytest.mark.django_db
PREVIEW = "/api/v1/leads/import/preview/"
COMMIT = "/api/v1/leads/import/commit/"
HEADER = "Name,Organization Name,Mobile,Source,Remarks\n"


def _csv(rows, name="leads.csv", pad=""):
    body = HEADER + "".join(f"Lead {n},Org {n},9{n:09d},META_ADS,{pad}\n" for n in range(rows))
    return SimpleUploadedFile(name, body.encode("utf-8"), content_type="text/csv")


def _xlsx(rows, name="leads.xlsx"):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Name", "Phone", "Source", "Organization Name"])
    for n in range(rows):
        ws.append([f"Lead {n}", f"9{n:09d}", "Website", f"Org {n}"])
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile(name, buf.getvalue())


def _post(c, url, upload):
    return c.post(url, {"file": upload}, format="multipart")


def _file_error(response):
    assert response.status_code == 400, response.content
    return " ".join(response.json()["fields"]["file"])


def test_exactly_1000_rows_are_accepted_and_1001_refused(client_for, dm):
    c = client_for(dm)
    ok = _post(c, PREVIEW, _csv(imports.MAX_ROWS))
    assert ok.status_code == 200 and ok.json()["total"] == 1000
    assert "At most 1000 rows" in _file_error(_post(c, PREVIEW, _csv(imports.MAX_ROWS + 1)))
    assert "At most 1000 rows" in _file_error(_post(c, COMMIT, _csv(imports.MAX_ROWS + 1)))
    assert Lead.objects.count() == 0
    assert not AuditLog.objects.filter(action="lead.import_committed").exists()


def test_blank_lines_do_not_count_towards_the_row_limit(client_for, dm):
    body = HEADER + "".join(f"Lead {n},9{n:09d},META_ADS,\n,,,\n" for n in range(1000))
    upload = SimpleUploadedFile("leads.csv", body.encode("utf-8"), content_type="text/csv")
    r = _post(client_for(dm), PREVIEW, upload)
    assert r.status_code == 200 and r.json()["total"] == 1000


def test_the_2_mb_limit_is_exact(client_for, dm):
    c = client_for(dm)
    rows = [f"Lead {n},9{n:09d},META_ADS," for n in range(1000)]
    room = imports.MAX_BYTES - len(HEADER) - sum(len(r) + 1 for r in rows)
    pad, extra = divmod(room, 1000)
    body = HEADER + "".join(r + "x" * (pad + (n < extra)) + "\n" for n, r in enumerate(rows))
    assert len(body.encode()) == imports.MAX_BYTES
    ok = _post(c, PREVIEW, SimpleUploadedFile("leads.csv", body.encode(), "text/csv"))
    assert ok.status_code == 200, ok.content  # the size is fine (the remarks may be too long)
    over = SimpleUploadedFile("leads.csv", (body + "x").encode(), "text/csv")
    assert "larger than 2048 KB" in _file_error(_post(c, COMMIT, over))
    assert Lead.objects.count() == 0


def test_an_oversized_csv_cell_is_a_file_error_not_a_server_error(client_for, dm):
    # Round 2 raised csv.Error (HTTP 500) on a cell over the csv module's 128 KB field limit.
    body = HEADER + "Lead 1,9000000001,META_ADS," + "x" * 200_000 + "\n"
    upload = SimpleUploadedFile("leads.csv", body.encode(), "text/csv")
    assert "could not be read" in _file_error(_post(client_for(dm), COMMIT, upload))
    assert Lead.objects.count() == 0


@pytest.mark.parametrize("name", ["leads.xls", "leads.txt", "leads.json", "leads", "leads.csv.exe"])
def test_only_csv_and_xlsx_are_read(client_for, dm, name):
    response = _post(client_for(dm), COMMIT, _csv(2, name=name))
    assert "Upload a .csv or .xlsx file." in _file_error(response)
    assert Lead.objects.count() == 0


def test_the_extension_is_case_insensitive(client_for, dm):
    r = _post(client_for(dm), PREVIEW, _csv(1, name="LEADS.CSV"))
    assert r.status_code == 200 and r.json()["total"] == 1


def test_unreadable_files_are_refused_cleanly(client_for, dm):
    c = client_for(dm)
    latin = SimpleUploadedFile(
        "leads.csv", (HEADER + "Zoë,9000000001,META_ADS,\n").encode("latin-1"), "text/csv"
    )
    assert "UTF-8" in _file_error(_post(c, COMMIT, latin))
    broken = SimpleUploadedFile("leads.xlsx", b"PK\x03\x04 not really a workbook")
    assert "could not be read" in _file_error(_post(c, COMMIT, broken))
    empty = SimpleUploadedFile("leads.csv", b"\n\n", "text/csv")
    assert "empty" in _file_error(_post(c, COMMIT, empty))
    assert Lead.objects.count() == 0


def test_xlsx_row_limit_and_commit(client_for, dm):
    c = client_for(dm)
    assert "At most 1000 rows" in _file_error(_post(c, COMMIT, _xlsx(imports.MAX_ROWS + 1)))
    assert Lead.objects.count() == 0
    done = _post(c, COMMIT, _xlsx(3))
    assert done.status_code == 201 and len(done.json()["created"]) == 3
    assert Lead.objects.count() == 3
    assert AuditLog.objects.get(action="lead.import_committed").new_value["created"] == 3
