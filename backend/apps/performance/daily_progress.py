"""Daily Progress (Nov 2026): one employee's day and month-to-date progress against the approved
monthly KRA targets. Backend only; adapted selectively from the friend-project pack.

A READ MODEL. It creates, completes and moves nothing: no task, no monthly KRA record
(MonthlyPerformance and its breakdown), no target, weight, scoring band or leave record is read
for writing. Its only persisted data are the employee's own remarks (DailyProgressRemark) and the
append-only day-close snapshots (DailyProgressRecord).

THE FORMULA (owner-approved; pure code in daily_formula.py). For an additive numeric KPI (a count
or an amount that accumulates over the month) with an approved monthly target T:
    weight(date)       1 ordinary eligible working day; 0.5 approved half-day leave; 0 approved
                       full-day leave, weekend, company holiday, or a date the employee is not
                       employed; pending / rejected / withdrawn leave reduces NOTHING
    units              = sum of the weights over the month
    daily target       = T / units x weight(date)
    month-to-date goal = T / units x (units from the month start through the date)
    achievement        = verified actual / target (the day, and the month to date)
No eligible units: status NO_ELIGIBLE_UNITS (not applicable), never a division by zero.

WHERE EVERYTHING COMES FROM (all reused, nothing re-implemented):
- T: target_resolution.resolve_targets - the plan line's target or the employee's APPROVED
  override, exactly as the monthly KRA engine reads it (kra_engine.target_override_for); a
  per-working-day line's monthly figure is target x kra_engine.eligible_working_days (the engine's
  own multiplication). Placeholder / missing targets are reported, never guessed.
- Actuals: the registered metric functions (metrics.compute) over a one-day window and a
  month-to-date window - the verified business records the monthly KRA already uses.
- Calendar: leave.services.load_calendar_facts (the single COMPANY calendar: weekly offs,
  non-working Saturdays, holidays, special working days). There is NO per-employee calendar in the
  system; the employee-specific parts are the joining / leaving dates and the leave below.
- Approved leave: leave.LeaveRequestDay rows in status RESERVED or TAKEN (the Leave module's
  approved days; FULL = 1, FIRST_HALF / SECOND_HALF = 0.5 each) and the legacy performance
  ApprovedLeave rows the monthly KRA uses (whole days). Per date the larger reduction applies (they
  are never added), capped at one day. REQUESTED / REJECTED / WITHDRAWN / RELEASED days are not
  approved and reduce nothing.

SUPPORTED vs UNSUPPORTED KPIs. Supported: system metrics in INR or COUNT, higher-is-better, with a
truthful one-day value (metrics.rm DAY_MEASURABLE): R01-R04, R08, R11, R12. Reported as
UNSUPPORTED with the reason, existing semantics untouched, no daily formula invented:
percentages / ratios (R09, R15 ...), month-only measures (R05, R06, R07, R10, R13, R14, R16: the
reasons from metrics.rm MONTH_ONLY_REASON), lower-is-better measures, and lines scored from task
credits, MIS-entered actuals or HR entries.

SNAPSHOTS AND RETROACTIVE CHANGES. Closing a past date (capture_day, the nightly command / task)
writes revision 1 of DailyProgressRecord: the calculation inputs (formula version, plan version,
monthly targets and their source, the weight of every date of the month with the calendar class and
the leave facts used, eligible units, calendar digest) and the results with their source records.
A closed snapshot is never changed (database trigger: no UPDATE, no DELETE). If leave is approved
retroactively or a source record changes later, the LIVE view shows the current values and flags
`closed_snapshot.differs` with the list of differences; nothing is rewritten. A correction is a new
revision that supersedes the old one, only by an explicit request with a reason
(append_correction, audited) and only while the live figures really differ. Closing is idempotent.

REMARKS. Only the employee, for their own day, on a KPI line of that date's plan; audited; stale
edits are refused (optimistic version); locked once the month's KRA is FINALIZED.

ACCESS (mirrors the monthly KRA): everyone sees their own day; the other employees only for the
KRA readers (HR, Admin, Boss: perms.REVIEW_READERS) within org.visible_employees. The Operations
Manager and everyone else see nobody else's; a person outside the scope answers 404.
"""

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from fractions import Fraction

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status

from apps.audit.models import AuditLog
from apps.audit.services import record
from apps.core.errors import AppError, ConflictError, FieldValidationError
from apps.core.timeutils import ist_datetime, to_ist
from apps.leave import services as leave_services
from apps.leave import snapshots as leave_snapshots
from apps.leave.models import DayStatus, LeaveRequestDay

from . import config_services, kra_engine, perms
from . import metrics as registry
from . import target_resolution as tr
from .daily_formula import (
    FORMULA_VERSION,
    OK,
    ZERO,
    DayWeight,
    compute_kpi_day,
    text,
    units_through,
    weight_for,
)
from .metrics.rm import DAY_MEASURABLE, MONTH_ONLY_REASON
from .models import (
    ApprovedLeave,
    ComponentSource,
    DailyProgressRecord,
    DailyProgressRemark,
    KPIWeight,
    MonthlyPerformance,
    PerformanceStatus,
    TaskOutcome,
)
from .services import _period_window, month_bounds

logger = logging.getLogger(__name__)

ADDITIVE_UNITS = ("INR", "COUNT")
APPROVED_LEAVE_DAY_STATUSES = (DayStatus.RESERVED, DayStatus.TAKEN)
EARLIEST_DATE = date(2020, 1, 1)
MAX_REMARK = 2000
PLACES = 6  # amounts, targets, weights; percentages use 4 (display / serialization only)
PCT = 4
TASK_CREDIT_FORMULA_VERSION = "daily-task-credit/1"

SUPPORTED = "SUPPORTED"
UNSUPPORTED = "UNSUPPORTED"
TARGET_NOT_CONFIGURED = "TARGET_NOT_CONFIGURED"
ACTUAL_NOT_AVAILABLE = "ACTUAL_NOT_AVAILABLE"

# Unsupported reason codes
MONTH_ONLY = "MONTH_ONLY_MEASURE"
NOT_ADDITIVE = "NOT_ADDITIVE_RATIO_OR_PERCENT"
LOWER_IS_BETTER = "LOWER_IS_BETTER"
TASK_CREDITS = "TASK_CREDIT_KPI"
MIS_ACTUAL = "MIS_ENTERED_ACTUAL"
HR_ENTRY = "HR_ENTERED_SCORE"
NO_SYSTEM_METRIC = "NO_SYSTEM_METRIC"
UNKNOWN_METRIC = "UNKNOWN_METRIC"


