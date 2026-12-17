"""Coverage for the lead-list parser and the evidence file checks (pure validation, no DB)."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.core.errors import FieldValidationError
from apps.hr_iap import evidence, register

from .conftest import HEADER, PDF


def _fields(excinfo):
    return excinfo.value.fields


# ---- register.parse ------------------------------------------------------------------------------
def test_parse_reports_missing_required_columns():
    with pytest.raises(FieldValidationError) as exc:
        register.parse("leads.csv", b"Name,Phone,Email\nAsha,9876500001,a@x.example\n")
    assert _fields(exc) == {
        "file": ["Missing column(s): icp_fit, consent. ICP fit and consent are mandatory."]
    }


def test_parse_header_only_has_no_rows():
    with pytest.raises(FieldValidationError) as exc:
        register.parse("leads.csv", HEADER.encode())
    assert _fields(exc) == {"file": ["The lead list has no participant rows."]}


def test_parse_row_errors_and_flags():
    body = (
        "Full Name,Mobile,E-mail,Role,Present,ICP,Contact Consent\n"
        "Asha Verma,9876500001,asha@x.example,Manager,No,Y,true\n"
        ",9876500002,,,,yes,no\n"
        "Bimal Rao,,,,,yes,yes\n"
        "Chetan Das,12,,,,yes,yes\n"
        "Divya Nair,9876500001,,,,yes,yes\n"
        "Esha Gupta,9876500005,,,maybe,perhaps,unsure\n"
    )
    rows = register.parse("leads.csv", body.encode())
    by_row = {r["row_no"]: r for r in rows}
    first = by_row[2]
    assert first == {
        "row_no": 2,
        "name": "Asha Verma",
        "phone_raw": "9876500001",
        "phone_normalized": "9876500001",
        "email": "asha@x.example",
        "designation": "Manager",
        "attended": False,
        "icp_fit": True,
        "consent": True,
        "row_error": "",
    }
    assert by_row[3]["row_error"] == "Name is required."
    assert by_row[3]["attended"] is True and by_row[3]["consent"] is False
    assert by_row[4]["row_error"] == "Phone is required."
    assert by_row[5]["row_error"] == "Phone number is not valid."
    assert by_row[5]["phone_normalized"] == ""
    assert by_row[6]["row_error"] == "Duplicate phone in this list."
    last = by_row[7]
    assert last["row_error"] == "ICP fit must be Yes or No. Consent must be Yes or No."
    assert last["icp_fit"] is None and last["consent"] is None
    assert last["attended"] is True  # an unreadable attendance value does not reject the row


def test_parse_short_rows_read_missing_cells_as_blank():
    rows = register.parse("leads.csv", (HEADER + "Asha,9876500001\n").encode())
    assert rows[0]["email"] == "" and rows[0]["icp_fit"] is None and rows[0]["consent"] is None


# ---- evidence checks -----------------------------------------------------------------------------
def test_attendance_sheet_must_be_pdf_or_image():
    with pytest.raises(FieldValidationError) as exc:
        evidence.inspect_attendance_sheet(SimpleUploadedFile("sheet.docx", PDF))
    assert _fields(exc) == {"file": ["The signed attendance sheet must be a PDF, PNG or JPG."]}


@pytest.mark.parametrize(
    ("name", "data", "message"),
    [
        ("leads.txt", b"a,b\n", "The lead list must be a .csv or .xlsx file."),
        ("leads.csv", b"", "The file is empty."),
        ("leads.csv", b"a,\x00b\n", "The file content does not match its type."),
        ("leads.csv", b"Name\n\xff\xfe\xfa\n", "Save the CSV as UTF-8."),
    ],
)
def test_lead_list_rejections(name, data, message):
    with pytest.raises(FieldValidationError) as exc:
        evidence.inspect_lead_list(SimpleUploadedFile(name, data))
    assert _fields(exc) == {"file": [message]}


def test_lead_list_size_limit():
    big = SimpleUploadedFile("leads.csv", b"a" * (evidence.LEAD_LIST_MAX_BYTES + 1))
    with pytest.raises(FieldValidationError) as exc:
        evidence.inspect_lead_list(big)
    assert _fields(exc) == {"file": ["The lead list must be 2 MB or smaller."]}


def test_lead_list_csv_checksum_and_rewind():
    import hashlib

    data = (HEADER + "Asha,9876500001,,,Yes,Yes,Yes\n").encode()
    upload = SimpleUploadedFile("leads.csv", data)
    checked = evidence.inspect_lead_list(upload)
    assert checked.original_filename == "leads.csv" and checked.size_bytes == len(data)
    assert checked.sha256 == hashlib.sha256(data).hexdigest()
    assert upload.read() == data  # the upload was rewound for the caller
