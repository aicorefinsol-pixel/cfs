"""Output of the Admin-only Employee Activity section (read-only, plain rows)."""

from rest_framework import serializers

from apps.tasks.api.serializers import MonitoredEmployeeSerializer


class ActivityTargetSerializer(serializers.Serializer):
    value = serializers.FloatField(
        allow_null=True, help_text="null = no target is available (never zero)"
    )
    state = serializers.CharField(
        help_text="CONFIGURED, or why there is none: NO_ACTIVE_PLAN, NOT_IN_PLAN, PLACEHOLDER, "
        "NO_TARGET_VALUE, MONTHLY_TARGET_ONLY, NO_WORKING_DAYS, FUTURE"
    )


class ActivityCallCountsSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    lead = serializers.IntegerField()
    client = serializers.IntegerField()
    target = ActivityTargetSerializer()


class ActivityMeetingCountsSerializer(serializers.Serializer):
    completed = serializers.IntegerField(help_text="Counted by the R11 rule")
    recorded = serializers.IntegerField(help_text="Every meeting recorded as held")
    target = ActivityTargetSerializer()


class ActivityFollowUpCountsSerializer(serializers.Serializer):
    due = serializers.IntegerField()
    overdue = serializers.IntegerField()
    due_today = serializers.IntegerField()
    upcoming = serializers.IntegerField()
    completed = serializers.IntegerField(help_text="Recorded as done")
    completed_inferred = serializers.IntegerField(
        help_text="Not recorded as done: a later contact was recorded with the same lead / client"
    )
    rescheduled = serializers.IntegerField()
    cancelled = serializers.IntegerField()
    overdue_now = serializers.IntegerField(help_text="Whatever the chosen dates")
    due_today_now = serializers.IntegerField()
    upcoming_now = serializers.IntegerField()


class ActivityResponsibilitiesSerializer(serializers.Serializer):
    completed = serializers.IntegerField()
    expected = serializers.IntegerField(allow_null=True, help_text="null = none scheduled")


class ActivityPipelineCountsSerializer(serializers.Serializer):
    open = serializers.IntegerField(help_text="Now, whatever the chosen dates")
    converted = serializers.IntegerField()
    closed = serializers.IntegerField()


class ActivityPortfolioCountsSerializer(serializers.Serializer):
    clients = serializers.IntegerField(help_text="Active clients assigned now")
    reviews = serializers.IntegerField()
    reviews_completed = serializers.IntegerField(help_text="APPROVED reviews (R13)")
    by_status = serializers.DictField(child=serializers.IntegerField())


class ActivitySummarySerializer(serializers.Serializer):
    calls = ActivityCallCountsSerializer()
    meetings = ActivityMeetingCountsSerializer()
    follow_ups = ActivityFollowUpCountsSerializer()
    responsibilities = ActivityResponsibilitiesSerializer()
    pipeline = ActivityPipelineCountsSerializer()
    portfolio = ActivityPortfolioCountsSerializer()


class ActivityOverviewRowSerializer(serializers.Serializer):
    employee = MonitoredEmployeeSerializer()
    summary = ActivitySummarySerializer()


class ActivityOverviewSerializer(serializers.Serializer):
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    server_time = serializers.DateTimeField()
    timezone = serializers.CharField()
    employees = ActivityOverviewRowSerializer(many=True)


class ActivityDaySerializer(serializers.Serializer):
    date = serializers.DateField()
    calls = serializers.IntegerField()
    lead_calls = serializers.IntegerField()
    client_calls = serializers.IntegerField()
    calls_target = ActivityTargetSerializer()
    meetings = serializers.IntegerField()
    meetings_target = ActivityTargetSerializer()
    follow_ups_due = serializers.IntegerField()
    follow_ups_completed = serializers.IntegerField()
    follow_ups_completed_inferred = serializers.IntegerField()
    follow_ups_overdue = serializers.IntegerField()
    responsibilities_completed = serializers.IntegerField()
    responsibilities_expected = serializers.IntegerField(allow_null=True)
    reviews_completed = serializers.IntegerField()


class ActivityOutcomeCountSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    count = serializers.IntegerField()


class ActivityStageCountSerializer(serializers.Serializer):
    label = serializers.CharField()
    count = serializers.IntegerField()


class ActivityCallInsightsSerializer(serializers.Serializer):
    people = serializers.IntegerField(help_text="Different leads and clients called")
    with_follow_up = serializers.IntegerField()
    by_outcome = ActivityOutcomeCountSerializer(
        many=True, help_text="Chosen outcomes only; client-call outcomes are typed in words"
    )


class ActivityMeetingInsightsSerializer(serializers.Serializer):
    people = serializers.IntegerField()
    held = serializers.IntegerField()
    scheduled = serializers.IntegerField()
    not_held = serializers.IntegerField()
    cancelled = serializers.IntegerField()


class ActivityPipelineInsightsSerializer(serializers.Serializer):
    overdue = serializers.IntegerField(help_text="Open items whose next follow-up has passed")
    no_follow_up = serializers.IntegerField()
    by_stage = ActivityStageCountSerializer(many=True)