class NotInDailyProgress(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_in_daily_progress"
    message = "No employee record is linked to this login."


class ItemNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


class RemarkForbidden(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "remark_own_day_only"
    message = "Only the employee can write a remark on their own daily progress."


class CorrectionNotAllowed(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "correction_actor_not_allowed"
    message = "Only an active person with monthly performance authority can correct a day."


# --- the weights of a month -----------------------------------------------------------------------


@dataclass
class MonthWeights:
    employee_id: int
    year: int
    month: int
    calendar_code: str
    calendar_digest: str
    weights: list = field(default_factory=list)  # [DayWeight], every date of the month
    leave_facts: list = field(default_factory=list)  # the approved leave used, as plain dicts


def approved_leave_reductions(employee, first: date, last: date) -> tuple[dict, list]:
    """({date: leave reduction 0..1}, [leave facts]) of the employee within [first, last].
    Only APPROVED leave counts (see the module docstring); never any other state."""
    legacy: dict = {}
    app: dict = {}
    facts: list = []
    legacy_rows = ApprovedLeave.objects.filter(
        employee=employee, cancelled_at__isnull=True, start_date__lte=last, end_date__gte=first
    ).order_by("start_date", "id")
    for row in legacy_rows:
        start, end = max(row.start_date, first), min(row.end_date, last)
        facts.append(
            {
                "source": "PERFORMANCE_APPROVED_LEAVE",
                "id": row.pk,
                "start": row.start_date.isoformat(),
                "end": row.end_date.isoformat(),
                "reduction": "1",
            }
        )
        day = start
        while day <= end:
            legacy[day] = Decimal("1")
            day += timedelta(days=1)
    day_rows = LeaveRequestDay.objects.filter(
        employee=employee,
        status__in=APPROVED_LEAVE_DAY_STATUSES,
        leave_date__gte=first,
        leave_date__lte=last,
    ).order_by("leave_date", "slot", "id")
    for row in day_rows:
        app[row.leave_date] = app.get(row.leave_date, ZERO) + row.days
        facts.append(
            {
                "source": "LEAVE_REQUEST_DAY",
                "id": row.pk,
                "request_id": row.request_id,
                "date": row.leave_date.isoformat(),
                "slot": row.slot,
                "status": row.status,
                "reduction": format(row.days, "f"),
            }
        )
    reductions = {
        day: min(Decimal("1"), max(legacy.get(day, ZERO), app.get(day, ZERO)))
        for day in set(legacy) | set(app)
    }
    return reductions, facts


def month_weights(employee, year: int, month: int, calendar_code: str = "COMPANY") -> MonthWeights:
    """The weight of every date of the month for this employee (see daily_formula.weight_for)."""
    first, last = month_bounds(year, month)
    facts = leave_services.load_calendar_facts(calendar_code)
    digest = leave_snapshots.calendar_payload(facts, first, last)["digest"]
    reductions, leave_facts = approved_leave_reductions(employee, first, last)
    result = MonthWeights(employee.pk, year, month, facts.code, digest, [], leave_facts)
    day = first
    while day <= last:
        weight, kind = weight_for(
            employed=tr.employed_on(employee, day),
            calendar_working=facts.is_working_day(day),
            leave_reduction=reductions.get(day, ZERO),
        )
        result.weights.append(DayWeight(day, weight, kind, facts.classify(day)))
        day += timedelta(days=1)
    return result


# --- classifying a plan line ----------------------------------------------------------------------


def unsupported_reason(line, metric_code: str) -> tuple[str, str] | None:
    """(reason code, reason) when the line has no daily formula, else None (supported)."""
    if not metric_code:
        sources = {c.source_type for c in line.components.all()}
        if ComponentSource.RESPONSIBILITY_TASKS in sources:
            return TASK_CREDITS, (
                "Scored from task credits in the monthly KRA; there is no approved daily formula."
            )
        if ComponentSource.MANUAL_ACTUAL in sources:
            return MIS_ACTUAL, "The actual is entered monthly by MIS; there is no daily actual."
        if ComponentSource.MANUAL_ENTRY in sources:
            return HR_ENTRY, "Scored by HR for the month; there is no daily value."
        return NO_SYSTEM_METRIC, "No system metric measures this line."
    unit = registry.unit_of(metric_code)
    if unit is None:
        return UNKNOWN_METRIC, "The metric is not registered."
    if metric_code not in DAY_MEASURABLE:
        return MONTH_ONLY, MONTH_ONLY_REASON.get(metric_code, "Measured for the month only.")
    if unit not in ADDITIVE_UNITS:
        return NOT_ADDITIVE, (
            "A ratio / percentage is not additive: it has no daily share of a monthly target; "
            "the monthly KRA semantics are unchanged."
        )
    if line.kpi.direction != "HIGHER":
        return LOWER_IS_BETTER, (
            "A lower-is-better measure has no cumulative daily target; the monthly semantics "
            "are unchanged."
        )
    return None


# --- computing a day ------------------------------------------------------------------------------


def _decimal(value: Fraction | None) -> Decimal | None:
    if value is None:
        return None
    return Decimal(value.numerator) / Decimal(value.denominator)


def _safe(value):
    """JSON-safe copy of a metric's evidence (Decimal / Fraction / date to text)."""
    if isinstance(value, (Fraction, Decimal)):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_safe(v) for v in value]
    return value


def _context(employee, first: date, last: date, now: datetime):
    start, end = _period_window(first, last)
    return registry.MetricContext(
        employee=employee,
        period_start=first,
        period_end=last,
        start=start,
        end=end,
        cutoff=min(now, end),
        now=now,
    )


@dataclass
class Computed:
    """What the formula gives for one employee and date, before remarks and snapshots."""

    view: dict
    inputs: dict
    results: dict

    @property
    def has_plan(self) -> bool:
        return self.view["plan"]["state"] == "ACTIVE"

    @property
    def digest(self) -> str:
        return digest_of(self.inputs, self.results)


def digest_of(inputs: dict, results: dict) -> str:
    body = json.dumps(
        {"inputs": inputs, "results": results}, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(body.encode()).hexdigest()


def _target_block(target, monthly: Decimal | None) -> dict:
    return {
        "state": target.state,
        "source": target.source,
        "override_id": target.override_id,
        "basis": target.basis,
        "value": text(target.value, PLACES),
        "monthly_target": text(monthly, PLACES),
        "note": target.note,
    }


def _line_header(line, code: str) -> dict:
    return {
        "kpi_id": line.kpi_id,
        "kpi_code": line.kpi.code,
        "kpi_name": line.kpi.name,
        "metric_code": code,
    }


def _plan_lines(version):
    return (
        KPIWeight.objects.filter(weight_version=version)
        .select_related("kpi")
        .prefetch_related("components")
        .order_by("position", "id")
    )


def _is_task_credit_line(line) -> bool:
    """A task-credit line consists entirely of responsibility-task components."""
    components = list(line.components.all())
    return bool(components) and all(
        component.source_type == ComponentSource.RESPONSIBILITY_TASKS for component in components
    )


def _task_credit_window(item, day: date, *, month_to_date: bool) -> tuple[dict, list]:
    """Use the KRA engine's classified credits for one day or month-to-date."""
    component_rows = []
    parts = []
    source_records = []

    for outcome in item["outcomes"]:
        component = outcome.component
        selected = []

        for credit_row in outcome.rows:
            business_day = credit_row.business_date
            if business_day is None:
                continue

            included = business_day <= day if month_to_date else business_day == day
            if not included:
                continue

            selected.append(credit_row)
            source_records.append(
                {
                    "component_id": component.pk,
                    "task_id": credit_row.task_id,
                    "occurrence_id": credit_row.occurrence_id,
                    "business_date": business_day.isoformat(),
                    "reference": credit_row.reference,
                    "outcome": credit_row.outcome,
                    "na_reason": credit_row.na_reason,
                    "credit": text(credit_row.credit, PLACES),
                    "deadline_at": (
                        credit_row.deadline_at.isoformat() if credit_row.deadline_at else None
                    ),
                    "completed_at": (
                        credit_row.completed_at.isoformat() if credit_row.completed_at else None
                    ),
                }
            )

        applicable = [row for row in selected if row.applicable]
        achievement = kra_engine.component_achievement(selected)
        parts.append((component.pk, component.contribution_share, achievement))

        earned = sum(
            (row.credit for row in applicable if row.credit is not None),
            ZERO,
        )

        component_rows.append(
            {
                "component_id": component.pk,
                "label": (
                    component.label
                    or (component.responsibility.name if component.responsibility else "")
                    or item["line"].kpi.name
                ),
                "contribution_share": text(component.contribution_share, PCT),
                "normalized_share": None,
                "task_count": len(selected),
                "applicable_count": len(applicable),
                "on_time_count": sum(row.outcome == TaskOutcome.ON_TIME for row in selected),
                "late_count": sum(row.outcome == TaskOutcome.LATE for row in selected),
                "overdue_count": sum(row.outcome == TaskOutcome.OVERDUE for row in selected),
                "excluded_count": sum(not row.applicable for row in selected),
                "earned_credit": text(earned, PLACES) if applicable else None,
                "achievement_pct": text(_decimal(achievement), PCT),
            }
        )

    achievement, normalized = kra_engine.kpi_achievement(parts)

    for component_row in component_rows:
        share = normalized.get(component_row["component_id"])
        component_row["normalized_share"] = (
            text(_decimal(share), PCT) if share is not None else None
        )

    score_pct = (
        kra_engine.score_pct(item["line"].scoring_rule, achievement)
        if achievement is not None
        else None
    )

    summary = {
        "achievement_pct": text(_decimal(achievement), PCT),
        "score_pct": text(score_pct, PCT),
        "components": component_rows,
    }

    source_records.sort(
        key=lambda row: (
            row["business_date"],
            row["component_id"],
            row["task_id"] or 0,
            row["occurrence_id"] or 0,
        )
    )
    return summary, source_records


def _task_credit_row(item, day: date) -> dict:
    """Daily and month-to-date task credit, retaining KRA scoring and source evidence."""
    line = item["line"]
    daily, daily_sources = _task_credit_window(item, day, month_to_date=False)
    mtd, mtd_sources = _task_credit_window(item, day, month_to_date=True)

    status_text = (
        "CALCULATED"
        if daily["achievement_pct"] is not None or mtd["achievement_pct"] is not None
        else "NO_APPLICABLE_TASKS"
    )

    view_row = {
        "kpi_id": line.kpi_id,
        "kpi_code": line.kpi.code,
        "kpi_name": line.kpi.name,
        "metric_code": "",
        "support": "TASK_CREDITS",
        "status": status_text,
        "daily": daily,
        "month_to_date": mtd,
    }

    result_row = {
        **view_row,
        "evidence": {
            "daily": daily_sources,
            "month_to_date": mtd_sources,
        },
    }
    return {"view": view_row, "result": result_row}


def compute_day(employee, day: date, now: datetime | None = None) -> Computed:
    """Everything the daily view shows for `employee` on `day`, with no writes."""
    now = now or timezone.now()
    today = to_ist(now).date()
    if day > today:
        raise FieldValidationError(
            fields={"date": ["Daily progress is not available for future dates."]}
        )
    if day < EARLIEST_DATE:
        raise FieldValidationError(fields={"date": [f"Use a date from {EARLIEST_DATE}."]})
    first, last = month_bounds(day.year, day.month)
    targets = tr.resolve_targets(employee, day)
    plan = {
        "state": targets.plan_state,
        "name": targets.plan_name,
        "version": targets.plan_version,
        "reason": targets.plan_reason,
    }
    view = {
        "date": day.isoformat(),
        "is_today": day == today,
        "formula_version": FORMULA_VERSION,
        "employee": {
            "id": employee.pk,
            "full_name": employee.full_name,
            "department": employee.department.code,
        },
        "plan": plan,
        "calendar": None,
        "kpis": [],
        "task_kpis": [],
        "unsupported_kpis": [],
        "generated_at": now.isoformat(),
    }
    inputs = {"formula_version": FORMULA_VERSION, "date": day.isoformat(), "plan": plan}
    results = {"kpis": [], "task_kpis": [], "unsupported": []}
    if targets.plan_state != "ACTIVE":
        return Computed(view, inputs, results)
    resolution = config_services.resolve_plan(employee, last)
    version = resolution.version
    plan["version_id"] = inputs["plan"]["version_id"] = version.pk
    month = month_weights(employee, day.year, day.month)
    weights = month.weights
    today_weight = next(w for w in weights if w.day == day)
    view["calendar"] = {
        "calendar_code": month.calendar_code,
        "is_working_day": today_weight.kind not in ("NON_WORKING_DAY", "NOT_EMPLOYED"),
        "day_kind": today_weight.kind,
        "calendar_class": today_weight.calendar_class,
        "weight": text(today_weight.weight, PLACES),
        "total_eligible_units": text(sum((w.weight for w in weights), ZERO), PLACES),
        "cumulative_units": text(units_through(weights, day), PLACES),
        "leave_on_date": [f for f in month.leave_facts if _fact_on(f, day)],
    }
    inputs.update(
        calendar_code=month.calendar_code,
        calendar_digest=month.calendar_digest,
        day_weights=[
            {
                "date": w.day.isoformat(),
                "weight": text(w.weight, PLACES),
                "kind": w.kind,
                "calendar_class": w.calendar_class,
            }
            for w in weights
        ],
        leave_facts=month.leave_facts,
        total_eligible_units=view["calendar"]["total_eligible_units"],
        kpi_targets=[],
    )
    _, month_end = _period_window(first, last)
    eligible_month, _, _ = kra_engine.eligible_working_days(employee, first, last, month_end)
    cal = tr.DayCalendar(
        is_working_day=today_weight.kind not in ("NON_WORKING_DAY", "NOT_EMPLOYED"),
        employed=tr.employed_on(employee, day),
        month_working_days=0,
        eligible_month=eligible_month,
        eligible_to_date=0,
    )
    day_ctx = _context(employee, day, day, now)
    mtd_ctx = _context(employee, first, day, now)

    lines = list(_plan_lines(version))
    task_lines = [line for line in lines if _is_task_credit_line(line)]
    task_line_ids = {line.kpi_id for line in task_lines}
    task_items = {}
    task_error = None

    if task_line_ids:
        inputs["task_credit_formula_version"] = TASK_CREDIT_FORMULA_VERSION
        inputs["task_credit_kpi_ids"] = sorted(task_line_ids)
        try:
            # Evaluate at the selected day's cutoff. Do not let a later completion
            # change the result of an earlier business day.
            task_items = {
                item["line"].kpi_id: item
                for item in kra_engine.evaluate(
                    employee,
                    version,
                    first,
                    last,
                    mtd_ctx.cutoff,
                    {},
                    mtd_ctx.cutoff,
                    kpi_ids=task_line_ids,
                )
            }
        except kra_engine.VerificationConfigurationError as exc:
            task_error = str(exc)
            logger.warning(
                "Daily task-credit calculation refused for employee %s on %s: %s",
                employee.pk,
                day,
                exc,
            )

    for line in lines:
        code = tr._metric_code(line)
        header = _line_header(line, code)

        if line.kpi_id in task_line_ids:
            task_item = task_items.get(line.kpi_id)
            if task_error or task_item is None:
                reason = task_error or "The KRA engine returned no task-credit result."
                row = {
                    **header,
                    "support": UNSUPPORTED,
                    "reason_code": "TASK_CREDIT_CONFIGURATION",
                    "reason": reason,
                    "target": None,
                }
                view["unsupported_kpis"].append(row)
                results["unsupported"].append(
                    {
                        "kpi_code": row["kpi_code"],
                        "reason_code": row["reason_code"],
                        "reason": row["reason"],
                    }
                )
            else:
                row = _task_credit_row(task_item, day)
                view["task_kpis"].append(row["view"])
                results["task_kpis"].append(row["result"])
            continue

        why = unsupported_reason(line, code)
        if why is not None:
            target = targets.for_metric(code) if code else None
            row = {
                **header,
                "support": UNSUPPORTED,
                "reason_code": why[0],
                "reason": why[1],
                "target": _target_block(target, None) if target else None,
            }
            view["unsupported_kpis"].append(row)
            results["unsupported"].append(
                {"kpi_code": row["kpi_code"], "reason_code": why[0], "reason": why[1]}
            )
            continue
        row = _supported_row(
            employee, line, code, header, targets, cal, weights, day, day_ctx, mtd_ctx
        )
        view["kpis"].append(row["view"])
        results["kpis"].append(row["result"])
        inputs["kpi_targets"].append(row["input"])
    return Computed(view, inputs, results)


def _fact_on(fact: dict, day: date) -> bool:
    iso = day.isoformat()
    if "date" in fact:
        return fact["date"] == iso
    return fact["start"] <= iso <= fact["end"]


def _supported_row(employee, line, code, header, targets, cal, weights, day, day_ctx, mtd_ctx):
    unit = registry.unit_of(code)
    target = targets.for_metric(code)
    monthly = tr.monthly_target(target, cal)
    base = {
        **header,
        "support": SUPPORTED,
        "unit": unit,
        "direction": line.kpi.direction,
        "target": _target_block(target, monthly),
    }
    input_row = {
        "kpi_code": header["kpi_code"],
        "metric_code": code,
        "target_state": target.state,
        "target_source": target.source,
        "override_id": target.override_id,
        "basis": target.basis,
        "target_value": text(target.value, PLACES),
        "monthly_target": text(monthly, PLACES),
    }
    if monthly is None:
        base.update(status=TARGET_NOT_CONFIGURED)
        return {
            "view": base,
            "input": input_row,
            "result": {"kpi_code": header["kpi_code"], "status": TARGET_NOT_CONFIGURED},
        }
    day_value = registry.compute(code, day_ctx)
    mtd_value = registry.compute(code, mtd_ctx)
    daily_actual = _decimal(day_value.actual) if day_value.applicable else None
    mtd_actual = _decimal(mtd_value.actual) if mtd_value.applicable else None
    out = compute_kpi_day(monthly, weights, day, daily_actual, mtd_actual)
    if out.status == OK and (daily_actual is None or mtd_actual is None):
        status_text = ACTUAL_NOT_AVAILABLE
    else:
        status_text = out.status
    base.update(
        status=status_text,
        total_eligible_units=text(out.total_eligible_units, PLACES),
        weight=text(out.weight, PLACES),
        cumulative_units=text(out.cumulative_units, PLACES),
        daily_unit_target=text(out.daily_unit_target, PLACES),
        daily={
            "target": text(out.daily_target, PLACES),
            "actual": text(out.daily_actual, PLACES),
            "achievement_pct": text(out.daily_achievement_pct, PCT),
            "variance": text(out.daily_variance, PLACES),
            "na_reason": day_value.na_reason,
        },
        month_to_date={
            "expected": text(out.month_to_date_expected, PLACES),
            "actual": text(out.month_to_date_actual, PLACES),
            "achievement_pct": text(out.month_to_date_achievement_pct, PCT),
            "variance": text(out.month_to_date_variance, PLACES),
            "na_reason": mtd_value.na_reason,
        },
    )
    result = {
        "kpi_code": header["kpi_code"],
        "status": status_text,
        "monthly_target": text(monthly, PLACES),
        "total_eligible_units": base["total_eligible_units"],
        "weight": base["weight"],
        "cumulative_units": base["cumulative_units"],
        "daily_unit_target": base["daily_unit_target"],
        "daily": base["daily"],
        "month_to_date": base["month_to_date"],
        "evidence": {"day": _safe(day_value.detail), "month_to_date": _safe(mtd_value.detail)},
    }
    return {"view": base, "input": input_row, "result": result}


# --- the live view: remarks, the month lock and the closed snapshot ---------------------


def month_locked(employee, day: date) -> bool:
    return MonthlyPerformance.objects.filter(
        employee=employee, year=day.year, month=day.month, status=PerformanceStatus.FINALIZED
    ).exists()


def latest_record(employee, day: date) -> DailyProgressRecord | None:
    return (
        DailyProgressRecord.objects.filter(employee=employee, business_date=day)
        .order_by("-revision")
        .first()
    )


_COMPARED = (
    "status",
    "monthly_target",
    "total_eligible_units",
    "weight",
    "daily_unit_target",
)


def _flat(row: dict) -> dict:
    flat = {name: row.get(name) for name in _COMPARED}
    for block, key in (("daily", "daily"), ("month_to_date", "mtd")):
        for name, value in (row.get(block) or {}).items():
            if name != "na_reason":
                flat[f"{key}_{name}"] = value
    return flat


def differences(snapshot_inputs, snapshot_results, inputs, results) -> list:
    """What the current calculation says differently from a closed snapshot (readable list)."""
    found = []
    old = {r["kpi_code"]: r for r in snapshot_results.get("kpis", [])}
    new = {r["kpi_code"]: r for r in results.get("kpis", [])}
    for code in sorted(set(old) | set(new)):
        if code not in old or code not in new:
            found.append(
                {"kpi": code, "field": "presence", "closed": code in old, "now": code in new}
            )
            continue
        a, b = _flat(old[code]), _flat(new[code])
        for name in sorted(set(a) | set(b)):
            if a.get(name) != b.get(name):
                found.append(
                    {"kpi": code, "field": name, "closed": a.get(name), "now": b.get(name)}
                )

    old_tasks = {r["kpi_code"]: r for r in snapshot_results.get("task_kpis", [])}
    new_tasks = {r["kpi_code"]: r for r in results.get("task_kpis", [])}

    for code in sorted(set(old_tasks) | set(new_tasks)):
        if code not in old_tasks or code not in new_tasks:
            found.append(
                {
                    "kpi": code,
                    "field": "task_credit_presence",
                    "closed": code in old_tasks,
                    "now": code in new_tasks,
                }
            )
            continue

        before, after = old_tasks[code], new_tasks[code]
        for field_name in ("status", "daily", "month_to_date"):
            if before.get(field_name) != after.get(field_name):
                found.append(
                    {
                        "kpi": code,
                        "field": f"task_credit_{field_name}",
                        "closed": before.get(field_name),
                        "now": after.get(field_name),
                    }
                )

        old_evidence = before.get("evidence") or {}
        new_evidence = after.get("evidence") or {}
        if old_evidence != new_evidence:
            found.append(
                {
                    "kpi": code,
                    "field": "task_credit_sources",
                    "closed": {
                        period: len(old_evidence.get(period, []))
                        for period in ("daily", "month_to_date")
                    },
                    "now": {
                        period: len(new_evidence.get(period, []))
                        for period in ("daily", "month_to_date")
                    },
                }
            )

    old_w = {w["date"]: w for w in snapshot_inputs.get("day_weights", [])}
    new_w = {w["date"]: w for w in inputs.get("day_weights", [])}
    for iso in sorted(set(old_w) | set(new_w)):
        a, b = old_w.get(iso), new_w.get(iso)
        if (a or {}).get("weight") != (b or {}).get("weight") or (a or {}).get("kind") != (
            b or {}
        ).get("kind"):
            found.append(
                {
                    "kpi": None,
                    "field": "date_weight",
                    "date": iso,
                    "closed": a and {"weight": a["weight"], "kind": a["kind"]},
                    "now": b and {"weight": b["weight"], "kind": b["kind"]},
                }
            )
    return found


def _closed_block(employee, day: date, computed: Computed) -> dict | None:
    row = latest_record(employee, day)
    if row is None:
        return None
    differs = row.digest != computed.digest
    diff = (
        differences(row.inputs, row.results, computed.inputs, computed.results) if differs else []
    )
    if differs and not diff:
        diff = [{"kpi": None, "field": "source_records", "closed": None, "now": None}]
    return {
        "revision": row.revision,
        "captured_at": row.captured_at.isoformat(),
        "digest": row.digest,
        "formula_version": row.formula_version,
        "differs": differs,
        "differences": diff,
        "correction_reason": row.correction_reason,
        "results": row.results,
    }


def snapshot_history(employee, day: date) -> list[dict]:
    """Every closed revision of the day, oldest first: when it was closed, why a correction was
    made and which revision it replaced. Metadata only; the figures are in `closed_snapshot`."""
    rows = list(
        DailyProgressRecord.objects.filter(employee=employee, business_date=day)
        .select_related("supersedes")
        .order_by("revision")
    )
    latest = rows[-1].revision if rows else None
    return [
        {
            "revision": row.revision,
            "captured_at": row.captured_at.isoformat(),
            "correction_reason": row.correction_reason,
            "supersedes_revision": row.supersedes.revision if row.supersedes_id else None,
            "digest": row.digest,
            "formula_version": row.formula_version,
            "is_latest": row.revision == latest,
        }
        for row in rows
    ]


def remark_history(employee, day: date) -> list[dict]:
    """The saved versions of the employee's remarks for the day, oldest first, from the audit log
    (the remark row itself keeps only the latest text)."""
    rows = AuditLog.objects.filter(
        action="daily_progress.remark_saved",
        context__employee_id=employee.pk,
        context__business_date=day.isoformat(),
    ).order_by("occurred_at", "id")
    return [
        {
            "kpi_id": row.context.get("kpi_id"),
            "version": (row.new_value or {}).get("version"),
            "remark": (row.new_value or {}).get("remark"),
            "previous_remark": (row.old_value or {}).get("remark"),
            "saved_at": row.occurred_at.isoformat(),
        }
        for row in rows
    ]


def build_day(employee, day: date, now: datetime | None = None, *, own: bool = False) -> dict:
    """The live daily view, current figures. `own` is True only for the employee's own request:
    it is what allows remarks."""
    computed = compute_day(employee, day, now)
    view = computed.view
    locked = month_locked(employee, day)
    remarks = {
        r.kpi_id: r
        for r in DailyProgressRemark.objects.filter(employee=employee, business_date=day)
    }
    for row in view["kpis"] + view["task_kpis"] + view["unsupported_kpis"]:
        remark = remarks.get(row["kpi_id"])
        row["remark"] = (
            {
                "id": remark.pk,
                "text": remark.remark,
                "version": remark.version,
                "updated_at": remark.updated_at.isoformat(),
            }
            if remark
            else None
        )
        row["can_remark"] = bool(own and computed.has_plan and not locked)
    view["month_locked"] = locked
    view["closed_snapshot"] = _closed_block(employee, day, computed)
    view["snapshot_history"] = snapshot_history(employee, day)
    view["remark_history"] = remark_history(employee, day)
    return view


# --- remarks --------------------------------------------------------------------------------------


def save_remark(
    *,
    actor,
    employee,
    day: date,
    kpi_id: int,
    remark: str,
    version: int | None = None,
    now: datetime | None = None,
) -> DailyProgressRemark:
    """The employee's own remark on one KPI line of `day` (create, or edit with `version`)."""
    if getattr(employee, "user_id", None) is None or employee.user_id != getattr(actor, "pk", None):
        raise RemarkForbidden()
    text_value = (remark or "").strip()
    if not text_value:
        raise FieldValidationError(fields={"remark": ["Enter the remark."]})
    if len(text_value) > MAX_REMARK:
        raise FieldValidationError(fields={"remark": [f"Use at most {MAX_REMARK} characters."]})
    view = compute_day(employee, day, now).view
    if not any(
        r["kpi_id"] == kpi_id for r in view["kpis"] + view["task_kpis"] + view["unsupported_kpis"]
    ):
        raise ItemNotFound("This KPI is not in your plan for that date.")
    if month_locked(employee, day):
        raise ConflictError(
            "This month's KRA is finalized; its remarks can no longer change.",
            code="month_finalized",
        )
    try:
        with transaction.atomic():
            existing = (
                DailyProgressRemark.objects.select_for_update()
                .filter(employee=employee, business_date=day, kpi_id=kpi_id)
                .first()
            )
            if existing is None:
                if version not in (None, 0):
                    raise ConflictError("The remark changed meanwhile; reload.", code="stale")
                saved = DailyProgressRemark.objects.create(
                    employee=employee,
                    business_date=day,
                    kpi_id=kpi_id,
                    remark=text_value,
                    created_by=actor,
                )
                old = None
            else:
                if version is None or version != existing.version:
                    raise ConflictError("The remark changed meanwhile; reload.", code="stale")
                old = {"remark": existing.remark, "version": existing.version}
                existing.remark = text_value
                existing.version += 1
                existing.save(update_fields=["remark", "version", "updated_at"])
                saved = existing
            record(
                action="daily_progress.remark_saved",
                entity_type="daily_progress_remark",
                entity_id=saved.pk,
                actor=actor,
                old=old,
                new={"remark": saved.remark, "version": saved.version},
                extra={
                    "employee_id": employee.pk,
                    "business_date": day.isoformat(),
                    "kpi_id": kpi_id,
                },
            )
    except IntegrityError as error:  # a concurrent first save of the same remark
        raise ConflictError("The remark changed meanwhile; reload.", code="stale") from error
    return saved


# --- the day close (append-only snapshots) -------------------------------------------


def _employees_for(day: date):
    from apps.org.models import Employee

    return (
        Employee.objects.filter(Q(is_active=True) | Q(date_of_leaving__gte=day))
        .select_related("department", "user")
        .order_by("pk")
    )


def _after_closing_time(ist_now: datetime) -> bool:
    """True once the company working day has ended (the COMPANY calendar's work_end, IST). False
    when no working window is configured: a closing time is never guessed."""
    from apps.calendars.services import working_window

    window = working_window()
    return window is not None and ist_now.time() >= window[1]


def _require_past(day: date, now: datetime) -> None:
    """A date can be closed once it is over: any earlier date, or today after the company's
    closing time (calendar work_end)."""
    ist_now = to_ist(now)
    if day < ist_now.date() or (day == ist_now.date() and _after_closing_time(ist_now)):
        return
    raise FieldValidationError(
        fields={"date": ["Only a past business date, or today after closing time, can be closed."]}
    )


def capture_day(day: date, *, actor, now: datetime | None = None) -> dict:
    """Write revision 1 of the day-close snapshot of every employee with a KRA plan on `day` (a
    past date) that does not have one yet. Idempotent: an existing snapshot (any revision) is
    never touched, and a concurrent second run cannot write a duplicate. One employee's failure
    is logged and counted; it never stops the others."""
    now = now or timezone.now()
    _require_past(day, now)
    counts = {"written": 0, "existing": 0, "no_plan": 0, "not_employed": 0, "error": 0}
    failed_ids: list[int] = []
    for employee in _employees_for(day):
        if not tr.employed_on(employee, day):
            counts["not_employed"] += 1
            continue
        try:
            if DailyProgressRecord.objects.filter(employee=employee, business_date=day).exists():
                counts["existing"] += 1
                continue
            computed = compute_day(employee, day, now)
            if not computed.has_plan:
                counts["no_plan"] += 1
                continue
            with transaction.atomic():
                DailyProgressRecord.objects.create(
                    employee=employee,
                    business_date=day,
                    revision=1,
                    formula_version=FORMULA_VERSION,
                    plan_version_id=computed.view["plan"].get("version_id"),
                    inputs=computed.inputs,
                    results=computed.results,
                    digest=computed.digest,
                    captured_by=actor,
                )
            counts["written"] += 1
        except IntegrityError:
            counts["existing"] += 1  # another run wrote it first
        except Exception:  # isolate the employee: log it, count it, go on
            counts["error"] += 1
            failed_ids.append(employee.pk)
            logger.exception("Daily progress close failed for employee %s on %s", employee.pk, day)
    record(
        action="daily_progress.day_closed",
        entity_type="daily_progress",
        entity_id=0,
        actor=actor,
        use_request_user=False,
        new=counts,
        extra={"business_date": day.isoformat(), "failed_employee_ids": failed_ids},
    )
    return {"date": day.isoformat(), **counts, "failed_employee_ids": failed_ids}


def close_previous_day(now: datetime | None = None) -> dict:
    """The nightly job body: close the previous IST calendar date for everyone."""
    from apps.recurring.generator import scheduler_user

    now = now or timezone.now()
    return capture_day(to_ist(now).date() - timedelta(days=1), actor=scheduler_user(), now=now)


# A correction rewrites what the KRA readers see, so it is a named person's act: the authority
# already used for the monthly review (perms.REVIEW_READERS comment: writes need
# MANAGE_PERFORMANCE, finalizing FINALIZE_PERFORMANCE). Admin holds only REOPEN (read-only here).
CORRECTION_AUTHORITIES = (perms.MANAGE_PERFORMANCE, perms.FINALIZE_PERFORMANCE)


def require_correction_actor(actor) -> None:
    """A manual correction needs an explicit, active, human actor holding a correction authority.
    The automatic close keeps the scheduler identity; that identity can never correct a day."""
    from apps.recurring.generator import SCHEDULER_EMAIL

    if actor is None or getattr(actor, "pk", None) is None:
        raise CorrectionNotAllowed("A correction needs a named person as the actor.")
    if (actor.email or "").lower() == SCHEDULER_EMAIL:
        raise CorrectionNotAllowed("The system user cannot correct a day; use a named person.")
    if not actor.is_active:
        raise CorrectionNotAllowed("The actor's login is not active.")
    if not any(actor.has_perm(code) for code in CORRECTION_AUTHORITIES):
        raise CorrectionNotAllowed("The actor does not hold the authority to correct a day.")


def append_correction(
    *, actor, employee, day: date, reason: str, now: datetime | None = None
) -> DailyProgressRecord:
    """Append the next revision of a closed day, from the CURRENT calculation. Explicit only: a
    non-blank reason is required, the day must already be closed, and the live figures must really
    differ from the latest revision (nothing is written otherwise). The previous revision stays
    exactly as it was; the audit row names the human actor, the reason, both revisions and digests.
    Refused for a missing / inactive / unauthorized / system actor, and once the month's KRA is
    FINALIZED (a REOPENED month is not locked, as for remarks)."""
    require_correction_actor(actor)
    now = now or timezone.now()
    _require_past(day, now)
    reason = (reason or "").strip()
    if not reason:
        raise FieldValidationError(fields={"reason": ["Give the reason for the correction."]})
    with transaction.atomic():
        latest = (
            DailyProgressRecord.objects.select_for_update()
            .filter(employee=employee, business_date=day)
            .order_by("-revision")
            .first()
        )
        if latest is None:
            raise ConflictError("This day has not been closed.", code="day_not_closed")
        if month_locked(employee, day):
            raise ConflictError(
                "This month's KRA is finalized; a closed day can no longer be corrected.",
                code="month_finalized",
            )
        computed = compute_day(employee, day, now)
        if not computed.has_plan:
            raise ConflictError("No KRA plan applies to that date.", code="no_plan")
        if computed.digest == latest.digest:
            raise ConflictError(
                "The current calculation equals the closed snapshot; nothing to correct.",
                code="nothing_to_correct",
            )
        row = DailyProgressRecord.objects.create(
            employee=employee,
            business_date=day,
            revision=latest.revision + 1,
            supersedes=latest,
            correction_reason=reason,
            formula_version=FORMULA_VERSION,
            plan_version_id=computed.view["plan"].get("version_id"),
            inputs=computed.inputs,
            results=computed.results,
            digest=computed.digest,
            captured_by=actor,
        )
        record(
            action="daily_progress.snapshot_corrected",
            entity_type="daily_progress_record",
            entity_id=row.pk,
            actor=actor,
            use_request_user=False,
            old={"revision": latest.revision, "digest": latest.digest},
            new={"revision": row.revision, "digest": row.digest, "reason": reason},
            extra={
                "employee_id": employee.pk,
                "business_date": day.isoformat(),
                "actor_id": actor.pk,
            },
        )
    return row


# --- who may read whose daily progress -----------------------------------------------


def own_employee_record(user):
    from apps.org.selectors import own_employee

    return own_employee(user)


def _self_task_credit_figures(item, day: date) -> dict:
    """Employee-safe daily and MTD counts/achievement for one task-credit KPI line."""

    def summarize(window):
        components = window["components"]
        return {
            "achievement_pct": window["achievement_pct"],
            "task_count": sum(row["task_count"] for row in components),
            "on_time_count": sum(row["on_time_count"] for row in components),
            "late_count": sum(row["late_count"] for row in components),
            "overdue_count": sum(row["overdue_count"] for row in components),
        }

    daily, _ = _task_credit_window(item, day, month_to_date=False)
    month_to_date, _ = _task_credit_window(item, day, month_to_date=True)
    return {
        "daily": summarize(daily),
        "month_to_date": summarize(month_to_date),
    }


def _self_task_credit_progress(employee, day: date, now: datetime, allowed_task_ids: set[int]):
    """Daily task credits for a privacy-filtered self-summary.

    Never evaluates numeric/monthly KPIs.
    """
    first, last = month_bounds(day.year, day.month)
    targets = tr.resolve_targets(employee, day)
    if targets.plan_state != "ACTIVE":
        return "NO_ACTIVE_PLAN", []

    version = config_services.resolve_plan(employee, last).version
    task_lines = [line for line in _plan_lines(version) if _is_task_credit_line(line)]
    if not task_lines:
        return "NO_TASK_CREDIT_KPIS", []

    task_line_ids = {line.kpi_id for line in task_lines}
    context = _context(employee, first, day, now)
    try:
        items = kra_engine.evaluate(
            employee,
            version,
            first,
            last,
            context.cutoff,
            {},
            context.cutoff,
            kpi_ids=task_line_ids,
            allowed_task_ids=allowed_task_ids,
        )
    except kra_engine.VerificationConfigurationError as exc:
        logger.warning(
            "Personal daily task-credit summary refused for employee %s on %s: %s",
            employee.pk,
            day,
            exc,
        )
        return "UNAVAILABLE", []

    summaries = []
    for item in items:
        summaries.append(
            {
                "kpi_code": item["line"].kpi.code,
                "kpi_name": item["line"].kpi.name,
                **_self_task_credit_figures(item, day),
            }
        )
    return "AVAILABLE", summaries


def self_summary(user, day: date, now: datetime | None = None) -> dict:
    """Safe personal task summary. It exposes counts and daily task-credit percentages only.

    Task rows are first passed through the normal task visibility selector, which removes
    RM-internal client tasks for Digital Marketing users. The engine receives only those task
    ids, so hidden tasks cannot affect the returned task-credit counts or percentages.
    """
    from apps.sla.models import ClockKind
    from apps.tasks import selectors as task_selectors
    from apps.tasks.models import TaskStatus
    from apps.tasks.policy import OPEN_STATUSES

    employee = own_employee_record(user)
    if employee is None:
        raise NotInDailyProgress()

    now = now or timezone.now()
    today = to_ist(now).date()
    if day > today:
        raise FieldValidationError(
            fields={"date": ["Daily progress is not available for future dates."]}
        )
    if day < EARLIEST_DATE:
        raise FieldValidationError(fields={"date": [f"Use a date from {EARLIEST_DATE}."]})

    visible_assigned = task_selectors.visible_tasks(user).filter(assigned_to=employee)
    open_tasks = visible_assigned.filter(status__in=OPEN_STATUSES)
    open_count = open_tasks.count()
    overdue_count = (
        open_tasks.filter(
            sla_clocks__kind=ClockKind.RESOLUTION,
            sla_clocks__is_current=True,
            sla_clocks__stopped_at__isnull=True,
            sla_clocks__due_at__lt=now,
        )
        .distinct()
        .count()
    )

    month_start = ist_datetime(day.replace(day=1), time.min)
    day_start = ist_datetime(day, time.min)
    next_day_start = ist_datetime(day + timedelta(days=1), time.min)
    completed_on_day = visible_assigned.filter(
        status=TaskStatus.COMPLETED,
        completed_at__gte=day_start,
        completed_at__lt=next_day_start,
    ).count()
    completed_month_to_date = visible_assigned.filter(
        status=TaskStatus.COMPLETED,
        completed_at__gte=month_start,
        completed_at__lt=next_day_start,
    ).count()

    task_credit_status, task_kpis = _self_task_credit_progress(
        employee,
        day,
        now,
        set(visible_assigned.values_list("pk", flat=True)),
    )
    return {
        "date": day.isoformat(),
        "tasks": {
            "completed_on_day": completed_on_day,
            "completed_month_to_date": completed_month_to_date,
            "open_now": open_count,
            "overdue_now": overdue_count,
        },
        "task_credit_status": task_credit_status,
        "task_kpis": task_kpis,
    }


def read_scope(user):
    """The employees the caller may read besides themselves - the monthly KRA's own rule: only the
    KRA readers (perms.REVIEW_READERS), within org.visible_employees (HR and Admin: everyone).
    Never widened by a parameter."""
    from apps.org.models import Employee
    from apps.org.selectors import visible_employees

    if not any(user.has_perm(code) for code in perms.REVIEW_READERS):
        return Employee.objects.none()
    return visible_employees(user)


def access(user) -> dict:
    employee = own_employee_record(user)
    return {
        "self": employee is not None,
        "employee_id": employee.pk if employee is not None else None,
        "team": read_scope(user).exists(),
    }


def own_view(user, day: date, now: datetime | None = None) -> dict:
    employee = own_employee_record(user)
    if employee is None:
        raise NotInDailyProgress()
    return build_day(employee, day, now, own=True)


def employee_view(user, employee_id: int, day: date, now: datetime | None = None) -> dict:
    employee = read_scope(user).filter(pk=employee_id).first()
    if employee is None:
        raise ItemNotFound("No such employee in your daily progress scope.")
    return build_day(employee, day, now)


def team_view(user, day: date, now: datetime | None = None, department_id=None) -> dict:
    people = read_scope(user).select_related("department")
    if department_id:
        people = people.filter(department_id=department_id)
    if not people.exists():
        raise ItemNotFound("You have no team in daily progress.")
    rows = []
    for employee in people.order_by("department__code", "full_name", "pk"):
        if not tr.employed_on(employee, day):
            continue
        view = compute_day(employee, day, now).view
        rows.append(
            {
                "employee_id": employee.pk,
                "full_name": employee.full_name,
                "department": employee.department.code,
                "plan_state": view["plan"]["state"],
                "unsupported_kpis": len(view["unsupported_kpis"]),
                "kpis": [
                    {
                        "kpi_code": k["kpi_code"],
                        "status": k["status"],
                        "daily_target": (k.get("daily") or {}).get("target"),
                        "daily_actual": (k.get("daily") or {}).get("actual"),
                        "month_to_date_expected": (k.get("month_to_date") or {}).get("expected"),
                        "month_to_date_actual": (k.get("month_to_date") or {}).get("actual"),
                        "month_to_date_achievement_pct": (k.get("month_to_date") or {}).get(
                            "achievement_pct"
                        ),
                    }
                    for k in view["kpis"]
                ],
                "task_kpis": [
                    {
                        "kpi_code": k["kpi_code"],
                        "status": k["status"],
                        "daily_achievement_pct": (k.get("daily") or {}).get("achievement_pct"),
                        "daily_task_count": sum(
                            c["task_count"] for c in (k.get("daily") or {}).get("components", [])
                        ),
                        "daily_on_time_count": sum(
                            c["on_time_count"] for c in (k.get("daily") or {}).get("components", [])
                        ),
                        "daily_late_count": sum(
                            c["late_count"] for c in (k.get("daily") or {}).get("components", [])
                        ),
                        "daily_overdue_count": sum(
                            c["overdue_count"] for c in (k.get("daily") or {}).get("components", [])
                        ),
                        "month_to_date_achievement_pct": (k.get("month_to_date") or {}).get(
                            "achievement_pct"
                        ),
                        "month_to_date_task_count": sum(
                            c["task_count"]
                            for c in (k.get("month_to_date") or {}).get("components", [])
                        ),
                        "month_to_date_on_time_count": sum(
                            c["on_time_count"]
                            for c in (k.get("month_to_date") or {}).get("components", [])
                        ),
                        "month_to_date_late_count": sum(
                            c["late_count"]
                            for c in (k.get("month_to_date") or {}).get("components", [])
                        ),
                        "month_to_date_overdue_count": sum(
                            c["overdue_count"]
                            for c in (k.get("month_to_date") or {}).get("components", [])
                        ),
                    }
                    for k in view["task_kpis"]
                ],
            }
        )
    return {"date": day.isoformat(), "formula_version": FORMULA_VERSION, "employees": rows}
