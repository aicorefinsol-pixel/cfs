"""Seeds the department KRA plans as DRAFTS (approved 18 Oct: D-07, D-10, D-33). Nothing is
activated, no plan default is created and no existing row is modified (get_or_create only).

RM (policy v3, final): 16 KPI rows RM_R01..RM_R16 measured by system metrics, plan RM_KRA v1
DRAFT effective 2026-12-01 (proposed; activation is a separate Boss/Admin step, and no month is
recalculated retroactively), scoring rule RM_BENCHMARK v1 (100/85/70/50 -> 100/80/60/40, below
50 -> 10), bands = KRA_BANDS (policy s8, also the annual band), month deduction cap 50%,
policy s7 triggers (score caps 7.4 / 8.9; percentage L1/L2 tiers) and the two PROPOSED rules
(denied-without-evidence, non-compliant content) present but INACTIVE. Targets marked with a
dagger in the policy are stored as PLACEHOLDERS, which block activation until confirmed.

DM / INS / LOAN / HR (scorecard weights only; D-33): KPI rows + DRAFT plans with the weights and
one MANUAL_ENTRY component per line. No target, benchmark (scoring rule) or deduction is
invented: activation reports them missing. HR uses its 100-point weights divided by 10 and its
own DRAFT band scheme HR_BANDS (Top Performer / Strong / Average / Underperformer at
9 / 7.5 / 6 / 0); the HR family is HR-restricted (Boss-only, D-02).

Round 3 (19 Oct) safety guards:
- Forward REFUSES (nothing is written) when any code it would create already exists: a seeded
  KPI code, a plan version of a seeded family, the RM_BENCHMARK rule, the HR_BANDS scheme or a
  plan-family row, or when a department it needs (OPS, RM, DM, INS, LOAN, HR) or the KRA_BANDS v1
  scheme is missing. Earlier versions silently reused such objects.
- Reverse removes exactly these seeds, and only while every seeded row is still EXACTLY as
  seeded (every field compared with the seed definition and the model defaults; no row added to
  or removed from a seeded plan, rule or scheme) and unused (still DRAFT v1; no month, override,
  default, other plan line or deduction rule refers to them). Otherwise the reversal is refused
  and nothing changes: restore the backup instead.
"""

from datetime import date
from decimal import Decimal

from django.db import migrations

RM_FROM = date(2026, 12, 1)
DRAFT_FROM = date(2026, 12, 1)
RM_STEPS = [("100", "100"), ("85", "80"), ("70", "60"), ("50", "40")]

# code, name, weight, unit, direction, target, basis, placeholder, group, evidence source
RM_KPIS = [
    ("R01", "SIP booked (new monthly SIP value)", "1.00", "INR", "HIGHER", "200000", "PER_MONTH", False, "Revenue", "Transaction log (Ops)"),
    ("R02", "Lumpsum investment booked", "1.00", "INR", "HIGHER", "5000000", "PER_MONTH", False, "Revenue", "Transaction log (Ops)"),
    ("R03", "Insurance premium booked", "1.00", "INR", "HIGHER", "200000", "PER_MONTH", False, "Revenue", "Insurance tracker"),
    ("R04", "Loan amount disbursed", "1.00", "INR", "HIGHER", "10000000", "PER_MONTH", False, "Revenue", "Loan tracker"),
    ("R05", "Meeting-to-closure conversion", "0.50", "PERCENT", "HIGHER", "25", "PER_MONTH", True, "Conversion", "CRM"),
    ("R06", "Stale pipeline (no follow-up > 7 days)", "0.50", "PERCENT", "LOWER", "10", "PER_MONTH", True, "Conversion", "CRM"),
    ("R07", "New clients onboarded", "1.00", "COUNT", "HIGHER", "5", "PER_MONTH", False, "Client acquisition", "Onboarding register"),
    ("R08", "Outbound calls made (per working day)", "0.60", "COUNT", "HIGHER", "20", "PER_WORKING_DAY", True, "Activity", "Dialer / CRM call log"),
    ("R09", "Daily follow-up on digital leads", "0.60", "PERCENT", "HIGHER", "90", "PER_MONTH", True, "Activity", "CRM end-of-day report"),
    ("R10", "Lead response within 2 hours", "0.30", "PERCENT", "HIGHER", "90", "PER_MONTH", True, "Activity", "CRM timestamps"),
    ("R11", "Meetings held (per working day)", "0.50", "COUNT", "HIGHER", "2", "PER_WORKING_DAY", True, "Meetings and IAP", "CRM"),
    ("R12", "IAPs executed", "0.50", "COUNT", "HIGHER", "2", "PER_MONTH", False, "Meetings and IAP", "IAP register"),
    ("R13", "Quarterly portfolio-review coverage", "0.60", "PERCENT", "HIGHER", "100", "PER_MONTH", False, "Portfolio", "CRM"),
    ("R14", "Cross-sell: existing clients buying a new product category", "0.20", "COUNT", "HIGHER", "2", "PER_MONTH", True, "Portfolio", "CRM / transaction log"),
    ("R15", "CRM same-day update compliance", "0.40", "PERCENT", "HIGHER", "95", "PER_MONTH", True, "CRM discipline", "CRM audit (MIS)"),
    ("R16", "Client data completeness", "0.30", "PERCENT", "HIGHER", "95", "PER_MONTH", True, "CRM discipline", "CRM audit (MIS)"),
]

