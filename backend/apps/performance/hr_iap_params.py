"""Typed access to the HR H05 line parameters used by the KRA Config screen (HR IAP, Dec 2026).

Only a line whose KPI or system-metric component is HR_H05 carries them. They live in the line's
versioned `metric_params` (schema HrH05Schema in metric_params.py): editable only while the plan is
a DRAFT, audited by update_plan_line, fingerprinted at activation."""

from apps.core.errors import FieldValidationError

METRIC = "HR_H05"
VERSION = 1


def is_h05_line(line) -> bool:
    return line.kpi.metric_code == METRIC or any(
        c.metric_code == METRIC for c in line.components.all()
    )


def iap_params_of(line):
    if not is_h05_line(line):
        return None
    params = line.metric_params or {}
    return {
        "min_attendees": params.get("min_attendees"),
        "monthly_target": params.get("monthly_target"),
        "definition_version": params.get("definition_version", VERSION),
    }


def merged_iap_params(line, changes: dict) -> dict:
    if not is_h05_line(line):
        raise FieldValidationError(
            fields={"iap_min_attendees": ["Only the H05 'IAPs led by HR' line has IAP parameters."]}
        )
    params = dict(line.metric_params or {})
    params["definition_version"] = VERSION
    if "iap_min_attendees" in changes:
        params["min_attendees"] = int(changes["iap_min_attendees"])
    if "iap_monthly_target" in changes:
        params["monthly_target"] = int(changes["iap_monthly_target"])
    return params
