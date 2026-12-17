"""Phase 7.3 annual KRA figures (approved E18, original section 16). Computed on demand from
the stored months; nothing is stored, so the figures always follow the finalized history.

A month counts when it is FINALIZED, is a KRA (points) month of the calendar year, and has an
applicable maximum above 0. Missing, provisional, under-review, legacy (0-100 scale) and
all-N/A months are NOT counted - never as 0.
    annual total   = sum of the counted months' SCALED totals (each on the 10-point scale, N/A
                     rescaling approved 16 Oct 2026; at most 12 x 10 = 120)
    annual average = annual total / number of counted months (none when no month counts)
The scaled total is derived from each month's stored final total and applicable maximum, so a
month finalized before the rescaling rule is counted on the same scale (its stored band label
is shown as it was finalized).
"""

from decimal import ROUND_HALF_UP, Decimal

from .models import CalculationModel, MonthlyPerformance, PerformanceStatus

SIX = Decimal("0.000001")
MAXIMUM_TOTAL = Decimal("120")
NO_RECORD = "NO_RECORD"
NOT_FINALIZED = "NOT_FINALIZED"
LEGACY = "LEGACY_SCALE"
NOT_APPLICABLE = "NOTHING_APPLICABLE"


def _exclusion(performance) -> str | None:
    if performance.calculation_model != CalculationModel.KRA_POINTS:
        return LEGACY
    if performance.status != PerformanceStatus.FINALIZED:
        return NOT_FINALIZED
    if not performance.max_points_applicable or performance.max_points_applicable <= 0:
        return NOT_APPLICABLE
    return None


def _annual_band(counted, average) -> str:
    if average is None:
        return ""
    from .kra_engine import band_for

    latest = counted[-1]
    version = latest.weight_version
    scheme = (
        version.annual_band_scheme
        if version is not None and version.annual_band_scheme_id
        else latest.band_scheme
    )
    if scheme is None:
        return ""
    band = band_for(average, list(scheme.bands.all()))
    return band.name if band else ""


def annual_summary(employee, year: int) -> dict:
    records = {p.month: p for p in MonthlyPerformance.objects.filter(employee=employee, year=year)}
    counted, excluded = [], []
    for month in range(1, 13):
        performance = records.get(month)
        reason = NO_RECORD if performance is None else _exclusion(performance)
        if reason is None:
            counted.append(performance)
        else:
            excluded.append(
                {
                    "month": month,
                    "reason": reason,
                    "status": performance.status if performance else "",
                }
            )
    total = sum((p.scaled_total for p in counted), Decimal("0"))
    average = (total / len(counted)).quantize(SIX, ROUND_HALF_UP) if counted else None
    return {
        # D-16 / RM policy s10: the annual average is classified with the plan's band table
        # (the latest counted month's annual band scheme, else its monthly scheme).
        "annual_band": _annual_band(counted, average),
        "employee": employee.pk,
        "year": year,
        "applicable_months": len(counted),
        "annual_total": total if counted else None,
        "annual_average": average,
        "maximum_total": MAXIMUM_TOTAL,
        "months": [
            {
                "id": p.pk,
                "month": p.month,
                "final_total": p.final_total,
                "max_points_applicable": p.max_points_applicable,
                "scaled_total": p.scaled_total,
                "band": p.band_name,
            }
            for p in counted
        ],
        "excluded": excluded,
    }
