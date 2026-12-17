"""Live KRA scoring preview (29 Oct 2026): an RM's measured actual next to the effective
target, achievement, benchmark score and points of each KPI line - computed by the KRA engine
itself, never by a second formula.

- Plan: the one config_services.resolve_plan gives for the month's LAST day (D9), exactly as the
  monthly calculation resolves it.
- Resolved KRA plan: kra_engine.evaluate (documented "no writes") over the month with the
  cutoff the monthly calculation would use (min(now, month end)); targets are the employee's
  approved override or the plan line's target, PER_WORKING_DAY targets multiplied by the
  eligible working days (company calendar, joining / leaving dates); achievement is
  direction-aware (metrics.achievement); score % is the line's benchmark rule; points =
  weight x score %. Nothing is stored.
- Never presented as official: `official` is always False. The official score is the stored
  MonthlyPerformance (calculated, reviewed and finalized by HR).
- Placeholder targets are never scored: a line whose plan target is still a placeholder shows
  TARGET_AWAITING_APPROVAL with no target value, achievement, score or points, and the month
  total is withheld (SCORE_PENDING). No placeholder flag is changed here.
- No resolved plan (no RM plan default, plan not ACTIVE, ambiguous role): the measured actuals
  are shown with PLAN_NOT_RESOLVED and the reason. For information only, the targets of the
  department's latest plan version are listed as reference (a placeholder's value is not shown)
  with no achievement, score or points.
"""

from decimal import Decimal
from fractions import Fraction

from django.utils import timezone

from . import config_services, kra_engine
from . import metrics as registry
from .models import (
    CalculationModel,
    ComponentSource,
    KPIPlanFamily,
    KPIWeight,
    KPIWeightVersion,
    WeightVersionStatus,
    scaled_points,
)
from .services import _period_window, month_bounds

# line status values
SCORED = "SCORED"
NOT_APPLICABLE = "NOT_APPLICABLE"
TARGET_AWAITING_APPROVAL = "TARGET_AWAITING_APPROVAL"
TARGET_MISSING = "TARGET_MISSING"
PLAN_NOT_RESOLVED = "PLAN_NOT_RESOLVED"
NOT_IN_PLAN = "NOT_IN_PLAN"
# target state values
APPROVED = "APPROVED"
OVERRIDE = "OVERRIDE"
PLACEHOLDER = "PLACEHOLDER"
MISSING = "MISSING"
REFERENCE_ONLY = "REFERENCE_ONLY"
# month total state
TOTAL_PREVIEW = "PREVIEW"
TOTAL_PENDING = "SCORE_PENDING"
TOTAL_UNAVAILABLE = "NOT_AVAILABLE"

PREVIEW_NOTE = (
    "Live preview, measured now with the KRA engine. It is not your official KRA score: the "
    "official score is the stored monthly record calculated, reviewed and finalized by HR."
)


def _num(value):
    if value is None:
        return None
    return str(round(float(Fraction(value)), 4))


def _dec(value, places="0.0001"):
    if value is None:
        return None
    return str(Decimal(value).quantize(Decimal(places)))


def _metric_code(line) -> str:
    for component in line.components.all():
        if component.source_type == ComponentSource.METRIC:
            return component.metric_code or line.kpi.metric_code or ""
    return ""


def _plan_block(resolution, version, reference=None) -> dict:
    return {
        "state": resolution.state,
        "source": resolution.source,
        "reason": resolution.reason,
        "configuration": version.configuration if version else None,
        "version": version.version if version else None,
        "version_status": version.status if version else None,
        "effective_from": version.effective_from if version else None,
        "reference": (
            {
                "configuration": reference.configuration,
                "version": reference.version,
                "status": reference.status,
                "effective_from": reference.effective_from,
            }
            if reference is not None
            else None
        ),
    }


