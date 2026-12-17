"""Phase 7.3 settlement: turns the append-only HR adjustments and deduction applications of a KRA
month into its stored points, totals and band. The maths is apps.performance.deduction_math;
this module only decides which rows count and writes the results.

Which rows count (nothing is ever deleted or edited):
- Adjustment (E1, E2): the LATEST ScoreAdjustment of a KPI, if it is still valid - the KPI is
  applicable and its "after" points lie within [0, KPI maximum]. Its "after" points are the KPI's
  points before deductions, also after a recalculation (E14). An adjustment that is no longer
  valid (the KPI became N/A, or a new plan version lowered the maximum) is kept but not applied.
- Deduction: a DeductionApplication that is not a reversal, has not been reversed, and whose rule
  belongs to the month's plan version. A target that became N/A gives it nothing to take.
- Band ceiling (E9, E10): every active BAND_CEILING application caps the band; the lowest
  ceiling wins; points and totals are never changed by a ceiling.

Stored values keep 6 decimal places (ROUND_HALF_UP), like the engine: per KPI
adjustment = P - auto, deduction = P - final, final = auto + adjustment - deduction exactly;
the monthly final total is the sum of the stored final KPI points (E4).

50% month cap (approved 16 Oct 2026; maths in deduction_math.apply_month_cap): when the cap
binds (or deductions sit exactly at 50%), final KPI points are rounded UP to 6 places instead of
half up, so the STORED deduction total never exceeds 50% of the stored points before deductions
(auto + adjustment totals); settle() checks that on the values it stores and refuses otherwise.
The band is read from the month's score on the 10-point scale (N/A rescaling,
kra_engine.month_band); a month with nothing applicable has no band.
"""

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from fractions import Fraction

from django.db.models import Prefetch

from . import config_services
from . import deduction_math as dm
from .kra_engine import month_band
from .models import (
    CalculationModel,
    DeductionApplication,
    DeductionKind,
    MonthlyComponentResult,
    MonthlyKPIScore,
    MonthlyPerformance,
    PerformanceStatus,
    ScoreAdjustment,
)
from .services import PerformanceError, month_bounds

SIX = Decimal("0.000001")
ZERO = Decimal("0")


def to_points(value, rounding=ROUND_HALF_UP) -> Decimal:
    """A Fraction / Decimal as stored points (6 decimal places, half up by default)."""
    value = Fraction(value)
    return (Decimal(value.numerator) / Decimal(value.denominator)).quantize(SIX, rounding)


class MonthCapViolation(PerformanceError):
    code = "deduction_cap_violation"
    message = (
        "The stored deductions would exceed the plan's month deduction cap; nothing was saved."
    )


class PlanChangedUnderDeductions(PerformanceError):
    code = "plan_changed_under_deductions"
    message = (
        "Deductions applied under another KPI plan version are still active for this "
        "month; reverse them (under review) before it is recalculated."
    )


@dataclass
class Settlement:
    performance: object
    scores: list
    components: dict  # kpi score id -> [MonthlyComponentResult]
    latest_adjustment: dict  # kpi score id -> ScoreAdjustment | None
    adjustment_applied: dict  # kpi score id -> bool
    applications: list  # every DeductionApplication of the month (history)
    active_ids: set  # ids of the applications that count
    ceiling: object  # the Band that caps the month, or None
    result: dm.Result
    has_inputs: bool  # any adjustment or deduction row exists for the month
    automatic: list = None  # triggered rules evaluated for the month (policy s7)
    score_cap: object = None  # Decimal cap points of the lowest active score cap, or None
    cap_fraction: Fraction = dm.MONTH_CAP


def _rule(rule) -> dm.Rule:
    cap = None if rule.uncapped or rule.cap_pct is None else Fraction(rule.cap_pct)
    return dm.Rule(
        id=rule.pk,
        code=rule.code,
        name=rule.name,
        priority=rule.priority or 0,
        stacking=rule.stacking,
        cap_pct=cap,
    )


def _standing(applications) -> list:
    """Applications that are neither reversals nor reversed."""
    reversed_ids = {a.reverses_id for a in applications if a.reverses_id is not None}
    return [a for a in applications if a.reverses_id is None and a.pk not in reversed_ids]


