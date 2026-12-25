"""Employee Activity as one Excel workbook, following the overdue / KRA export conventions: bold
frozen header, autofilter, naive IST times and safe_cell for typed text. Every number comes from
the same EmployeeActivity object the screen uses."""

import io
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from apps.core.exports import safe_cell
from apps.core.timeutils import to_ist

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NOT_SET = "-"
WIDE = {"notes", "last_note", "outcome", "purpose", "reason", "cancel_reason"}
FOLLOW_UP_LABELS = {
    "OVERDUE": "Overdue",
    "DUE_TODAY": "Due today",
    "UPCOMING": "Upcoming",
    "COMPLETED": "Completed",
    "COMPLETED_INFERRED": "Contacted later (inferred)",
    "RESCHEDULED": "Rescheduled",
    "CANCELLED": "No longer needed",
}

CALLS = (
    ("logged_at", "Logged At (IST)"),
    ("at", "Call Time (IST)"),
    ("employee_name", "Employee"),
    ("party", "Lead / Client"),
    ("party_ref", "Reference"),
    ("party_name", "Name"),
    ("outcome", "Outcome"),
    ("notes", "Discussion Notes"),
    ("next_followup_at", "Next Follow-up (IST)"),
    ("followup_status", "Follow-up Status"),
    ("counted", "Counted"),
)
MEETINGS = (
    ("at", "Meeting Time (IST)"),
    ("party", "Lead / Client"),
    ("party_ref", "Reference"),
    ("party_name", "Name"),
    ("kind", "Type"),
    ("mode", "Mode"),
    ("status", "Status"),
    ("purpose", "Purpose"),
    ("outcome", "Outcome"),
    ("cancel_reason", "Cancel Reason"),
    ("notes", "Discussion Notes"),
    ("next_followup_at", "Next Follow-up (IST)"),
    ("followup_status", "Follow-up Status"),
    ("counted", "Counted Towards Target"),
)
FOLLOW_UPS = (
    ("due_at", "Due (IST)"),
    ("status", "Status"),
    ("party", "Lead / Client"),
    ("party_ref", "Reference"),
    ("party_name", "Name"),
    ("set_at", "Set On (IST)"),
    ("completed_at", "Completed At (IST)"),
    ("later_contact_at", "Later Contact, Inferred (IST)"),
    ("reason", "Reason"),
    ("notes", "Notes"),
)
PIPELINE = (
    ("kind", "Type"),
    ("ref", "Reference"),
    ("name", "Name"),
    ("stage", "Current Stage"),
    ("result", "Status"),
    ("assigned_at", "Assigned (IST)"),
    ("last_outcome", "Last Outcome"),
    ("last_note", "Last Note"),
    ("last_contact_at", "Last Contact (IST)"),
    ("next_followup_at", "Next Follow-up (IST)"),
    ("closed_on", "Closed On"),
)
CLIENTS = (
    ("client_code", "Client Code"),
    ("name", "Client"),
    ("is_active", "Active"),
    ("kyc_status", "KYC"),
    ("last_approved_review_date", "Last Completed Review"),
    ("review_due_on", "Next Review Due"),
    ("review_state", "Review Position"),
)
REVIEWS = (
    ("review_date", "Review Date"),
    ("client_code", "Client Code"),
    ("client_name", "Client"),
    ("status_label", "Status"),
    ("submitted_at", "Submitted (IST)"),
    ("decided_at", "Decided (IST)"),
    ("completed", "Completed"),
)
DAILY = (
    ("date", "Date"),
    ("calls", "Calls"),
    ("lead_calls", "Lead Calls"),
    ("client_calls", "Existing Client Calls"),
    ("calls_target", "Calls Target"),
    ("meetings", "Meetings"),
    ("meetings_target", "Meetings Target"),
    ("follow_ups_due", "Follow-ups Due"),
    ("follow_ups_completed", "Follow-ups Completed"),
    ("follow_ups_completed_inferred", "Follow-ups Contacted Later (Inferred)"),
    ("follow_ups_overdue", "Follow-ups Overdue"),
    ("responsibilities_completed", "Responsibilities Completed"),
    ("responsibilities_expected", "Responsibilities Expected"),
    ("reviews_completed", "Portfolio Reviews Completed"),
)


