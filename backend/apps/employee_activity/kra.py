"""The KRA tab: the month of the To date, exactly as the KRA engine reads it.

Nothing is calculated here. Targets, approved overrides, effective dates and actuals come from
`kra_preview.month_preview` (the engine's own evaluation, which writes nothing). The official
month, when HR has calculated one, is read from `MonthlyPerformance`. A line the system cannot
measure keeps its reason instead of a number."""

from datetime import timedelta

from apps.core.timeutils import to_ist
from apps.performance import config_services, daily_progress, kra_preview
from apps.performance.models import (
    CalculationModel,
    ComponentSource,
    EmployeeTargetOverride,
    KPIWeight,
    MonthlyPerformance,
    TargetOverrideStatus,
)
from apps.performance.services import month_bounds

MEASURED_BY = {
    ComponentSource.METRIC: "System records",
    ComponentSource.RESPONSIBILITY_TASKS: "Duties completed on time",
    ComponentSource.MANUAL_ENTRY: "Scored by HR",
    ComponentSource.MANUAL_ACTUAL: "Entered by MIS with evidence",
}
NOT_MEASURED = {
    ComponentSource.RESPONSIBILITY_TASKS: "Scored when HR calculates the month.",
    ComponentSource.MANUAL_ENTRY: "HR scores this after the month is calculated.",
    ComponentSource.MANUAL_ACTUAL: "The actual is entered monthly by MIS.",
}
REASONS = {
    "HR_RULES_NOT_CONFIRMED": "Waiting for the HR scoring rules to be confirmed.",
    "NO_APPROVED_SUBMISSION": "No approved monthly submission yet.",
    "NO_IAP_HELD": "No IAP held this month.",
    "NO_QUALIFIED_LEADS": "No qualified leads this month.",
    "NO_COMMON_TARGET": "No company target is set for this quarter.",
    "BEFORE_FIRST_QUARTER": "Before the first measured quarter.",
    "TARGET_MISSING": "No target is set.",
    "NO_ELIGIBLE_WORKING_DAYS": "No completed working day yet.",
}
NOT_CONFIGURED = "Target not configured"
CUTOFF_NOTE = (
    "Actuals cover the KRA month up to the calculated-through date. They do not stop at the "
    "selected To date."
)


def _reason(code: str) -> str:
    return REASONS.get(code, "Nothing to measure yet this month.") if code else ""


def _overrides(employee, last) -> dict:
    """{kpi id: the approved override in effect on the month's last day}, the engine's rule."""
    rows = (
        EmployeeTargetOverride.objects.filter(
            employee=employee, effective_from__lte=last, status=TargetOverrideStatus.APPROVED
        )
        .exclude(effective_to__lt=last)
        .order_by("effective_from", "id")
    )
    return {r.kpi_id: r for r in rows}


def _line(line, measured, override, score) -> dict:
    sources = [c.source_type for c in line.components.all()]
    source = ComponentSource.METRIC if measured else (sources[0] if sources else None)
    out = {
        "code": line.kpi.code,
        "name": line.display_name or line.kpi.name,
        "weight": float(line.weight),
        "unit": line.kpi.unit or "",
        "lower_is_better": line.kpi.direction == "LOWER",
        "basis": line.get_target_basis_display(),
        "measured_by": MEASURED_BY.get(source, "Not configured"),
        "target": None,
        "target_to_date": None,
        "target_source": None,
        "override_from": None,
        "override_to": None,
        "actual": None,
        "achievement_pct": None,
        "reason": NOT_MEASURED.get(source, "No measurement is configured."),
        "official_points": None,
    }
    if measured:
        target = measured["target"]
        overridden = target["source"] == "OVERRIDE" and override is not None
        out.update(
            unit=measured["unit"] or "",
            target=_number(target["value"]),
            target_to_date=_number(target["effective"]),
            actual=_number(measured["actual"]),
            achievement_pct=_number(measured["achievement_pct"]),
            reason=measured["status_reason"] or _reason(measured["na_reason"]),
        )
        if out["target"] is not None:
            out["target_source"] = "OVERRIDE" if overridden else "PLAN"
        elif not out["reason"]:
            out["reason"] = NOT_CONFIGURED
        if overridden:
            out.update(override_from=override.effective_from, override_to=override.effective_to)
    elif line.target_value is not None and not line.target_is_placeholder:
        # entered or scored by people: the target still applies, the actual arrives with the month
        out["target"] = float(override.target_value if override else line.target_value)
        out["target_source"] = "OVERRIDE" if override else "PLAN"
        if override:
            out.update(override_from=override.effective_from, override_to=override.effective_to)
    if score is not None:
        out["official_points"] = _number(score.final_points)
        if not measured:
            out["actual"] = _number(score.actual_value)
            out["achievement_pct"] = _number(score.achievement_pct)
            if out["achievement_pct"] is not None:
                out["reason"] = ""
    return out


def _last_day(cutoff):
    """The last day measured: a month ends at an exclusive midnight."""
    return to_ist(cutoff - timedelta(microseconds=1)).date() if cutoff else None


def _number(value) -> float | None:
    return None if value is None else float(value)


def month_of(activity, viewer) -> dict:
    """The KRA of the month containing the To date (this month when that date is still ahead)."""
    day = min(activity.last, to_ist(activity.now).date())
    first, last = month_bounds(day.year, day.month)
    body = {
        "month": first,
        "cutoff": None,
        "cutoff_date": None,
        "plan": None,
        "plan_reason": "",
        "provisional": last >= to_ist(activity.now).date(),
        "official": None,
        "lines": [],
    }
    employee = activity.employee
    # the monthly KRA's own reading scope decides, as on the Performance screens
    if not daily_progress.read_scope(viewer).filter(pk=employee.pk).exists():
        return {**body, "plan_reason": "This employee's KRA is outside your access."}
    resolution = config_services.resolve_plan(employee, last)
    version = resolution.version
    if (
        resolution.state != config_services.ResolutionState.RESOLVED
        or version.calculation_model != CalculationModel.KRA_POINTS
    ):
        return {**body, "plan_reason": "No KRA plan applies to this employee for this month."}
    official = MonthlyPerformance.objects.filter(
        employee=employee,
        year=day.year,
        month=day.month,
        calculation_model=CalculationModel.KRA_POINTS,
    ).first()
    scores = {s.kpi_id: s for s in official.kpi_scores.all()} if official else {}
    preview = kra_preview.month_preview(employee, day.year, day.month, now=activity.now)
    # the engine's own end of measurement: now, or the end of the month
    body["cutoff"], body["cutoff_date"] = preview["cutoff"], _last_day(preview["cutoff"])
    measured = {line["kpi"]: line for line in preview["lines"]}
    overrides = _overrides(employee, last)
    lines = (
        KPIWeight.objects.filter(weight_version=version)
        .select_related("kpi")
        .prefetch_related("components")
        .order_by("position", "id")
    )
    body["plan"] = f"{version.name} v{version.version}"
    body["lines"] = [
        _line(x, measured.get(x.kpi.code), overrides.get(x.kpi_id), scores.get(x.kpi_id))
        for x in lines
    ]
    if official is not None:
        body["official"] = {
            "status": official.get_status_display(),
            "final_total": _number(official.final_total),
            "maximum": _number(official.max_points_applicable),
            "band": official.band_name or "",
            "cutoff_date": _last_day(official.cutoff_at),
        }
    return body
