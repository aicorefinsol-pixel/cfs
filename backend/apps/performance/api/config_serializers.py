"""Phase 7.1 KRA configuration API shapes. Choice values travel as plain strings (validated by
apps.performance.config_services), and every class is prefixed KpiCfg so the OpenAPI component
names never collide with existing ones."""

from decimal import Decimal

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.org.models import Department, Employee
from apps.recurring.models import Responsibility

from ..models import KPI, Band, BandScheme, KPIWeightVersion, ScoringRule
from .fields import WeightField

TARGET_HELP = (
    "Percentage KPIs are entered in percentage points: 90 means 90%, 0.9 means "
    "0.9% (nothing is rescaled). Higher is better: greater than 0; lower is better: "
    "0 or more; at most 100, except meeting-to-closure (R05), which may exceed 100."
)

# --- references ------------------------------------------------------------------------------


class KpiCfgKpiRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class KpiCfgVersionedRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    version = serializers.IntegerField()
    name = serializers.CharField()
    status = serializers.CharField()


class KpiCfgPlanRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    configuration = serializers.CharField()
    version = serializers.IntegerField()
    name = serializers.CharField()
    status = serializers.CharField()
    calculation_model = serializers.CharField()


class KpiCfgBandRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    min_points = serializers.DecimalField(max_digits=5, decimal_places=2)


class KpiCfgResponsibilityRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class KpiCfgDepartmentRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class KpiCfgEmployeeRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()


# --- read shapes -------------------------------------------------------------------------------


class KpiCfgKpiSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()
    description = serializers.CharField()
    is_active = serializers.BooleanField()
    unit = serializers.CharField()
    direction = serializers.CharField()
    category = serializers.CharField()
    evidence_source = serializers.CharField()
    metric_code = serializers.CharField()


class KpiCfgComponentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    plan_line = serializers.IntegerField(source="plan_line_id")
    position = serializers.IntegerField()
    source_type = serializers.CharField()
    responsibility = KpiCfgResponsibilityRefSerializer(allow_null=True)
    label = serializers.CharField()
    contribution_share = serializers.DecimalField(max_digits=9, decimal_places=6)
    task_scope = serializers.CharField()
    manual_match = serializers.CharField()
    verification_policy = serializers.CharField()
    metric_code = serializers.CharField()
    target_value = serializers.DecimalField(max_digits=18, decimal_places=4, allow_null=True)
    direction = serializers.CharField(help_text="HIGHER, LOWER or blank (judged against the line)")
    scoring_rule = KpiCfgVersionedRefSerializer(allow_null=True)


class KpiCfgLineSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    plan_version = serializers.IntegerField(source="weight_version_id")
    kpi = KpiCfgKpiRefSerializer()
    name = serializers.CharField(source="label", help_text="display_name, or the KPI's name")
    display_name = serializers.CharField()
    weight = WeightField(help_text="Maximum points of this KPI (fixed).")
    scoring_rule = KpiCfgVersionedRefSerializer(allow_null=True)
    position = serializers.IntegerField()
    target_value = serializers.DecimalField(max_digits=18, decimal_places=4, allow_null=True)
    target_basis = serializers.CharField()
    target_is_placeholder = serializers.BooleanField()
    target_note = serializers.CharField()
    group_label = serializers.CharField()
    evidence_required = serializers.BooleanField()
    components = KpiCfgComponentSerializer(many=True)
    iap_params = serializers.SerializerMethodField(
        help_text=(
            "HR H05 lines only: the typed IAP parameters (minimum "
            "attendees per IAP, monthly IAP count)."
        )
    )

    @extend_schema_field(serializers.DictField(allow_null=True))
    def get_iap_params(self, line):
        from apps.performance.hr_iap_params import iap_params_of

        return iap_params_of(line)


class KpiCfgDeductionRuleSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    plan_version = serializers.IntegerField(source="plan_version_id")
    code = serializers.CharField()
    name = serializers.CharField()
    kind = serializers.CharField()
    scope = serializers.CharField()
    min_pct = serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True)
    max_pct = serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True)
    ceiling_band = KpiCfgBandRefSerializer(allow_null=True)
    stacking = serializers.CharField()
    cap_pct = serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True)
    uncapped = serializers.BooleanField()
    priority = serializers.IntegerField(allow_null=True)
    description = serializers.CharField()
    cap_points = serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True)
    trigger_kpi = KpiCfgKpiRefSerializer(allow_null=True)
    trigger_basis = serializers.CharField()
    trigger_comparator = serializers.CharField()
    trigger_threshold = serializers.DecimalField(max_digits=9, decimal_places=4, allow_null=True)
    trigger_group = serializers.CharField()
    is_active = serializers.BooleanField()


class KpiCfgPlanSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    configuration = serializers.CharField()
    version = serializers.IntegerField()
    name = serializers.CharField()
    calculation_model = serializers.CharField()
    status = serializers.CharField()
    effective_from = serializers.DateField()
    effective_to = serializers.DateField(allow_null=True)
    band_scheme = KpiCfgVersionedRefSerializer(allow_null=True)
    credit_on_time = serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True)
    credit_late = serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True)
    credit_overdue = serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True)
    deduction_stacking_method = serializers.CharField()
    month_deduction_cap_pct = serializers.DecimalField(max_digits=5, decimal_places=2)
    annual_band_scheme = KpiCfgVersionedRefSerializer(allow_null=True)
    created_at = serializers.DateTimeField()
    activated_at = serializers.DateTimeField(allow_null=True)
    retired_at = serializers.DateTimeField(allow_null=True)
    retire_reason = serializers.CharField()


class KpiCfgPlanDetailSerializer(KpiCfgPlanSerializer):
    lines = KpiCfgLineSerializer(many=True, source="weights")
    deduction_rules = KpiCfgDeductionRuleSerializer(many=True)
    is_hr_restricted = serializers.SerializerMethodField(
        help_text="D-02: an HR-department plan family; configuring or activating it needs "
        "performance.configure_hr_kpis (HR). Display hint only; the services "
        "refuse every other caller."
    )

    def get_is_hr_restricted(self, obj) -> bool:
        from ..config_services import family_is_hr_restricted

        return family_is_hr_restricted(obj.configuration)

    plan_context = serializers.SerializerMethodField(
        help_text="Dec 2026: who this plan version is for (departments, roles, employees), so the "
        "Add component dialog can offer only the relevant responsibilities. Read-only; it changes "
        "no scoring, weight, version or approval behaviour."
    )

    def get_plan_context(self, obj) -> dict:
        from apps.performance.models import EmployeeKPIAssignment, KPIPlanDefault, KPIPlanFamily

        departments: dict[int, dict] = {}
        roles: set[str] = set()
        family = (
            KPIPlanFamily.objects.select_related("department")
            .filter(code=obj.configuration)
            .first()
        )
        if family is not None and family.department_id:
            dept = family.department
            departments[dept.pk] = {"id": dept.pk, "code": dept.code, "name": dept.name}
        for default in KPIPlanDefault.objects.select_related("department", "role").filter(
            configuration=obj.configuration, ended_at__isnull=True
        ):
            departments[default.department_id] = {
                "id": default.department_id,
                "code": default.department.code,
                "name": default.department.name,
            }
            roles.add(default.role.name)
        employees = {}
        for assignment in EmployeeKPIAssignment.objects.select_related(
            "employee", "employee__department"
        ).filter(weight_version=obj):
            employee = assignment.employee
            employees[employee.pk] = {"id": employee.pk, "full_name": employee.full_name}
            dept = employee.department
            if dept is not None:
                departments.setdefault(
                    dept.pk, {"id": dept.pk, "code": dept.code, "name": dept.name}
                )
        return {
            "departments": sorted(departments.values(), key=lambda d: d["name"]),
            "roles": sorted(roles),
            "employees": sorted(employees.values(), key=lambda e: e["full_name"]),
        }


class KpiCfgPlanReadinessSerializer(serializers.Serializer):
    """Phase 7.5A: read-only activation readiness of a plan version."""

    plan_id = serializers.IntegerField()
    status = serializers.CharField()
    calculation_model = serializers.CharField()
    ready = serializers.BooleanField(help_text="True when Admin could activate it right now.")
    problems = serializers.ListField(
        child=serializers.CharField(),
        help_text="Exactly what activation would refuse with (empty when ready).",
    )
    checked_on = serializers.DateField(
        help_text="The IST date of the check (the effective date must be after it)."
    )


