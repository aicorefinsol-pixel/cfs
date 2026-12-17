"""Insurance Manager KPI matrix I01-I18 (Dec 2026): system metrics.

Registered into apps.performance.metrics (loaded by its `_load`, like HR_H05-H07). Only KPIs whose
data is TRUSTWORTHY are measured here; every other child (I02, I05-I14) is a MANUAL_ACTUAL
component: MIS / Operations enter the actual WITH an evidence reference (the existing KRA evidence
workflow) and "a figure without proof scores zero" (guide s9).

  I01  renewals closed before due date          RenewalCase (assigned / outcome owner,
                                               due date, close time)
  I03  renewal communication >= 10 days ahead   first CONTACT_RECORDED event (server time) per case
  I04  lead first contact within 2 working hrs  referred prospect (sourcing) -> first logged
                                                contact, office hours from the company calendar
                                                office hours from the company calendar
  I15-I18 common quarterly business             SourcingCredit rows (verified completion
                                                 events only)

Time semantics follow the other metrics: facts about LOGGING use the server-recorded time.
"""

from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

from django.db.models import Q

from apps.performance.metrics import EXTRA_MONTH_ONLY_REASON, MetricValue, ratio, register

from .models import (
    InsuranceContact,
    RenewalCase,
    RenewalCaseEvent,
    RenewalCaseStatus,
)

CLOSED_ON_OR_BEFORE_DUE = (
    RenewalCaseStatus.RENEWED,
    RenewalCaseStatus.DECLINED,
    RenewalCaseStatus.LOST,
)
NOT_DUE = (RenewalCaseStatus.NOT_APPLICABLE, RenewalCaseStatus.CANCELLED)
INS_METRIC_CODES = ("INS_I01", "INS_I03", "INS_I04", "INS_I15", "INS_I16", "INS_I17", "INS_I18")
EXTRA_MONTH_ONLY_REASON.update(
    {
        code: "Measured over the whole month (or quarter), so it exists only as a month figure."
        for code in INS_METRIC_CODES
    }
)
FIRST_CONTACT_SECONDS = 2 * 3600
COMMUNICATION_LEAD_DAYS = 10


def _cases(ctx):
    """Renewal cases due in the month that belong to the employee: the OUTCOME owner once closed,
    the assignee while open. Cases of a cancelled policy or marked not applicable are not due."""
    return (
        RenewalCase.objects.filter(due_date__gte=ctx.period_start, due_date__lte=ctx.period_end)
        .exclude(status__in=NOT_DUE)
        .filter(
            Q(outcome_owner=ctx.employee) | Q(outcome_owner__isnull=True, assigned_to=ctx.employee)
        )
    )


def _due_so_far(ctx, cases):
    """Cases whose due date has arrived by the cutoff (a mid-month run does not call a renewal
    due later this month 'missed'), plus any already closed."""
    today = ctx.cutoff.date() if hasattr(ctx.cutoff, "date") else ctx.cutoff
    return [c for c in cases if c.due_date <= today or c.closed_at is not None]


@register("INS_I01", unit="PERCENT", label="I01 Renewals closed before due date")
def i01_renewals_closed_before_due(ctx):
    """Share of renewal cases due so far that were closed (renewed, declined or lost) on or before
    the due date. NOT_APPLICABLE and cancelled cases are excluded; the missed count is kept in
    the evidence."""
    from .renewal_accountability import classify

    rows = _due_so_far(ctx, _cases(ctx))
    missed = 0
    evidence = []
    for case in rows:
        # 7 Dec 2026: a client's documented refusal is not an employee miss (renewal_accountability)
        fact = classify(case, cutoff=ctx.cutoff, tz=ctx.cutoff.tzinfo)
        missed += fact["penalised"]
        evidence.append({"case": case.pk, **fact})
    value = ratio(len(rows) - missed, len(rows), due=len(rows), missed=missed)
    # the count of missed or late renewals drives deduction L1 / L2 (DETAIL trigger)
    value.detail["missed"] = missed
    value.detail["cases"] = evidence[:200]
    return value


@register("INS_I03", unit="PERCENT", label="I03 Renewal communication 10+ days before due")
def i03_communication_ten_days_ahead(ctx):
    """Share of due renewal cases whose first recorded client contact happened at least 10 days
    before the due date."""
    rows = _due_so_far(ctx, _cases(ctx))
    first_contact = {}
    events = (
        RenewalCaseEvent.objects.filter(
            case_id__in=[c.pk for c in rows], event_type="CONTACT_RECORDED"
        )
        .order_by("id")
        .values_list("case_id", "created_at")
    )
    for case_id, at in events:
        first_contact.setdefault(case_id, at)
    ahead = 0
    for case in rows:
        at = first_contact.get(case.pk)
        if at is not None and at.astimezone(ctx.cutoff.tzinfo).date() <= case.due_date - timedelta(
            days=COMMUNICATION_LEAD_DAYS
        ):
            ahead += 1
    return ratio(ahead, len(rows), due=len(rows), communicated_in_time=ahead)


