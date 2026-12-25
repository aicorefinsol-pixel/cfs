"""Shared helpers: every assertion goes through the real endpoints, as the Admin."""

import io
import json
from datetime import timedelta

from django.utils import timezone
from openpyxl import load_workbook

from apps.core.timeutils import to_ist

BASE = "/api/v1/operations/employee-activity/all/"


def today():
    return to_ist(timezone.now()).date()


def around() -> dict:
    """Yesterday and today: flow tests stamp times a few minutes or hours before now."""
    return {"date_from": today() - timedelta(days=1), "date_to": today()}


def get(api, path="", **query):
    response = api.get(f"{BASE}{path}", query)
    assert response.status_code == 200, response.content
    return response.json()


def detail(api, employee, **query):
    return get(api, f"{employee.pk}/", **query)


def records(api, employee, tab, view, **query):
    return get(api, f"{employee.pk}/records/{tab}/{view}/", **query)


def cells(api, employee, tab, view, **query):
    return [r["cells"] for r in records(api, employee, tab, view, **query)["results"]]


def workbook(api, employee, **query):
    response = api.get(f"{BASE}{employee.pk}/export/excel/", query)
    assert response.status_code == 200, response.content
    assert f"employee-activity-{employee.pk}-" in response["Content-Disposition"]
    return load_workbook(io.BytesIO(response.content))


def header_row(sheet) -> int:
    """The row of a table's column names: the row above the frozen pane."""
    return int(sheet.freeze_panes[1:]) - 1


def facts(sheet) -> dict:
    """The lines above a table."""
    rows = sheet.iter_rows(max_row=header_row(sheet) - 1, max_col=2, values_only=True)
    return {label: value for label, value in rows if label}


def table(sheet) -> list[dict]:
    names, *rows = sheet.iter_rows(min_row=header_row(sheet), values_only=True)
    return [dict(zip(names, row, strict=True)) for row in rows]


def everything(api, employee, **query) -> str:
    """All the text the feature gives out about one employee: page, every list, KRA, workbook."""
    page = detail(api, employee, **query)
    lists = [
        records(api, employee, tab["key"], view["key"], **query)
        for tab in page["tabs"]
        for view in tab["views"]
    ]
    book = workbook(api, employee, **query)
    sheets = {s.title: [[str(v) for v in r] for r in s.iter_rows(values_only=True)] for s in book}
    overview = get(api, **query)
    kra = get(api, f"{employee.pk}/kra/", **query)
    return json.dumps([page, lists, sheets, overview, kra])


def kpi(body, key):
    return next(k["value"] for k in body["kpis"] if k["key"] == key)


def kinds(api, employee, **query):
    return [r["kind"] for r in cells(api, employee, "pending", "items", **query)]