# code, name, kind, trigger KPI, basis, comparator, threshold, pct, cap points, group, active
RM_DEDUCTIONS = [
    ("CRM_NOT_UPDATED", "CRM not updated", "SCORE_CAP", "R15", "ACTUAL", "LT", "80", None, "7.40", "", True),
    ("PORTFOLIO_REVIEWS_MISSED", "Portfolio reviews missed", "SCORE_CAP", "R13", "ACTUAL", "LT", "90", None, "8.90", "", True),
    ("MEETINGS_BELOW_70", "Meetings below 70% of target", "PERCENT_RANGE", "R11", "ACHIEVEMENT", "LT", "70", "25", None, "", True),
    ("DIGITAL_LEADS_L1", "Digital leads left uncalled (L1)", "PERCENT_RANGE", "R09", "ACTUAL", "LT", "80", "10", None, "DIGITAL_LEADS", True),
    ("DIGITAL_LEADS_L2", "Digital leads left uncalled (L2)", "PERCENT_RANGE", "R09", "ACTUAL", "LT", "60", "25", None, "DIGITAL_LEADS", True),
    ("CLIENT_DATA_L1", "Incomplete client data (L1)", "PERCENT_RANGE", "R16", "ACTUAL", "LT", "90", "20", None, "CLIENT_DATA", True),
    ("CLIENT_DATA_L2", "Incomplete client data (L2)", "PERCENT_RANGE", "R16", "ACTUAL", "LT", "80", "40", None, "CLIENT_DATA", True),
    ("STALE_PIPELINE_L1", "High drop-off in pipeline (L1)", "PERCENT_RANGE", "R06", "ACTUAL", "GT", "25", "20", None, "STALE_PIPELINE", True),
    ("STALE_PIPELINE_L2", "High drop-off in pipeline (L2)", "PERCENT_RANGE", "R06", "ACTUAL", "GT", "40", "50", None, "STALE_PIPELINE", True),
    # Proposed in the policy (D-10): defined, INACTIVE; applied by the reviewer once approved.
    ("DENIED_NO_EVIDENCE_L1", "Leads closed as denied without evidence (L1, proposed)", "PERCENT_RANGE", None, "", "", None, "10", None, "", False),
    ("DENIED_NO_EVIDENCE_L2", "Leads closed as denied without evidence (L2, proposed)", "PERCENT_RANGE", None, "", "", None, "25", None, "", False),
    ("NON_COMPLIANT_CONTENT", "Non-compliant IAP / marketing content (proposed)", "SCORE_CAP", None, "", "", None, None, "7.40", "", False),
]