class KpiCfgStepSerializer(serializers.Serializer):
    min_achievement_pct = serializers.DecimalField(max_digits=5, decimal_places=2)
    score_pct = serializers.DecimalField(max_digits=5, decimal_places=2)


class KpiCfgScoringRuleSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    version = serializers.IntegerField()
    name = serializers.CharField()
    status = serializers.CharField()
    effective_from = serializers.DateField()
    effective_to = serializers.DateField(allow_null=True)
    below_min_score_pct = serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True)
    method = serializers.CharField()
    steps = KpiCfgStepSerializer(many=True)
    activated_at = serializers.DateTimeField(allow_null=True)
    retired_at = serializers.DateTimeField(allow_null=True)
    retire_reason = serializers.CharField()


class KpiCfgBandSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    min_points = serializers.DecimalField(
        max_digits=5, decimal_places=2, help_text="The band applies at or above this total."
    )
    position = serializers.IntegerField()


class KpiCfgBandSchemeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    version = serializers.IntegerField()
    name = serializers.CharField()
    status = serializers.CharField()
    effective_from = serializers.DateField()
    effective_to = serializers.DateField(allow_null=True)
    bands = KpiCfgBandSerializer(many=True)
    activated_at = serializers.DateTimeField(allow_null=True)
    retired_at = serializers.DateTimeField(allow_null=True)
    retire_reason = serializers.CharField()


class KpiCfgPlanDefaultSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    department = KpiCfgDepartmentRefSerializer()
    role = serializers.CharField(source="role.name")
    configuration = serializers.CharField()
    effective_from = serializers.DateField()
    effective_to = serializers.DateField(allow_null=True)
    created_at = serializers.DateTimeField()
    ended_at = serializers.DateTimeField(allow_null=True)


class KpiCfgOverrideSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    employee = KpiCfgEmployeeRefSerializer()
    plan_version = KpiCfgPlanRefSerializer(source="weight_version")
    effective_from = serializers.DateField()
    effective_to = serializers.DateField(allow_null=True)
    reason = serializers.CharField()
    created_at = serializers.DateTimeField()


class KpiCfgTargetOverrideSerializer(serializers.Serializer):
    """Item G: one employee's own target for one KPI (history kept; never deleted)."""

    id = serializers.IntegerField()
    employee = KpiCfgEmployeeRefSerializer()
    kpi = KpiCfgKpiRefSerializer()
    target_value = serializers.DecimalField(max_digits=18, decimal_places=4)
    effective_from = serializers.DateField()
    effective_to = serializers.DateField(allow_null=True)
    reason = serializers.CharField()
    created_by = serializers.IntegerField(source="created_by_id")
    created_at = serializers.DateTimeField()
    ended_by = serializers.IntegerField(source="ended_by_id", allow_null=True)
    ended_at = serializers.DateTimeField(allow_null=True)
    # 29 Oct 2026: effective only once APPROVED by someone other than the proposer.
    status = serializers.CharField(help_text="PROPOSED, APPROVED or REJECTED")
    decided_by = serializers.IntegerField(source="decided_by_id", allow_null=True)
    decided_at = serializers.DateTimeField(allow_null=True)
    decision_note = serializers.CharField(allow_blank=True)
    # Release A: the plan version the target was set against (null / "" = an older, unbound row).
    plan_version = serializers.IntegerField(source="plan_version_id", allow_null=True)
    bound_target_basis = serializers.CharField(allow_blank=True)


class KpiCfgTargetOverrideEndRequestSerializer(serializers.Serializer):
    """Release A: a request to end an approved target override (history kept; never deleted)."""

    id = serializers.IntegerField()
    override = serializers.IntegerField(source="override_id")
    employee = KpiCfgEmployeeRefSerializer(source="override.employee")
    kpi = KpiCfgKpiRefSerializer(source="override.kpi")
    target_value = serializers.DecimalField(
        max_digits=18, decimal_places=4, source="override.target_value"
    )
    override_effective_from = serializers.DateField(source="override.effective_from")
    override_effective_to = serializers.DateField(source="override.effective_to", allow_null=True)
    last_day = serializers.DateField()
    reason = serializers.CharField()
    requested_by = serializers.IntegerField(source="requested_by_id")
    requested_at = serializers.DateTimeField()
    status = serializers.CharField(help_text="PROPOSED, APPROVED, REJECTED or WITHDRAWN")
    decided_by = serializers.IntegerField(source="decided_by_id", allow_null=True)
    decided_at = serializers.DateTimeField(allow_null=True)
    decision_note = serializers.CharField(allow_blank=True)
    withdrawn_by = serializers.IntegerField(source="withdrawn_by_id", allow_null=True)
    withdrawn_at = serializers.DateTimeField(allow_null=True)
    withdrawal_reason = serializers.CharField(allow_blank=True)


