from rest_framework import serializers

from apps.clients.restricted_text import HidesTypedText

from ..models import RuleMode, VerificationCategory


class VerificationDepartmentSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()


class VerificationVerifierSerializer(serializers.Serializer):
    employee = serializers.IntegerField()
    name = serializers.CharField()
    department = serializers.CharField()


class VerificationAssignmentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    employee = serializers.IntegerField()
    name = serializers.CharField()
    department = serializers.CharField(allow_null=True)
    eligible = serializers.BooleanField()
    ineligible_reason = serializers.CharField(allow_null=True)
    added_by = serializers.CharField(allow_null=True)
    added_at = serializers.DateTimeField()
    added_reason = serializers.CharField()


class VerificationRuleSerializer(serializers.Serializer):
    category = serializers.ChoiceField(choices=VerificationCategory.choices)
    label = serializers.CharField()
    protected_departments = VerificationDepartmentSerializer(many=True)
    mode = serializers.ChoiceField(choices=RuleMode.choices)
    version = serializers.IntegerField()
    updated_by = serializers.CharField(allow_null=True)
    updated_at = serializers.DateTimeField(allow_null=True)
    last_reason = serializers.CharField(allow_blank=True)
    current_verifiers = VerificationVerifierSerializer(many=True)
    assignments = VerificationAssignmentSerializer(many=True)
    role_note = serializers.CharField(allow_blank=True)


class VerificationRuleModeInputSerializer(serializers.Serializer):
    mode = serializers.ChoiceField(choices=RuleMode.choices)
    version = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(allow_blank=True)


class VerificationAssignmentInputSerializer(serializers.Serializer):
    employee = serializers.IntegerField()
    reason = serializers.CharField(allow_blank=True)


class VerificationRemovalInputSerializer(serializers.Serializer):
    reason = serializers.CharField(allow_blank=True)


class VerificationHistorySerializer(HidesTypedText, serializers.Serializer):
    id = serializers.IntegerField()
    occurred_at = serializers.DateTimeField()
    actor = serializers.CharField(allow_null=True)
    action = serializers.CharField()
    category = serializers.CharField()
    old = serializers.JSONField(allow_null=True)
    new = serializers.JSONField(allow_null=True)
    reason = serializers.CharField(allow_blank=True)

    typed_text_fields = ("reason",)
