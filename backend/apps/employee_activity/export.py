"""One employee's activity as an Excel workbook: Summary, Daily, every table of the page and the
KRA, from the same object as the screen. An RM keeps the existing RM workbook, with the shared
sheets added after it. Every sheet says whose it is, for which dates, and when it was made."""

import io
from datetime import datetime

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils.cell import coordinate_from_string

from apps.core.timeutils import to_ist
from apps.crm import employee_activity_export as rm_export
from apps.crm.employee_activity_export import XLSX_CONTENT_TYPE, _cell

from . import kra
from .rm import RmStaffActivity

__all__ = ["XLSX_CONTENT_TYPE", "write_xlsx"]
DASH = "-"
WIDTHS = {"long": 48, "files": 36, "datetime": 20, "date": 14, "number": 14, "money": 16}
FORMATS = {"datetime": "yyyy-mm-dd hh:mm", "date": "yyyy-mm-dd", "money": "#,##0.00"}
KRA_COLUMNS = (
    ("code", "KPI"),
    ("name", "Name"),
    ("weight", "Weight"),
    ("measured_by", "Measured By"),
    ("unit", "Unit"),
    ("basis", "Target Basis"),
    ("target", "Target"),
    ("target_source", "Target Source"),
    ("override_from", "Override From"),
    ("override_to", "Override To"),
    ("target_to_date", "Target To Date"),
    ("actual", "Actual"),
    ("achievement_pct", "Achievement %"),
    ("official_points", "Official Points"),
    ("reason", "Note"),
)
PERIOD = "%d %b %Y"


def _value(value, kind):
    """A missing value is a dash, like on the screen: it was not recorded."""
    if kind == "files":
        value = ", ".join(f"{f['name']} (uploaded by {f['by']})" for f in value)
    value = _cell(value)
    return DASH if value is None else value


def _sheet_name(book, label: str) -> str:
    for char in "[]:*?/\\":
        label = label.replace(char, " ")
    name, n = label[:31], 2
    while name in book.sheetnames:
        name = f"{label[:27]} ({n})"
        n += 1
    return name


def _table(book, title, columns, rows):
    """`columns`: [(label, type)]; `rows`: lists of values in the same order."""
    sheet = book.create_sheet(_sheet_name(book, title))
    sheet.append([label for label, _ in columns])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for values in rows:
        sheet.append([_value(v, kind) for v, (_, kind) in zip(values, columns, strict=True)])
        for cell, (_, kind) in zip(sheet[sheet.max_row], columns, strict=True):
            if kind in FORMATS and cell.value != DASH:
                has_time = isinstance(cell.value, datetime)
                cell.number_format = FORMATS["datetime" if has_time else kind]
            if kind == "long":
                cell.alignment = Alignment(wrap_text=True, vertical="top")
    for cell, (label, kind) in zip(sheet[1], columns, strict=True):
        width = WIDTHS.get(kind, 24)
        sheet.column_dimensions[cell.column_letter].width = max(width, len(label) + 4)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    return sheet


def _head(activity, sheet, extra=()):
    """The lines above a table: whose it is, the dates and the time it was made."""
    lines = [
        ("Employee", activity.employee.full_name),
        ("Department", activity.employee.department.name),
        ("Selected dates", f"{activity.first:{PERIOD}} to {activity.last:{PERIOD}}"),
        ("Generated (IST)", activity.now),
        *extra,
    ]
    # rows are added above: the frozen header and the filter move down with the table
    table = sheet.auto_filter.ref
    sheet.insert_rows(1, len(lines) + 1)
    for number, (label, value) in enumerate(lines, start=1):
        sheet.cell(number, 1, label).font = Font(bold=True)
        cell = sheet.cell(number, 2, _value(value, "text"))
        if isinstance(value, datetime):
            cell.number_format = FORMATS["datetime"]
            cell.alignment = Alignment(horizontal="left")
    if table:
        first, last = table.split(":")
        down = len(lines) + 1
        column, bottom = coordinate_from_string(last)
        sheet.freeze_panes = f"A{down + 2}"
        sheet.auto_filter.ref = f"A{down + 1}:{column}{bottom + down}"


def _heading(column) -> str:
    return f"{column.label} (IST)" if column.type == "datetime" else column.label


def _facts(book, title, rows):
    sheet = book.create_sheet(_sheet_name(book, title))
    for label, value in rows:
        sheet.append([label, _value(value, "text")])
        sheet.cell(sheet.max_row, 1).font = Font(bold=True)
        if isinstance(value, datetime):
            sheet.cell(sheet.max_row, 2).number_format = FORMATS["datetime"]
    sheet.column_dimensions["A"].width, sheet.column_dimensions["B"].width = 42, 48


