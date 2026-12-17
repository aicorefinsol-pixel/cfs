from datetime import date, datetime

from rest_framework import serializers

from apps.clients.restricted_text import HidesTypedText

from ..models import (
    ActivityKind,
    BusinessTransaction,
    IapDecision,
    IapEngagement,
    IapSession,
    IapStep,
    IapType,
    MeetingMode,
    Opportunity,
    OpportunityStage,
    ProductCategory,
    RmActivity,
    TransactionFrequency,
    TransactionStatus,
)


class ProductCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductCategory
        fields = ["id", "code", "name", "kpi_bucket", "sort_order", "is_active"]


class ActivityKindSerializer(serializers.ModelSerializer):
    class Meta:
        model = ActivityKind
        fields = ["id", "code", "name", "is_meeting", "is_call", "sort_order", "is_active"]


class ProductCategoryInputSerializer(serializers.Serializer):
    """R-06 (round 2). On PATCH a field not sent keeps its value; `code` is ignored on PATCH."""

    code = serializers.CharField(max_length=30, required=False)
    name = serializers.CharField(max_length=80, required=False)
    kpi_bucket = serializers.CharField(required=False)
    sort_order = serializers.IntegerField(min_value=0, required=False)
    is_active = serializers.BooleanField(required=False)


class ActivityKindInputSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=30, required=False)
    name = serializers.CharField(max_length=80, required=False)
    is_meeting = serializers.BooleanField(required=False)
    is_call = serializers.BooleanField(required=False)
    sort_order = serializers.IntegerField(min_value=0, required=False)
    is_active = serializers.BooleanField(required=False)


class OptionsSerializer(serializers.Serializer):
    product_categories = ProductCategorySerializer(many=True)
    activity_kinds = ActivityKindSerializer(many=True)
    meeting_modes = serializers.ListField(child=serializers.DictField())
    iap_types = serializers.ListField(child=serializers.DictField())
    iap_steps = serializers.ListField(child=serializers.DictField())
    iap_min_attendees = serializers.IntegerField()


class ActivitySerializer(serializers.ModelSerializer):
    kind = serializers.CharField(source="kind.code")
    kind_name = serializers.CharField(source="kind.name")
    is_meeting = serializers.BooleanField(source="kind.is_meeting")
    client_code = serializers.CharField(source="client.client_code")
    client_name = serializers.CharField(source="client.name")
    rm_name = serializers.CharField(source="rm.full_name")
    corrected = serializers.SerializerMethodField()

    class Meta:
        model = RmActivity
        fields = [
            "id",
            "client",
            "client_code",
            "client_name",
            "rm",
            "rm_name",
            "kind",
            "kind_name",
            "is_meeting",
            "mode",
            "occurred_at",
            "logged_at",
            "purpose",
            "outcome",
            "people_met",
            "location",
            "notes",
            "next_followup_at",
            "opportunity",
            "corrects",
            "corrected",
            "duration_seconds",
        ]

    def get_corrected(self, obj) -> bool:
        return hasattr(obj, "corrected_by")


class ActivityInputSerializer(serializers.Serializer):
    client = serializers.IntegerField()
    kind = serializers.CharField()
    occurred_at = serializers.DateTimeField(required=False, allow_null=True)
    mode = serializers.ChoiceField(choices=MeetingMode.choices, required=False, allow_blank=True)
    purpose = serializers.CharField(required=False, allow_blank=True)
    outcome = serializers.CharField(required=False, allow_blank=True)
    people_met = serializers.CharField(required=False, allow_blank=True)
    location = serializers.CharField(required=False, allow_blank=True)
    notes = serializers.CharField(required=False, allow_blank=True)
    next_followup_at = serializers.DateTimeField(required=False, allow_null=True)
    opportunity = serializers.IntegerField(required=False, allow_null=True)
    duration_seconds = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    corrects = serializers.IntegerField(required=False, allow_null=True)


class OpportunitySerializer(serializers.ModelSerializer):
    product_category = serializers.CharField(source="product_category.code")
    product_category_name = serializers.CharField(source="product_category.name")
    client_code = serializers.SerializerMethodField()
    lead_ref = serializers.SerializerMethodField()
    rm_name = serializers.CharField(source="rm.full_name")

    class Meta:
        model = Opportunity
        fields = [
            "id",
            "rm",
            "rm_name",
            "client",
            "client_code",
            "lead",
            "lead_ref",
            "product_category",
            "product_category_name",
            "potential_value",
            "expected_close",
            "stage",
            "notes",
            "opened_at",
            "last_activity_at",
            "closed_at",
            "close_reason",
            "version",
        ]

    def get_client_code(self, obj) -> str | None:
        return obj.client.client_code if obj.client_id else None

    def get_lead_ref(self, obj) -> str | None:
        return obj.lead.ref if obj.lead_id else None