DEPARTMENT_PLANS = {
    # family: (department, plan name, [(kpi code, name, weight)], hr)
    "DM_KRA": ("DM", "Digital Marketing KRA", [
        ("DM_LEAD_GENERATION", "Lead Generation & Funnel Performance", "3.00"),
        ("DM_CAMPAIGN_ROI", "Campaign Effectiveness & ROI", "2.50"),
        ("DM_CONTENT", "Content Execution & Impact", "2.00"),
        ("DM_LEAD_MANAGEMENT", "Lead Management & Coordination", "1.00"),
        ("DM_BUSINESS_CONTRIBUTION", "Business Contribution", "1.00"),
        ("DM_EXECUTION_DISCIPLINE", "Execution Discipline", "0.50"),
    ], False),
    "INS_KRA": ("INS", "Insurance KRA", [
        ("INS_RENEWALS", "Renewal Effectiveness", "3.00"),
        ("INS_LEAD_HANDLING", "Lead Handling", "1.50"),
        ("INS_COMPLIANCE", "Compliance & Accuracy", "1.50"),
        ("INS_SALES_COORDINATION", "Sales Coordination", "1.00"),
        ("INS_CLIENT_SERVICING", "Client Servicing", "1.00"),
        ("INS_CAPABILITY", "Internal Capability Building", "1.00"),
        ("INS_REVENUE", "Revenue Contribution", "1.00"),
    ], False),
    "LOAN_KRA": ("LOAN", "Loans KRA", [
        ("LOAN_COLLECTIONS", "Collection Effectiveness", "3.00"),
        ("LOAN_FINANCIAL_COMPLIANCE", "Financial Accuracy & Compliance", "2.00"),
        ("LOAN_PROCESSING", "Loan Processing & Conversion", "1.50"),
        ("LOAN_PAYMENT_EXECUTION", "Payment Execution", "1.00"),
        ("LOAN_RM_COORDINATION", "RM Coordination", "1.00"),
        ("LOAN_BUSINESS_CONTRIBUTION", "Business Contribution", "1.00"),
        ("LOAN_REPORTING", "Reporting & Knowledge Sharing", "0.50"),
    ], False),
    "HR_KRA": ("HR", "HR KRA (100-point scorecard / 10)", [
        ("HR_HIRING", "Hiring & Talent Management", "2.00"),
        ("HR_PERFORMANCE_MGMT", "Performance Management", "2.00"),
        ("HR_DISCIPLINE", "Discipline & Compliance", "1.50"),
        ("HR_COORDINATION", "Coordination & Execution", "1.50"),
        ("HR_RETENTION", "Retention & Stability", "1.00"),
        ("HR_OPERATIONAL_SUPPORT", "Operational Support", "1.00"),
        ("HR_BUSINESS_CONTRIBUTION", "Business Contribution", "1.00"),
    ], True),
}
HR_BANDS = [("Top Performer", "9.0", 1), ("Strong", "7.5", 2), ("Average", "6.0", 3),
            ("Underperformer", "0", 4)]


SEED_DEPARTMENTS = ("OPS", "RM", "DM", "INS", "LOAN", "HR")
# The R08 evidence label was "CRM call log" in the 18 Oct seed; performance 0009 moves it to the
# policy text and back. Both are the untouched seed for the reverse check.
R08_LABELS = ("Dialer / CRM call log", "CRM call log")


def _seed_codes():
    kpis = [f"RM_{row[0]}" for row in RM_KPIS]
    for _dept, _name, lines, _hr in DEPARTMENT_PLANS.values():
        kpis += [code for code, _n, _w in lines]
    return kpis


def _refuse_collisions(apps):
    """Round 3: refuse instead of silently reusing an object the owner may have created."""
    KPI = apps.get_model("performance", "KPI")
    Version = apps.get_model("performance", "KPIWeightVersion")
    ScoringRule = apps.get_model("performance", "ScoringRule")
    BandScheme = apps.get_model("performance", "BandScheme")
    Family = apps.get_model("performance", "KPIPlanFamily")
    Department = apps.get_model("org", "Department")
    problems = []
    kpis = sorted(KPI.objects.filter(code__in=_seed_codes()).values_list("code", flat=True))
    if kpis:
        problems.append(f"KPI codes already exist: {', '.join(kpis)}")
    plans = sorted({f"{c} v{v}" for c, v in Version.objects.filter(
        configuration__in=SEEDED_FAMILIES).values_list("configuration", "version")})
    if plans:
        problems.append(f"plan versions already exist: {', '.join(plans)}")
    if ScoringRule.objects.filter(code="RM_BENCHMARK").exists():
        problems.append("scoring rule RM_BENCHMARK already exists")
    if BandScheme.objects.filter(code="HR_BANDS").exists():
        problems.append("band scheme HR_BANDS already exists")
    families = sorted(Family.objects.filter(
        code__in=[*SEEDED_FAMILIES, "OPERATIONS_KRA"]).values_list("code", flat=True))
    if families:
        problems.append(f"plan families already exist: {', '.join(families)}")
    found = set(Department.objects.filter(code__in=SEED_DEPARTMENTS).values_list("code",
                                                                                  flat=True))
    missing = [code for code in SEED_DEPARTMENTS if code not in found]
    if missing:
        problems.append(f"departments missing: {', '.join(missing)}")
    if not BandScheme.objects.filter(code="KRA_BANDS", version=1).exists():
        problems.append("band scheme KRA_BANDS v1 (performance 0004) is missing")
    if problems:
        raise RuntimeError(
            "Refusing to seed the policy plans (performance 0008): " + "; ".join(problems)
            + ". Nothing was written. Rename or remove the colliding objects (or restore the "
            "missing ones) and migrate again; see the migration guide pre-checks.")