def active_application_ids(performance, applications) -> set:
    return {
        a.pk
        for a in _standing(applications)
        if a.rule.plan_version_id == performance.weight_version_id
    }


def prepare_recalculation(employee, year: int, month: int) -> None:
    """Called in the same transaction just BEFORE the frozen 7.2 engine recalculates a KRA
    month (services.calculate_month). HR's settled adjustment / deduction points and band
    ceiling are set aside, so the engine computes, stores and audits the AUTOMATIC score only;
    settle() re-applies every valid adjustment and deduction right after (E14). Nothing of HR's
    append-only history is touched. A month whose standing deductions were applied under a plan
    version other than the one now applying is refused (they would otherwise stop counting
    silently): HR reverses them under review first."""
    performance = (
        MonthlyPerformance.objects.select_for_update()
        .filter(employee=employee, year=year, month=month)
        .first()
    )
    if (
        performance is None
        or performance.calculation_model != CalculationModel.KRA_POINTS
        or performance.status not in (PerformanceStatus.DRAFT, PerformanceStatus.CALCULATED)
    ):
        return  # nothing settled to set aside; the engine decides (and refuses) the rest
    standing = _standing(
        list(
            DeductionApplication.objects.filter(monthly_performance=performance).select_related(
                "rule"
            )
        )
    )
    if standing:
        resolution = config_services.resolve_plan(employee, month_bounds(year, month)[1])
        version = resolution.version
        if version is not None and any(a.rule.plan_version_id != version.pk for a in standing):
            raise PlanChangedUnderDeductions()
    MonthlyKPIScore.objects.filter(monthly_performance=performance).update(
        adjustment_points=ZERO, deduction_points=ZERO
    )
    if performance.band_ceiling_id is not None:
        MonthlyPerformance.objects.filter(pk=performance.pk).update(band_ceiling=None)


def _exact_actual(score, components):
    """The trigger KPI's measured actual, exact (D-09: no rounding before a threshold)."""
    for component in components:
        exact = (component.metric_detail or {}).get("actual_fraction")
        if exact:
            return Fraction(exact)
        if component.actual_value is not None:
            return Fraction(component.actual_value)
    return Fraction(score.actual_value) if score.actual_value is not None else None


def _trigger_value(rule, score, components):
    from . import metrics

    if score is None or score.not_applicable:
        return None  # nothing measured: a trigger never fires on an N/A KPI
    if rule.trigger_component:
        # one child of a grouped line (Insurance matrix): only that component is read
        components = [c for c in components if c.label_snapshot == rule.trigger_component]
        if not components or not all(c.applicable for c in components):
            return None
    if rule.trigger_basis == "DETAIL":
        found = (components[0].metric_detail or {}).get(rule.trigger_detail_key)
        return Fraction(found) if found is not None else None
    actual = _exact_actual(score, components)
    if actual is None:
        return None
    if rule.trigger_basis == "ACHIEVEMENT":
        target = next(
            (Fraction(c.target_value) for c in components if c.target_value is not None), None
        )
        return metrics.achievement(actual, target, score.direction_snapshot or "HIGHER")
    return actual


def evaluate_triggers(performance, scores, by_score) -> list[dict]:
    """Policy s7: "triggers are measured from the same data as the KPIs". Every active rule with
    a trigger KPI is evaluated on the month's measured values; within one trigger group only the
    most severe matching rule applies (L1 / L2 tiers). Read-only; returns one row per rule."""
    version = performance.weight_version
    if version is None:
        return []
    rules = list(
        version.deduction_rules.filter(trigger_kpi__isnull=False)
        .select_related("trigger_kpi")
        .order_by("priority", "code")
    )
    by_kpi = {s.kpi_id: s for s in scores}
    rows = []
    for rule in rules:
        score = by_kpi.get(rule.trigger_kpi_id)
        value = _trigger_value(rule, score, by_score.get(score.pk, []) if score else [])
        threshold = Fraction(rule.trigger_threshold)
        matched = bool(
            rule.is_active
            and value is not None
            and (value < threshold if rule.trigger_comparator == "LT" else value > threshold)
        )
        rows.append(
            {"rule": rule, "score": score, "value": value, "matched": matched, "applied": False}
        )
    groups = {}
    for row in rows:
        if not row["matched"]:
            continue
        key = row["rule"].trigger_group or f"rule:{row['rule'].pk}"
        groups.setdefault(key, []).append(row)
    for members in groups.values():

        def severity(row):
            rule = row["rule"]
            if rule.kind == DeductionKind.SCORE_CAP:
                return (1, -Fraction(rule.cap_points))  # a lower cap is more severe
            return (0, Fraction(rule.min_pct or 0))

        max(members, key=severity)["applied"] = True
    return rows


