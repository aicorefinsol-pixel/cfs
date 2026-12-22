"""Bulk lead import for the DME (leads.import_leads): PREVIEW, then an all-or-nothing COMMIT.

- CSV (UTF-8, header row) or XLSX (first sheet, header row); at most MAX_ROWS rows and
  MAX_BYTES bytes. Header names are matched case-insensitively (aliases below).
- Every row is validated exactly as a single create would be (required name/phone, phone
  normalisation, valid source, e-mail, lengths, received_at not in the future).
- Duplicates: a phone that matches an existing lead or an earlier row of the same file is
  reported and NOT imported (a duplicate needs the single-create override with a reason).
- Commit re-validates the same file inside one transaction and creates every valid row through
  services.create_lead (same events, masking and audit as a manual create). If any row that was
  valid fails at commit, nothing is created. The import is audited with counts only (no PII).
- Formula-like cell values are stored as typed text; every export already neutralises them
  (apps.core.exports).
"""

import csv
import io
from datetime import datetime

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from apps.audit import services as audit
from apps.core.errors import FieldValidationError
from apps.core.timeutils import IST

from . import actions, perms
from .errors import NotAllowed
from .models import PUBLIC_LEAD_SOURCES
from .phone import PhoneError, normalize_phone

MAX_ROWS = 1000
MAX_BYTES = 2 * 1024 * 1024
COLUMNS = {
    "name": ("name", "lead name", "client name", "full name"),
    "phone": ("phone", "mobile", "mobile number", "phone number", "contact"),
    "email": ("email", "e-mail", "email id"),
    "city": ("city", "location"),
    "organization_name": (
        "organization_name",
        "organization name",
        "organisation name",
        "organization",
        "organisation",
        "company",
        "company name",
    ),
    "product_interest": ("product_interest", "product", "product interest", "interest"),
    "source": ("source", "lead source"),
    "source_detail": ("source_detail", "source detail"),
    "campaign": ("campaign", "campaign name"),
    "received_at": ("received_at", "received", "received on", "date"),
    "marketing_remarks": ("marketing_remarks", "remarks", "notes"),
}
PUBLIC_SOURCE_CODES = tuple(s.value for s in PUBLIC_LEAD_SOURCES)  # never the internal value
SOURCE_ALIASES = {s.label.upper(): s.value for s in PUBLIC_LEAD_SOURCES}
SOURCE_ALIASES.update(
    {
        "META": "META_ADS",
        "FACEBOOK": "META_ADS",
        "INSTAGRAM": "META_ADS",
        "GOOGLE": "GOOGLE_ADS",
        "WALKIN": "WALK_IN",
        "WALK IN": "WALK_IN",
    }
)


def _read(upload):
    name = (getattr(upload, "name", "") or "").lower()
    size = getattr(upload, "size", None)
    if size is not None and size > MAX_BYTES:
        raise FieldValidationError(
            fields={"file": [f"The file is larger than {MAX_BYTES // 1024} KB."]}
        )
    data = upload.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise FieldValidationError(
            fields={"file": [f"The file is larger than {MAX_BYTES // 1024} KB."]}
        )
    if name.endswith(".xlsx"):
        from openpyxl import load_workbook

        try:
            sheet = load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
        except Exception:  # noqa: BLE001 - any parser failure is a user-facing file error
            raise FieldValidationError(
                fields={"file": ["The Excel file could not be read."]}
            ) from None
        rows = [["" if c is None else c for c in row] for row in sheet.iter_rows(values_only=True)]
    elif name.endswith(".csv"):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise FieldValidationError(fields={"file": ["Save the CSV as UTF-8."]}) from None
        try:
            rows = list(csv.reader(io.StringIO(text)))
        except csv.Error:  # e.g. one cell over the csv module's field limit (128 KB)
            raise FieldValidationError(
                fields={"file": ["The CSV file could not be read."]}
            ) from None
    else:
        raise FieldValidationError(fields={"file": ["Upload a .csv or .xlsx file."]})
    rows = [r for r in rows if any(str(c).strip() for c in r)]
    if not rows:
        raise FieldValidationError(fields={"file": ["The file is empty."]})
    if len(rows) - 1 > MAX_ROWS:
        raise FieldValidationError(fields={"file": [f"At most {MAX_ROWS} rows per import."]})
    return rows


