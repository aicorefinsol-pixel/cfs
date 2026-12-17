"""Read-only resolution of an employee's KPI targets for a day, for the RM daily tracker
(docs/RM-DAILY-KPI-TRACKER-DESIGN.md, 24 Oct 2026).

The KRA engine is the source of truth and is reused, never re-implemented:
- the plan is the one `config_services.resolve_plan` gives for the month's LAST day (D9);
- the target is the employee's own override for the KPI in effect on that day (item G,
  `kra_engine.target_override_for`), else the plan line's target;
- working days come from the company calendar and the employee's joining / leaving dates
  (`kra_engine.eligible_working_days`, the function the engine multiplies per-day targets by).
A placeholder plan target is never treated as a live target. Nothing here writes anything."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from apps.calendars.services import is_working_day

from . import config_services, kra_engine
from .models import CalculationModel, ComponentSource, KPIWeight
from .services import _period_window, month_bounds

# target.state values
CONFIGURED = "CONFIGURED"
NO_ACTIVE_PLAN = "NO_ACTIVE_PLAN"
NOT_IN_PLAN = "NOT_IN_PLAN"
PLACEHOLDER = "PLACEHOLDER"
NO_TARGET_VALUE = "NO_TARGET_VALUE"

PER_WORKING_DAY = "PER_WORKING_DAY"
PER_MONTH = "PER_MONTH"


@dataclass(frozen=True)
class MetricTarget:
    state: str
    source: str | None = None  # "PLAN" or "OVERRIDE" when CONFIGURED
    override_id: int | None = None
    basis: str | None = None
    value: Decimal | None = None  # in the line's basis (per month or per working day)
    direction: str | None = None
    note: str = ""


@dataclass
class TargetSet:
    plan_state: str  # ACTIVE, NO_PLAN, AMBIGUOUS_ROLE or NOT_KRA
    plan_reason: str
    plan_name: str | None
    plan_version: int | None
    targets: dict = field(default_factory=dict)  # metric code -> MetricTarget
    period_start: date | None = None
    period_end: date | None = None

    def for_metric(self, code: str) -> MetricTarget:
        if self.plan_state != "ACTIVE":
            return MetricTarget(NO_ACTIVE_PLAN)
        return self.targets.get(code, MetricTarget(NOT_IN_PLAN))


def _metric_code(line) -> str:
    """The system metric that measures the line, exactly as the KRA engine reads it: a METRIC
    component's own code, else the KPI's code (kra_engine: `component.metric_code or
    line.kpi.metric_code`). A line with no METRIC component (task, HR or MIS-entered only) is
    not system-measured, so its target never sits next to a system actual (deep audit 24 Oct)."""
    for component in line.components.all():
        if component.source_type == ComponentSource.METRIC:
            return component.metric_code or line.kpi.metric_code or ""
    return ""


def resolve_targets(employee, day: date) -> TargetSet:
    """Every system-measured target of the employee's plan for `day`'s month."""
    period_start, period_end = month_bounds(day.year, day.month)
    resolution = config_services.resolve_plan(employee, period_end)  # D9
    if resolution.state == config_services.ResolutionState.AMBIGUOUS_ROLE:
        return TargetSet(
            "AMBIGUOUS_ROLE",
            resolution.reason,
            None,
            None,
            period_start=period_start,
            period_end=period_end,
        )
    if resolution.state != config_services.ResolutionState.RESOLVED:
        return TargetSet(
            "NO_PLAN",
            resolution.reason,
            None,
            None,
            period_start=period_start,
            period_end=period_end,
        )
    version = resolution.version
    if version.calculation_model != CalculationModel.KRA_POINTS:
        return TargetSet(
            "NOT_KRA",
            "The plan is a legacy weight assignment (no targets).",
            version.name,
            version.version,
            period_start=period_start,
            period_end=period_end,
        )
    result = TargetSet(
        "ACTIVE",
        resolution.reason,
        version.name,
        version.version,
        period_start=period_start,
        period_end=period_end,
    )
    lines = (
        KPIWeight.objects.filter(weight_version=version)
        .select_related("kpi")
        .prefetch_related("components")
        .order_by("position", "id")
    )
    for line in lines:
        code = _metric_code(line)
        if not code or code in result.targets:
            continue
        override = kra_engine.target_override_for(employee, line.kpi_id, period_end)
        direction = line.kpi.direction
        if override is not None:
            result.targets[code] = MetricTarget(
                CONFIGURED,
                "OVERRIDE",
                override.pk,
                line.target_basis,
                override.target_value,
                direction,
                override.reason,
            )
        elif line.target_is_placeholder:
            result.targets[code] = MetricTarget(
                PLACEHOLDER, basis=line.target_basis, direction=direction, note=line.target_note
            )
        elif line.target_value is None:
            result.targets[code] = MetricTarget(
                NO_TARGET_VALUE, basis=line.target_basis, direction=direction
            )
        else:
            result.targets[code] = MetricTarget(
                CONFIGURED,
                "PLAN",
                None,
                line.target_basis,
                line.target_value,
                direction,
                line.target_note,
            )
    return result


def employed_on(employee, day: date) -> bool:
    joined, left = employee.date_of_joining, getattr(employee, "date_of_leaving", None)
    return (joined is None or joined <= day) and (left is None or day <= left)


@dataclass(frozen=True)
class DayCalendar:
    is_working_day: bool
    employed: bool
    month_working_days: int  # company working days of the whole month
    eligible_month: int  # ... the employee is employed on (engine function)
    eligible_to_date: int  # ... from the 1st up to and including `day`


def day_calendar(employee, day: date) -> DayCalendar:
    from apps.calendars.services import working_days

    period_start, period_end = month_bounds(day.year, day.month)
    _, month_end = _period_window(period_start, period_end)
    _, day_end = _period_window(period_start, day)
    eligible_month, _, _ = kra_engine.eligible_working_days(
        employee, period_start, period_end, month_end
    )
    eligible_to_date, _, _ = kra_engine.eligible_working_days(employee, period_start, day, day_end)
    return DayCalendar(
        is_working_day=is_working_day(day),
        employed=employed_on(employee, day),
        month_working_days=len(working_days(period_start, period_end)),
        eligible_month=eligible_month,
        eligible_to_date=eligible_to_date,
    )


def monthly_target(target: MetricTarget, cal: DayCalendar) -> Decimal | None:
    if target.state != CONFIGURED:
        return None
    if target.basis == PER_WORKING_DAY:
        return target.value * cal.eligible_month
    return target.value


def target_to_date(target: MetricTarget, cal: DayCalendar) -> Decimal | None:
    """Per-working-day targets accumulate day by day; a per-month target is not pro-rated."""
    if target.state != CONFIGURED or target.basis != PER_WORKING_DAY:
        return None
    return target.value * cal.eligible_to_date