def _reference_version(employee, period_end):
    """The department's plan version shown for reference when no plan resolves: an ACTIVE
    version covering the month if one exists, else the latest version of the family."""
    families = list(
        KPIPlanFamily.objects.filter(department_id=employee.department_id).values_list(
            "code", flat=True
        )
    )
    if not families:
        return None
    qs = KPIWeightVersion.objects.filter(
        configuration__in=families, calculation_model=CalculationModel.KRA_POINTS
    )
    covering = (
        qs.filter(status=WeightVersionStatus.ACTIVE, effective_from__lte=period_end)
        .exclude(effective_to__lt=period_end)
        .order_by("-version")
        .first()
    )
    return covering or qs.order_by("-effective_from", "-version").first()


def _line_base(line, metric_code, unit) -> dict:
    return {
        "kpi": line.kpi.code,
        "metric_code": metric_code,
        "weight": _dec(line.weight, "0.01"),
        "unit": line.kpi.unit or unit,
        "direction": line.kpi.direction,
        "basis": line.target_basis,
    }


def _empty_score() -> dict:
    return {"achievement_pct": None, "score_pct": None, "points": None}


def _reference_lines(employee, version, period_start, period_end, cutoff, actuals) -> dict:
    """Targets of a plan version that does NOT apply to the employee: shown for reference, never
    scored. A placeholder's value is withheld."""
    days = None
    out = {}
    for line in (
        KPIWeight.objects.filter(weight_version=version)
        .select_related("kpi")
        .prefetch_related("components")
        .order_by("position", "id")
    ):
        code = _metric_code(line)
        if not code:
            continue
        target = {
            "state": REFERENCE_ONLY,
            "source": "PLAN",
            "value": None,
            "effective": None,
            "placeholder": line.target_is_placeholder,
            "eligible_working_days": None,
        }
        if not line.target_is_placeholder and line.target_value is not None:
            target["value"] = _dec(line.target_value)
            if line.target_basis == "PER_WORKING_DAY":
                if days is None:
                    days = kra_engine.eligible_working_days(
                        employee, period_start, period_end, cutoff
                    )[0]
                target["eligible_working_days"] = days
            target["effective"] = _num(
                registry.effective_target(line.target_value, line.target_basis, days)
            )
        value = actuals.get(code)
        out[code] = {
            **_line_base(line, code, None),
            "target": target,
            **_empty_score(),
            "status": PLAN_NOT_RESOLVED,
            "status_reason": (
                "Target awaiting approval (placeholder)."
                if line.target_is_placeholder
                else "This plan version does not apply to you for this month."
            ),
            "actual": _num(value.actual) if value is not None else None,
            "na_reason": value.na_reason if value is not None else "",
        }
    return out


