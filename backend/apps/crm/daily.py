"""RM daily KPI tracker (24 Oct 2026; docs/RM-DAILY-KPI-TRACKER-DESIGN.md). Read-only.

For ONE employee and ONE IST date: the day's and the month-to-date measured actuals of the RM
metrics (the registered metric functions, unchanged, over a day / month-to-date window), the
employee's targets as the KRA engine resolves them (plan line or employee override, company
calendar, joining / leaving dates), remaining amounts and progress where they are meaningful,
the day's recorded work, and follow-ups (open / due and whether a call was logged on them - a
follow-up is never reported as "completed": completion is not recorded)."""

from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction

from django.db.models import Count
from django.utils import timezone

from apps.clients import confidentiality
from apps.core.errors import AppError
from apps.core.timeutils import to_ist
from apps.performance import metrics as registry
from apps.performance import target_resolution as tr

# Which metrics have a truthful single-day value is part of each metric's definition: it lives with
# the metrics and is also shown in the KRA metric catalogue (DAY_MEASURABLE, MONTH_ONLY_REASON).
from apps.performance.metrics.rm import DAY_MEASURABLE, MONTH_ONLY_REASON
from apps.performance.services import _period_window, month_bounds

from .models import BusinessTransaction, RmActivity, TransactionStatus

PERIOD_FUTURE, PERIOD_TODAY, PERIOD_PAST = "FUTURE", "TODAY", "PAST"
EARLIEST_DATE = date(2020, 1, 1)


class NoEmployeeRecord(AppError):
    status_code = 404
    code = "no_employee_record"
    message = "No employee record is linked to your login."


# Metrics whose definition gives a legitimate single-day value (design section 3). The others
# are month-to-date only, with the reason shown to the RM.
COUNT_UNITS = ("COUNT", "INR")

# status values
NOT_STARTED, IN_PROGRESS, ACHIEVED = "NOT_STARTED", "IN_PROGRESS", "ACHIEVED"
BELOW_TARGET, WITHIN_TARGET, ABOVE_TARGET = "BELOW_TARGET", "WITHIN_TARGET", "ABOVE_TARGET"
NOT_APPLICABLE = "NOT_APPLICABLE"
TARGET_NOT_CONFIGURED = "TARGET_NOT_CONFIGURED"
NOT_MEASURED_FOR_DAY = "NOT_MEASURED_FOR_DAY"
NOT_A_WORKING_DAY, NOT_EMPLOYED = "NOT_A_WORKING_DAY", "NOT_EMPLOYED"
MONTHLY_TARGET_ONLY = "MONTHLY_TARGET_ONLY"
NO_ELIGIBLE_WORKING_DAYS = "NO_ELIGIBLE_WORKING_DAYS"


def _num(value):
    if value is None:
        return None
    return str(round(float(Fraction(value)), 4))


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


def evaluate(actual, target, direction, unit) -> dict:
    """Remaining / progress / status of an actual against a target. Remaining and progress only
    for higher-is-better counts and amounts; ratios and lower-is-better measures get a status
    only (subtracting there would mislead). A missing or zero target is never 'achieved'."""
    out = {"remaining": None, "progress_pct": None}
    if target is None:
        return {**out, "status": TARGET_NOT_CONFIGURED}
    target = Fraction(Decimal(target))
    if direction == "LOWER":
        return {**out, "status": WITHIN_TARGET if actual <= target else ABOVE_TARGET}
    if target <= 0:
        return {**out, "status": TARGET_NOT_CONFIGURED}
    if unit in COUNT_UNITS:
        status = ACHIEVED if actual >= target else (NOT_STARTED if actual == 0 else IN_PROGRESS)
        return {
            "remaining": _num(max(target - actual, Fraction(0))),
            "progress_pct": _num(actual * 100 / target),
            "status": status,
        }
    return {**out, "status": ACHIEVED if actual >= target else BELOW_TARGET}


def _target_block(target: tr.MetricTarget) -> dict:
    return {
        "state": target.state,
        "source": target.source,
        "override_id": target.override_id,
        "basis": target.basis,
        "value": _num(target.value) if target.value is not None else None,
        "note": target.note,
    }


