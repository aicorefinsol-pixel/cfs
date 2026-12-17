from rest_framework import serializers

from apps.clients import restricted_text

from .. import policy
from ..models import (
    Consumption,
    EntitlementMethod,
    LapseRule,
    LeavePolicyVersion,
    LeaveType,
    LeaveYearConfig,
    LifecycleStatus,
)

POLICY_VALUE_FIELDS = policy.POLICY_CONFIG_FIELDS


def _name(user):
    if user is None:
        return None
    return (user.get_full_name() or user.email) if hasattr(user, "get_full_name") else user.email


class LeaveTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = LeaveType
        fields = ["id", "code", "name", "generates_balance", "is_active", "sort_order"]
        read_only_fields = fields


class LeavePolicyVersionSerializer(serializers.ModelSerializer):
    """A policy version as the configuration screens need it. A blank / null value is simply 'not
    configured'; `missing_for_activation` lists what still blocks activation (empty = ready)."""

    leave_type_code = serializers.CharField(source="leave_type.code", read_only=True)
    missing_for_activation = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    editor_names = serializers.SerializerMethodField()
    you_prepared_or_edited = serializers.SerializerMethodField()
    activated_by_name = serializers.SerializerMethodField()
    ended_by_name = serializers.SerializerMethodField()
    retired_by_name = serializers.SerializerMethodField()

    class Meta:
        model = LeavePolicyVersion
        fields = [
            "id",
            "leave_type",
            "leave_type_code",
            "version",
            "status",
            "effective_from",
            "effective_to",
            "note",
            *POLICY_VALUE_FIELDS,
            "missing_for_activation",
            "created_by",
            "created_by_name",
            "editor_ids",
            "editor_names",
            "you_prepared_or_edited",
            "created_at",
            "updated_at",
            "activated_by",
            "activated_by_name",
            "activated_at",
            "activation_reason",
            "params_digest",
            "ended_by",
            "ended_by_name",
            "ended_at",
            "retired_by",
            "retired_by_name",
            "retired_at",
            "retirement_reason",
        ]
        read_only_fields = fields

    def get_editor_names(self, obj) -> list[str]:
        from django.contrib.auth import get_user_model

        users = get_user_model().objects.filter(pk__in=obj.editor_ids or [])
        return sorted(_name(u) for u in users)

    def get_you_prepared_or_edited(self, obj) -> bool:
        """Display hint: this user prepared or edited the draft, so cannot activate it (the
        service and the database enforce it)."""
        request = self.context.get("request")
        user = getattr(request, "user", None)
        return bool(
            user is not None
            and getattr(user, "is_authenticated", False)
            and policy.is_maker(user.pk, obj.created_by_id, obj.editor_ids)
        )

    def get_missing_for_activation(self, obj) -> dict:
        if obj.status != LifecycleStatus.DRAFT:
            return {}
        return policy.missing_for_activation(
            obj, generates_balance=obj.leave_type.generates_balance
        )

    def get_created_by_name(self, obj) -> str | None:
        return _name(obj.created_by)

    def get_activated_by_name(self, obj) -> str | None:
        return _name(obj.activated_by)

    def get_ended_by_name(self, obj) -> str | None:
        return _name(obj.ended_by)

    def get_retired_by_name(self, obj) -> str | None:
        return _name(obj.retired_by)


class LeavePolicyDraftInputSerializer(serializers.Serializer):
    """Create / edit a DRAFT. Every value is optional and may be null (not configured); only the
    keys sent are changed. No default is ever applied."""

    leave_type = serializers.CharField(required=False, help_text="Leave type code (create only)")
    effective_from = serializers.DateField(required=False, allow_null=True)
    effective_to = serializers.DateField(required=False, allow_null=True)
    note = serializers.CharField(required=False, allow_blank=True)
    weekly_off_consumption = serializers.ChoiceField(
        choices=Consumption.choices, required=False, allow_blank=True
    )
    public_holiday_consumption = serializers.ChoiceField(
        choices=Consumption.choices, required=False, allow_blank=True
    )
    non_working_saturday_consumption = serializers.ChoiceField(
        choices=Consumption.choices, required=False, allow_blank=True
    )
    special_working_day_consumption = serializers.ChoiceField(
        choices=Consumption.choices, required=False, allow_blank=True
    )
    notice_days = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    emergency_window_days = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    entitlement_method = serializers.ChoiceField(
        choices=EntitlementMethod.choices, required=False, allow_blank=True
    )
    annual_credit_days = serializers.DecimalField(
        max_digits=6, decimal_places=2, required=False, allow_null=True
    )
    monthly_accrual_days = serializers.DecimalField(
        max_digits=6, decimal_places=2, required=False, allow_null=True
    )
    carry_forward_allowed = serializers.BooleanField(required=False, allow_null=True)
    carry_forward_limit_days = serializers.DecimalField(
        max_digits=6, decimal_places=2, required=False, allow_null=True
    )
    carry_forward_expiry_months = serializers.IntegerField(
        required=False, allow_null=True, min_value=0
    )
    lapse_rule = serializers.ChoiceField(
        choices=LapseRule.choices, required=False, allow_blank=True
    )


