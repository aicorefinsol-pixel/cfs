"""N8 (27 Oct 2026; decision register N8-6): a READ-ONLY "activation readiness" report.

Lists, for every KRA plan family, what is still waiting for an owner decision before the plan can
run: the activation problems the engine itself reports (placeholder targets included), the
deduction (section 7) rules still inactive, the effective date, the department + role defaults
and the active employees the plan currently resolves to. It changes nothing: no value is filled
in, no plan is activated and no default is created - those remain owner decisions (M-1, M-12,
D-06, M-26, M-7, M-15), made on the existing configuration screens.
"""

from datetime import date

from django.utils import timezone

from apps.core.timeutils import to_ist

from . import config_services
from .models import CalculationModel, KPIPlanDefault, KPIWeightVersion


def _latest_versions():
    latest = {}
    for version in (
        KPIWeightVersion.objects.filter(calculation_model=CalculationModel.KRA_POINTS)
        .exclude(status="RETIRED")
        .order_by("configuration", "-version")
    ):
        latest.setdefault(version.configuration, version)
    return [latest[c] for c in sorted(latest)]


def report(today: date | None = None) -> list[dict]:
    from apps.org.models import Employee

    today = today or to_ist(timezone.now()).date()
    employees = list(Employee.objects.filter(is_active=True).select_related("department", "user"))
    rows = []
    for version in _latest_versions():
        lines = list(version.weights.select_related("kpi").order_by("position", "id"))
        defaults = list(
            KPIPlanDefault.objects.filter(configuration=version.configuration)
            .filter(effective_to__isnull=True)
            .select_related("department", "role")
            .order_by("effective_from", "id")
        )
        on_day = max(today, version.effective_from)
        resolved = [
            e
            for e in employees
            if (r := config_services.resolve_plan(e, on_day)).state == "RESOLVED"
            and r.version is not None
            and r.version.configuration == version.configuration
        ]
        problems = config_services.plan_readiness(version) if version.status == "DRAFT" else []
        rows.append(
            {
                "configuration": version.configuration,
                "version": version.version,
                "status": version.status,
                "effective_from": version.effective_from,
                "activation_overdue": version.status == "DRAFT" and version.effective_from <= today,
                "activation_problems": problems,
                "placeholder_targets": [
                    line.kpi.code for line in lines if line.target_is_placeholder
                ],
                "inactive_deduction_rules": sorted(
                    version.deduction_rules.filter(is_active=False).values_list("code", flat=True)
                ),
                "defaults": [
                    {
                        "department": d.department.code,
                        "role": d.role.name,
                        "effective_from": d.effective_from,
                    }
                    for d in defaults
                ],
                "employees_resolving": len(resolved),
            }
        )
    return rows