class KpiCfgResolutionSerializer(serializers.Serializer):
    employee = KpiCfgEmployeeRefSerializer()
    date = serializers.DateField()
    state = serializers.CharField(help_text="RESOLVED, NO_PLAN or AMBIGUOUS_ROLE")
    source = serializers.CharField(allow_null=True, help_text="OVERRIDE, DEFAULT or null")
    reason = serializers.CharField()
    roles = serializers.ListField(child=serializers.CharField())
    plan_version = KpiCfgPlanRefSerializer(allow_null=True)
    override_id = serializers.IntegerField(allow_null=True)
    default_id = serializers.IntegerField(allow_null=True)
    matching_default_ids = serializers.ListField(child=serializers.IntegerField())


# --- inputs -------------------------------------------------------------------------------------


def _text(**kwargs):
    return serializers.CharField(allow_blank=True, **kwargs)


class KpiCfgKpiUpdateInputSerializer(serializers.Serializer):
    description = _text(required=False)
    unit = _text(required=False)
    direction = _text(required=False)
    category = _text(required=False, max_length=60)
    evidence_source = _text(required=False, max_length=200)
    metric_code = _text(required=False, max_length=40)


class KpiCfgKpiCreateInputSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=40)
    name = serializers.CharField(max_length=120)
    description = _text(required=False, default="")
    unit = _text(required=False, default="")
    direction = _text(required=False, default="HIGHER")
    category = _text(required=False, default="", max_length=60)
    evidence_source = _text(required=False, default="", max_length=200)
    metric_code = _text(required=False, default="", max_length=40)


class KpiCfgPlanCreateInputSerializer(serializers.Serializer):
    configuration = serializers.CharField(max_length=40)
    name = serializers.CharField(max_length=120)
    effective_from = serializers.DateField()
    effective_to = serializers.DateField(required=False, allow_null=True, default=None)
    band_scheme = serializers.PrimaryKeyRelatedField(
        queryset=BandScheme.objects.all(), required=False, allow_null=True, default=None
    )
    credit_on_time = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, default=Decimal("1.00")
    )
    credit_late = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, default=Decimal("0.25")
    )
    credit_overdue = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, default=Decimal("0.00")
    )
    deduction_stacking_method = _text(required=False, default="")
    month_deduction_cap_pct = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, default=Decimal("50.00")
    )


class KpiCfgPlanUpdateInputSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120, required=False)
    effective_from = serializers.DateField(required=False)
    effective_to = serializers.DateField(required=False, allow_null=True)
    band_scheme = serializers.PrimaryKeyRelatedField(
        queryset=BandScheme.objects.all(), required=False, allow_null=True
    )
    credit_on_time = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)
    credit_late = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)
    credit_overdue = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)
    deduction_stacking_method = _text(required=False)
    month_deduction_cap_pct = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False
    )
    annual_band_scheme = serializers.PrimaryKeyRelatedField(
        queryset=BandScheme.objects.all(), required=False, allow_null=True
    )


class KpiCfgRetireInputSerializer(serializers.Serializer):
    last_day = serializers.DateField()
    reason = _text()


class KpiCfgLineCreateInputSerializer(serializers.Serializer):
    kpi = serializers.PrimaryKeyRelatedField(queryset=KPI.objects.all())
    weight = WeightField()
    display_name = _text(max_length=120, required=False, default="")
    scoring_rule = serializers.PrimaryKeyRelatedField(
        queryset=ScoringRule.objects.all(), required=False, allow_null=True, default=None
    )
    position = serializers.IntegerField(
        min_value=0, max_value=32767, required=False, allow_null=True, default=None
    )
    target_value = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True, help_text=TARGET_HELP
    )
    target_basis = _text(required=False)
    target_is_placeholder = serializers.BooleanField(required=False)
    target_note = _text(required=False, max_length=200)
    group_label = _text(required=False, max_length=80)
    evidence_required = serializers.BooleanField(required=False)