@register("INS_I04", unit="PERCENT", label="I04 Lead first contact within 2 working hours")
def i04_first_contact_two_working_hours(ctx):
    """Dec 2026 rule. Every Insurance CFS Lead ASSIGNED to the Insurance Manager in the month,
    whatever its source (RM, Operations, Loan, HR, Management, direct, other).

    Clock: starts at the actual assignment / referral to the employee (`SourcingAssignment`,
    kind PROCESSING), NOT at lead creation; counts company working hours (10:00-18:00, working
    days).
    Stop: the first actual timestamped CALL / WHATSAPP / EMAIL communication log on the lead
    (`InsuranceContact`) at or after the assignment. A status change alone is not a contact.

    Result = contacted within 2 working hours / eligible leads x 100.
    * assigned, not contacted, and the 2 working hours HAVE elapsed -> in the denominator (late);
    * assigned, not contacted, window still open at the cutoff -> pending: not counted yet;
    * closed Not Interested / cancelled before the window elapsed and never contacted -> excluded
      (the lead was closed by the employee with a reason, it is not a miss);
    * no eligible lead at all -> N/A (never 0%): the KPI weight leaves the month's denominator."""
    from apps.calendars.services import working_seconds_between
    from apps.sourcing.models import (
        AssignmentKind,
        Product,
        SourcedProspect,
        SourcingAssignment,
        SourcingContact,
        SourcingStatus,
    )

    assigned = {}
    for a in SourcingAssignment.objects.filter(
        kind=AssignmentKind.PROCESSING,
        employee=ctx.employee,
        assigned_at__gte=ctx.start,
        assigned_at__lt=ctx.end,
        prospect__product=Product.INSURANCE,
    ).order_by("assigned_at", "id"):
        assigned[a.prospect_id] = (
            a.assigned_at
        )  # the latest assignment to this employee is the start
    leads = {
        p.pk: p
        for p in SourcedProspect.objects.filter(pk__in=list(assigned))
        .exclude(status=SourcingStatus.CANCELLED)
        .select_related("insurance_prospect")
    }
    in_time = late = pending = excluded = 0
    evidence = []
    for pid, since in sorted(assigned.items()):
        row = leads.get(pid)
        if row is None:
            excluded += 1
            continue
        # the first ACTUAL communication log: the lead-hub call log (SourcingContact) or, on the
        # linked Insurance prospect, an Insurance contact - whichever was recorded first
        modes = ("CALL", "WHATSAPP", "EMAIL")
        stamps = list(
            SourcingContact.objects.filter(prospect_id=pid, created_at__gte=since, mode__in=modes)
            .order_by("created_at", "id")
            .values_list("created_at", flat=True)[:1]
        )
        if row.insurance_prospect_id:
            stamps += list(
                InsuranceContact.objects.filter(
                    prospect_id=row.insurance_prospect_id, created_at__gte=since, mode__in=modes
                )
                .order_by("created_at", "id")
                .values_list("created_at", flat=True)[:1]
            )
        first = min(stamps) if stamps else None
        if first is not None:
            ok = working_seconds_between(since, first) <= FIRST_CONTACT_SECONDS
            in_time += ok
            late += not ok
            outcome = "IN_TIME" if ok else "LATE"
        else:
            window_over = working_seconds_between(since, ctx.cutoff) > FIRST_CONTACT_SECONDS
            closed = row.status == SourcingStatus.NOT_INTERESTED
            if closed and not window_over:
                excluded += 1
                outcome = "EXCLUDED_NOT_INTERESTED"
            elif window_over:
                late += 1
                outcome = "LATE_NOT_CONTACTED"
            else:
                pending += 1
                outcome = "PENDING"
        evidence.append(
            {
                "lead": row.lead_no,
                "assigned_at": since.isoformat(),
                "outcome": outcome,
                "first_contact_at": first.isoformat() if first else None,
            }
        )
    return ratio(
        in_time,
        in_time + late,
        eligible=in_time + late,
        assigned=len(assigned),
        contacted_in_time=in_time,
        late=late,
        pending=pending,
        excluded=excluded,
        leads=evidence,
    )