def seed(apps, schema_editor):
    _refuse_collisions(apps)
    KPI = apps.get_model("performance", "KPI")
    Version = apps.get_model("performance", "KPIWeightVersion")
    Weight = apps.get_model("performance", "KPIWeight")
    Component = apps.get_model("performance", "KPIComponent")
    ScoringRule = apps.get_model("performance", "ScoringRule")
    Step = apps.get_model("performance", "ScoringRuleStep")
    BandScheme = apps.get_model("performance", "BandScheme")
    Band = apps.get_model("performance", "Band")
    DeductionRule = apps.get_model("performance", "DeductionRule")
    Family = apps.get_model("performance", "KPIPlanFamily")
    Department = apps.get_model("org", "Department")

    def family(code, name, dept_code, hr=False):
        Family.objects.get_or_create(code=code, defaults={
            "name": name, "department": Department.objects.filter(code=dept_code).first(),
            "is_hr_restricted": hr})

    family("OPERATIONS_KRA", "Operations KRA", "OPS")

    # --- RM -----------------------------------------------------------------------------
    family("RM_KRA", "Relationship Manager KRA (policy v3)", "RM")
    rule, created = ScoringRule.objects.get_or_create(code="RM_BENCHMARK", version=1, defaults={
        "name": "RM policy v3 benchmark", "status": "DRAFT", "effective_from": RM_FROM,
        "below_min_score_pct": Decimal("10"), "method": "STEPS"})
    if created:
        for minimum, score in RM_STEPS:
            Step.objects.create(rule=rule, min_achievement_pct=Decimal(minimum),
                                score_pct=Decimal(score))
    bands = BandScheme.objects.filter(code="KRA_BANDS", version=1).first()
    kpis = {}
    for code, name, _w, unit, direction, _t, _b, _p, group, evidence in RM_KPIS:
        kpis[code], _ = KPI.objects.get_or_create(code=f"RM_{code}", defaults={
            "name": f"{code} {name}", "score_source": "SYSTEM", "unit": unit,
            "direction": direction, "category": group, "evidence_source": evidence,
            "metric_code": f"RM_{code}", "kra_only": True, "is_active": True,
            "description": f"RM policy v3 {code}. Measured from operational records."})
    assert sum(Decimal(row[2]) for row in RM_KPIS) == Decimal("10.00")
    plan, created = Version.objects.get_or_create(configuration="RM_KRA", version=1, defaults={
        "name": "Relationship Manager KRA (policy v3)", "effective_from": RM_FROM,
        "status": "DRAFT", "calculation_model": "KRA_POINTS", "band_scheme": bands,
        "annual_band_scheme": bands, "credit_on_time": Decimal("1.00"),
        "credit_late": Decimal("0.25"), "credit_overdue": Decimal("0.00"),
        "deduction_stacking_method": "ADDITIVE", "month_deduction_cap_pct": Decimal("50")})
    if created:
        for position, (code, name, weight, _u, _d, target, basis, placeholder, group,
                       evidence) in enumerate(RM_KPIS, start=1):
            line = Weight.objects.create(
                weight_version=plan, kpi=kpis[code], weight=Decimal(weight),
                display_name=f"{code} {name}", scoring_rule=rule, position=position,
                target_value=Decimal(target), target_basis=basis,
                target_is_placeholder=placeholder,
                target_note=("Policy placeholder (dagger): confirm or replace with a 60-90 day "
                             "baseline before activation." if placeholder else "Policy v3 target."),
                group_label=group, evidence_required=True)
            Component.objects.create(plan_line=line, position=1, source_type="METRIC",
                                     metric_code=f"RM_{code}", label=f"System metric RM_{code}")
        for priority, (code, name, kind, trigger, basis, comparator, threshold, pct, cap,
                       group, active) in enumerate(RM_DEDUCTIONS, start=1):
            DeductionRule.objects.create(
                plan_version=plan, code=code, name=name, kind=kind, scope="OVERALL",
                stacking="STACK", priority=priority,
                min_pct=Decimal(pct) if pct else None, max_pct=Decimal(pct) if pct else None,
                cap_pct=Decimal(pct) if pct else None,
                cap_points=Decimal(cap) if cap else None,
                trigger_kpi=kpis[trigger] if trigger else None, trigger_basis=basis,
                trigger_comparator=comparator,
                trigger_threshold=Decimal(threshold) if threshold else None,
                trigger_group=group, is_active=active,
                description=("RM policy v3 s7." if active else
                             "Proposed in RM policy v3 s7; inactive until approved (D-10)."))

    # --- DM / INS / LOAN / HR -------------------------------------------------------------
    hr_scheme, created = BandScheme.objects.get_or_create(code="HR_BANDS", version=1, defaults={
        "name": "HR performance bands (100-point scorecard / 10)", "status": "DRAFT",
        "effective_from": DRAFT_FROM})
    if created:
        for name, minimum, position in HR_BANDS:
            Band.objects.create(scheme=hr_scheme, name=name, min_points=Decimal(minimum),
                                position=position)
    for configuration, (dept, plan_name, lines, hr) in DEPARTMENT_PLANS.items():
        family(configuration, plan_name, dept, hr=hr)
        assert sum(Decimal(w) for _, _, w in lines) == Decimal("10.00"), configuration
        rows = {}
        for code, name, _w in lines:
            rows[code], _ = KPI.objects.get_or_create(code=code, defaults={
                "name": name, "score_source": "MANAGER", "kra_only": True, "is_active": True,
                "category": plan_name, "description": "Scorecard KRA (weights only; targets, "
                "benchmarks and deductions not yet defined - D-33)."})
        version, created = Version.objects.get_or_create(
            configuration=configuration, version=1, defaults={
                "name": plan_name, "effective_from": DRAFT_FROM, "status": "DRAFT",
                "calculation_model": "KRA_POINTS",
                "band_scheme": hr_scheme if hr else bands,
                "annual_band_scheme": hr_scheme if hr else bands,
                "month_deduction_cap_pct": Decimal("50")})
        if created:
            for position, (code, name, weight) in enumerate(lines, start=1):
                line = Weight.objects.create(weight_version=version, kpi=rows[code],
                                             weight=Decimal(weight), position=position)
                Component.objects.create(plan_line=line, position=1, source_type="MANUAL_ENTRY",
                                         label=name)