def valid_adjustment(score, adjustment) -> bool:
    return (
        adjustment is not None
        and not score.not_applicable
        and ZERO <= adjustment.after_points <= score.weight
    )


def compute(performance) -> Settlement:
    """Read-only: the settled values of a KRA month (nothing is written)."""
    components = MonthlyComponentResult.objects.select_related("component").order_by("id")
    adjustments = ScoreAdjustment.objects.order_by("created_at", "id")
    scores = list(
        performance.kpi_scores.select_related("kpi")
        .prefetch_related(
            Prefetch("component_results", queryset=components),
            Prefetch("adjustments", queryset=adjustments),
        )
        .order_by("id")
    )
    applications = list(
        DeductionApplication.objects.filter(monthly_performance=performance)
        .select_related("rule", "ceiling_band", "kpi_score__kpi", "component_result", "applied_by")
        .order_by("applied_at", "id")
    )
    active = active_application_ids(performance, applications)
    latest, applied, inputs = {}, {}, []
    by_score = {}
    for score in scores:
        history = list(score.adjustments.all())
        latest[score.pk] = history[-1] if history else None
        applied[score.pk] = valid_adjustment(score, latest[score.pk])
        by_score[score.pk] = list(score.component_results.all())
        inputs.append(
            dm.KpiInput(
                id=score.pk,
                weight=Fraction(score.weight),
                auto=Fraction(score.auto_points or 0),
                applicable=not score.not_applicable,
                adjusted=Fraction(latest[score.pk].after_points) if applied[score.pk] else None,
                components=tuple(
                    dm.ComponentInput(
                        id=r.pk, share=Fraction(r.share_snapshot or 0), applicable=r.applicable
                    )
                    for r in by_score[score.pk]
                ),
            )
        )
    deductions, ceilings, caps = [], [], []
    for item in applications:
        if item.pk not in active:
            continue
        if item.rule.kind == DeductionKind.BAND_CEILING:
            ceilings.append(item.ceiling_band or item.rule.ceiling_band)
            continue
        if item.rule.kind == DeductionKind.SCORE_CAP:
            caps.append(item.rule.cap_points)
            continue
        scope = item.rule.scope
        target = {dm.COMPONENT: item.component_result_id, dm.KPI: item.kpi_score_id}.get(scope)
        deductions.append(
            dm.Deduction(
                id=item.pk,
                rule=_rule(item.rule),
                percent=Fraction(item.percent),
                scope=scope,
                target_id=target,
            )
        )
    automatic = evaluate_triggers(performance, scores, by_score)
    for row in automatic:
        if not row["applied"]:
            continue
        rule = row["rule"]
        if rule.kind == DeductionKind.SCORE_CAP:
            caps.append(rule.cap_points)
            continue
        scope = rule.scope or dm.OVERALL
        target = None
        if scope == dm.KPI:
            target = row["score"].pk
        elif scope == dm.COMPONENT:
            first = by_score.get(row["score"].pk, [])
            target = first[0].pk if first else None
        deductions.append(
            dm.Deduction(
                id=-rule.pk,
                rule=_rule(rule),
                percent=Fraction(rule.min_pct),
                scope=scope,
                target_id=target,
            )
        )
    version = performance.weight_version if performance.weight_version_id else None
    method = version.deduction_stacking_method if version else ""
    cap_fraction = (Fraction(version.month_deduction_cap_pct) / 100) if version else dm.MONTH_CAP
    score_cap = min(caps) if caps else None
    limit = None
    if score_cap is not None:
        applicable_max = sum(
            (Fraction(s.weight) for s in scores if not s.not_applicable), Fraction(0)
        )
        limit = Fraction(score_cap) * applicable_max / 10  # cap on the 10-point scale (N/A)
    result = dm.settle(
        inputs,
        deductions,
        method,
        month_cap=not finalized_before_cap(performance),
        cap_fraction=cap_fraction,
        score_cap_total=limit,
    )
    ceiling = min((c for c in ceilings if c is not None), key=lambda b: b.min_points, default=None)
    return Settlement(
        performance=performance,
        scores=scores,
        components=by_score,
        latest_adjustment=latest,
        adjustment_applied=applied,
        applications=applications,
        active_ids=active,
        ceiling=ceiling,
        result=result,
        has_inputs=(
            bool(applications) or any(latest.values()) or any(row["applied"] for row in automatic)
        ),
        automatic=automatic,
        score_cap=score_cap if result.score_cap_applied else None,
        cap_fraction=cap_fraction,
    )