def month_preview(employee, year: int, month: int, now=None) -> dict:
    """The live preview for one employee and month (read-only)."""
    now = now or timezone.now()
    period_start, period_end = month_bounds(year, month)
    start, end = _period_window(period_start, period_end)
    cutoff = min(now, end)
    body = {
        "official": False,
        "note": PREVIEW_NOTE,
        "cutoff": cutoff,
        "provisional": cutoff < end,
        "plan": None,
        "lines": [],
        "total": {
            "state": TOTAL_UNAVAILABLE,
            "reason": "",
            "points_before_deductions": None,
            "applicable_max": None,
            "scaled_before_deductions": None,
            "band": None,
        },
    }
    if now < start:
        body["total"]["reason"] = "The month has not started."
        return body
    resolution = config_services.resolve_plan(employee, period_end)  # D9
    version = resolution.version
    resolved = (
        resolution.state == config_services.ResolutionState.RESOLVED
        and version is not None
        and version.calculation_model == CalculationModel.KRA_POINTS
    )
    if not resolved:
        reference = _reference_version(employee, period_end)
        body["plan"] = _plan_block(resolution, version, reference)
        if version is not None and version.calculation_model != CalculationModel.KRA_POINTS:
            body["plan"]["reason"] = "The plan is a legacy weight assignment (no targets)."
        ctx = registry.MetricContext(
            employee=employee,
            period_start=period_start,
            period_end=period_end,
            start=start,
            end=end,
            cutoff=cutoff,
            now=now,
        )
        actuals = {
            item["code"]: registry.compute(item["code"], ctx)
            for item in registry.catalogue()
            if item["code"].startswith("RM_")
        }
        lines = (
            _reference_lines(employee, reference, period_start, period_end, cutoff, actuals)
            if reference is not None
            else {}
        )
        for item in registry.catalogue():
            code = item["code"]
            if not code.startswith("RM_"):
                continue
            row = lines.get(code) or {
                "kpi": None,
                "metric_code": code,
                "weight": None,
                "unit": item["unit"],
                "direction": None,
                "basis": None,
                "target": {
                    "state": MISSING,
                    "source": None,
                    "value": None,
                    "effective": None,
                    "placeholder": False,
                    "eligible_working_days": None,
                },
                **_empty_score(),
                "status": PLAN_NOT_RESOLVED,
                "status_reason": "",
                "actual": _num(actuals[code].actual),
                "na_reason": actuals[code].na_reason,
            }
            row["label"] = item["label"]
            row["metric_unit"] = item["unit"]
            body["lines"].append(row)
        body["total"]["reason"] = "No KRA plan applies to you for this month: " + resolution.reason
        return body

    body["plan"] = _plan_block(resolution, version)
    results = kra_engine.evaluate(
        employee, version, period_start, period_end, cutoff, previous_manual={}, now=now
    )
    catalogue = {item["code"]: item for item in registry.catalogue()}
    pending = []
    total, applicable_max = Decimal("0"), Decimal("0")
    for item in results:
        line = item["line"]
        code = _metric_code(line)
        if not code:
            continue  # not a system-measured line: no live actual to show
        measured = item["measured"] or {}
        info = measured.get("target_info") or {}
        source = info.get("source") or "PLAN"
        placeholder = line.target_is_placeholder and source == "PLAN"
        target = {
            "state": (
                PLACEHOLDER
                if placeholder
                else OVERRIDE
                if source == "OVERRIDE"
                else MISSING
                if measured.get("target") is None
                else APPROVED
            ),
            "source": source,
            "placeholder": placeholder,
            "value": None if placeholder else info.get("value"),
            "effective": None if placeholder else _num(measured.get("target")),
            "eligible_working_days": info.get("eligible_working_days"),
        }
        na_reason = next((o.na_reason for o in item["outcomes"] if o.na_reason), "")
        row = {
            **_line_base(line, code, catalogue.get(code, {}).get("unit")),
            "label": line.label,
            "metric_unit": catalogue.get(code, {}).get("unit"),
            "target": target,
            "actual": _num(measured.get("actual")),
            "na_reason": "" if item["achievement"] is not None else na_reason,
            "pending_cases": (measured.get("detail") or {}).get("pending")
            if isinstance((measured.get("detail") or {}).get("pending"), int)
            else None,
            **_empty_score(),
            "status_reason": "",
        }
        if placeholder:
            row["status"] = TARGET_AWAITING_APPROVAL
            row["status_reason"] = "Target awaiting approval: score pending."
            pending.append(code)
        elif item["achievement"] is None:
            if na_reason == kra_engine.NA.TARGET_MISSING:
                row["status"] = TARGET_MISSING
                pending.append(code)
            else:
                row["status"] = NOT_APPLICABLE
        else:
            row["status"] = SCORED
            row["achievement_pct"] = _num(item["achievement"])
            row["score_pct"] = _dec(item["score_pct"], "0.01")
            row["points"] = _dec(item["points"], "0.000001")
            total += item["points"]
            applicable_max += line.weight
        body["lines"].append(row)
    if pending:
        body["total"].update(
            state=TOTAL_PENDING,
            reason=(
                "Score pending: target awaiting approval or missing for " + ", ".join(pending) + "."
            ),
        )
    elif applicable_max:
        band = None
        if version.band_scheme_id:
            found = kra_engine.month_band(
                total, applicable_max, list(version.band_scheme.bands.all())
            )
            band = found.name if found else None
        body["total"].update(
            state=TOTAL_PREVIEW,
            reason="Before deductions; provisional while the month is running."
            if body["provisional"]
            else "Before deductions.",
            points_before_deductions=_dec(total, "0.000001"),
            applicable_max=_dec(applicable_max, "0.01"),
            scaled_before_deductions=_dec(scaled_points(total, applicable_max), "0.000001"),
            band=band,
        )
    else:
        body["total"]["reason"] = "No KPI line is applicable yet."
    return body