def _day_block(code, unit, value, target, cal) -> dict:
    if code not in DAY_MEASURABLE:
        return {
            "measurable": False,
            "reason": MONTH_ONLY_REASON.get(code, ""),
            "actual": None,
            "na_reason": "",
            "target": None,
            "remaining": None,
            "progress_pct": None,
            "status": NOT_MEASURED_FOR_DAY,
        }
    block = {
        "measurable": True,
        "reason": "",
        "actual": _num(value.actual),
        "na_reason": value.na_reason,
        "target": None,
        "remaining": None,
        "progress_pct": None,
    }
    if not value.applicable:
        return {**block, "status": NOT_APPLICABLE}
    if target.state != tr.CONFIGURED:
        return {**block, "status": TARGET_NOT_CONFIGURED}
    if target.basis != tr.PER_WORKING_DAY:
        return {**block, "status": MONTHLY_TARGET_ONLY}
    if not cal.employed:
        return {**block, "status": NOT_EMPLOYED}
    if not cal.is_working_day:
        return {**block, "status": NOT_A_WORKING_DAY}
    return {
        **block,
        "target": _num(target.value),
        **evaluate(value.actual, target.value, target.direction, unit),
    }


def _month_block(unit, value, target, cal) -> dict:
    monthly = tr.monthly_target(target, cal)
    to_date = tr.target_to_date(target, cal)
    block = {
        "actual": _num(value.actual),
        "na_reason": value.na_reason,
        "target_to_date": _num(to_date) if to_date is not None else None,
        "monthly_target": _num(monthly) if monthly is not None else None,
        "remaining": None,
        "progress_pct": None,
        "pending": value.detail.get("pending")
        if isinstance(value.detail.get("pending"), int)
        else None,
    }
    if not value.applicable:
        return {**block, "status": NOT_APPLICABLE}
    if target.state != tr.CONFIGURED:
        return {**block, "status": TARGET_NOT_CONFIGURED}
    if target.basis == tr.PER_WORKING_DAY:
        if cal.eligible_to_date == 0:
            return {**block, "status": NO_ELIGIBLE_WORKING_DAYS}
        compare = to_date
    else:
        compare = monthly  # a per-month target is not pro-rated: progress vs the full month
    return {**block, **evaluate(value.actual, compare, target.direction, unit)}


def _activity(employee, start, end, viewer=None) -> dict:
    from apps.leads.models import CallOutcome, LeadCall
    from apps.performance.metrics.rm import _meetings, _valid_calls

    calls = {"total": 0, "distinct_leads": 0, "connected": 0, "by_outcome": []}
    if employee.user_id:
        qs = _valid_calls(
            LeadCall.objects.filter(
                logged_by=employee.user, logged_at__gte=start, logged_at__lt=end
            )
        )
        rows = dict(qs.values_list("outcome").annotate(n=Count("id")).values_list("outcome", "n"))
        calls = {
            "total": sum(rows.values()),
            "distinct_leads": qs.values("lead_id").distinct().count(),
            "connected": sum(n for o, n in rows.items() if o.startswith("CONNECTED")),
            "by_outcome": [
                {"outcome": o, "label": CallOutcome(o).label, "count": rows[o]}
                for o in CallOutcome.values
                if rows.get(o)
            ],
        }
    acts = confidentiality.hide(
        RmActivity.objects.filter(
            rm=employee, occurred_at__gte=start, occurred_at__lt=end, corrected_by__isnull=True
        ),
        viewer,
    )
    kinds = list(
        acts.values("kind__code", "kind__name", "kind__is_call", "kind__is_meeting")
        .annotate(n=Count("id"))
        .order_by("kind__name")
    )
    ctx = registry.MetricContext(
        employee=employee,
        period_start=to_ist(start).date(),
        period_end=to_ist(start).date(),
        start=start,
        end=end,
        cutoff=end,
    )
    return {
        "lead_calls": calls,
        "client_activities": {
            "total": sum(k["n"] for k in kinds),
            "calls": sum(k["n"] for k in kinds if k["kind__is_call"]),
            "meetings_logged": sum(k["n"] for k in kinds if k["kind__is_meeting"]),
            "qualifying_meetings": len(_meetings(ctx)),
            "by_kind": [
                {"kind": k["kind__code"], "label": k["kind__name"], "count": k["n"]} for k in kinds
            ],
        },
    }


def _transactions(employee, day: date, viewer=None) -> dict:
    own = BusinessTransaction.objects.filter(rm=employee, transaction_date=day)
    rows = dict(
        confidentiality.hide(own, viewer)
        .values_list("status")
        .annotate(n=Count("id"))
        .values_list("status", "n")
    )
    return {s: rows.get(s, 0) for s in TransactionStatus.values}