def _header(row):
    index = {}
    for position, cell in enumerate(row):
        key = str(cell).strip().lower()
        for field, aliases in COLUMNS.items():
            if key in aliases and field not in index:
                index[field] = position
    missing = [f for f in ("name", "phone", "source") if f not in index]
    if missing:
        raise FieldValidationError(
            fields={"file": ["Missing column(s): " + ", ".join(missing) + "."]}
        )
    return index


def _received(value):
    if value in ("", None):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=IST)
    text = str(value).strip()
    parsed = parse_datetime(text)
    if parsed is None:
        day = parse_date(text)
        if day is None:
            for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M"):
                try:
                    parsed = datetime.strptime(text, fmt)
                    break
                except ValueError:
                    continue
            if parsed is None:
                raise ValueError("Use a date like 2026-10-18 or 18/10/2026 (time optional).")
        else:
            parsed = datetime(day.year, day.month, day.day)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=IST)


def _validate(rows):
    from .services import duplicates_of

    index = _header(rows[0])
    seen = {}
    out = []
    for number, row in enumerate(rows[1:], start=2):

        def cell(field, row=row):
            pos = index.get(field)
            value = row[pos] if pos is not None and pos < len(row) else ""
            return value if isinstance(value, datetime) else str(value).strip()

        errors, data = [], {f: cell(f) for f in COLUMNS}
        if not data["name"]:
            errors.append("Name is required.")
        if not data["organization_name"]:
            errors.append("Organization name is required.")
        source = SOURCE_ALIASES.get(
            data["source"].upper(), data["source"].upper().replace(" ", "_")
        )
        if source not in PUBLIC_SOURCE_CODES:
            errors.append("Choose a valid source.")
        data["source"] = source
        key = None
        try:
            key = normalize_phone(data["phone"])
        except PhoneError as exc:
            errors.append(str(exc))
        try:
            data["received_at"] = _received(data["received_at"])
            if data["received_at"] and data["received_at"] > timezone.now():
                errors.append("Received date cannot be in the future.")
        except ValueError as exc:
            errors.append(str(exc))
            data["received_at"] = None
        for field, limit in (
            ("name", 150),
            ("email", 254),
            ("city", 100),
            ("organization_name", 150),
            ("product_interest", 100),
            ("source_detail", 200),
            ("campaign", 120),
        ):
            if len(str(data[field])) > limit:
                errors.append(f"{field} has more than {limit} characters.")
        if data["email"] and "@" not in data["email"]:
            errors.append("Enter a valid email address.")
        status, duplicate_of = ("ERROR" if errors else "OK"), None
        if not errors:
            if key in seen:
                status, duplicate_of = "DUPLICATE_IN_FILE", f"row {seen[key]}"
            else:
                dups = duplicates_of(key)
                if dups:
                    status, duplicate_of = "DUPLICATE_EXISTING", dups[0].ref
            seen.setdefault(key, number)
        out.append(
            {
                "row": number,
                "status": status,
                "errors": errors,
                "duplicate_of": duplicate_of,
                "name": data["name"],
                "data": data,
            }
        )
    return out


def preview(*, actor, upload) -> dict:
    if not actor.has_perm(perms.IMPORT_LEADS):
        raise NotAllowed()
    rows = _validate(_read(upload))
    return _summary(rows)


def _summary(rows):
    counts = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {
        "total": len(rows),
        "counts": counts,
        "rows": [{k: v for k, v in r.items() if k != "data"} for r in rows],
    }


def commit(*, actor, upload) -> dict:
    from .services import create_lead

    if not actor.has_perm(perms.IMPORT_LEADS) or not actor.has_perm(perms.CREATE_LEAD):
        raise NotAllowed()
    rows = _validate(_read(upload))
    created = []
    with transaction.atomic():
        for r in rows:
            if r["status"] != "OK":
                continue
            data = {k: v for k, v in r["data"].items() if v not in ("", None)}
            lead = create_lead(actor=actor, data=data)  # raises -> whole import rolls back
            created.append({"row": r["row"], "lead": lead.pk, "ref": lead.ref})
        summary = _summary(rows)
        audit.record(
            action=actions.AUDIT_LEAD_IMPORT,
            entity_type="lead_import",
            entity_id=timezone.now().strftime("%Y%m%d%H%M%S"),
            actor=actor,
            new={
                "rows": summary["total"],
                "created": len(created),
                "skipped": summary["total"] - len(created),
                "counts": summary["counts"],
            },
        )
    return {**summary, "created": created}