class ActivityPortfolioInsightsSerializer(serializers.Serializer):
    overdue = serializers.IntegerField(help_text="Assigned clients whose review is overdue now")
    due = serializers.IntegerField()
    in_progress = serializers.IntegerField()
    submitted = serializers.IntegerField()


class ActivityInsightsSerializer(serializers.Serializer):
    calls = ActivityCallInsightsSerializer()
    meetings = ActivityMeetingInsightsSerializer()
    pipeline = ActivityPipelineInsightsSerializer()
    portfolio = ActivityPortfolioInsightsSerializer()


class EmployeeActivitySerializer(serializers.Serializer):
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    server_time = serializers.DateTimeField()
    timezone = serializers.CharField()
    employee = MonitoredEmployeeSerializer()
    summary = ActivitySummarySerializer()
    insights = ActivityInsightsSerializer()
    daily = ActivityDaySerializer(many=True)


class _PartyRowSerializer(serializers.Serializer):
    source = serializers.CharField()
    id = serializers.IntegerField()
    party = serializers.CharField(help_text="LEAD or CLIENT (existing client)")
    party_id = serializers.IntegerField()
    party_ref = serializers.CharField()
    party_name = serializers.CharField()


class ActivityCallSerializer(_PartyRowSerializer):
    employee_name = serializers.CharField()
    at = serializers.DateTimeField(help_text="When the call took place, as recorded")
    logged_at = serializers.DateTimeField(help_text="Server time; decides the day it counts for")
    outcome = serializers.CharField(allow_blank=True)
    outcome_code = serializers.CharField(allow_blank=True, help_text="Blank = typed in words")
    notes = serializers.CharField(allow_blank=True)
    next_followup_at = serializers.DateTimeField(allow_null=True)
    followup_status = serializers.CharField(allow_blank=True)
    counted = serializers.BooleanField()


class ActivityMeetingSerializer(_PartyRowSerializer):
    at = serializers.DateTimeField()
    kind = serializers.CharField()
    mode = serializers.CharField(allow_blank=True)
    status = serializers.CharField(help_text="HELD, SCHEDULED, NOT_HELD or CANCELLED")
    purpose = serializers.CharField(allow_blank=True)
    outcome = serializers.CharField(
        allow_blank=True, help_text="Blank for a booking: no outcome is stored for one"
    )
    cancel_reason = serializers.CharField(allow_blank=True)
    notes = serializers.CharField(allow_blank=True)
    next_followup_at = serializers.DateTimeField(allow_null=True)
    followup_status = serializers.CharField(allow_blank=True)
    counted = serializers.BooleanField()


class ActivityFollowUpSerializer(_PartyRowSerializer):
    set_at = serializers.DateTimeField()
    due_at = serializers.DateTimeField()
    status = serializers.CharField(
        help_text="OVERDUE, DUE_TODAY, UPCOMING, COMPLETED (recorded as done), "
        "COMPLETED_INFERRED (only a later contact is recorded), RESCHEDULED or CANCELLED"
    )
    completed_at = serializers.DateTimeField(
        allow_null=True, help_text="Only for COMPLETED, and only when the time is stored"
    )
    later_contact_at = serializers.DateTimeField(
        allow_null=True, help_text="Only for COMPLETED_INFERRED: the contact it is inferred from"
    )
    reason = serializers.CharField(allow_blank=True)
    notes = serializers.CharField(allow_blank=True)


class ActivityPipelineRowSerializer(serializers.Serializer):
    kind = serializers.CharField(help_text="LEAD, CLIENT_OPPORTUNITY or BUSINESS_LEAD")
    id = serializers.IntegerField()
    ref = serializers.CharField()
    name = serializers.CharField()
    stage = serializers.CharField()
    result = serializers.CharField(help_text="OPEN, CONVERTED or CLOSED")
    assigned_at = serializers.DateTimeField(allow_null=True)
    closed_on = serializers.DateField(allow_null=True)
    last_outcome = serializers.CharField(allow_blank=True)
    last_note = serializers.CharField(allow_blank=True)
    last_contact_at = serializers.DateTimeField(allow_null=True)
    next_followup_at = serializers.DateTimeField(allow_null=True)


class ActivityClientSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    client_code = serializers.CharField()
    name = serializers.CharField()
    is_active = serializers.BooleanField()
    kyc_status = serializers.CharField()
    last_approved_review_date = serializers.DateField(allow_null=True)
    review_due_on = serializers.DateField(allow_null=True)
    review_state = serializers.CharField()
    open_review = serializers.IntegerField(allow_null=True)


class ActivityReviewSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    client_id = serializers.IntegerField()
    client_code = serializers.CharField()
    client_name = serializers.CharField()
    review_date = serializers.DateField()
    status = serializers.CharField()
    status_label = serializers.CharField()
    submitted_at = serializers.DateTimeField(allow_null=True)
    decided_at = serializers.DateTimeField(allow_null=True)
    completed = serializers.BooleanField()