def _cell(value):
    if isinstance(value, dict):  # a target: a dash when it is not available, never 0
        value = value["value"]
        return NOT_SET if value is None else value
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, datetime):
        return to_ist(value).replace(tzinfo=None)
    return safe_cell(value)


def _sheet(book, title, columns, rows):
    sheet = book.create_sheet(title)
    sheet.append([label for _, label in columns])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows:
        sheet.append([_cell(row[key]) for key, _ in columns])
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, datetime):
                cell.number_format = "yyyy-mm-dd hh:mm"
    for index, (key, label) in enumerate(columns, start=1):
        width = 48 if key in WIDE else max(14, len(label) + 4)
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{len(rows) + 1}"


def _summary_rows(data) -> list[tuple]:
    s = data.summary()
    calls, meetings, due = s["calls"], s["meetings"], s["follow_ups"]
    tasks, pipe, folio = s["responsibilities"], s["pipeline"], s["portfolio"]
    return [
        ("Employee", data.employee.full_name),
        ("Department", data.employee.department.name),
        ("From", data.first),
        ("To", data.last),
        ("Generated (IST)", data.now),
        ("Calls completed", calls["total"]),
        ("Calls target", calls["target"]),
        ("Lead calls", calls["lead"]),
        ("Existing client calls", calls["client"]),
        ("Meetings completed", meetings["completed"]),
        ("Meetings target", meetings["target"]),
        ("Follow-ups due", due["due"]),
        ("Follow-ups completed", due["completed"]),
        ("Follow-ups contacted later (inferred)", due["completed_inferred"]),
        ("Follow-ups overdue", due["overdue"]),
        ("Follow-ups overdue now (any date)", due["overdue_now"]),
        ("Responsibilities completed", tasks["completed"]),
        ("Responsibilities expected", {"value": tasks["expected"]}),
        ("Pipeline open (now)", pipe["open"]),
        ("Pipeline converted in these dates", pipe["converted"]),
        ("Pipeline closed in these dates", pipe["closed"]),
        ("Active clients assigned (now)", folio["clients"]),
        ("Portfolio reviews", folio["reviews"]),
        ("Portfolio reviews completed", folio["reviews_completed"]),
    ]


def _labelled(rows, key):
    return [{**r, key: FOLLOW_UP_LABELS.get(r[key], r[key])} for r in rows]


def write_xlsx(data, viewer, *, calls, meetings, follow_ups) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Summary"
    for label, value in _summary_rows(data):
        sheet.append([label, _cell(value)])
        sheet.cell(sheet.max_row, 1).font = Font(bold=True)
        if isinstance(value, datetime):
            sheet.cell(sheet.max_row, 2).number_format = "yyyy-mm-dd hh:mm"
    sheet.column_dimensions["A"].width, sheet.column_dimensions["B"].width = 42, 28
    daily = [
        {**r, "responsibilities_expected": {"value": r["responsibilities_expected"]}}
        for r in data.daily()
    ]
    _sheet(book, "Daily", DAILY, daily)
    _sheet(book, "Calls", CALLS, _labelled(calls, "followup_status"))
    _sheet(book, "Meetings", MEETINGS, _labelled(meetings, "followup_status"))
    _sheet(book, "Follow-ups", FOLLOW_UPS, _labelled(follow_ups, "status"))
    _sheet(book, "Pipeline", PIPELINE, data.pipeline)
    _sheet(book, "Clients (now)", CLIENTS, data.clients(viewer))
    _sheet(book, "Portfolio Reviews", REVIEWS, data.reviews)
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()
