"""Insurance KPI matrix I01-I18 as a NEW DRAFT version of the Insurance KRA plan (Dec 2026).

Nothing existing is edited. The latest INS_KRA version is CLONED: its seven parent lines (names,
KPIs and weights 3.00 / 1.50 / 1.50 / 1.00 / 1.00 / 1.00 / 1.00 = 10) are kept exactly; the I01-I18
children become components of their parent line, each with its own target, direction and the
guide's band credit; the guide's deductions become automatic triggers. The new version is a DRAFT:
every dagger figure of the guide is a placeholder, which blocks activation until Admin confirms it.
Idempotent; refuses (writes nothing) when the parent lines are not the expected seven.
"""

from datetime import date
from decimal import Decimal

from django.db import migrations

CONFIGURATION = "INS_KRA"
PLAN_NAME = "Insurance KRA (Role Guide I01-I18)"
BENCHMARK = "INS_BENCHMARK"
PROPORTIONAL = "INS_LINE_PROPORTIONAL"
FROM = date(2027, 1, 1)

# Guide s8 band credit: 100% -> full, 85-99 -> 80, 70-84 -> 60, 50-69 -> 40, below 50 -> 10.
STEPS = [("100", "100"), ("85", "80"), ("70", "60"), ("50", "40")]
BELOW_MIN = "10"

# parent KPI code -> (children). child: (id, label<=40, share = guide points, kind, metric / None,
# target, direction, dagger placeholder)
M, A = "METRIC", "MANUAL_ACTUAL"
PARENTS = {
    "INS_RENEWALS": [
        ("I01", "I01 Renewals closed before due", "2.10", M, "INS_I01", "95", "", True),
        ("I02", "I02 Forward tracker refreshed (weeks)", "0.55", A, None, "4", "", False),
        ("I03", "I03 Renewal contact 10+ days ahead", "0.55", M, "INS_I03", "95", "", False),
    ],
    "INS_LEAD_HANDLING": [
        ("I04", "I04 First contact within 2 working hrs", "0.80", M, "INS_I04", "95", "", False),
        ("I05", "I05 Weekly follow-up sheet (weeks)", "0.80", A, None, "4", "", False),
    ],
    "INS_COMPLIANCE": [
        ("I06", "I06 Reconciliations on time (of 2)", "0.55", A, None, "2", "", False),
        ("I07", "I07 Portal / policy data accuracy", "0.55", A, None, "98", "", True),
        ("I08", "I08 Documentation audit-ready", "0.50", A, None, "98", "", True),
    ],
    "INS_SALES_COORDINATION": [
        ("I09", "I09 Joint client meetings with RMs", "0.75", A, None, "8", "", False),
        ("I10", "I10 Weekly pipeline reviews", "0.30", A, None, "4", "", False),
    ],
    "INS_CLIENT_SERVICING": [
        ("I11", "I11 Servicing / claims within standard", "0.75", A, None, "95", "", True),
        ("I12", "I12 Queries answered in 1 working day", "0.25", A, None, "95", "", False),
        ("I13", "I13 Valid client escalations", "0.25", A, None, "0", "LOWER", True),
    ],
    "INS_CAPABILITY": [
        ("I14", "I14 Training sessions delivered", "0.80", A, None, "2", "", False),
    ],
    "INS_REVENUE": [
        ("I15", "I15 Insurance premium sourced", "0.125", M, "INS_I15", "100", "", False),
        ("I16", "I16 New SIP sourced", "0.125", M, "INS_I16", "100", "", False),
        ("I17", "I17 Loan case sourced", "0.125", M, "INS_I17", "100", "", False),
        ("I18", "I18 Lump sum sourced", "0.125", M, "INS_I18", "100", "", False),
    ],
}
EXPECTED_WEIGHTS = {
    "INS_RENEWALS": "3.00", "INS_LEAD_HANDLING": "1.50", "INS_COMPLIANCE": "1.50",
    "INS_SALES_COORDINATION": "1.00", "INS_CLIENT_SERVICING": "1.00",
    "INS_CAPABILITY": "1.00", "INS_REVENUE": "1.00",
}
LABEL = {child[0]: child[1] for kids in PARENTS.values() for child in kids}