def finalized_before_cap(performance) -> bool:
    """A FINALIZED month whose STORED deductions exceed its plan's month cap (50% unless the
    plan sets another value) was finalized before the month cap rule (16 Oct 2026): it is shown
    exactly as it was stored (per-rule lines not cut), and it changes only through reopen +
    return like any finalized month (the cap then applies). Round 3 (G-12): compared with the
    plan's own cap instead of a fixed 50%, so a month legitimately settled under a plan cap
    above 50% is not mistaken for a pre-cap month (identical result for every 50% plan)."""
    if performance.status != PerformanceStatus.FINALIZED:
        return False
    stored = (performance.deduction_total, performance.auto_total, performance.adjustment_total)
    if any(value is None for value in stored):
        return False
    percentage = stored[0] - (performance.cap_reduction_total or ZERO)
    version = performance.weight_version if performance.weight_version_id else None
    cap = (Fraction(version.month_deduction_cap_pct) / 100) if version else dm.MONTH_CAP
    return Fraction(percentage) > Fraction(stored[1] + stored[2]) * cap


def _set(instance, values: dict) -> list:
    changed = [name for name, value in values.items() if getattr(instance, name) != value]
    for name in changed:
        setattr(instance, name, values[name])
    return changed


def _settled_rows(data: Settlement, final_rounding):
    """[(score, stored values)] and the month totals for one rounding of the final points."""
    totals = {
        "adjustment": ZERO,
        "deduction": ZERO,
        "final": ZERO,
        "max": ZERO,
        "auto": ZERO,
        "percentage": ZERO,
        "cap": ZERO,
    }
    rows = []
    for score in data.scores:
        outcome = data.result.kpis[score.pk]
        if score.not_applicable:
            values = {"adjustment_points": ZERO, "deduction_points": ZERO, "final_points": ZERO}
        else:
            points = to_points(outcome.points)
            # The percentage deductions (bounded by the month cap) and, on top, the score cap
            # (rounded DOWN so a capped month never shows more than its cap).
            pct_final = to_points(outcome.final + outcome.cap_reduction, final_rounding)
            final = pct_final
            if outcome.cap_reduction:
                final = min(pct_final, to_points(outcome.final, ROUND_FLOOR))
            values = {
                "adjustment_points": points - score.auto_points,
                "deduction_points": points - final,
                "final_points": final,
            }
            totals["max"] += score.weight
            totals["auto"] += score.auto_points
            totals["adjustment"] += values["adjustment_points"]
            totals["deduction"] += values["deduction_points"]
            totals["percentage"] += points - pct_final
            totals["cap"] += pct_final - final
        totals["final"] += values["final_points"]
        rows.append((score, values))
    return rows, totals