class KpiCfgLineUpdateInputSerializer(serializers.Serializer):
    weight = WeightField(required=False)
    display_name = _text(max_length=120, required=False)
    scoring_rule = serializers.PrimaryKeyRelatedField(
        queryset=ScoringRule.objects.all(), required=False, allow_null=True
    )
    position = serializers.IntegerField(min_value=0, max_value=32767, required=False)
    target_value = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True, help_text=TARGET_HELP
    )
    target_basis = _text(required=False)
    target_is_placeholder = serializers.BooleanField(required=False)
    target_note = _text(required=False, max_length=200)
    group_label = _text(required=False, max_length=80)
    evidence_required = serializers.BooleanField(required=False)
    iap_min_attendees = serializers.IntegerField(
        min_value=1,
        max_value=10000,
        required=False,
        help_text=(
            "HR H05 line only: minimum actual attendees for an IAP "
            "to count (snapshotted per event)."
        ),
    )
    iap_monthly_target = serializers.IntegerField(
        min_value=1,
        max_value=31,
        required=False,
        help_text="HR H05 line only: the monthly IAP count.",
    )
    placeholder_approval_reference = _text(
        required=False,
        max_length=500,
        help_text="Required when clearing a placeholder: the business owner's approval reason "
        "or reference (audited).",
    )


class KpiCfgTargetHistoryVersionSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    status = serializers.CharField()
    effective_from = serializers.DateField()
    effective_to = serializers.DateField(allow_null=True)
    activated_at = serializers.DateTimeField(allow_null=True)
    retired_at = serializers.DateTimeField(allow_null=True)
    in_plan = serializers.BooleanField()
    target_value = serializers.DecimalField(max_digits=18, decimal_places=4, allow_null=True)
    target_basis = serializers.CharField(allow_blank=True)
    target_is_placeholder = serializers.BooleanField(allow_null=True)
    target_note = serializers.CharField(allow_blank=True)
    weight = WeightField(allow_null=True)


class KpiCfgTargetHistoryEventSerializer(serializers.Serializer):
    at = serializers.DateTimeField()
    actor = serializers.IntegerField(allow_null=True)
    action = serializers.CharField()
    version = serializers.IntegerField(allow_null=True)
    old = serializers.DictField(allow_null=True)
    new = serializers.DictField(allow_null=True)
    approval_reference = serializers.CharField(allow_blank=True)


class KpiCfgTargetHistorySerializer(serializers.Serializer):
    configuration = serializers.CharField()
    kpi = serializers.CharField()
    unit = serializers.CharField(allow_blank=True)
    direction = serializers.CharField(allow_blank=True)
    versions = KpiCfgTargetHistoryVersionSerializer(many=True)
    events = KpiCfgTargetHistoryEventSerializer(many=True)
    overrides = serializers.DictField(child=serializers.IntegerField())


class KpiCfgComponentCreateInputSerializer(serializers.Serializer):
    source_type = serializers.CharField(
        help_text="RESPONSIBILITY_TASKS, MANUAL_ENTRY, METRIC or MANUAL_ACTUAL"
    )
    metric_code = _text(
        required=False,
        default="",
        max_length=40,
        help_text="METRIC only: one of performance/metric-catalogue/",
    )
    responsibility = serializers.PrimaryKeyRelatedField(
        queryset=Responsibility.objects.all(), required=False, allow_null=True, default=None
    )
    label = _text(max_length=120, required=False, default="")
    contribution_share = serializers.DecimalField(
        max_digits=9, decimal_places=6, required=False, default=Decimal("1")
    )
    task_scope = _text(required=False, default="", help_text="SCHEDULED, MANUAL or BOTH")
    manual_match = _text(required=False, default="", help_text="NONE, TASK_TYPE or CATEGORY")
    verification_policy = _text(required=False, default="", help_text="NOT_REQUIRED or REQUIRED")
    position = serializers.IntegerField(
        min_value=0, max_value=32767, required=False, allow_null=True, default=None
    )
    target_value = serializers.DecimalField(
        max_digits=18,
        decimal_places=4,
        required=False,
        allow_null=True,
        default=None,
        help_text="Optional component target (with direction); blank = judged against the line.",
    )
    direction = _text(required=False, default="", help_text="HIGHER or LOWER, with a target")
    scoring_rule = serializers.PrimaryKeyRelatedField(
        queryset=ScoringRule.objects.all(),
        required=False,
        allow_null=True,
        default=None,
        help_text="Optional benchmark (needs target and direction).",
    )


