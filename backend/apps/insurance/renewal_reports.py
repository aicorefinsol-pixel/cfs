"""Renewal dashboard, case-list filters and KPIs (3 Nov 2026). Calculated from the database on
every request; nothing is stored.

KPI definitions (finalised; see the report for the full text):
- Cohort = the month of the case's due date (the expiring term's expiry date). A policy due in
  January and renewed in February stays in January.
- Eligible (denominator) = every case of the cohort EXCEPT Cancelled and Not applicable.
  Declined, Lost, open (pending) and overdue cases are included.
- Conversion rate = renewed / eligible x 100.
- On-time rate = renewed with renewed_on (actual completion date) <= the original expiry date,
  divided by renewed. A renewal completed ON the expiry date counts as on time.
- Follow-up completion rate = completed follow-ups / follow-ups due (completed, or scheduled for
  a date up to today; cancelled ones are not counted) of the eligible cases.
- Premium retention rate = expiring-term premium of renewed cases / expiring-term premium of
  eligible cases x 100. Source: InsurancePolicyTerm.premium_amount of the EXPIRING term (a
  required field, never assumed zero). The new terms' premium is reported separately.
- Attribution (one rule, no double counting): a closed case counts for its outcome owner (the
  assignee when it closed), an open case for its current assignee; no assignee -> "Unassigned".
- SCOPE (assigned-only, Nov 2026): every number here is computed over the caller's own scope
  (apps.insurance.scope) and never over the whole team; an Insurance Manager's figures cover
  the same assigned scope, grouped by owner.
- Provisional until every eligible case of the cohort is closed AND every term due in the cohort
  has reached its workflow start (30 days before expiry); otherwise final.
"""

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Count, Q
from django.utils import timezone

from apps.core.errors import FieldValidationError
from apps.core.timeutils import IST

from . import renewal_dates, scope
from .access import has_insurance_access
from .client_policy_services import parse_month
from .errors import InsuranceAccessDenied
from .models import (
    InsurancePolicy,
    RenewalCase,
    RenewalCaseStatus,
    RenewalFollowUp,
    RenewalFollowUpStatus,
)
from .renewal_services import CASE_START_DAYS, CLOSED, EXCLUDED, OPEN, is_renewal_manager

S = RenewalCaseStatus
SCOPES = ("all", "mine")
STATUS_FILTERS = (*S.values, "open", "closed", "overdue")


def _require_access(actor) -> None:
    if not has_insurance_access(actor):
        raise InsuranceAccessDenied()