# code, name, parent, child id, basis, key, comparator, threshold, pct, group
DEDUCTIONS = [
    ("D_RENEWAL_L1", "Missed or late renewal (L1)", "INS_RENEWALS", "I01", "DETAIL", "missed", "GT", "0", "30", "D_RENEWAL"),
    ("D_RENEWAL_L2", "Missed or late renewal (L2)", "INS_RENEWALS", "I01", "DETAIL", "missed", "GT", "2", "50", "D_RENEWAL"),
    ("D_RECON", "Delay in reconciliation", "INS_COMPLIANCE", "I06", "ACTUAL", "", "LT", "2", "25", "D_RECON"),
    ("D_LEADGAP_L1", "Gaps in lead follow-up (L1)", "INS_LEAD_HANDLING", "I04", "ACTUAL", "", "LT", "90", "10", "D_LEADGAP"),
    ("D_LEADGAP_L2", "Gaps in lead follow-up (L2)", "INS_LEAD_HANDLING", "I04", "ACTUAL", "", "LT", "75", "30", "D_LEADGAP"),
    ("D_DATA_L1", "Incorrect or incomplete data (L1)", "INS_COMPLIANCE", "I07", "ACTUAL", "", "LT", "95", "20", "D_DATA"),
    ("D_DATA_L2", "Incorrect or incomplete data (L2)", "INS_COMPLIANCE", "I07", "ACTUAL", "", "LT", "90", "40", "D_DATA"),
    # 10% per shortfall against 8 joint meetings, at most 50%
    *[(f"D_RMMEET_{n}", f"Missed RM interaction ({n} short)", "INS_SALES_COORDINATION", "I09",
       "ACTUAL", "", "LT", str(8 - n + 1), str(10 * n), "D_RMMEET") for n in range(1, 6)],
    # 20% per shortfall against 2 sessions, at most 40%
    ("D_TRAIN_1", "Skipped training session (1 short)", "INS_CAPABILITY", "I14", "ACTUAL", "", "LT", "2", "20", "D_TRAIN"),
    ("D_TRAIN_2", "Skipped training session (2 short)", "INS_CAPABILITY", "I14", "ACTUAL", "", "LT", "1", "40", "D_TRAIN"),
    ("D_ESC_L1", "Valid client escalation (L1)", "INS_CLIENT_SERVICING", "I13", "ACTUAL", "", "GT", "0", "20", "D_ESC"),
    ("D_ESC_L2", "Valid client escalation (L2)", "INS_CLIENT_SERVICING", "I13", "ACTUAL", "", "GT", "1", "50", "D_ESC"),
]