def settle(performance) -> Settlement:
    """Recompute and store the settled points, totals and band of a non-finalized KRA month
    from the automatic points and every valid HR adjustment / deduction. Never changes the
    record's version and never audits: the calling action does both. Writes only what changed,
    so a month without adjustments or deductions keeps exactly the engine's values."""
    if performance.status == PerformanceStatus.FINALIZED:
        raise ValueError("A finalized month is never settled again.")
    data = compute(performance)
    # Half up as before; if that would put the STORED deductions above 50% of the stored points
    # (the cap binds, or the deductions sit exactly at 50%), finals are rounded UP instead, which
    # keeps every stored deduction at or below its exact (capped) value.
    rounding = ROUND_HALF_UP
    rows, totals = _settled_rows(data, rounding)

    def over_cap(values):
        limit = Fraction(values["auto"] + values["adjustment"]) * data.cap_fraction
        return Fraction(values["percentage"]) > limit

    if over_cap(totals):
        rounding = ROUND_CEILING
        rows, totals = _settled_rows(data, rounding)
    # Component deductions round in the same direction as their KPI's deduction, so a component
    # never shows more than its KPI (finals rounded up = deductions rounded down).
    component_rounding = ROUND_FLOOR if rounding == ROUND_CEILING else ROUND_HALF_UP
    if over_cap(totals):
        raise MonthCapViolation()  # never expected: the maths and rounding above prevent it
    for score, values in rows:
        changed = _set(score, values)
        if changed:
            score.save(update_fields=[*changed, "updated_at"])
        outcome = data.result.kpis[score.pk]
        for component in data.components[score.pk]:
            taken = outcome.component_deductions.get(component.pk, 0)
            changed = _set(component, {"deduction_points": to_points(taken, component_rounding)})
            if changed:
                component.save(update_fields=changed)
    band = None
    if performance.band_scheme_id is not None:
        band = month_band(
            totals["final"], totals["max"], list(performance.band_scheme.bands.all()), data.ceiling
        )
    changed = _set(
        performance,
        {
            "max_points_applicable": totals["max"],
            "auto_total": totals["auto"],
            "adjustment_total": totals["adjustment"],
            "deduction_total": totals["deduction"],
            "final_total": totals["final"],
            "band": band,
            "band_name": band.name if band else "",
            "band_ceiling": data.ceiling,
            "cap_reduction_total": totals["cap"],
            "score_cap_points": data.score_cap if totals["cap"] else None,
        },
    )
    if changed:
        performance.save(update_fields=[*changed, "updated_at"])
    return data


# --- presentation (HR / Admin detail, audit snapshots, the employee view) ---------------------


def _target_labels(data: Settlement):
    kpis = {s.pk: s for s in data.scores}
    components = {c.pk: (c, kpis[s_id]) for s_id, rows in data.components.items() for c in rows}
    return kpis, components


def lines(data: Settlement) -> list[dict]:
    """One row per rule and target: the rule, the affected KPI / component and the points."""
    kpis, components = _target_labels(data)
    rows = []
    for line in data.result.lines:
        kpi_label = component_label = ""
        kpi_id = component_id = None
        if line.scope == dm.COMPONENT:
            component, score = components[line.target_id]
            kpi_id, kpi_label = score.kpi_id, score.name_snapshot or score.kpi.name
            component_id, component_label = component.component_id, component.label_snapshot
        elif line.scope == dm.KPI:
            score = kpis[line.target_id]
            kpi_id, kpi_label = score.kpi_id, score.name_snapshot or score.kpi.name
        rows.append(
            {
                "scope": line.scope,
                "rule_id": line.rule.id,
                "rule_code": line.rule.code,
                "rule_name": line.rule.name,
                "kpi_id": kpi_id,
                "kpi": kpi_label,
                "component_id": component_id,
                "component": component_label,
                "rate_pct": to_points(line.rate * 100),
                "effective": line.effective,
                "points": to_points(line.points),
                "application_ids": list(line.deduction_ids),
                "eligible_points": to_points(
                    line.eligible_points if line.eligible_points is not None else line.points
                ),
            }
        )
    automatic_ids = {-row["rule"].pk for row in (data.automatic or []) if row["applied"]}
    for row in rows:
        row["automatic"] = any(i in automatic_ids for i in row["application_ids"])
    for item in data.automatic or []:
        rule = item["rule"]
        if item["applied"] and rule.kind == DeductionKind.SCORE_CAP:
            rows.append(
                {
                    "scope": "OVERALL",
                    "rule_id": rule.pk,
                    "rule_code": rule.code,
                    "rule_name": rule.name,
                    "kpi_id": None,
                    "kpi": "",
                    "component_id": None,
                    "component": "",
                    "rate_pct": None,
                    "effective": data.score_cap is not None and rule.cap_points == data.score_cap,
                    "points": ZERO,
                    "application_ids": [],
                    "eligible_points": ZERO,
                    "cap_points": rule.cap_points,
                    "automatic": True,
                }
            )
    for item in data.applications:
        if item.pk in data.active_ids and item.rule.kind == DeductionKind.BAND_CEILING:
            band = item.ceiling_band or item.rule.ceiling_band
            score = item.kpi_score
            component = item.component_result
            rows.append(
                {
                    "scope": item.rule.scope,
                    "rule_id": item.rule_id,
                    "rule_code": item.rule.code,
                    "rule_name": item.rule.name,
                    "kpi_id": score.kpi_id if score else None,
                    "kpi": (score.name_snapshot or score.kpi.name) if score else "",
                    "component_id": component.component_id if component else None,
                    "component": component.label_snapshot if component else "",
                    "rate_pct": None,
                    "effective": band is not None
                    and data.ceiling is not None
                    and band.pk == data.ceiling.pk,
                    "points": ZERO,
                    "application_ids": [item.pk],
                    "ceiling_band": band.name if band else "",
                    "eligible_points": ZERO,
                }
            )
    return rows