def follow_ups(employee, day: date, now: datetime) -> dict:
    """Design section 6. Per assignment of this RM current at the start of the day (lead not
    converted / closed before the day): the open follow-up at 00:00 IST is the latest valid call
    logged before then; due on the day / overdue at the start by its next_followup_at. 'Action
    recorded' = a valid call logged by this RM on that assignment during the day. Completion is
    not recorded anywhere, so it is never claimed."""
    from apps.leads.models import LeadAssignment, LeadCall
    from apps.performance.metrics.rm import _terminal_days, _valid_calls

    start, end = _period_window(day, day)
    result = {
        "open_at_start": {"due_on_day": 0, "overdue": 0},
        "action_recorded_on_day": {"due_on_day": 0, "overdue": 0},
        "completion_tracked": False,
        "queue": None,
    }
    if not employee.user_id:
        return result
    assignments = list(
        LeadAssignment.objects.filter(rm=employee, assigned_at__lt=start)
        .exclude(ended_at__lte=start)
        .values_list("pk", "lead_id")
    )
    if not assignments:
        return _with_queue(result, employee, day, now)
    terminal = _terminal_days([lead for _, lead in assignments])
    ids = [pk for pk, lead in assignments if not (terminal.get(lead) and terminal[lead] <= day)]
    latest = {}
    for assignment_id, followup in (
        _valid_calls(LeadCall.objects.filter(assignment_id__in=ids, logged_at__lt=start))
        .order_by("assignment_id", "-logged_at", "-id")
        .values_list("assignment_id", "next_followup_at")
    ):
        latest.setdefault(assignment_id, followup)
    acted = set(
        _valid_calls(
            LeadCall.objects.filter(
                assignment_id__in=ids,
                logged_by=employee.user,
                logged_at__gte=start,
                logged_at__lt=end,
            )
        ).values_list("assignment_id", flat=True)
    )
    for assignment_id, followup in latest.items():
        if followup is None:
            continue
        key = (
            "due_on_day"
            if to_ist(followup).date() == day
            else ("overdue" if followup < start else None)
        )
        if key is None:
            continue  # due on a later day
        result["open_at_start"][key] += 1
        result["action_recorded_on_day"][key] += assignment_id in acted
    return _with_queue(result, employee, day, now)


def _with_queue(result, employee, day, now):
    from apps.leads.selectors import followup_queue

    if day == to_ist(now).date() and employee.user_id:
        _, _, counts = followup_queue(employee.user, now=now, cap=0)
        result["queue"] = counts
    return result


def rm_day_summary(employee, day: date, now: datetime | None = None, viewer=None) -> dict:
    now = now or timezone.now()
    today = to_ist(now).date()
    state = PERIOD_FUTURE if day > today else (PERIOD_TODAY if day == today else PERIOD_PAST)
    cal = tr.day_calendar(employee, day)
    targets = tr.resolve_targets(employee, day)
    first, _ = month_bounds(day.year, day.month)
    body = {
        "date": day,
        "today": today,
        "timezone": "Asia/Kolkata",
        "period_state": state,
        "is_working_day": cal.is_working_day,
        "employed_on_date": cal.employed,
        "generated_at": now,
        "month": {
            "year": day.year,
            "month": day.month,
            "working_days": cal.month_working_days,
            "eligible_working_days": cal.eligible_month,
            "eligible_working_days_to_date": cal.eligible_to_date,
        },
        "plan": {
            "state": targets.plan_state,
            "name": targets.plan_name,
            "version": targets.plan_version,
            "reason": targets.plan_reason,
        },
        "metrics": [],
        "activity": None,
        "follow_ups": None,
    }
    if state == PERIOD_FUTURE:
        return body  # nothing can have happened yet: no actuals are invented
    day_ctx = _context(employee, day, day, now)
    mtd_ctx = _context(employee, first, day, now)
    for item in registry.catalogue():
        code = item["code"]
        if not code.startswith("RM_"):
            continue
        target = targets.for_metric(code)
        day_value = registry.compute(code, day_ctx) if code in DAY_MEASURABLE else None
        mtd_value = registry.compute(code, mtd_ctx)
        body["metrics"].append(
            {
                "code": code,
                "label": item["label"],
                "unit": item["unit"],
                "direction": target.direction,
                "day": _day_block(code, item["unit"], day_value, target, cal),
                "month_to_date": _month_block(item["unit"], mtd_value, target, cal),
                "target": _target_block(target),
            }
        )
    body["activity"] = {
        **_activity(employee, day_ctx.start, day_ctx.end, viewer),
        "transactions": _transactions(employee, day, viewer),
    }
    body["follow_ups"] = follow_ups(employee, day, now)
    return body