# --- I15-I18: common quarterly business (verified completion events) --------------------------


def _quarter_context(ctx):
    """(quarter_start, is_quarter_end_month). Scored at each quarter's last month; the other
    months carry the last COMPLETED quarter's result (the guide's I17 pattern, applied to all
    four because the targets are quarterly)."""
    from apps.sourcing import quarters

    this_q = quarters.quarter_start(ctx.period_start)
    if ctx.period_start.month % 3 == 0:
        return this_q
    prev_end = this_q - timedelta(days=1)
    return quarters.quarter_start(prev_end)


def _credits(ctx, product, quarter):
    from apps.sourcing.models import CreditState, SourcingCredit

    return SourcingCredit.objects.filter(
        source_employee=ctx.employee,
        product=product,
        quarter_start=quarter,
        state=CreditState.CREDITED,
    )


def _target(code, quarter):
    from apps.sourcing import services

    return services.target_for(code, quarter)


def _percent_of_target(ctx, code, product, *, want_ticket=False, in_quarter=False):
    """`in_quarter=True` (Insurance I15-I18, Dec 2026): the quarter that CONTAINS the month,
    cumulative to the cutoff - no month reset, credit already earned is retained, and the next
    quarter starts fresh (nothing carries over). The default (other roles) is unchanged: scored at
    the quarter-end month, other months carry the last completed quarter."""
    from apps.sourcing import quarters

    quarter = quarters.quarter_start(ctx.period_start) if in_quarter else _quarter_context(ctx)
    target = _target(code, quarter)
    if target is None:
        return MetricValue(
            actual=None, na_reason="NO_COMMON_TARGET", detail={"quarter": str(quarter)}
        )
    if quarter < date(2026, 10, 1):
        return MetricValue(
            actual=None, na_reason="BEFORE_FIRST_QUARTER", detail={"quarter": str(quarter)}
        )
    rows = list(_credits(ctx, product, quarter).values_list("amount", flat=True))
    total = sum((Decimal(a) for a in rows), Decimal(0))
    detail = {
        "quarter": quarters.label(quarter),
        "quarter_start": str(quarter),
        "credits": len(rows),
        "credited_total": str(total),
        "target": str(target.target_value),
        "target_version": target.version,
        "actual_amount": str(total),
        "actual_pct_uncapped": str(
            (Fraction(total) / Fraction(target.target_value) * 100).__float__().__round__(2)
        ),
        "quarter_to_date": bool(in_quarter),
    }
    if want_ticket:
        cases = len(rows)
        average = (total / cases) if cases else Decimal(0)
        cases_part = min(Fraction(cases) / Fraction(target.target_value), Fraction(1))
        ticket_part = (
            min(Fraction(average) / Fraction(target.min_average_ticket), Fraction(1))
            if cases
            else Fraction(0)
        )
        detail.update(
            cases=cases,
            average_ticket=str(average.quantize(Decimal("0.01"))),
            minimum_average_ticket=str(target.min_average_ticket),
        )
        return MetricValue(actual=cases_part * ticket_part * 100, detail=detail)
    pct = min(Fraction(total) / Fraction(target.target_value), Fraction(1)) * 100
    return MetricValue(actual=pct, detail=detail)


@register("INS_I15", unit="PERCENT", label="I15 Insurance premium sourced (% of quarterly target)")
def i15_premium(ctx):
    """First-year premium of policies issued from sourced prospects in the quarter, as a percentage
    of the Admin-set quarterly target."""
    return _percent_of_target(ctx, "I15", "INSURANCE", in_quarter=True)


@register("INS_I16", unit="PERCENT", label="I16 New SIP sourced (% of quarterly target)")
def i16_sip(ctx):
    """Monthly SIP instalment value of first instalments cleared in the quarter, as a percentage of
    the Admin-set quarterly target."""
    return _percent_of_target(ctx, "I16", "SIP", in_quarter=True)


@register("INS_I17", unit="PERCENT", label="I17 Loan case sourced (% of quarterly target)")
def i17_loan(ctx):
    """Loan cases disbursed in the quarter (average ticket at or above the minimum), as a percentage
    of the Admin-set quarterly target."""
    return _percent_of_target(ctx, "I17", "LOAN", want_ticket=True, in_quarter=True)


@register("INS_I18", unit="PERCENT", label="I18 Lump sum sourced (% of quarterly target)")
def i18_lumpsum(ctx):
    """Lump sums credited in the quarter, as a percentage of the Admin-set quarterly target."""
    return _percent_of_target(ctx, "I18", "LUMPSUM", in_quarter=True)
