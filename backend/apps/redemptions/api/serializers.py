"""Portfolio update obligations API serializers. Names are prefixed "PortfolioUpdate" so the
OpenAPI components never collide with existing ones."""

from rest_framework import serializers


class PortfolioUpdateClientSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class PortfolioUpdateRmSerializer(serializers.Serializer):
    """The responsible RM by display name only (privacy policy: no employee ids)."""

    name = serializers.CharField()


class PortfolioUpdateProgressSerializer(serializers.Serializer):
    """Where the reminder clock stands (business days of the company calendar, IST dates)."""

    anchor_date = serializers.DateField(allow_null=True)
    business_days_elapsed = serializers.IntegerField()
    stage_due = serializers.CharField(allow_null=True)
    stage_due_number = serializers.IntegerField()
    last_stage = serializers.CharField(allow_blank=True)
    last_stage_at = serializers.DateTimeField(allow_null=True)
    no_recipient = serializers.BooleanField()
    overdue = serializers.BooleanField()


class PortfolioUpdateSerializer(PortfolioUpdateProgressSerializer):
    id = serializers.IntegerField()
    kind = serializers.CharField()
    status = serializers.CharField()
    client = PortfolioUpdateClientSerializer()
    responsible_rm = PortfolioUpdateRmSerializer()
    pending_items = serializers.IntegerField()
    covered_items = serializers.IntegerField()
    outstanding_amount = serializers.DecimalField(max_digits=18, decimal_places=2)
    next_followup_on = serializers.DateField(allow_null=True)
    unable_reason = serializers.CharField(allow_blank=True)
    opened_at = serializers.DateTimeField()
    closed_at = serializers.DateTimeField(allow_null=True)
    version = serializers.IntegerField()


class PortfolioUpdateItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    kind = serializers.CharField()
    status = serializers.CharField()
    request = serializers.IntegerField(source="request_id")
    execution = serializers.IntegerField(source="execution_id")
    reference = serializers.CharField()
    amount = serializers.DecimalField(max_digits=18, decimal_places=2)
    execution_date = serializers.DateField()
    product_category = serializers.CharField(source="product_category.code")
    verified_at = serializers.DateTimeField()
    frozen_rm_name = serializers.CharField(source="frozen_rm.full_name")
    covered_at = serializers.DateTimeField(allow_null=True)
    voided_at = serializers.DateTimeField(allow_null=True)
    void_reason = serializers.CharField(allow_blank=True)


class PortfolioUpdateEventSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    action = serializers.CharField()
    stage_key = serializers.CharField(allow_blank=True)
    from_status = serializers.CharField(allow_blank=True)
    to_status = serializers.CharField(allow_blank=True)
    reason = serializers.CharField(allow_blank=True)
    reference = serializers.CharField(allow_blank=True)
    actor_name = serializers.CharField()
    outcome = serializers.JSONField(allow_null=True)  # an allow-listed dict, never the raw details
    created_at = serializers.DateTimeField()


class PortfolioUpdateDetailSerializer(PortfolioUpdateSerializer):
    items = PortfolioUpdateItemSerializer(many=True)
    events = PortfolioUpdateEventSerializer(many=True)
    can_mark_unable = serializers.BooleanField()
    can_resume = serializers.BooleanField()


class PortfolioUpdateUnableSerializer(serializers.Serializer):
    reason = serializers.CharField(allow_blank=True)
    next_followup_on = serializers.DateField()
    version = serializers.IntegerField(required=False)


class PortfolioUpdateResumeSerializer(serializers.Serializer):
    version = serializers.IntegerField(required=False)