def forwards(apps, schema_editor):
    Version = apps.get_model("performance", "KPIWeightVersion")
    Weight = apps.get_model("performance", "KPIWeight")
    Component = apps.get_model("performance", "KPIComponent")
    ScoringRule = apps.get_model("performance", "ScoringRule")
    Step = apps.get_model("performance", "ScoringRuleStep")
    Deduction = apps.get_model("performance", "DeductionRule")

    if Version.objects.filter(configuration=CONFIGURATION, name=PLAN_NAME).exists():
        return  # already seeded
    source = Version.objects.filter(configuration=CONFIGURATION).order_by("-version").first()
    if source is None:
        return  # no Insurance plan on this database: nothing to clone
    lines = {w.kpi.code: w for w in Weight.objects.filter(weight_version=source).select_related("kpi")}
    found = {code: f"{w.weight:.2f}" for code, w in lines.items()}
    if found != EXPECTED_WEIGHTS:
        raise RuntimeError(
            "Refusing to seed the Insurance KPI matrix: the latest INS_KRA plan does not have the "
            f"seven expected parent lines and weights (found {found}). Nothing was written; "
            "decide the parent weights first, then add the matrix by cloning that version."
        )

    benchmark, created = ScoringRule.objects.get_or_create(
        code=BENCHMARK, version=1,
        defaults={"name": "Insurance guide band credit (100/80/60/40/10)", "status": "DRAFT",
                  "effective_from": FROM, "below_min_score_pct": Decimal(BELOW_MIN),
                  "method": "STEPS"})
    if created:
        for minimum, score in STEPS:
            Step.objects.create(rule=benchmark, min_achievement_pct=Decimal(minimum),
                                score_pct=Decimal(score))
    proportional, _ = ScoringRule.objects.get_or_create(
        code=PROPORTIONAL, version=1,
        defaults={"name": "Insurance parent line: weighted average of child credits (max 100%)",
                  "status": "DRAFT", "effective_from": FROM,
                  "below_min_score_pct": Decimal("0"), "method": "PROPORTIONAL"})

    plan = Version.objects.create(
        configuration=CONFIGURATION, version=source.version + 1, name=PLAN_NAME,
        effective_from=FROM, status="DRAFT", calculation_model="KRA_POINTS",
        band_scheme=source.band_scheme, annual_band_scheme=source.annual_band_scheme,
        credit_on_time=source.credit_on_time, credit_late=source.credit_late,
        credit_overdue=source.credit_overdue,
        deduction_stacking_method=source.deduction_stacking_method,
        month_deduction_cap_pct=source.month_deduction_cap_pct or Decimal("50"))
    new_lines = {}
    for position, (code, children) in enumerate(PARENTS.items(), start=1):
        old = lines[code]
        dagger = [c for c in children if c[7]]
        line = Weight.objects.create(
            weight_version=plan, kpi=old.kpi, weight=old.weight,
            display_name=old.display_name or old.kpi.name, scoring_rule=proportional,
            position=position, target_value=Decimal("100"), target_basis="PER_MONTH",
            target_is_placeholder=bool(dagger),
            target_note=(
                "Line target is not used: every child carries its own target. Placeholder until "
                "the dagger figures are confirmed: " + ", ".join(c[0] for c in dagger)
                if dagger else "Line target is not used: every child carries its own target."),
            group_label=old.kpi.name, evidence_required=True)
        new_lines[code] = line
        for index, (cid, label, share, kind, metric, target, direction, _d) in enumerate(children, start=1):
            Component.objects.create(
                plan_line=line, position=index, source_type=kind, label=label,
                contribution_share=Decimal(share), metric_code=metric or "",
                target_value=Decimal(target), direction=direction, scoring_rule=benchmark)

    for priority, (code, name, parent, child, basis, key, comparator, threshold, pct, group) in enumerate(DEDUCTIONS, start=1):
        Deduction.objects.create(
            plan_version=plan, code=code, name=name, kind="PERCENT_RANGE", scope="OVERALL",
            stacking="STACK", priority=priority, min_pct=Decimal(pct), max_pct=Decimal(pct),
            cap_pct=Decimal(pct), trigger_kpi=new_lines[parent].kpi, trigger_basis=basis,
            trigger_component=LABEL[child], trigger_detail_key=key, trigger_comparator=comparator,
            trigger_threshold=Decimal(threshold), trigger_group=group, is_active=True,
            description="Insurance Manager role guide s8 (figures marked for confirmation).")


def backwards(apps, schema_editor):
    # Raw, id-based deletes (as performance 0008 does): when this runs inside a longer rollback the
    # historical models of other apps can be stale, and ORM relation filters / collectors then fail.
    db = schema_editor.connection.alias if schema_editor is not None else "default"
    Version = apps.get_model("performance", "KPIWeightVersion")
    Weight = apps.get_model("performance", "KPIWeight")
    Component = apps.get_model("performance", "KPIComponent")
    ScoringRule = apps.get_model("performance", "ScoringRule")
    Step = apps.get_model("performance", "ScoringRuleStep")
    Deduction = apps.get_model("performance", "DeductionRule")
    plan = Version.objects.filter(configuration=CONFIGURATION, name=PLAN_NAME, status="DRAFT").first()
    if plan is not None:
        line_ids = list(Weight.objects.filter(weight_version_id=plan.pk).values_list("pk", flat=True))
        Deduction.objects.filter(plan_version_id=plan.pk)._raw_delete(db)
        Component.objects.filter(plan_line_id__in=line_ids)._raw_delete(db)
        Weight.objects.filter(pk__in=line_ids)._raw_delete(db)
        Version.objects.filter(pk=plan.pk)._raw_delete(db)
    rule_ids = list(ScoringRule.objects.filter(
        code__in=[BENCHMARK, PROPORTIONAL], status="DRAFT").values_list("pk", flat=True))
    Step.objects.filter(rule_id__in=rule_ids)._raw_delete(db)
    ScoringRule.objects.filter(pk__in=rule_ids)._raw_delete(db)


class Migration(migrations.Migration):
    dependencies = [
        ("insurance", "0015_term_renewal_due"),
        ("performance", "0021_component_targets_and_component_triggers"),
    ]
    operations = [migrations.RunPython(forwards, backwards)]
