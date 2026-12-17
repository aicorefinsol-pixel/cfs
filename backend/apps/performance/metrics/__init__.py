"""System metrics: KPI actuals measured from operational records (RM policy v3).

A metric is a read-only function registered under a code (e.g. "RM_R01"). For one employee
and one month it returns a MetricValue: the measured ACTUAL in the KPI's unit, plus the counts
it was derived from (no personal data) as the evidence of the computation. The KRA engine
judges the actual against the plan line's target and direction (achievement), so targets,
weights and bands stay configuration and a metric never knows the policy's numbers.

Rules shared by every metric (approved D-08, D-09):
- A ratio metric whose denominator is zero is N/A (`na_reason`), and the month is rescaled;
  except when the metric declares `zero_when_empty` (R05: no meetings scores 0, not N/A).
- Nothing is rounded before the policy bands are applied: actuals are exact Fractions.
- Time semantics (item J, 23 Oct): AUDIT and LOGGING-DELAY facts use the server-recorded time
  (`logged_at`, `filed_at`); facts about WHEN a business event happened (a meeting held, an
  activity done) use the validated event time (`occurred_at` / `called_at`, which the services
  bound: never in the future, at most 24 h back for lead calls and 7 days back for client
  activities). Each metric states which one it uses (see rm.py and docs/KRA-RM-METRICS.md).
"""

from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction

REGISTRY: dict = {}
# Month-only reasons contributed by metric modules outside rm.py (HR Performance), merged into the
# catalogue.
EXTRA_MONTH_ONLY_REASON: dict = {}
_LOADED = False


@dataclass
class MetricValue:
    actual: Fraction | None
    na_reason: str = ""
    detail: dict = field(default_factory=dict)

    @property
    def applicable(self) -> bool:
        return self.actual is not None and not self.na_reason


@dataclass(frozen=True)
class MetricContext:
    employee: object
    period_start: object  # date
    period_end: object  # date
    start: object  # aware datetime (inclusive)
    end: object  # aware datetime (exclusive)
    cutoff: object  # aware datetime (min(now, month end))
    # Item B: the moment the metric is evaluated (defaults to the cutoff). A metric whose outcome
    # is judged after the month end (R10: a response window still open at month end) uses it;
    # everything else keeps measuring up to the cutoff.
    now: object = None

    @property
    def evaluated_at(self):
        return self.now or self.cutoff


def register(code: str, *, unit: str, label: str):
    def wrap(fn):
        REGISTRY[code] = {"fn": fn, "unit": unit, "label": label}
        return fn

    return wrap


def _load():
    global _LOADED
    if not _LOADED:
        from apps.hr_hiring import metrics as _h10  # noqa: F401  (HR_H10, Dec 2026)
        from apps.hr_performance import metrics as _hr  # noqa: F401  (HR_H05-H07, gated)
        from apps.insurance import kpi_metrics as _ins  # noqa: F401  (INS_I01-I18, Dec 2026)
        from apps.sourcing import (
            role_kpi_metrics as _roles,  # noqa: F401  (common lines of every role, L09, L13)
        )

        from . import rm  # noqa: F401  (registers the RM policy metrics)

        _LOADED = True


def known(code: str) -> bool:
    _load()
    return code in REGISTRY


def unit_of(code: str) -> str | None:
    """The registered unit (INR / PERCENT / COUNT) of a system metric, or None if unknown."""
    _load()
    item = REGISTRY.get(code)
    return item["unit"] if item else None


def _summary(fn) -> str:
    """The first paragraph of a metric function's docstring: how it is calculated."""
    doc = (fn.__doc__ or "").strip().split("\n\n")[0]
    return " ".join(doc.split())


def catalogue() -> list[dict]:
    """The registered (implemented) system metrics. Each is a monthly KRA measure; `day_measurable`
    says whether a one-day value is truthful (otherwise `day_note` gives the reason)."""
    _load()
    from .rm import DAY_MEASURABLE
    from .rm import MONTH_ONLY_REASON as RM_MONTH_ONLY

    MONTH_ONLY_REASON = {**RM_MONTH_ONLY, **EXTRA_MONTH_ONLY_REASON}

    return [
        {
            "code": code,
            "unit": item["unit"],
            "label": item["label"],
            "description": _summary(item["fn"]),
            "period": "MONTH",
            "day_measurable": code in DAY_MEASURABLE,
            "day_note": MONTH_ONLY_REASON.get(code, ""),
        }
        for code, item in sorted(REGISTRY.items())
    ]


def compute(code: str, context: MetricContext) -> MetricValue:
    _load()
    item = REGISTRY.get(code)
    if item is None:
        return MetricValue(actual=None, na_reason="UNKNOWN_METRIC")
    return item["fn"](context)


def ratio(
    numerator: int,
    denominator: int,
    *,
    percent=True,
    na_reason="ZERO_DENOMINATOR",
    zero_when_empty=False,
    **detail,
) -> MetricValue:
    """numerator / denominator (as a percentage by default), N/A on a zero denominator."""
    detail = {"numerator": numerator, "denominator": denominator, **detail}
    if denominator == 0:
        if zero_when_empty:
            return MetricValue(actual=Fraction(0), detail={**detail, "zero_when_empty": True})
        return MetricValue(actual=None, na_reason=na_reason, detail=detail)
    value = Fraction(numerator, denominator)
    return MetricValue(actual=value * 100 if percent else value, detail=detail)


def amount(total, **detail) -> MetricValue:
    return MetricValue(actual=Fraction(Decimal(total)), detail={"total": str(total), **detail})


def count(n: int, **detail) -> MetricValue:
    return MetricValue(actual=Fraction(n), detail={"count": n, **detail})


# --- achievement against a target (engine side) ---------------------------------------------

ACHIEVEMENT_CAP = Fraction(999)  # storage bound for an achievement percentage (9,6 digits)


def effective_target(target_value, basis: str, working_days: int) -> Fraction | None:
    if target_value is None:
        return None
    target = Fraction(Decimal(target_value))
    if basis == "PER_WORKING_DAY":
        target *= working_days
    return target


def achievement(actual: Fraction, target: Fraction | None, direction: str) -> Fraction | None:
    """Policy s6: higher is better -> actual / target; lower is better -> target / actual, and
    100% when at or under target (so an actual of 0 is 100%). None when there is no usable
    target (a higher-is-better target of 0 cannot be divided by)."""
    if target is None:
        return None
    if direction == "LOWER":
        if actual <= target:
            return Fraction(100)
        return min(ACHIEVEMENT_CAP, target * 100 / actual)
    if target <= 0:
        return None
    return min(ACHIEVEMENT_CAP, actual * 100 / target)
