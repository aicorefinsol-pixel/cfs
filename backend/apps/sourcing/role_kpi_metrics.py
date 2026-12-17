"""System metrics for the common business lines of every role guide, plus Loan L09 and L13.

Why this file exists (audit, 8 Dec 2026): the role guides give every role the same four common
business targets under DIFFERENT KPI codes, but until now only the Insurance codes (INS_I15-I18)
had a system metric. Each adapter below measures exactly what INS_I15-I18 measure, from the SAME
CommonTarget versions and the SAME CREDITED SourcingCredit rows, so a sale is counted once for
the company and once for its immutable source employee, whatever role that employee holds:

    underlying line      SIP    Insurance  Lumpsum  Loan        (CommonTarget code I16/I15/I18/I17)
    Digital Marketing    M01    M02        M03      M04
    HR Manager           H01    H02        H03      H04
    Loan Manager         L14    L15        L20      L16
    Operations Manager   O15    O16        O17      O18

NOTHING here sets a weight, target or penalty. A metric only becomes a score when Admin binds
it to a KPI line of a plan through the existing KRA configuration; no plan is created or
activated by this module.

L09 and L13 use the definitions in the Loan Manager Role Guide:
    L09  steps done within the standard / steps tracked (target >= 90%, weight 0.80 in the guide)
         Tracked here: the Loan P4 stage clocks held by the Loan Manager (P4.2, P4.3, P4.4,
         P4.6). P4.5 belongs to the referring RM and is never counted against the Loan Manager.
         P6 lender-side steps keep no stage clock yet, so they are NOT in this figure
         (reported in detail.scope).
    L13  pipeline reviews actually recorded by this employee in the month (guide: >= 2 a month).
         A scheduled reminder is not a review: only a LoanReview row counts."""

from apps.insurance.kpi_metrics import _percent_of_target
from apps.performance.metrics import EXTRA_MONTH_ONLY_REASON, count, ratio, register

# role-specific code -> (underlying CommonTarget code, product)
ROLE_COMMON = {
    "DM_M01": ("I16", "SIP"),
    "DM_M02": ("I15", "INSURANCE"),
    "DM_M03": ("I18", "LUMPSUM"),
    "DM_M04": ("I17", "LOAN"),
    "HR_H01": ("I16", "SIP"),
    "HR_H02": ("I15", "INSURANCE"),
    "HR_H03": ("I18", "LUMPSUM"),
    "HR_H04": ("I17", "LOAN"),
    "LOAN_L14": ("I16", "SIP"),
    "LOAN_L15": ("I15", "INSURANCE"),
    "LOAN_L20": ("I18", "LUMPSUM"),
    "LOAN_L16": ("I17", "LOAN"),
    "OPS_O15": ("I16", "SIP"),
    "OPS_O16": ("I15", "INSURANCE"),
    "OPS_O17": ("I18", "LUMPSUM"),
    "OPS_O18": ("I17", "LOAN"),
}
LABEL = {
    "SIP": "New SIP sourced",
    "INSURANCE": "Insurance premium sourced",
    "LUMPSUM": "Lump sum sourced",
    "LOAN": "Loan case sourced",
}
_NOTE = (
    "Measured over the whole quarter from credited sourcing events, "
    "so it exists only as a month figure."
)
EXTRA_MONTH_ONLY_REASON.update({code: _NOTE for code in ROLE_COMMON})
EXTRA_MONTH_ONLY_REASON.update(
    {
        "LOAN_L09": "Measured over the month's tracked steps.",
        "LOAN_L13": "A monthly count of recorded reviews.",
    }
)


def _make(code, under, product):
    def fn(ctx):
        v = _percent_of_target(ctx, under, product, want_ticket=(product == "LOAN"))
        v.detail = {**v.detail, "common_target_code": under, "role_code": code.split("_", 1)[1]}
        return v

    fn.__doc__ = (
        f"{LABEL[product]} (% of the Admin-set common target {under}); same credits as INS_{under}."
    )
    return fn


for _code, (_under, _product) in ROLE_COMMON.items():
    register(
        _code, unit="PERCENT", label=f"{_code.split('_', 1)[1]} {LABEL[_product]} (% of target)"
    )(_make(_code, _under, _product))

L09_STAGES = ("LOAN_P4_2", "LOAN_P4_3", "LOAN_P4_4", "LOAN_P4_6")


@register("LOAN_L09", unit="PERCENT", label="L09 Loan case steps within standard")
def l09_steps_within_standard(ctx):
    """Of the Loan P4 steps this employee holds whose clock started in the month and has been
    decided (completed, or overdue), the share completed within the standard. A clock still running
    inside its window is not counted yet. A step the lender or client delayed is not a miss only if
    it is recorded as such; the stage clock is the single source, so nothing is inferred here."""
    from apps.sourcing.models import LeadStageSla

    rows = LeadStageSla.objects.filter(
        employee=ctx.employee,
        stage__in=L09_STAGES,
        started_at__gte=ctx.start,
        started_at__lt=ctx.end,
    )
    met = late = 0
    for r in rows:
        if r.completed_at is not None:
            if r.completed_at <= r.due_at:
                met += 1
            else:
                late += 1
        elif ctx.cutoff > r.due_at:
            late += 1  # the window passed and the step was never completed
    return ratio(
        met,
        met + late,
        tracked=met + late,
        within_standard=met,
        late=late,
        scope=(
            "Loan P4.2, P4.3, P4.4 and P4.6 stage clocks only; P6 lender steps are not clocked yet"
        ),
    )


@register("LOAN_L13", unit="COUNT", label="L13 Pipeline reviews held with RMs")
def l13_reviews_held(ctx):
    """Reviews recorded by this employee in the month. Only a LoanReview row counts;
    a reminder never does."""
    from apps.sourcing.models import LoanReview

    n = LoanReview.objects.filter(
        held_by=ctx.employee.user, held_at__gte=ctx.start, held_at__lt=ctx.end
    ).count()
    return count(n)