class OpportunityInputSerializer(serializers.Serializer):
    product_category = serializers.CharField()
    client = serializers.IntegerField(required=False, allow_null=True)
    lead = serializers.IntegerField(required=False, allow_null=True)
    potential_value = serializers.DecimalField(
        max_digits=18, decimal_places=2, required=False, allow_null=True
    )
    expected_close = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True)


class OpportunityCloseSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    stage = serializers.ChoiceField(
        choices=[(OpportunityStage.WON, "Won"), (OpportunityStage.LOST, "Lost")]
    )
    reason = serializers.CharField(required=False, allow_blank=True)


class IapSessionSerializer(HidesTypedText, serializers.ModelSerializer):
    counts_for_kpi = serializers.SerializerMethodField()
    # N5 (27 Oct 2026): HR's decision on the evidence, and the correction chain.
    decision = serializers.SerializerMethodField()
    decision_reason = serializers.SerializerMethodField()
    decided_at = serializers.SerializerMethodField()
    corrected_by = serializers.SerializerMethodField()

    class Meta:
        model = IapSession
        fields = [
            "id",
            "held_on",
            "attendee_count",
            "attendance_evidence_ref",
            "lead_list_evidence_ref",
            "notes",
            "filed_at",
            "counts_for_kpi",
            "decision",
            "decision_reason",
            "decided_at",
            "corrects",
            "corrected_by",
        ]

    def get_counts_for_kpi(self, obj) -> bool:
        from ..services import iap_session_counts

        return iap_session_counts(obj)

    def _decision(self, obj):
        return getattr(obj, "decision", None)  # reverse one-to-one: None when undecided

    def get_decision(self, obj) -> str | None:
        found = self._decision(obj)
        return found.decision if found else None

    def get_decision_reason(self, obj) -> str:
        found = self._decision(obj)
        return found.reason if found else ""

    def get_decided_at(self, obj) -> datetime | None:
        found = self._decision(obj)
        return found.decided_at if found else None

    def get_corrected_by(self, obj) -> int | None:
        correction = IapSession.objects.filter(corrects_id=obj.pk).values_list("pk", flat=True)
        return correction.first()

    typed_text_fields = (
        "attendance_evidence_ref",
        "lead_list_evidence_ref",
        "notes",
        "decision_reason",
    )


class IapReviewSessionSerializer(IapSessionSerializer):  # inherits HidesTypedText from its parent
    """N5: a session in HR's verification queue, with its IAP and RM."""

    iap = serializers.IntegerField(source="engagement_id")
    company = serializers.CharField(source="engagement.company")
    rm_name = serializers.CharField(source="engagement.rm.full_name")

    class Meta(IapSessionSerializer.Meta):
        fields = [*IapSessionSerializer.Meta.fields, "iap", "company", "rm_name"]

    typed_text_fields = (
        "attendance_evidence_ref",
        "lead_list_evidence_ref",
        "notes",
        "decision_reason",
        "company",
    )


class IapDecisionInputSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=IapDecision.choices)
    reason = serializers.CharField(required=False, allow_blank=True, default="")


class IapSerializer(HidesTypedText, serializers.ModelSerializer):
    sessions = IapSessionSerializer(many=True, read_only=True)
    rm_name = serializers.CharField(source="rm.full_name")

    class Meta:
        model = IapEngagement
        fields = [
            "id",
            "rm",
            "rm_name",
            "company",
            "iap_type",
            "address",
            "staff_strength",
            "contact_name",
            "contact_designation",
            "contact_mobile",
            "contact_email",
            "current_step",
            "first_contacted_on",
            "next_followup_at",
            "created_at",
            "version",
            "sessions",
        ]

    typed_text_fields = (
        "company",
        "address",
        "contact_name",
        "contact_designation",
        "contact_mobile",
        "contact_email",
    )


class IapInputSerializer(serializers.Serializer):
    company = serializers.CharField()
    iap_type = serializers.ChoiceField(choices=IapType.choices, required=False, default="OTHER")
    address = serializers.CharField(required=False, allow_blank=True)
    staff_strength = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    contact_name = serializers.CharField(required=False, allow_blank=True)
    contact_designation = serializers.CharField(required=False, allow_blank=True)
    contact_mobile = serializers.CharField(required=False, allow_blank=True)
    contact_email = serializers.EmailField(required=False, allow_blank=True)
    first_contacted_on = serializers.DateField(required=False, allow_null=True)
    next_followup_at = serializers.DateTimeField(required=False, allow_null=True)


class IapStepInputSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    step = serializers.ChoiceField(choices=IapStep.choices)
    note = serializers.CharField(required=False, allow_blank=True)


class IapSessionInputSerializer(serializers.Serializer):
    held_on = serializers.DateField()
    attendee_count = serializers.IntegerField(min_value=0)
    attendance_evidence_ref = serializers.CharField(allow_blank=True)
    lead_list_evidence_ref = serializers.CharField(allow_blank=True)
    notes = serializers.CharField(required=False, allow_blank=True)
    # N5: the id of a session HR rejected that this one corrects (optional, once).
    corrects = serializers.IntegerField(required=False, allow_null=True)


class TransactionSerializer(HidesTypedText, serializers.ModelSerializer):
    # Reviewer-only for a Digital Marketing holder: what the verifier recorded and why it was
    # decided or reversed. Everyone else sees them as before.
    typed_text_fields = ("evidence_ref", "decision_note", "reversal_reason")

    client_code = serializers.CharField(source="client.client_code")
    client_name = serializers.CharField(source="client.name")
    rm_name = serializers.CharField(source="rm.full_name")
    product_category = serializers.CharField(source="product_category.code")
    product_category_name = serializers.CharField(source="product_category.name")
    kpi_bucket = serializers.CharField(source="product_category.kpi_bucket")
    counts_for_kpi = serializers.SerializerMethodField()
    # P1 (27 Oct 2026): the KYC gate at verification. A hint for the screen only; the service
    # refuses (409 kyc_not_verified) whatever the screen shows.
    client_kyc_status = serializers.CharField(source="client.kyc_status")
    verify_blocked_reason = serializers.SerializerMethodField()
    # Insurance processing, as simply as the submitter needs it: PROCESSING, VERIFIED,
    # ACTION_NEEDED (reserved: no state needs the RM today) or null. No reviewer, suggestion,
    # record, evidence or note is ever part of it.
    insurance_status = serializers.SerializerMethodField()

    class Meta:
        model = BusinessTransaction
        fields = [
            "id",
            "client",
            "client_code",
            "client_name",
            "rm",
            "rm_name",
            "product_category",
            "product_category_name",
            "kpi_bucket",
            "opportunity",
            "transaction_date",
            "amount",
            "frequency",
            "annualized_amount",
            "external_ref",
            "description",
            "status",
            "submitted_at",
            "verified_at",
            "evidence_ref",
            "decision_note",
            "reversed_at",
            "reversal_reason",
            "commission_estimate",
            "commission_credited",
            "commission_recorded_at",
            "counts_for_kpi",
            "client_kyc_status",
            "verify_blocked_reason",
            "insurance_status",
            "version",
        ]

    def get_insurance_status(self, obj) -> str | None:
        from apps.insurance.work import rm_status

        if obj.product_category.kpi_bucket != "INSURANCE":
            return None
        return rm_status(obj)

    def get_counts_for_kpi(self, obj) -> bool:
        return obj.status == TransactionStatus.VERIFIED

    def get_verify_blocked_reason(self, obj) -> str | None:
        from apps.clients import kyc_gate

        if obj.status != TransactionStatus.SUBMITTED:
            return None
        if kyc_gate.blocks(obj.client, kyc_gate.TRANSACTION_VERIFY):
            return kyc_gate.KycNotVerified.message
        return None


class TransactionInputSerializer(serializers.Serializer):
    client = serializers.IntegerField()
    product_category = serializers.CharField()
    transaction_date = serializers.DateField()
    amount = serializers.DecimalField(max_digits=18, decimal_places=2)
    frequency = serializers.ChoiceField(
        choices=TransactionFrequency.choices, required=False, default="ONE_TIME"
    )
    external_ref = serializers.CharField(allow_blank=True)
    description = serializers.CharField(required=False, allow_blank=True)
    opportunity = serializers.IntegerField(required=False, allow_null=True)
    commission_estimate = serializers.DecimalField(
        max_digits=18, decimal_places=2, required=False, allow_null=True
    )
    # Read only for the deferred-check intake (Digital Marketing holders), where it is required;
    # ignored for everyone else.
    idempotency_key = serializers.CharField(required=False, allow_blank=True)


class TransactionDecisionSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    decision = serializers.ChoiceField(choices=[("VERIFIED", "Verify"), ("REJECTED", "Reject")])
    evidence_ref = serializers.CharField(required=False, allow_blank=True)
    note = serializers.CharField(required=False, allow_blank=True)


class TransactionReverseSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    reason = serializers.CharField(allow_blank=True)


class CommissionSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    credited = serializers.DecimalField(max_digits=18, decimal_places=2)


class MonthQuerySerializer(serializers.Serializer):
    year = serializers.IntegerField(min_value=2020, max_value=2100)
    month = serializers.IntegerField(min_value=1, max_value=12)


class DayQuerySerializer(serializers.Serializer):
    date = serializers.DateField(required=False)

    def validate_date(self, value):
        from ..daily import EARLIEST_DATE

        if value < EARLIEST_DATE:
            raise serializers.ValidationError("Choose a date from 2020 onwards.")
        return value


class MetricRowSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    unit = serializers.CharField()
    actual = serializers.CharField(allow_null=True)
    na_reason = serializers.CharField()
    detail = serializers.DictField()


class KraPreviewTargetSerializer(serializers.Serializer):
    state = serializers.CharField(
        help_text="APPROVED, OVERRIDE, PLACEHOLDER, MISSING or REFERENCE_ONLY (plan not in force)"
    )
    source = serializers.CharField(allow_null=True)
    placeholder = serializers.BooleanField()
    value = serializers.CharField(
        allow_null=True, help_text="In the line's basis; never shown for a placeholder"
    )
    effective = serializers.CharField(allow_null=True, help_text="The month's effective target")
    eligible_working_days = serializers.IntegerField(allow_null=True)


class KraPreviewLineSerializer(serializers.Serializer):
    kpi = serializers.CharField(allow_null=True)
    metric_code = serializers.CharField()
    label = serializers.CharField()
    weight = serializers.CharField(allow_null=True)
    unit = serializers.CharField(allow_null=True)
    metric_unit = serializers.CharField(allow_null=True)
    direction = serializers.CharField(allow_null=True)
    basis = serializers.CharField(allow_null=True)
    target = KraPreviewTargetSerializer()
    actual = serializers.CharField(allow_null=True)
    na_reason = serializers.CharField(allow_blank=True)
    pending_cases = serializers.IntegerField(allow_null=True, required=False)
    achievement_pct = serializers.CharField(allow_null=True)
    score_pct = serializers.CharField(allow_null=True)
    points = serializers.CharField(allow_null=True)
    status = serializers.CharField(
        help_text="SCORED, NOT_APPLICABLE, TARGET_AWAITING_APPROVAL, "
        "TARGET_MISSING or PLAN_NOT_RESOLVED"
    )
    status_reason = serializers.CharField(allow_blank=True)


class KraPreviewPlanRefSerializer(serializers.Serializer):
    configuration = serializers.CharField()
    version = serializers.IntegerField()
    status = serializers.CharField()
    effective_from = serializers.DateField()


class KraPreviewPlanSerializer(serializers.Serializer):
    state = serializers.CharField()
    source = serializers.CharField(allow_null=True)
    reason = serializers.CharField(allow_blank=True)
    configuration = serializers.CharField(allow_null=True)
    version = serializers.IntegerField(allow_null=True)
    version_status = serializers.CharField(allow_null=True)
    effective_from = serializers.DateField(allow_null=True)
    reference = KraPreviewPlanRefSerializer(allow_null=True)


class KraPreviewTotalSerializer(serializers.Serializer):
    state = serializers.CharField(help_text="PREVIEW, SCORE_PENDING or NOT_AVAILABLE")
    reason = serializers.CharField(allow_blank=True)
    points_before_deductions = serializers.CharField(allow_null=True)
    applicable_max = serializers.CharField(allow_null=True)
    scaled_before_deductions = serializers.CharField(allow_null=True)
    band = serializers.CharField(allow_null=True)


class KraPreviewSerializer(serializers.Serializer):
    """29 Oct 2026: live KRA preview (kra_engine), never the official stored score."""

    official = serializers.BooleanField()
    note = serializers.CharField()
    cutoff = serializers.DateTimeField()
    provisional = serializers.BooleanField()
    plan = KraPreviewPlanSerializer(allow_null=True)
    lines = KraPreviewLineSerializer(many=True)
    total = KraPreviewTotalSerializer()


