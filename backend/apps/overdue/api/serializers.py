from rest_framework import serializers

from apps.clients.restricted_text import HidesTypedText, is_setup_text

from ..models import OverdueCause, OverdueReviewEvent, ReviewDecision
from ..reports import overdue_minutes
from ..selectors import can_review, can_submit


class OverdueUserRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    email = serializers.EmailField()


class OverdueEmployeeRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()
    employee_code = serializers.CharField(allow_null=True)


class OverdueDepartmentRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class OverdueReviewEventSerializer(HidesTypedText, serializers.ModelSerializer):
    """One row of the case history. The text is the employee's explanation or the reviewer's remark,
    so
    it is hidden from viewers who may not read typed text, like the case's own text fields."""

    actor = OverdueUserRefSerializer()

    class Meta:
        model = OverdueReviewEvent
        fields = ["id", "kind", "actor", "category", "text", "case_version", "created_at"]
        read_only_fields = fields

    typed_text_fields = ("text",)


class OverdueCaseSerializer(HidesTypedText, serializers.Serializer):
    """Facts are read-only copies taken when the case opened. The employee's REASON and the
    reviewer's authoritative CAUSE are separate. Dependencies are not part of the platform
    yet, so there is no dependency information (shown as not applicable)."""

    id = serializers.IntegerField()
    status = serializers.CharField()
    opened_at = serializers.DateTimeField()
    opened_via = serializers.CharField()
    # facts
    task_id = serializers.IntegerField()
    task_reference = serializers.CharField(source="task.reference")
    task_title = serializers.CharField()
    employee = OverdueEmployeeRefSerializer()
    department = OverdueDepartmentRefSerializer()
    task_creator = OverdueUserRefSerializer()
    task_assigned_at = serializers.DateTimeField()
    priority = serializers.CharField()
    category_name = serializers.CharField()
    sla_start_at = serializers.DateTimeField()
    sla_due_at = serializers.DateTimeField()
    sla_rule_code = serializers.CharField()
    sla_rule_name = serializers.CharField()
    overdue_at = serializers.DateTimeField()
    completed_at = serializers.DateTimeField(source="task.completed_at", allow_null=True)
    overdue_minutes = serializers.SerializerMethodField()
    # employee reason
    reason_category = serializers.CharField()
    explanation = serializers.CharField()
    submitted_at = serializers.DateTimeField(allow_null=True)
    submitted_by = OverdueUserRefSerializer(allow_null=True)
    # reviewer authoritative cause
    cause = serializers.CharField()
    review_remark = serializers.CharField()
    review_decision = serializers.CharField()
    reviewed_at = serializers.DateTimeField(allow_null=True)
    reviewed_by = OverdueUserRefSerializer(allow_null=True)
    version = serializers.IntegerField()
    can_submit = serializers.SerializerMethodField()
    can_review = serializers.SerializerMethodField()
    history = OverdueReviewEventSerializer(source="events", many=True, read_only=True)

    def get_overdue_minutes(self, case) -> int:
        return overdue_minutes(case)

    def get_can_submit(self, case) -> bool:
        return can_submit(self.context["request"].user, case)

    def get_can_review(self, case) -> bool:
        return can_review(self.context["request"].user, case)

    typed_text_fields = (
        "task_title",
        "explanation",
        "review_remark",
    )

    def keeps_text(self, instance, field):
        if field != "task_title":
            return False
        task = instance["task"] if isinstance(instance, dict) else instance.task
        return is_setup_text(task, "title")


class SubmitReasonSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    reason_category = serializers.ChoiceField(choices=OverdueCause.choices)
    explanation = serializers.CharField(max_length=4000)


class ReviewSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    cause = serializers.ChoiceField(choices=OverdueCause.choices)
    remark = serializers.CharField(max_length=4000)


class DecisionSerializer(serializers.Serializer):
    """Accept, reject or ask for clarification. The remark is required for the last two; a cause is
    required to reject and optional to accept (the employee's reason is recorded when omitted)."""

    version = serializers.IntegerField(min_value=1)
    decision = serializers.ChoiceField(choices=ReviewDecision.choices)
    remark = serializers.CharField(max_length=4000, required=False, allow_blank=True, default="")
    cause = serializers.ChoiceField(choices=OverdueCause.choices, required=False, allow_blank=True)
