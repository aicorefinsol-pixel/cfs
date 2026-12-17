"""Parse the structured lead list into participant rows. ICP fit and consent must be explicit
Yes/No per participant; attendance is a separate column and never implies consent."""

import io

from apps.core.errors import FieldValidationError
from apps.leads.imports import MAX_ROWS, _read
from apps.leads.phone import PhoneError, normalize_phone

COLUMNS = {
    "name": ("name", "participant name", "full name"),
    "phone": ("phone", "mobile", "mobile number", "phone number", "contact"),
    "email": ("email", "e-mail", "email id"),
    "designation": ("designation", "role", "title"),
    "attended": ("attended", "attendance", "present"),
    "icp_fit": ("icp fit", "icp_fit", "icp", "fit"),
    "consent": ("consent", "consent to contact", "contact consent"),
}
REQUIRED = ("name", "phone", "icp_fit", "consent")
YES = {"yes", "y", "true", "1"}
NO = {"no", "n", "false", "0"}


class _Upload:
    """Adapter so apps.leads.imports._read can parse stored bytes."""

    def __init__(self, name, data):
        self.name, self.size, self._buf = name, len(data), io.BytesIO(data)

    def read(self, n=-1):
        return self._buf.read(n)


def _yes_no(value):
    text = str(value).strip().lower()
    if text in YES:
        return True
    if text in NO:
        return False
    return None


def parse(name: str, data: bytes) -> list[dict]:
    rows = _read(_Upload(name, data))
    header = {}
    for position, cell in enumerate(rows[0]):
        key = str(cell).strip().lower()
        for field, aliases in COLUMNS.items():
            if key in aliases and field not in header:
                header[field] = position
    missing = [f for f in REQUIRED if f not in header]
    if missing:
        raise FieldValidationError(
            fields={
                "file": [
                    "Missing column(s): "
                    + ", ".join(missing)
                    + ". ICP fit and consent are mandatory."
                ]
            }
        )
    if len(rows) < 2:
        raise FieldValidationError(fields={"file": ["The lead list has no participant rows."]})
    out, seen = [], set()
    for row_no, row in enumerate(rows[1 : MAX_ROWS + 1], start=2):

        def cell(field, row=row):
            pos = header.get(field)
            return "" if pos is None or pos >= len(row) else str(row[pos]).strip()

        errors = []
        name_v, phone_raw = cell("name")[:150], cell("phone")[:32]
        if not name_v:
            errors.append("Name is required.")
        phone = ""
        if not phone_raw:
            errors.append("Phone is required.")
        else:
            try:
                phone = normalize_phone(phone_raw)
            except PhoneError:
                errors.append("Phone number is not valid.")
        if phone and phone in seen:
            errors.append("Duplicate phone in this list.")
        if phone:
            seen.add(phone)
        icp, consent = _yes_no(cell("icp_fit")), _yes_no(cell("consent"))
        if icp is None:
            errors.append("ICP fit must be Yes or No.")
        if consent is None:
            errors.append("Consent must be Yes or No.")
        attended = _yes_no(cell("attended")) if cell("attended") else True
        out.append(
            {
                "row_no": row_no,
                "name": name_v,
                "phone_raw": phone_raw,
                "phone_normalized": phone,
                "email": cell("email")[:254],
                "designation": cell("designation")[:100],
                "attended": True if attended is None else attended,
                "icp_fit": icp,
                "consent": consent,
                "row_error": " ".join(errors)[:300],
            }
        )
    return out
