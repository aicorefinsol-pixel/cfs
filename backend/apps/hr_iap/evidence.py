"""Private evidence validation for HR IAP: a signed attendance sheet (PDF/PNG/JPG, checked from
the file's bytes by the project's upload inspector) and a structured lead list (CSV or XLSX)."""

import csv
import hashlib
import io
from pathlib import PurePath

from apps.core.errors import FieldValidationError
from apps.tasks.attachments import CheckedUpload, inspect_upload

ATTENDANCE_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}
LEAD_LIST_EXTENSIONS = {".csv", ".xlsx"}
LEAD_LIST_MAX_BYTES = 2 * 1024 * 1024


def _reject(field, message):
    raise FieldValidationError(fields={field: [message]})


def inspect_attendance_sheet(upload) -> CheckedUpload:
    extension = PurePath(upload.name or "").suffix.lower()
    if extension not in ATTENDANCE_EXTENSIONS:
        _reject("file", "The signed attendance sheet must be a PDF, PNG or JPG.")
    return inspect_upload(upload)


def inspect_lead_list(upload) -> CheckedUpload:
    name = PurePath(upload.name or "").name
    extension = PurePath(name).suffix.lower()
    if extension not in LEAD_LIST_EXTENSIONS:
        _reject("file", "The lead list must be a .csv or .xlsx file.")
    if upload.size is None or upload.size == 0:
        _reject("file", "The file is empty.")
    if upload.size > LEAD_LIST_MAX_BYTES:
        _reject("file", "The lead list must be 2 MB or smaller.")
    if extension == ".xlsx":
        return inspect_upload(upload)
    data = upload.read()
    upload.seek(0)
    if b"\x00" in data:
        _reject("file", "The file content does not match its type.")
    try:
        text = data.decode("utf-8-sig")
        list(csv.reader(io.StringIO(text)))
    except (UnicodeDecodeError, csv.Error):
        _reject("file", "Save the CSV as UTF-8.")
    return CheckedUpload(
        original_filename=name[:255], size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest()
    )