SEEDED_FAMILIES = ["RM_KRA", *DEPARTMENT_PLANS]


_DEFAULT = object()


def _norm(value):
    if isinstance(value, Decimal):
        return value.normalize()
    return value


def _differences(obj, expected: dict, label: str) -> list[str]:
    """Every concrete field of a seeded row must equal the seed definition (``expected``,
    keyed by field name; foreign keys by the related id) or, where the seed did not set it, the
    model default. ``expected`` values may be a tuple of accepted alternatives (``("any", ...)``)."""
    out = []
    for field in obj._meta.concrete_fields:
        if field.primary_key or field.name == "created_at":
            continue
        actual = getattr(obj, field.attname)
        want = expected.get(field.name, _DEFAULT)
        if want is _DEFAULT:
            want = field.get_default()
        options = want[1:] if isinstance(want, tuple) and want and want[0] == "any" else (want,)
        if all(_norm(actual) != _norm(option) for option in options):
            out.append(f"{label}.{field.name}")
    return out


def _seed_drift(apps) -> list[str]:
    """What differs from the untouched seed (empty list = exactly as seeded)."""
    KPI = apps.get_model("performance", "KPI")
    Version = apps.get_model("performance", "KPIWeightVersion")
    Weight = apps.get_model("performance", "KPIWeight")
    Component = apps.get_model("performance", "KPIComponent")
    ScoringRule = apps.get_model("performance", "ScoringRule")
    Step = apps.get_model("performance", "ScoringRuleStep")
    BandScheme = apps.get_model("performance", "BandScheme")
    Band = apps.get_model("performance", "Band")
    DeductionRule = apps.get_model("performance", "DeductionRule")
    Family = apps.get_model("performance", "KPIPlanFamily")
    Department = apps.get_model("org", "Department")
    dept = dict(Department.objects.values_list("code", "pk"))
    bands = BandScheme.objects.filter(code="KRA_BANDS", version=1).first()
    bands_id = bands.pk if bands else None
    drift = []

    def one(model, label, **lookup):
        rows = list(model.objects.filter(**lookup))
        if len(rows) != 1:
            drift.append(f"{label} missing or duplicated")
            return None
        return rows[0]

    # families
    families = {"OPERATIONS_KRA": ("Operations KRA", "OPS", False),
                "RM_KRA": ("Relationship Manager KRA (policy v3)", "RM", False)}
    families.update({c: (n, d, hr) for c, (d, n, _l, hr) in DEPARTMENT_PLANS.items()})
    for code, (name, dcode, hr) in families.items():
        row = one(Family, f"family {code}", code=code)
        if row is not None:
            drift += _differences(row, {"code": code, "name": name, "department": dept.get(dcode),
                                        "is_hr_restricted": hr}, f"family {code}")
    # RM scoring rule + steps
    rule = one(ScoringRule, "RM_BENCHMARK", code="RM_BENCHMARK", version=1)
    if rule is not None:
        drift += _differences(rule, {"code": "RM_BENCHMARK", "version": 1,
                                     "name": "RM policy v3 benchmark", "status": "DRAFT",
                                     "effective_from": RM_FROM,
                                     "below_min_score_pct": Decimal("10"), "method": "STEPS"},
                              "RM_BENCHMARK")
        steps = sorted((_norm(s.min_achievement_pct), _norm(s.score_pct))
                       for s in Step.objects.filter(rule_id=rule.pk))
        if steps != sorted((_norm(Decimal(a)), _norm(Decimal(b))) for a, b in RM_STEPS):
            drift.append("RM_BENCHMARK steps")
    # HR bands
    hr_scheme = one(BandScheme, "HR_BANDS", code="HR_BANDS", version=1)
    if hr_scheme is not None:
        drift += _differences(hr_scheme, {"code": "HR_BANDS", "version": 1,
                                          "name": "HR performance bands (100-point scorecard / 10)",
                                          "status": "DRAFT", "effective_from": DRAFT_FROM},
                              "HR_BANDS")
        got = sorted((b.name, _norm(b.min_points), b.position)
                     for b in Band.objects.filter(scheme_id=hr_scheme.pk))
        if got != sorted((n, _norm(Decimal(m)), p) for n, m, p in HR_BANDS):
            drift.append("HR_BANDS bands")
    # KPIs
    kpi_ids = {}
    for code, name, _w, unit, direction, _t, _b, _p, group, evidence in RM_KPIS:
        row = one(KPI, f"KPI RM_{code}", code=f"RM_{code}")
        if row is None:
            continue
        kpi_ids[code] = row.pk
        drift += _differences(row, {
            "code": f"RM_{code}", "name": f"{code} {name}", "score_source": "SYSTEM",
            "unit": unit, "direction": direction, "category": group,
            "evidence_source": ("any", *R08_LABELS) if code == "R08" else evidence,
            "metric_code": f"RM_{code}", "kra_only": True, "is_active": True,
            "description": f"RM policy v3 {code}. Measured from operational records.",
            "updated_at": ("any", getattr(row, "updated_at", None))}, f"KPI RM_{code}")
    for _dept, plan_name, lines, _hr in DEPARTMENT_PLANS.values():
        for code, name, _w in lines:
            row = one(KPI, f"KPI {code}", code=code)
            if row is None:
                continue
            kpi_ids[code] = row.pk
            drift += _differences(row, {
                "code": code, "name": name, "score_source": "MANAGER", "kra_only": True,
                "is_active": True, "category": plan_name,
                "description": "Scorecard KRA (weights only; targets, benchmarks and "
                               "deductions not yet defined - D-33).",
                "updated_at": ("any", getattr(row, "updated_at", None))}, f"KPI {code}")
    # RM plan, lines, components, deduction rules
    plan = one(Version, "plan RM_KRA v1", configuration="RM_KRA", version=1)
    if plan is not None and rule is not None:
        drift += _differences(plan, {
            "configuration": "RM_KRA", "version": 1,
            "name": "Relationship Manager KRA (policy v3)", "effective_from": RM_FROM,
            "status": "DRAFT", "calculation_model": "KRA_POINTS", "band_scheme": bands_id,
            "annual_band_scheme": bands_id, "credit_on_time": Decimal("1.00"),
            "credit_late": Decimal("0.25"), "credit_overdue": Decimal("0.00"),
            "deduction_stacking_method": "ADDITIVE", "month_deduction_cap_pct": Decimal("50")},
            "plan RM_KRA")
        lines = {w.position: w for w in Weight.objects.filter(weight_version_id=plan.pk)}
        if sorted(lines) != list(range(1, len(RM_KPIS) + 1)):
            drift.append("plan RM_KRA lines added or removed")
        for position, (code, name, weight, _u, _d, target, basis, placeholder, group,
                       _e) in enumerate(RM_KPIS, start=1):
            line = lines.get(position)
            if line is None:
                continue
            drift += _differences(line, {
                "weight_version": plan.pk, "kpi": kpi_ids.get(code), "weight": Decimal(weight),
                "display_name": f"{code} {name}", "scoring_rule": rule.pk, "position": position,
                "target_value": Decimal(target), "target_basis": basis,
                "target_is_placeholder": placeholder,
                "target_note": ("Policy placeholder (dagger): confirm or replace with a 60-90 "
                                "day baseline before activation." if placeholder
                                else "Policy v3 target."),
                "group_label": group, "evidence_required": True}, f"RM_KRA line {code}")
            comps = list(Component.objects.filter(plan_line_id=line.pk))
            if len(comps) != 1:
                drift.append(f"RM_KRA line {code} components added or removed")
            else:
                drift += _differences(comps[0], {
                    "plan_line": line.pk, "position": 1, "source_type": "METRIC",
                    "metric_code": f"RM_{code}", "label": f"System metric RM_{code}"},
                    f"RM_KRA component {code}")
        rules = {r.code: r for r in DeductionRule.objects.filter(plan_version_id=plan.pk)}
        if set(rules) != {row[0] for row in RM_DEDUCTIONS}:
            drift.append("plan RM_KRA deduction rules added or removed")
        for priority, (code, name, kind, trigger, basis, comparator, threshold, pct, cap,
                       group, active) in enumerate(RM_DEDUCTIONS, start=1):
            row = rules.get(code)
            if row is None:
                continue
            drift += _differences(row, {
                "plan_version": plan.pk, "code": code, "name": name, "kind": kind,
                "scope": "OVERALL", "stacking": "STACK", "priority": priority,
                "min_pct": Decimal(pct) if pct else None, "max_pct": Decimal(pct) if pct else None,
                "cap_pct": Decimal(pct) if pct else None,
                "cap_points": Decimal(cap) if cap else None,
                "trigger_kpi": kpi_ids.get(trigger) if trigger else None, "trigger_basis": basis,
                "trigger_comparator": comparator,
                "trigger_threshold": Decimal(threshold) if threshold else None,
                "trigger_group": group, "is_active": active,
                "description": ("RM policy v3 s7." if active else
                                "Proposed in RM policy v3 s7; inactive until approved (D-10).")},
                f"RM_KRA rule {code}")
    # department plans
    for configuration, (_dept, plan_name, lines_def, hr) in DEPARTMENT_PLANS.items():
        version = one(Version, f"plan {configuration} v1", configuration=configuration, version=1)
        if version is None:
            continue
        scheme_id = hr_scheme.pk if (hr and hr_scheme is not None) else bands_id
        drift += _differences(version, {
            "configuration": configuration, "version": 1, "name": plan_name,
            "effective_from": DRAFT_FROM, "status": "DRAFT", "calculation_model": "KRA_POINTS",
            "band_scheme": scheme_id, "annual_band_scheme": scheme_id,
            "month_deduction_cap_pct": Decimal("50")}, f"plan {configuration}")
        if DeductionRule.objects.filter(plan_version_id=version.pk).exists():
            drift.append(f"plan {configuration} deduction rules added")
        lines = {w.position: w for w in Weight.objects.filter(weight_version_id=version.pk)}
        if sorted(lines) != list(range(1, len(lines_def) + 1)):
            drift.append(f"plan {configuration} lines added or removed")
        for position, (code, name, weight) in enumerate(lines_def, start=1):
            line = lines.get(position)
            if line is None:
                continue
            drift += _differences(line, {"weight_version": version.pk, "kpi": kpi_ids.get(code),
                                         "weight": Decimal(weight), "position": position},
                                  f"{configuration} line {code}")
            comps = list(Component.objects.filter(plan_line_id=line.pk))
            if len(comps) != 1:
                drift.append(f"{configuration} line {code} components added or removed")
            else:
                drift += _differences(comps[0], {"plan_line": line.pk, "position": 1,
                                                 "source_type": "MANUAL_ENTRY", "label": name},
                                      f"{configuration} component {code}")
    return drift