class KpiCfgComponentUpdateInputSerializer(serializers.Serializer):
    source_type = serializers.CharField(required=False)
    responsibility = serializers.PrimaryKeyRelatedField(
        queryset=Responsibility.objects.all(), required=False, allow_null=True
    )
    label = _text(max_length=120, required=False)
    contribution_share = serializers.DecimalField(max_digits=9, decimal_places=6, required=False)
    task_scope = _text(required=False)
    manual_match = _text(required=False)
    verification_policy = _text(required=False)
    position = serializers.IntegerField(min_value=0, max_value=32767, required=False)
    metric_code = _text(required=False, max_length=40)
    target_value = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True
    )
    direction = _text(required=False)
    scoring_rule = serializers.PrimaryKeyRelatedField(
        queryset=ScoringRule.objects.all(), required=False, allow_null=True
    )


class KpiCfgDeductionCreateInputSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=40)
    name = serializers.CharField(max_length=120)
    kind = serializers.CharField(help_text="PERCENT_RANGE or BAND_CEILING")
    scope = _text(required=False, default="", help_text="COMPONENT, KPI or OVERALL")
    min_pct = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True, default=None
    )
    max_pct = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True, default=None
    )
    ceiling_band = serializers.PrimaryKeyRelatedField(
        queryset=Band.objects.all(), required=False, allow_null=True, default=None
    )
    stacking = _text(required=False, default="", help_text="STACK or NON_STACKING")
    cap_pct = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True, default=None
    )
    uncapped = serializers.BooleanField(required=False, default=False)
    priority = serializers.IntegerField(
        min_value=1, max_value=32767, required=False, allow_null=True, default=None
    )
    description = _text(required=False, default="")
    cap_points = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True
    )
    trigger_kpi = serializers.PrimaryKeyRelatedField(
        queryset=KPI.objects.all(), required=False, allow_null=True
    )
    trigger_basis = _text(required=False, help_text="ACTUAL or ACHIEVEMENT")
    trigger_comparator = _text(required=False, help_text="LT or GT")
    trigger_threshold = serializers.DecimalField(
        max_digits=9, decimal_places=4, required=False, allow_null=True
    )
    trigger_group = _text(required=False, max_length=40)
    is_active = serializers.BooleanField(required=False)


class KpiCfgDeductionUpdateInputSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120, required=False)
    kind = serializers.CharField(required=False)
    scope = _text(required=False)
    min_pct = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True
    )
    max_pct = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True
    )
    ceiling_band = serializers.PrimaryKeyRelatedField(
        queryset=Band.objects.all(), required=False, allow_null=True
    )
    stacking = _text(required=False)
    cap_pct = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True
    )
    uncapped = serializers.BooleanField(required=False)
    priority = serializers.IntegerField(
        min_value=1, max_value=32767, required=False, allow_null=True
    )
    description = _text(required=False)
    cap_points = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True
    )
    trigger_kpi = serializers.PrimaryKeyRelatedField(
        queryset=KPI.objects.all(), required=False, allow_null=True
    )
    trigger_basis = _text(required=False, help_text="ACTUAL or ACHIEVEMENT")
    trigger_comparator = _text(required=False, help_text="LT or GT")
    trigger_threshold = serializers.DecimalField(
        max_digits=9, decimal_places=4, required=False, allow_null=True
    )
    trigger_group = _text(required=False, max_length=40)
    is_active = serializers.BooleanField(required=False)


class KpiCfgScoringRuleCreateInputSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=40)
    name = serializers.CharField(max_length=120)
    effective_from = serializers.DateField()
    effective_to = serializers.DateField(required=False, allow_null=True, default=None)
    below_min_score_pct = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True, default=None
    )
    steps = KpiCfgStepSerializer(many=True, required=False, default=list)
    method = _text(required=False, default="STEPS", help_text="STEPS or PROPORTIONAL")


class KpiCfgScoringRuleUpdateInputSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120, required=False)
    effective_from = serializers.DateField(required=False)
    effective_to = serializers.DateField(required=False, allow_null=True)
    below_min_score_pct = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True
    )
    steps = KpiCfgStepSerializer(many=True, required=False, help_text="Replaces all steps.")
    method = _text(required=False, help_text="STEPS or PROPORTIONAL")


class KpiCfgBandInputSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    min_points = serializers.DecimalField(max_digits=5, decimal_places=2)
    position = serializers.IntegerField(
        min_value=0, max_value=32767, required=False, allow_null=True, default=None
    )


class KpiCfgBandSchemeCreateInputSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=40)
    name = serializers.CharField(max_length=120)
    effective_from = serializers.DateField()
    effective_to = serializers.DateField(required=False, allow_null=True, default=None)
    bands = KpiCfgBandInputSerializer(many=True, required=False, default=list)


class KpiCfgBandSchemeUpdateInputSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120, required=False)
    effective_from = serializers.DateField(required=False)
    effective_to = serializers.DateField(required=False, allow_null=True)
    bands = KpiCfgBandInputSerializer(many=True, required=False, help_text="Replaces all bands.")


class KpiCfgPlanDefaultCreateInputSerializer(serializers.Serializer):
    department = serializers.PrimaryKeyRelatedField(queryset=Department.objects.all())
    role = serializers.CharField(help_text="System role: Employee, Operations Manager, HR, Admin")
    configuration = serializers.CharField(max_length=40, help_text="KRA plan family code")
    effective_from = serializers.DateField()
    effective_to = serializers.DateField(required=False, allow_null=True, default=None)


class KpiCfgEndInputSerializer(serializers.Serializer):
    last_day = serializers.DateField()


class KpiCfgOverrideCreateInputSerializer(serializers.Serializer):
    employee = serializers.PrimaryKeyRelatedField(queryset=Employee.objects.all())
    plan_version = serializers.PrimaryKeyRelatedField(queryset=KPIWeightVersion.objects.all())
    effective_from = serializers.DateField()
    effective_to = serializers.DateField(required=False, allow_null=True, default=None)
    reason = _text()
    rm_exception_reason = _text(
        required=False,
        default="",
        help_text="Only to give RM_KRA to someone outside the RM department (Admin, audited).",
    )


class KpiCfgOverrideEndInputSerializer(serializers.Serializer):
    last_day = serializers.DateField()
    reason = _text(required=False, default="")


class KpiCfgTargetOverrideDecisionInputSerializer(serializers.Serializer):
    # Plain text (validated by the service), so the schema's shared "decision" enum is untouched.
    decision = _text(max_length=10, help_text="APPROVED or REJECTED")
    note = _text(required=False, default="", help_text="Required (approving and rejecting)")


class KpiCfgTargetOverrideEndRequestCreateInputSerializer(serializers.Serializer):
    last_day = serializers.DateField(help_text="The last day the target override applies.")
    reason = _text(help_text="Why the override should end (required, at most 1000 characters)")


class KpiCfgTargetOverrideEndRequestWithdrawInputSerializer(serializers.Serializer):
    reason = _text(help_text="Why the request is withdrawn (required, at most 1000 characters)")


class KpiCfgTargetOverrideCreateInputSerializer(serializers.Serializer):
    employee = serializers.PrimaryKeyRelatedField(queryset=Employee.objects.all())
    kpi = serializers.PrimaryKeyRelatedField(queryset=KPI.objects.all())
    target_value = serializers.DecimalField(
        max_digits=18,
        decimal_places=4,
        help_text="In the plan line's basis (per month or per working day). " + TARGET_HELP,
    )
    effective_from = serializers.DateField()
    effective_to = serializers.DateField(required=False, allow_null=True, default=None)
    reason = _text()


class KpiCfgResolutionQuerySerializer(serializers.Serializer):
    employee = serializers.PrimaryKeyRelatedField(queryset=Employee.objects.all())
    date = serializers.DateField()