def _int(params, name):
    raw = (params.get(name) or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        raise FieldValidationError(fields={name: ["Not a valid id."]}) from None


def _date(params, name):
    raw = (params.get(name) or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise FieldValidationError(fields={name: ["Use the format YYYY-MM-DD."]}) from None


def _month_bounds(day: date):
    start = day.replace(day=1)
    end = date(start.year + 1, 1, 1) if start.month == 12 else date(start.year, start.month + 1, 1)
    return start, end


def _aware(day: date):
    return datetime.combine(day, time.min, tzinfo=IST)


CASE_RELATED = (
    "policy",
    "policy__client",
    "policy__company",
    "policy__insurance_type",
    "policy__responsible_employee",
    "term",
    "renewal_term",
    "assigned_to",
    "outcome_owner",
    "closed_by",
    "task",
)


def case_queryset(actor, *, scoped=True):
    """Cases in the caller's scope only. scoped=False is for answers built right after a service
    call that already checked the scope (a hand-over must not turn into a 404)."""
    base = scope.cases(actor) if scoped else RenewalCase.objects.all()
    return base.select_related(*CASE_RELATED)


def _dimension_filters(params, *, case_prefix="policy__"):
    q = Q()
    if (insurer := _int(params, "insurer")) is not None:
        q &= Q(**{f"{case_prefix}company_id": insurer})
    if (kind := _int(params, "insurance_type")) is not None:
        q &= Q(**{f"{case_prefix}insurance_type_id": kind})
    return q


def _scope(params) -> str:
    value = (params.get("scope") or "all").strip()
    if value not in SCOPES:
        raise FieldValidationError(fields={"scope": ["Use all or mine."]})
    return value


def filter_cases(qs, params, actor, today: date):
    """Case list filters: scope (all / mine), employee (id or "none"), insurer, insurance_type,
    status (a status, open, closed or overdue), due_from / due_to (expiry range), cohort
    (YYYY-MM of the due date), follow_up (today / missed) and q (client, policy number)."""
    if _scope(params) == "mine":
        qs = qs.filter(assigned_to__user=actor)
    employee = (params.get("employee") or "").strip()
    if employee.lower() == "none":
        qs = qs.filter(assigned_to__isnull=True)
    elif (employee_id := _int(params, "employee")) is not None:
        qs = qs.filter(assigned_to_id=employee_id)
    qs = qs.filter(_dimension_filters(params))
    status = (params.get("status") or "").strip()
    if status:
        if status not in STATUS_FILTERS:
            raise FieldValidationError(fields={"status": ["Not a valid status filter."]})
        if status == "open":
            qs = qs.filter(status__in=OPEN)
        elif status == "closed":
            qs = qs.filter(status__in=CLOSED)
        elif status == "overdue":
            qs = qs.filter(status__in=OPEN).filter(
                renewal_dates.past_grace_q(today, "due_date", "policy__insurance_type")
            )
        else:
            qs = qs.filter(status=status)
    if (start := _date(params, "due_from")) is not None:
        qs = qs.filter(due_date__gte=start)
    if (end := _date(params, "due_to")) is not None:
        qs = qs.filter(due_date__lte=end)
    if (params.get("cohort") or "").strip():
        start, end, _ = parse_month(params.get("cohort"), today)
        qs = qs.filter(due_date__gte=start, due_date__lt=end)
    follow_up = (params.get("follow_up") or "").strip()
    if follow_up:
        scheduled = RenewalFollowUp.objects.filter(status=RenewalFollowUpStatus.SCHEDULED)
        if follow_up == "today":
            scheduled = scheduled.filter(scheduled_on=today)
        elif follow_up == "missed":
            scheduled = scheduled.filter(scheduled_on__lt=today)
        else:
            raise FieldValidationError(fields={"follow_up": ["Use today or missed."]})
        qs = qs.filter(status__in=OPEN, pk__in=scheduled.values("case_id"))
    if q := (params.get("q") or "").strip()[:100]:
        condition = Q(policy__client__name__icontains=q) | Q(term__policy_number__icontains=q)
        qs = qs.filter(condition)
    return qs


# --- dashboard ------------------------------------------------------------------------------


def _uncased_policies(params, actor, scope_name):
    """Live policies in the caller's scope whose CURRENT term has no case yet."""
    qs = (
        scope.policies(actor)
        .filter(
            status=InsurancePolicy.Status.ACTIVE,
            current_term__isnull=False,
            current_term__renewal_case__isnull=True,
        )
        .filter(_dimension_filters(params, case_prefix=""))
    )
    if scope_name == "mine":
        qs = qs.filter(responsible_employee__user=actor)
    employee = (params.get("employee") or "").strip()
    if employee.lower() == "none":
        qs = qs.filter(responsible_employee__isnull=True)
    elif (employee_id := _int(params, "employee")) is not None:
        qs = qs.filter(responsible_employee_id=employee_id)
    return qs


def dashboard(*, actor, params) -> dict:
    """Cards and pipeline for the scope (all / mine) and the employee / insurer / type filters.
    'My renewals' is always the caller's own open cases."""
    _require_access(actor)
    today = timezone.localdate()
    scope_name = _scope(params)
    cases = filter_cases(
        scope.cases(actor),
        {k: params.get(k) for k in ("scope", "employee", "insurer", "insurance_type")},
        actor,
        today,
    )
    open_cases = cases.filter(status__in=OPEN)
    uncased = _uncased_policies(params, actor, scope_name)
    month_start, month_end = _month_bounds(today)
    expiry = "current_term__renewal_due"
    past_grace = renewal_dates.past_grace_q(today, "due_date", "policy__insurance_type")

    def uncased_between(start, end):
        return uncased.filter(**{f"{expiry}__gte": start, f"{expiry}__lte": end}).count()

    def open_between(start, end):
        return open_cases.filter(due_date__gte=start, due_date__lte=end).count()

    follow_ups = RenewalFollowUp.objects.filter(
        status=RenewalFollowUpStatus.SCHEDULED, case__in=open_cases
    )
    d = timedelta
    cards = {
        "upcoming_renewals": uncased_between(
            today + d(days=CASE_START_DAYS + 1), today + d(days=60)
        ),
        "my_renewals": scope.cases(actor).filter(status__in=OPEN, assigned_to__user=actor).count(),
        "follow_ups_due_today": follow_ups.filter(scheduled_on=today).count(),
        "follow_ups_missed": follow_ups.filter(scheduled_on__lt=today).count(),
        "overdue_renewals": open_cases.filter(past_grace).count(),
        "renewed_this_month": cases.filter(
            status=S.RENEWED, renewed_on__gte=month_start, renewed_on__lt=month_end
        ).count(),
        "declined_lost_this_month": cases.filter(
            status__in=(S.DECLINED, S.LOST),
            closed_at__gte=_aware(month_start),
            closed_at__lt=_aware(month_end),
        ).count(),
        "open_cases": open_cases.count(),
        "unassigned_cases": open_cases.filter(assigned_to__isnull=True).count(),
    }
    pipeline = {
        "overdue": open_cases.filter(past_grace).count(),
        "days_0_30": open_between(today, today + d(days=30))
        + uncased_between(today, today + d(days=30)),
        "days_31_60": open_between(today + d(days=31), today + d(days=60))
        + uncased_between(today + d(days=31), today + d(days=60)),
        "days_61_90": open_between(today + d(days=61), today + d(days=90))
        + uncased_between(today + d(days=61), today + d(days=90)),
    }
    return {
        "as_of": today,
        "scope": scope_name,
        "month": today.strftime("%Y-%m"),
        "is_manager": is_renewal_manager(actor),
        "cards": cards,
        "pipeline": pipeline,
        "definitions": {
            "upcoming_renewals": "Active policies expiring in 31-60 days (workflow not started).",
            "renewed_this_month": "Renewals completed this month (completion date), any cohort.",
            "declined_lost_this_month": "Cases closed as Declined or Lost this month.",
            "pipeline": "Open cases by due date plus active policies whose workflow has not "
            "started yet; overdue = open cases past their expiry date.",
        },
    }


# --- KPIs -----------------------------------------------------------------------------------


def _rate(numerator, denominator):
    if not denominator:
        return None  # undefined, never shown as 0 %
    return round(float(Decimal(numerator) * 100 / Decimal(denominator)), 1)


def _empty():
    return {
        "eligible": 0,
        "renewed": 0,
        "declined": 0,
        "lost": 0,
        "open": 0,
        "overdue": 0,
        "renewed_on_time": 0,
        "follow_ups_due": 0,
        "follow_ups_completed": 0,
        "follow_ups_missed": 0,
        "premium_due": Decimal("0"),
        "premium_renewed": Decimal("0"),
        "premium_renewed_new_terms": Decimal("0"),
    }


def _finish(row):
    row["conversion_rate"] = _rate(row["renewed"], row["eligible"])
    row["on_time_rate"] = _rate(row["renewed_on_time"], row["renewed"])
    row["follow_up_completion_rate"] = _rate(row["follow_ups_completed"], row["follow_ups_due"])
    row["premium_retention_rate"] = _rate(row["premium_renewed"], row["premium_due"])
    for key in ("premium_due", "premium_renewed", "premium_renewed_new_terms"):
        row[key] = str(row[key].quantize(Decimal("0.01")))
    return row


def kpis(*, actor, params) -> dict:
    """KPIs of one cohort month (default: the current IST month). Managers get one row per
    employee (plus Unassigned); other staff get their own row only. Totals cover the cohort."""
    _require_access(actor)
    today = timezone.localdate()
    start, end, label = parse_month(params.get("cohort"), today)
    manager = is_renewal_manager(actor)
    cases = list(
        scope.cases(actor)
        .filter(due_date__gte=start, due_date__lt=end)
        .filter(_dimension_filters(params))
        .select_related("term", "renewal_term", "assigned_to", "outcome_owner")
    )
    eligible = [c for c in cases if c.status not in EXCLUDED]
    follow_ups = defaultdict(lambda: {"due": 0, "completed": 0, "missed": 0})
    rows_fu = (
        RenewalFollowUp.objects.filter(case_id__in=[c.pk for c in eligible])
        .exclude(status=RenewalFollowUpStatus.CANCELLED)
        .values("case_id")
        .annotate(
            due=Count(
                "id", filter=Q(status=RenewalFollowUpStatus.COMPLETED) | Q(scheduled_on__lte=today)
            ),
            completed=Count("id", filter=Q(status=RenewalFollowUpStatus.COMPLETED)),
            missed=Count(
                "id", filter=Q(status=RenewalFollowUpStatus.SCHEDULED, scheduled_on__lt=today)
            ),
        )
    )
    for item in rows_fu:
        follow_ups[item["case_id"]] = item
    total = _empty()
    per_owner = {}
    names = {}
    frequencies = set()
    for case in eligible:
        owner = case.outcome_owner if case.status in CLOSED else case.assigned_to
        key = owner.pk if owner else None
        names[key] = owner.full_name if owner else "Unassigned"
        row = per_owner.setdefault(key, _empty())
        frequencies.add(case.term.premium_frequency)
        fu = follow_ups[case.pk]
        for target in (total, row):
            target["eligible"] += 1
            target["premium_due"] += case.term.premium_amount
            target["follow_ups_due"] += fu["due"]
            target["follow_ups_completed"] += fu["completed"]
            target["follow_ups_missed"] += fu["missed"]
            if case.status == S.RENEWED:
                target["renewed"] += 1
                target["premium_renewed"] += case.term.premium_amount
                if case.renewal_term is not None:
                    target["premium_renewed_new_terms"] += case.renewal_term.premium_amount
                if case.renewed_on <= case.due_date:  # the KPI keeps measuring the renewal date
                    target["renewed_on_time"] += 1
            elif case.status == S.DECLINED:
                target["declined"] += 1
            elif case.status == S.LOST:
                target["lost"] += 1
            else:
                target["open"] += 1
                if renewal_dates.is_past_grace(case.due_date, case.policy.insurance_type, today):
                    target["overdue"] += 1
    # Completeness: terms due in the cohort whose workflow has not started yet.
    not_started = (
        scope.policies(actor)
        .filter(
            status__in=(InsurancePolicy.Status.ACTIVE, InsurancePolicy.Status.LAPSED),
            current_term__renewal_due__gte=start,
            current_term__renewal_due__lt=end,
            current_term__renewal_case__isnull=True,
        )
        .filter(_dimension_filters(params, case_prefix=""))
        .count()
    )
    reasons = []
    if total["open"]:
        reasons.append(f"{total['open']} eligible case(s) still open.")
    if not_started:
        reasons.append(f"{not_started} policy term(s) due in this month have no case yet.")
    if end - timedelta(days=1) > today + timedelta(days=CASE_START_DAYS):
        reasons.append("Some terms due this month have not reached the 30-day workflow start.")
    from apps.org.models import Employee

    employee_filter = _int(params, "employee")
    own_employee = Employee.objects.filter(user=actor).first()
    own = own_employee.pk if own_employee else None
    rows = []
    for key, row in per_owner.items():
        if not manager and key != own:
            continue
        if manager and employee_filter is not None and key != employee_filter:
            continue
        rows.append({"employee_id": key, "employee_name": names[key], **_finish(row)})
    if not manager and own not in per_owner:
        rows.append(
            {
                "employee_id": own,
                "employee_name": own_employee.full_name if own_employee else None,
                **_finish(_empty()),
            }
        )
    rows.sort(key=lambda r: (r["employee_id"] is None, (r["employee_name"] or "").lower()))
    excluded = len(cases) - len(eligible)
    return {
        "cohort": label,
        "as_of": today,
        "status": "provisional" if reasons else "final",
        "provisional_reasons": reasons,
        "is_manager": manager,
        "excluded": excluded,
        "terms_without_case": not_started,
        "premium_frequency_mixed": len(frequencies) > 1,
        "total": _finish(total),
        "employees": rows,
    }


def calendar(*, actor, params) -> dict:
    """Month-wise renewal calendar over the SAME scoped case queryset and filters as the list and
    the dashboard (scope, employee, insurer, insurance_type, status, q). Nothing is a second
    source of truth: a day is the cases whose due date falls on it."""
    from calendar import monthrange

    today = timezone.localdate()
    raw = (params.get("month") or params.get("cohort") or "").strip()
    start, end, label = parse_month(raw or None, today)
    base = case_queryset(actor)
    filt = {k: v for k, v in params.items() if k not in ("month", "cohort", "due_from", "due_to")}
    qs = filter_cases(base, filt, actor, today).filter(
        due_date__gte=start, due_date__lt=end
    )  # parse_month: end is exclusive
    rows = list(qs.order_by("due_date", "id")[:1000])
    days: dict = {}
    for c in rows:
        d = days.setdefault(
            c.due_date.isoformat(),
            {
                "date": c.due_date,
                "total": 0,
                "open": 0,
                "renewed": 0,
                "declined": 0,
                "lost": 0,
                "overdue": 0,
                "cases": [],
            },
        )
        d["total"] += 1
        is_open = c.status in OPEN
        d["open"] += is_open
        d["renewed"] += c.status == "RENEWED"
        d["declined"] += c.status == "DECLINED"
        d["lost"] += c.status == "LOST"
        d["overdue"] += bool(is_open and c.overdue_at)
        d["cases"].append(c)
    prev_month = (start.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    next_month = end.strftime("%Y-%m")
    return {
        "month": start.strftime("%Y-%m"),
        "label": label,
        "previous": prev_month,
        "next": next_month,
        "first_weekday": start.weekday(),
        "days_in_month": monthrange(start.year, start.month)[1],
        "today": today,
        "summary": {
            "total": len(rows),
            "open": sum(d["open"] for d in days.values()),
            "renewed": sum(d["renewed"] for d in days.values()),
            "declined": sum(d["declined"] for d in days.values()),
            "lost": sum(d["lost"] for d in days.values()),
            "overdue": sum(d["overdue"] for d in days.values()),
        },
        "days": [days[k] for k in sorted(days)],
    }