class LeaveReasonInputSerializer(serializers.Serializer):
    reason = serializers.CharField(allow_blank=True)


class LeaveEndDateInputSerializer(serializers.Serializer):
    effective_to = serializers.DateField()
    reason = serializers.CharField(allow_blank=True)


class LeaveYearConfigSerializer(serializers.ModelSerializer):
    missing_for_activation = serializers.SerializerMethodField()
    current_problems = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    activated_by_name = serializers.SerializerMethodField()
    ended_by_name = serializers.SerializerMethodField()
    retired_by_name = serializers.SerializerMethodField()

    class Meta:
        model = LeaveYearConfig
        fields = [
            "id",
            "version",
            "status",
            "effective_from",
            "effective_to",
            "note",
            *policy.YEAR_CONFIG_FIELDS,
            "missing_for_activation",
            "current_problems",
            "created_by",
            "created_by_name",
            "created_at",
            "updated_at",
            "activated_by",
            "activated_by_name",
            "activated_at",
            "activation_reason",
            "params_digest",
            "ended_by",
            "ended_by_name",
            "ended_at",
            "retired_by",
            "retired_by_name",
            "retired_at",
            "retirement_reason",
        ]
        read_only_fields = fields

    def get_missing_for_activation(self, obj) -> dict:
        if obj.status != LifecycleStatus.DRAFT:
            return {}
        missing = policy.missing_year_fields(obj)
        if not missing and not policy.year_start_on(obj, obj.effective_from):
            missing["effective_from"] = (
                "Takes effect on the first day of a leave year of this pattern."
            )
        return missing

    def get_current_problems(self, obj) -> dict:
        return policy.year_problems(obj)

    def get_created_by_name(self, obj) -> str | None:
        return _name(obj.created_by)

    def get_activated_by_name(self, obj) -> str | None:
        return _name(obj.activated_by)

    def get_ended_by_name(self, obj) -> str | None:
        return _name(obj.ended_by)

    def get_retired_by_name(self, obj) -> str | None:
        return _name(obj.retired_by)


class LeaveYearDraftInputSerializer(serializers.Serializer):
    effective_from = serializers.DateField(required=False, allow_null=True)
    effective_to = serializers.DateField(required=False, allow_null=True)
    note = serializers.CharField(required=False, allow_blank=True)
    year_start_month = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=12
    )
    year_start_day = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=31
    )
    year_end_month = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=12
    )
    year_end_day = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=31
    )


class LeaveResolutionSerializer(serializers.Serializer):
    state = serializers.CharField(help_text="CONFIGURED, UNCONFIGURED or CONFLICT")
    message = serializers.CharField(allow_blank=True)
    version = serializers.JSONField(allow_null=True)


class LeavePolicyResolutionSerializer(LeaveResolutionSerializer):
    version = LeavePolicyVersionSerializer(allow_null=True)


class LeaveYearResolutionSerializer(LeaveResolutionSerializer):
    version = LeaveYearConfigSerializer(allow_null=True)


class LeaveAuditEntrySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    action = serializers.CharField()
    actor = serializers.SerializerMethodField()
    occurred_at = serializers.DateTimeField()
    old_value = serializers.JSONField(allow_null=True)
    new_value = serializers.JSONField(allow_null=True)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if restricted_text.viewer_is_restricted(self.context):
            data = restricted_text.redact_audit_row("leave_", data)
        return data

    def get_actor(self, obj) -> str | None:
        return _name(obj.actor_user)