class RmSummarySerializer(serializers.Serializer):
    employee = serializers.IntegerField()
    employee_name = serializers.CharField()
    year = serializers.IntegerField()
    month = serializers.IntegerField()
    period_state = serializers.ChoiceField(choices=["FUTURE", "CURRENT", "CLOSED"])
    metrics = MetricRowSerializer(many=True)
    transactions = serializers.DictField(child=serializers.IntegerField())
    open_opportunities = serializers.IntegerField()
    note = serializers.CharField()
    kra = KraPreviewSerializer(required=False, allow_null=True)


# --- RM daily tracker (24 Oct 2026; docs/RM-DAILY-KPI-TRACKER-DESIGN.md) ----------------------
# `status` is a documented string (not an enum): another "status" enum already exists in the
# schema, and a second one would need a settings-level ENUM_NAME_OVERRIDES entry.

_STATUS = [
    "NOT_STARTED",
    "IN_PROGRESS",
    "ACHIEVED",
    "BELOW_TARGET",
    "WITHIN_TARGET",
    "ABOVE_TARGET",
    "NOT_APPLICABLE",
    "TARGET_NOT_CONFIGURED",
    "NOT_MEASURED_FOR_DAY",
    "NOT_A_WORKING_DAY",
    "NOT_EMPLOYED",
    "MONTHLY_TARGET_ONLY",
    "NO_ELIGIBLE_WORKING_DAYS",
]


class RmDayMetricDaySerializer(serializers.Serializer):
    measurable = serializers.BooleanField()
    reason = serializers.CharField(allow_blank=True)
    actual = serializers.CharField(allow_null=True)
    na_reason = serializers.CharField(allow_blank=True)
    target = serializers.CharField(allow_null=True)
    remaining = serializers.CharField(allow_null=True)
    progress_pct = serializers.CharField(allow_null=True)
    status = serializers.CharField(help_text="One of: " + ", ".join(_STATUS))


class RmDayMetricMonthSerializer(serializers.Serializer):
    actual = serializers.CharField(allow_null=True)
    na_reason = serializers.CharField(allow_blank=True)
    target_to_date = serializers.CharField(allow_null=True)
    monthly_target = serializers.CharField(allow_null=True)
    remaining = serializers.CharField(allow_null=True)
    progress_pct = serializers.CharField(allow_null=True)
    pending = serializers.IntegerField(allow_null=True)
    status = serializers.CharField(help_text="One of: " + ", ".join(_STATUS))


class RmDayTargetSerializer(serializers.Serializer):
    state = serializers.ChoiceField(
        choices=["CONFIGURED", "NO_ACTIVE_PLAN", "NOT_IN_PLAN", "PLACEHOLDER", "NO_TARGET_VALUE"]
    )
    source = serializers.CharField(allow_null=True, help_text="PLAN or OVERRIDE")
    override_id = serializers.IntegerField(allow_null=True)
    basis = serializers.CharField(allow_null=True, help_text="PER_MONTH or PER_WORKING_DAY")
    value = serializers.CharField(allow_null=True)
    note = serializers.CharField(allow_blank=True)


class RmDayMetricSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    unit = serializers.CharField()
    direction = serializers.CharField(allow_null=True)
    day = RmDayMetricDaySerializer()
    month_to_date = RmDayMetricMonthSerializer()
    target = RmDayTargetSerializer()


class RmDayMonthSerializer(serializers.Serializer):
    year = serializers.IntegerField()
    month = serializers.IntegerField()
    working_days = serializers.IntegerField()
    eligible_working_days = serializers.IntegerField()
    eligible_working_days_to_date = serializers.IntegerField()


class RmDayPlanSerializer(serializers.Serializer):
    state = serializers.ChoiceField(choices=["ACTIVE", "NO_PLAN", "AMBIGUOUS_ROLE", "NOT_KRA"])
    name = serializers.CharField(allow_null=True)
    version = serializers.IntegerField(allow_null=True)
    reason = serializers.CharField(allow_blank=True)


class RmDayCountRowSerializer(serializers.Serializer):
    outcome = serializers.CharField(required=False)
    kind = serializers.CharField(required=False)
    label = serializers.CharField()
    count = serializers.IntegerField()


class RmDayLeadCallsSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    distinct_leads = serializers.IntegerField()
    connected = serializers.IntegerField()
    by_outcome = RmDayCountRowSerializer(many=True)


class RmDayClientActivitiesSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    calls = serializers.IntegerField()
    meetings_logged = serializers.IntegerField()
    qualifying_meetings = serializers.IntegerField()
    by_kind = RmDayCountRowSerializer(many=True)