def _summary(activity) -> list[tuple]:
    duties, pending = activity.duties, activity.pending_counts
    rows = [
        ("Employee", activity.employee.full_name),
        ("Department", activity.employee.department.name),
        ("Role", activity.role_label),
        ("From", activity.first),
        ("To", activity.last),
        ("Generated (IST)", activity.now),
        ("Duties completed", duties["completed"]),
        ("Duties expected", duties["expected"]),
        ("Duties pending", duties["pending"]),
        ("Duties overdue", duties["overdue"]),
        ("Duties completed late", duties["completed_late"]),
    ]
    rows += [(k["label"] + (" (now)" if k["now"] else ""), k["value"]) for k in activity.kpis]
    rows += [("Pending items (now)", pending["open"]), ("Overdue items (now)", pending["overdue"])]
    return rows + [("Note", note) for note in activity.data_notes]


def _daily(book, activity):
    actions = [(k["key"], k["label"]) for k in activity.kpis if not k["now"]]
    columns = [
        ("Date", "date"),
        ("First Login (IST)", "datetime"),
        ("Duties Completed", "number"),
        ("Duties Expected", "number"),
        *((label, "number") for _, label in actions),
    ]
    rows = [
        [
            d["date"],
            d["first_login_at"],
            d["duties_completed"],
            d["duties_expected"],
            *(d["actions"][key] for key, _ in actions),
        ]
        for d in activity.daily
    ]
    _head(activity, _table(book, "Daily", columns, rows))


def _views(book, activity):
    for tab in activity.tabs:
        for view in tab.views:
            columns = [(_heading(c), c.type) for c in view.columns]
            rows = [[r["cells"].get(c.key) for c in view.columns] for r in view.rows()]
            notes = [("Note", view.note)] if view.note else []
            _head(activity, _table(book, view.label, columns, rows), notes)


def _kra(book, activity, viewer):
    month = kra.month_of(activity, viewer)
    sheet_rows = [[line[key] for key, _ in KRA_COLUMNS] for line in month["lines"]]
    kinds = {"override_from": "date", "override_to": "date", "reason": "long"}
    columns = [(label, kinds.get(key, "text")) for key, label in KRA_COLUMNS]
    official, cutoff = month["official"], month["cutoff_date"]
    status, total = None, None
    if month["plan"]:
        status = "Month in progress, provisional" if month["provisional"] else "Month ended"
    if official:
        status = f"Official: {official['status']}"
        total = official["final_total"]
    extra = [
        ("KRA month", f"{month['month']:%B %Y}"),
        ("KRA plan", month["plan"] or month["plan_reason"]),
        ("KRA status", status),
        ("Official total", total),
        ("Official maximum", official["maximum"] if official else None),
        ("Official band", (official["band"] or None) if official else None),
        (
            "Official score covers through",
            f"{official['cutoff_date']:{PERIOD}}" if official and official["cutoff_date"] else None,
        ),
        ("Actuals calculated through", f"{cutoff:{PERIOD}}" if cutoff else None),
        ("Note", kra.CUTOFF_NOTE if cutoff else None),
    ]
    _head(activity, _table(book, f"KRA {month['month']:%b %Y}", columns, sheet_rows), extra)


def write_xlsx(activity, viewer, *, by_party=list, filters=None, party=None) -> bytes:
    """`by_party` and `filters` are the RM screen's own list filters; other roles have none."""
    if isinstance(activity, RmStaffActivity):
        rm_filters = ", ".join(
            str(v).replace("_", " ").capitalize() for v in (filters or {}).values() if v
        )
        party = party and f"{party.capitalize()}s only"
        data = activity.rm
        book = load_workbook(
            io.BytesIO(
                rm_export.write_xlsx(
                    data,
                    viewer,
                    calls=by_party(data.calls),
                    meetings=by_party(data.meetings),
                    follow_ups=data.follow_ups(**(filters or {})),
                )
            )
        )
        chosen = {"Follow-ups": rm_filters, "Calls": party, "Meetings": party}
        for sheet in book.worksheets[1:]:  # its Summary already says all of this
            used = chosen.get(sheet.title)
            _head(activity, sheet, [("Filter", used)] if used else [])
    else:
        book = Workbook()
        book.remove(book.active)
        _facts(book, "Summary", _summary(activity))
        _daily(book, activity)
    _views(book, activity)
    _kra(book, activity, viewer)
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


def filename(activity) -> str:
    stamp = f"{to_ist(activity.now):%Y%m%d-%H%M}"
    return (
        f"employee-activity-{activity.employee.pk}-{activity.first}-to-{activity.last}-{stamp}.xlsx"
    )
