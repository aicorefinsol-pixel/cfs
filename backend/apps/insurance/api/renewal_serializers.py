"""Insurance renewal management API shapes (3 Nov 2026)."""

from django.utils import timezone
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .. import renewal_dates
from ..models import ClientResponse, RenewalCaseStatus, RenewalFollowUpStatus
from ..renewal_services import MANUAL_OUTCOMES, OPEN, can_work
from .serializers import _partial, _person, type_display

# Plain text fields (not enums) for status values, so the schema adds no enum-name collisions.
_STATUS_HELP = ", ".join(RenewalCaseStatus.values)


class RenewalEmployeeRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()
    is_active = serializers.BooleanField()


class RenewalPolicyRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    client_id = serializers.IntegerField()
    client_name = serializers.CharField(source="client.name")
    company_id = serializers.IntegerField()
    company_name = serializers.CharField(source="company.name")
    insurance_type_id = serializers.IntegerField()
    insurance_type_display = serializers.SerializerMethodField()
    status = serializers.CharField(help_text="Policy lifecycle: ACTIVE, LAPSED or CANCELLED")
    responsible_employee = RenewalEmployeeRefSerializer(allow_null=True)

    def get_insurance_type_display(self, obj) -> str:
        return type_display(obj.insurance_type, obj.insurance_type_details)


class RenewalTermRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    sequence = serializers.IntegerField()
    policy_number = serializers.CharField()
    premium_amount = serializers.DecimalField(max_digits=14, decimal_places=2)
    premium_frequency = serializers.CharField()
    start_date = serializers.DateField()
    expiry_date = serializers.DateField()
    renewal_date = serializers.DateField(allow_null=True)
    renewal_date_missing = serializers.BooleanField(
        help_text="No renewal date recorded: the workflow falls back to the expiry date"
    )
    effective_renewal_date = serializers.DateField(
        help_text="The date the workflow runs on: the renewal date, else the expiry date"
    )


class RenewalCaseSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    policy = RenewalPolicyRefSerializer()
    term = RenewalTermRefSerializer()
    due_date = serializers.DateField(
        help_text=(
            "Renewal date of the term (expiry date for legacy terms "
            "without one); cohort = its month"
        )
    )
    status = serializers.CharField(help_text=_STATUS_HELP)
    status_label = serializers.CharField(source="get_status_display")
    is_open = serializers.SerializerMethodField()
    is_overdue = serializers.SerializerMethodField(
        help_text="Open and beyond the insurance type grace period after the renewal date"
    )
    overdue_at = serializers.DateTimeField(allow_null=True)
    days_to_expiry = serializers.SerializerMethodField()
    assigned_to = RenewalEmployeeRefSerializer(allow_null=True)
    client_response = serializers.CharField(help_text=", ".join(ClientResponse.values))
    last_contact_at = serializers.DateTimeField(allow_null=True)
    quotation_amount = serializers.DecimalField(max_digits=14, decimal_places=2, allow_null=True)
    next_follow_up_on = serializers.DateField(allow_null=True)
    remarks = serializers.CharField()
    closed_at = serializers.DateTimeField(allow_null=True)
    closed_by_name = serializers.SerializerMethodField()
    close_reason = serializers.CharField()
    outcome_owner = RenewalEmployeeRefSerializer(allow_null=True)
    renewed_on = serializers.DateField(allow_null=True)
    renewal_term = RenewalTermRefSerializer(allow_null=True)
    task_id = serializers.IntegerField(allow_null=True)
    task_status = serializers.SerializerMethodField()
    can_update = serializers.SerializerMethodField(
        help_text="The caller is the assignee or an Insurance Manager"
    )
    version = serializers.IntegerField()
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()

    def _today(self):
        return self.context.get("today") or timezone.localdate()

    def get_is_open(self, obj) -> bool:
        return obj.status in OPEN

    def get_is_overdue(self, obj) -> bool:
        return obj.status in OPEN and renewal_dates.is_past_grace(
            obj.due_date, obj.policy.insurance_type, self._today()
        )

    def get_days_to_expiry(self, obj) -> int:
        return (obj.due_date - self._today()).days

    def get_closed_by_name(self, obj) -> str | None:
        return _person(obj.closed_by) if obj.closed_by_id else None

    def get_task_status(self, obj) -> str | None:
        return obj.task.status if obj.task_id else None

    def get_can_update(self, obj) -> bool:
        actor = self.context.get("actor")
        if actor is None:
            return False
        if self.context.get("manager"):
            return True
        return can_work(actor, obj)


class RenewalFollowUpSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    case_id = serializers.IntegerField()
    scheduled_on = serializers.DateField()
    notes = serializers.CharField()
    status = serializers.CharField(help_text=", ".join(RenewalFollowUpStatus.values))
    is_missed = serializers.SerializerMethodField()
    assigned_to = RenewalEmployeeRefSerializer(allow_null=True)
    completed_on = serializers.DateField(allow_null=True)
    outcome = serializers.CharField()
    closed_by_name = serializers.SerializerMethodField()
    closed_at = serializers.DateTimeField(allow_null=True)
    created_by_name = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()

    def get_is_missed(self, obj) -> bool:
        return (
            obj.status == RenewalFollowUpStatus.SCHEDULED
            and obj.scheduled_on < timezone.localdate()
        )

    def get_closed_by_name(self, obj) -> str | None:
        return _person(obj.closed_by) if obj.closed_by_id else None

    def get_created_by_name(self, obj) -> str | None:
        return _person(obj.created_by)


class RenewalCaseEventSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    event_type = serializers.CharField()
    changes = serializers.JSONField()
    actor_name = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()

    def get_actor_name(self, obj) -> str | None:
        return _person(obj.actor)


class RenewalCaseDetailSerializer(RenewalCaseSerializer):
    follow_ups = serializers.SerializerMethodField()
    events = serializers.SerializerMethodField()

    @extend_schema_field(RenewalFollowUpSerializer(many=True))
    def get_follow_ups(self, obj):
        rows = obj.follow_ups.select_related("assigned_to", "closed_by", "created_by").order_by(
            "scheduled_on", "id"
        )
        return RenewalFollowUpSerializer(rows, many=True).data

    @extend_schema_field(RenewalCaseEventSerializer(many=True))
    def get_events(self, obj):
        rows = obj.events.select_related("actor").order_by("id")
        return RenewalCaseEventSerializer(rows, many=True).data


# --- inputs ---------------------------------------------------------------------------------


class RenewalContactInputSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    client_response = serializers.ChoiceField(choices=ClientResponse.choices)
    contacted_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None, help_text="Default now; not in the future"
    )
    note = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")
    # Plain text (validated by the service) so the schema adds no enum-name collision.
    status = serializers.CharField(
        max_length=16,
        required=False,
        allow_null=True,
        default=None,
        help_text="Optional: " + ", ".join(OPEN) + ". Default: a Pending case becomes Contacted",
    )


class RenewalCaseUpdateInputSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    status = serializers.CharField(max_length=16, help_text=", ".join(OPEN))
    client_response = serializers.ChoiceField(choices=ClientResponse.choices, allow_blank=True)
    quotation_amount = serializers.CharField(max_length=64, allow_blank=True, allow_null=True)
    remarks = serializers.CharField(max_length=2000, allow_blank=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _partial(self)


class RenewalCloseInputSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    outcome = serializers.CharField(max_length=16, help_text=", ".join(MANUAL_OUTCOMES))
    reason = serializers.CharField(max_length=2000, allow_blank=True)


class RenewalReasonInputSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=2000, allow_blank=True)


class RenewalReassignInputSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    employee = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=2000, allow_blank=True)


class RenewalFollowUpCreateInputSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    scheduled_on = serializers.DateField()
    notes = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")


class RenewalFollowUpCompleteInputSerializer(serializers.Serializer):
    completed_on = serializers.DateField(required=False, allow_null=True, default=None)
    outcome = serializers.CharField(max_length=2000, allow_blank=True)


class RenewalFollowUpCancelInputSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=2000, allow_blank=True)


# --- dashboard and KPIs ---------------------------------------------------------------------


class RenewalCardsSerializer(serializers.Serializer):
    upcoming_renewals = serializers.IntegerField()
    my_renewals = serializers.IntegerField()
    follow_ups_due_today = serializers.IntegerField()
    follow_ups_missed = serializers.IntegerField()
    overdue_renewals = serializers.IntegerField()
    renewed_this_month = serializers.IntegerField()
    declined_lost_this_month = serializers.IntegerField()
    open_cases = serializers.IntegerField()
    unassigned_cases = serializers.IntegerField()


class RenewalPipelineSerializer(serializers.Serializer):
    overdue = serializers.IntegerField()
    days_0_30 = serializers.IntegerField()
    days_31_60 = serializers.IntegerField()
    days_61_90 = serializers.IntegerField()


class RenewalDashboardSerializer(serializers.Serializer):
    as_of = serializers.DateField()
    scope = serializers.CharField()
    month = serializers.CharField()
    is_manager = serializers.BooleanField()
    cards = RenewalCardsSerializer()
    pipeline = RenewalPipelineSerializer()
    definitions = serializers.DictField(child=serializers.CharField())


class RenewalKpiRowSerializer(serializers.Serializer):
    eligible = serializers.IntegerField()
    renewed = serializers.IntegerField()
    declined = serializers.IntegerField()
    lost = serializers.IntegerField()
    open = serializers.IntegerField()
    overdue = serializers.IntegerField()
    renewed_on_time = serializers.IntegerField()
    follow_ups_due = serializers.IntegerField()
    follow_ups_completed = serializers.IntegerField()
    follow_ups_missed = serializers.IntegerField()
    premium_due = serializers.CharField()
    premium_renewed = serializers.CharField()
    premium_renewed_new_terms = serializers.CharField()
    conversion_rate = serializers.FloatField(allow_null=True)
    on_time_rate = serializers.FloatField(allow_null=True)
    follow_up_completion_rate = serializers.FloatField(allow_null=True)
    premium_retention_rate = serializers.FloatField(allow_null=True)


class RenewalKpiEmployeeRowSerializer(RenewalKpiRowSerializer):
    employee_id = serializers.IntegerField(allow_null=True)
    employee_name = serializers.CharField(allow_null=True)


class RenewalKpisSerializer(serializers.Serializer):
    cohort = serializers.CharField()
    as_of = serializers.DateField()
    status = serializers.CharField(help_text="provisional or final")
    provisional_reasons = serializers.ListField(child=serializers.CharField())
    is_manager = serializers.BooleanField()
    excluded = serializers.IntegerField(help_text="Cancelled and Not applicable cases")
    terms_without_case = serializers.IntegerField()
    premium_frequency_mixed = serializers.BooleanField()
    total = RenewalKpiRowSerializer()
    employees = RenewalKpiEmployeeRowSerializer(many=True)


class RenewalAssigneeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()
    department = serializers.CharField(allow_null=True)


class RenewalCalendarDaySerializer(serializers.Serializer):
    date = serializers.DateField()
    total = serializers.IntegerField()
    open = serializers.IntegerField()
    renewed = serializers.IntegerField()
    declined = serializers.IntegerField()
    lost = serializers.IntegerField()
    overdue = serializers.IntegerField()
    cases = RenewalCaseSerializer(many=True)


class RenewalCalendarSerializer(serializers.Serializer):
    month = serializers.CharField(help_text="YYYY-MM")
    label = serializers.CharField()
    previous = serializers.CharField()
    next = serializers.CharField()
    first_weekday = serializers.IntegerField(help_text="0 = Monday")
    days_in_month = serializers.IntegerField()
    today = serializers.DateField()
    summary = serializers.DictField(child=serializers.IntegerField())
    days = RenewalCalendarDaySerializer(many=True)


class RenewalMissedReasonInputSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=2000)
