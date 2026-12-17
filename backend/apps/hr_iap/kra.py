"""The effective APPROVED HR KRA parameters for H05 (monthly IAP count and minimum attendees).

Read from the ACTIVE KRA plan version effective on the date, on the line whose KPI or METRIC
component is HR_H05, from that line's `metric_params` (edited by Admin in KRA Config while the
plan is a DRAFT, audited by apps.performance.config_services). A DRAFT or RETIRED version is never
read. When no active line carries a value, the configured default in settings is used and the
source is reported as DEFAULT."""

from dataclasses import dataclass

from django.conf import settings
from django.db.models import Q

from apps.performance.models import CalculationModel, KPIWeight, WeightVersionStatus

METRIC = "HR_H05"


@dataclass(frozen=True)
class H05Params:
    min_attendees: int
    monthly_target: int
    source: str  # "KRA" or "DEFAULT"
    plan_version_id: int | None


def _lines_on(day):
    return (
        KPIWeight.objects.filter(
            weight_version__status=WeightVersionStatus.ACTIVE,
            weight_version__calculation_model=CalculationModel.KRA_POINTS,
            weight_version__effective_from__lte=day,
        )
        .filter(
            Q(weight_version__effective_to__isnull=True) | Q(weight_version__effective_to__gte=day)
        )
        .filter(Q(kpi__metric_code=METRIC) | Q(components__metric_code=METRIC))
        .select_related("weight_version")
        .distinct()
        .order_by("-weight_version__effective_from", "-weight_version__version", "-id")
    )


def effective_h05(day) -> H05Params:
    line = _lines_on(day).first()
    params = (line.metric_params or {}) if line is not None else {}
    minimum = params.get("min_attendees")
    target = params.get("monthly_target")
    from_kra = minimum is not None
    return H05Params(
        min_attendees=int(minimum)
        if minimum is not None
        else int(settings.HR_IAP_DEFAULT_MIN_ATTENDEES),
        monthly_target=int(target)
        if target is not None
        else int(settings.HR_IAP_DEFAULT_MONTHLY_TARGET),
        source="KRA" if from_kra else "DEFAULT",
        plan_version_id=line.weight_version_id if (line is not None and from_kra) else None,
    )