class RmDayActivitySerializer(serializers.Serializer):
    lead_calls = RmDayLeadCallsSerializer()
    client_activities = RmDayClientActivitiesSerializer()
    transactions = serializers.DictField(child=serializers.IntegerField())


class RmDayFollowupCountsSerializer(serializers.Serializer):
    due_on_day = serializers.IntegerField()
    overdue = serializers.IntegerField()


class RmDayQueueSerializer(serializers.Serializer):
    overdue = serializers.IntegerField()
    today = serializers.IntegerField()
    upcoming = serializers.IntegerField()


class RmDayFollowupsSerializer(serializers.Serializer):
    open_at_start = RmDayFollowupCountsSerializer()
    action_recorded_on_day = RmDayFollowupCountsSerializer()
    completion_tracked = serializers.BooleanField()
    queue = RmDayQueueSerializer(allow_null=True)


class RmDaySummarySerializer(serializers.Serializer):
    date = serializers.DateField()
    today = serializers.DateField()
    timezone = serializers.CharField()
    period_state = serializers.ChoiceField(choices=["FUTURE", "TODAY", "PAST"])
    is_working_day = serializers.BooleanField()
    employed_on_date = serializers.BooleanField()
    generated_at = serializers.DateTimeField()
    month = RmDayMonthSerializer()
    plan = RmDayPlanSerializer()
    metrics = RmDayMetricSerializer(many=True)
    activity = RmDayActivitySerializer(allow_null=True)
    follow_ups = RmDayFollowupsSerializer(allow_null=True)


class AsOfField(serializers.Field):
    """A date (the end of that IST day, inclusive) or an ISO date-time (naive: IST)."""

    def to_internal_value(self, data):
        text = str(data).strip()
        try:
            if len(text) == 10:
                return date.fromisoformat(text)
            return datetime.fromisoformat(text)
        except ValueError:
            raise serializers.ValidationError(
                "Give a date (YYYY-MM-DD) or an ISO date-time."
            ) from None

    def to_representation(self, value):
        return value.isoformat()


class FlowQuerySerializer(serializers.Serializer):
    """Filters of GET /crm/flows/. They only narrow what the caller may already see."""

    start_date = serializers.DateField(required=False)
    end_date = serializers.DateField(required=False)
    client = serializers.IntegerField(required=False, min_value=1)
    rm = serializers.IntegerField(required=False, min_value=1)
    category = serializers.CharField(required=False, max_length=30)
    as_of = AsOfField(required=False)
    group_by = serializers.ChoiceField(choices=["month", "quarter"], required=False)

    def validate_category(self, value):
        if not ProductCategory.objects.filter(code=value).exists():
            raise serializers.ValidationError("Choose a valid product category code.")
        return value

    def validate(self, attrs):
        from .. import flows

        start, end = attrs.get("start_date"), attrs.get("end_date")
        if (start is None) != (end is None):
            raise serializers.ValidationError("Give both start_date and end_date, or neither.")
        if start is not None:
            if end < start:
                raise serializers.ValidationError({"end_date": "Cannot be before the start date."})
            if (end - start).days > flows.MAX_PERIOD_DAYS:
                raise serializers.ValidationError({"end_date": "The period is too long."})
            group = attrs.get("group_by")
            if group:
                span = (end.year - start.year) * (12 if group == "month" else 4) + (
                    (end.month - start.month)
                    if group == "month"
                    else ((end.month - 1) // 3 - (start.month - 1) // 3)
                )
                if span + 1 > flows.MAX_BUCKETS:
                    raise serializers.ValidationError(
                        {"group_by": f"At most {flows.MAX_BUCKETS} periods."}
                    )
        return attrs


class ActivityContextSerializer(serializers.ModelSerializer):
    """Phase 4 Client Context: what a reviewer needs from an activity - when, what kind, the
    purpose and the outcome. The free-text notes, people met and location are not sent."""

    kind_name = serializers.CharField(source="kind.name")
    is_meeting = serializers.BooleanField(source="kind.is_meeting")
    rm_name = serializers.CharField(source="rm.full_name")
    corrected = serializers.SerializerMethodField()

    class Meta:
        model = RmActivity
        fields = [
            "id",
            "kind_name",
            "is_meeting",
            "mode",
            "occurred_at",
            "purpose",
            "outcome",
            "rm",
            "rm_name",
            "corrected",
        ]

    def get_corrected(self, obj) -> bool:
        return hasattr(obj, "corrected_by")
