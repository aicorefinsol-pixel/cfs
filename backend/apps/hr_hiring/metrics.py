"""HR_H10 - Hiring & Recruitment, weight 0.75 of the HR scorecard (target 100%).

Each requirement carries three stages (Prepare JD / Conduct Interview / Close Position) whose
weights are frozen on the requirement from the H10 matrix version in force when Admin initiated it.
A stage earns its frozen credit only once it is completed WITH evidence, and the credit belongs to
the employee who performed it.

actual % = sum(credit earned) / sum(credit available to this employee) x 100, over the requirements
initiated in the month (IST month of Admin's initiation), cancelled ones excluded. A stage that was
never performed counts against the current owner of the requirement only.

A month with no eligible requirement scores the FULL 0.75: the metric is 100% (never N/A, so the
KRA engine does not rescale and the HR maximum stays 10.00). A requirement still in progress makes
the month PENDING (pending > 0), which the engine already treats as a finalization blocker."""

from decimal import Decimal
from fractions import Fraction

from django.conf import settings
from django.db.models import Q

from apps.performance.metrics import EXTRA_MONTH_ONLY_REASON, MetricValue, register

from .models import STAGE_ORDER, Evidence, Requirement, RequirementStatus

_MONTH_ONLY = (
    "Measured per requirement initiated in the month, so it exists only for a whole month."
)
EXTRA_MONTH_ONLY_REASON["HR_H10"] = _MONTH_ONLY


def _gated() -> MetricValue:
    return MetricValue(
        actual=None, na_reason="HR_RULES_NOT_CONFIRMED", detail={"pending": 1, "gated": True}
    )


def month_requirements(employee, year, month):
    return (
        Requirement.objects.filter(period_year=year, period_month=month)
        .exclude(status=RequirementStatus.CANCELLED)
        .filter(Q(hr_owner=employee) | Q(stages__completed_by=employee))
        .select_related("matrix")
        .prefetch_related("stages")
        .distinct()
    )


def evaluate(employee, year, month) -> dict:
    """The H10 figures for one employee and month; a plain dict so reports can reuse it."""
    pending = 0
    rows = []
    earned_d, possible_d = Decimal("0"), Decimal("0")
    for req in month_requirements(employee, year, month):
        done = {s.stage: s for s in req.stages.all()}
        with_evidence = {
            e for e in Evidence.objects.filter(requirement=req).values_list("stage", flat=True)
        }
        r_earned = r_possible = Decimal("0")
        for stage in STAGE_ORDER:
            rec = done.get(stage)
            if rec is not None and rec.completed_by_id == employee.pk:
                r_possible += rec.credit
                if stage in with_evidence:
                    r_earned += rec.credit
            elif rec is None and req.hr_owner_id == employee.pk:
                r_possible += req.matrix.weight_of(stage)  # not performed yet / never performed
        if r_possible == 0:
            continue
        unresolved = req.status == RequirementStatus.ACTIVE and req.hr_owner_id == employee.pk
        pending += 1 if unresolved else 0
        earned_d += r_earned
        possible_d += r_possible
        rows.append(
            {
                "requirement": req.ref,
                "status": req.status,
                "earned": str(r_earned),
                "possible": str(r_possible),
                "pending": unresolved,
            }
        )
    return {"earned": earned_d, "possible": possible_d, "pending": pending, "requirements": rows}


@register("HR_H10", unit="PERCENT", label="H10 Hiring and recruitment (stage credit with evidence)")
def h10_hiring(ctx):
    """Credit earned for completed, evidenced hiring stages / credit available x 100, over the
    requirements Admin initiated in the month. No requirement in the month scores 100% (full
    weight);
    a requirement still in progress makes the month pending."""
    if not settings.HR_PERFORMANCE_SCORING_ENABLED:
        return _gated()
    data = evaluate(ctx.employee, ctx.period_start.year, ctx.period_start.month)
    if not data["requirements"]:
        return MetricValue(
            actual=Fraction(100),
            detail={"source": "no_eligible_requirement", "pending": 0, "requirements": []},
        )
    actual = Fraction(data["earned"]) / Fraction(data["possible"]) * 100
    explanation = (
        f"{data['pending']} hiring requirement(s) are still in progress; "
        "the score is provisional until they are closed or cancelled."
        if data["pending"]
        else ""
    )
    return MetricValue(
        actual=actual,
        detail={
            "source": "requirements",
            "earned": str(data["earned"]),
            "possible": str(data["possible"]),
            "pending": data["pending"],
            "pending_reason": explanation,
            "requirements": data["requirements"],
        },
    )