def cap_summary(data: Settlement) -> dict:
    """The 50% month cap as computed now: limit, eligible deductions and whether it bound."""
    result = data.result
    return {
        "limit_pct": to_points(data.cap_fraction * 100).normalize(),
        "base_points": to_points(result.base),
        "limit_points": to_points(result.cap_limit),
        "eligible_points": to_points(result.eligible_deduction),
        "applied": result.cap_applied,
        "in_force": result.cap_in_force,
    }


def _plain(value):
    """JSON-safe copy for the audit log: Decimal / Fraction -> str, recursively."""
    from fractions import Fraction

    if isinstance(value, (Decimal, Fraction)):
        return str(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def snapshot(data: Settlement) -> dict:
    """What the month's numbers are, for the audit log (finalize / reopen / settle)."""
    return _plain(_snapshot(data))


def _snapshot(data: Settlement) -> dict:
    performance = data.performance
    return {
        "status": performance.status,
        "auto_total": str(performance.auto_total),
        "adjustment_total": str(performance.adjustment_total),
        "deduction_total": str(performance.deduction_total),
        "final_total": str(performance.final_total),
        "max_points_applicable": str(performance.max_points_applicable),
        "scaled_total": (
            str(performance.scaled_total) if performance.scaled_total is not None else None
        ),
        "band": performance.band_name,
        "band_ceiling": performance.band_ceiling.name if performance.band_ceiling else None,
        "kpis": {
            s.kpi.code: {
                "not_applicable": s.not_applicable,
                "auto_points": str(s.auto_points),
                "adjustment_points": str(s.adjustment_points),
                "deduction_points": str(s.deduction_points),
                "final_points": str(s.final_points),
            }
            for s in data.scores
        },
        "deductions": [
            {
                **row,
                "rate_pct": str(row["rate_pct"]) if row["rate_pct"] is not None else None,
                "points": str(row["points"]),
                "eligible_points": str(row["eligible_points"]),
            }
            for row in lines(data)
        ],
        "deduction_cap": {
            k: (str(v) if isinstance(v, Decimal) else v) for k, v in cap_summary(data).items()
        },
        "score_cap_points": str(performance.score_cap_points)
        if performance.score_cap_points is not None
        else None,
        "cap_reduction_total": str(performance.cap_reduction_total),
        "triggers": [
            {
                "rule_code": row["rule"].code,
                "kpi": row["rule"].trigger_kpi.code,
                "basis": row["rule"].trigger_basis,
                "comparator": row["rule"].trigger_comparator,
                "threshold": str(row["rule"].trigger_threshold),
                "active": row["rule"].is_active,
                "value": str(to_points(row["value"])) if row["value"] is not None else None,
                "matched": row["matched"],
                "applied": row["applied"],
            }
            for row in (data.automatic or [])
        ],
        "active_deduction_ids": sorted(data.active_ids),
    }