def unseed(apps, schema_editor):
    # Raw deletes (no ORM collector): historical models of other apps may be stale here.
    db = schema_editor.connection.alias
    Version = apps.get_model("performance", "KPIWeightVersion")
    Weight = apps.get_model("performance", "KPIWeight")
    Component = apps.get_model("performance", "KPIComponent")
    DeductionRule = apps.get_model("performance", "DeductionRule")
    ScoringRule = apps.get_model("performance", "ScoringRule")
    BandScheme = apps.get_model("performance", "BandScheme")
    KPI = apps.get_model("performance", "KPI")
    Family = apps.get_model("performance", "KPIPlanFamily")
    Monthly = apps.get_model("performance", "MonthlyPerformance")
    Assignment = apps.get_model("performance", "EmployeeKPIAssignment")
    Default = apps.get_model("performance", "KPIPlanDefault")
    versions = list(Version.objects.filter(configuration__in=SEEDED_FAMILIES))
    for version in versions:
        used = (version.status != "DRAFT" or version.version != 1
                or Monthly.objects.filter(weight_version_id=version.pk).exists()
                or Assignment.objects.filter(weight_version_id=version.pk).exists()
                or Default.objects.filter(configuration=version.configuration).exists())
        if used:
            raise RuntimeError(
                f"Refusing to reverse: plan {version.configuration} v{version.version} is in use "
                "or no longer the untouched seed. Restore the backup instead.")
    drift = _seed_drift(apps)
    if drift:
        raise RuntimeError(
            "Refusing to reverse performance 0008: the seeded configuration was changed after "
            f"seeding ({'; '.join(drift[:12])}{' ...' if len(drift) > 12 else ''}). Reversing "
            "would delete those edits. Nothing was changed. Restore the backup instead.")
    version_ids = [v.pk for v in versions]
    lines = Weight.objects.filter(weight_version_id__in=version_ids)
    line_ids = list(lines.values_list("pk", flat=True))
    kpi_ids = list(lines.values_list("kpi_id", flat=True))
    Component.objects.filter(plan_line_id__in=line_ids)._raw_delete(db)
    DeductionRule.objects.filter(plan_version_id__in=version_ids)._raw_delete(db)
    Weight.objects.filter(pk__in=line_ids)._raw_delete(db)
    Version.objects.filter(pk__in=version_ids)._raw_delete(db)
    for code in ("RM_BENCHMARK",):
        rule = ScoringRule.objects.filter(code=code, version=1, status="DRAFT").first()
        if rule is not None and not Weight.objects.filter(scoring_rule_id=rule.pk).exists():
            apps.get_model("performance", "ScoringRuleStep").objects.filter(
                rule_id=rule.pk)._raw_delete(db)
            ScoringRule.objects.filter(pk=rule.pk)._raw_delete(db)
    scheme = BandScheme.objects.filter(code="HR_BANDS", version=1, status="DRAFT").first()
    if scheme is not None and not Version.objects.filter(band_scheme_id=scheme.pk).exists() \
            and not Version.objects.filter(annual_band_scheme_id=scheme.pk).exists():
        apps.get_model("performance", "Band").objects.filter(scheme_id=scheme.pk)._raw_delete(db)
        BandScheme.objects.filter(pk=scheme.pk)._raw_delete(db)
    used_kpis = set(Weight.objects.filter(kpi_id__in=kpi_ids).values_list("kpi_id", flat=True))
    used_kpis |= set(DeductionRule.objects.filter(trigger_kpi_id__in=kpi_ids)
                     .values_list("trigger_kpi_id", flat=True))  # Round 3
    KPI.objects.filter(pk__in=[k for k in kpi_ids if k not in used_kpis])._raw_delete(db)
    Family.objects.filter(code__in=[*SEEDED_FAMILIES, "OPERATIONS_KRA"])._raw_delete(db)


class Migration(migrations.Migration):
    dependencies = [
        ("performance", "0007_policy_attributes"),
        ("org", "0005_seed_digital_marketing_department"),
    ]

    operations = [migrations.RunPython(seed, unseed)]
