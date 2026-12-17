"""Redemption request / execution API serializers (Package 7). Names are prefixed "Redemption" so
the OpenAPI components never collide. Inputs are text on purpose: the services own every
validation message (amounts, dates, text lengths)."""

from rest_framework import serializers

from .serializers import PortfolioUpdateClientSerializer

MONEY = {"max_digits": 18, "decimal_places": 2}


class RedemptionAccessSerializer(serializers.Serializer):
    can_handle = serializers.BooleanField()
    is_rm = serializers.BooleanField()
    can_create = serializers.BooleanField()
    can_view = serializers.BooleanField()


class RedemptionAmountsSerializer(serializers.Serializer):
    requested = serializers.DecimalField(**MONEY)
    approved = serializers.DecimalField(**MONEY, allow_null=True)
    reserved = serializers.DecimalField(**MONEY)
    verified = serializers.DecimalField(**MONEY)
    pending = serializers.DecimalField(**MONEY)
    remaining = serializers.DecimalField(**MONEY, allow_null=True)


class RedemptionPersonSerializer(serializers.Serializer):
    """A person by display name only (privacy policy: no user or employee ids)."""

    name = serializers.CharField()


class RedemptionEventSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    action = serializers.CharField()
    from_status = serializers.CharField(allow_blank=True)
    to_status = serializers.CharField(allow_blank=True)
    actor = RedemptionPersonSerializer()
    reason = serializers.CharField(allow_blank=True)
    reference = serializers.CharField(allow_blank=True)
    exception_kind = serializers.CharField(allow_blank=True)
    exception_reason = serializers.CharField(allow_blank=True)
    exception_reference = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()


class RedemptionExecutionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    request = serializers.IntegerField()
    status = serializers.CharField()
    amount = serializers.DecimalField(**MONEY)
    execution_date = serializers.DateField()
    reference = serializers.CharField()
    evidence_note = serializers.CharField(allow_blank=True)
    submitted_by_name = serializers.CharField()
    submitted_at = serializers.DateTimeField()
    verified_by_name = serializers.CharField(allow_null=True)
    verified_at = serializers.DateTimeField(allow_null=True)
    decision_note = serializers.CharField(allow_blank=True)
    decision_ref = serializers.CharField(allow_blank=True)
    voided_by_name = serializers.CharField(allow_null=True)
    voided_at = serializers.DateTimeField(allow_null=True)
    void_reason = serializers.CharField(allow_blank=True)
    version = serializers.IntegerField()
    client = PortfolioUpdateClientSerializer()
    product_category = serializers.CharField()
    can_verify = serializers.BooleanField()
    can_reject = serializers.BooleanField()
    can_void = serializers.BooleanField()


class RedemptionExecutionDetailSerializer(RedemptionExecutionSerializer):
    events = RedemptionEventSerializer(many=True)


class RedemptionRequestSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    status = serializers.CharField()
    source = serializers.CharField()
    client = PortfolioUpdateClientSerializer()
    product_category = serializers.CharField()
    request_date = serializers.DateField()
    note = serializers.CharField(allow_blank=True)
    prior_auth_ref = serializers.CharField(allow_blank=True)
    prior_auth_date = serializers.DateField(allow_null=True)
    rm = RedemptionPersonSerializer()
    initiated_by_name = serializers.CharField()
    initiated_at = serializers.DateTimeField()
    decided_by_name = serializers.CharField(allow_null=True)
    decided_at = serializers.DateTimeField(allow_null=True)
    decision_note = serializers.CharField(allow_blank=True)
    decision_ref = serializers.CharField(allow_blank=True)
    closed_by_name = serializers.CharField(allow_null=True)
    closed_at = serializers.DateTimeField(allow_null=True)
    close_reason = serializers.CharField(allow_blank=True)
    version = serializers.IntegerField()
    amounts = RedemptionAmountsSerializer()
    can_approve = serializers.BooleanField()
    can_return = serializers.BooleanField()
    can_reject = serializers.BooleanField()
    can_resubmit = serializers.BooleanField()
    can_cancel = serializers.BooleanField()
    can_close = serializers.BooleanField()
    can_record_execution = serializers.BooleanField()


class RedemptionRequestDetailSerializer(RedemptionRequestSerializer):
    executions = RedemptionExecutionSerializer(many=True)
    events = RedemptionEventSerializer(many=True)


class RedemptionCreateSerializer(serializers.Serializer):
    client = serializers.IntegerField()
    product_category = serializers.CharField()
    requested_amount = serializers.CharField()
    request_date = serializers.DateField(required=False, allow_null=True)
    note = serializers.CharField(required=False, allow_blank=True, default="")
    source = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    prior_auth_ref = serializers.CharField(required=False, allow_blank=True, default="")
    prior_auth_date = serializers.DateField(required=False, allow_null=True)


class RedemptionVersionSerializer(serializers.Serializer):
    version = serializers.IntegerField()


class RedemptionApproveSerializer(RedemptionVersionSerializer):
    approved_amount = serializers.CharField()
    note = serializers.CharField(required=False, allow_blank=True, default="")
    decision_ref = serializers.CharField(required=False, allow_blank=True, default="")
    exception_reason = serializers.CharField(required=False, allow_blank=True, default="")
    exception_reference = serializers.CharField(required=False, allow_blank=True, default="")


class RedemptionReasonSerializer(RedemptionVersionSerializer):
    reason = serializers.CharField(allow_blank=True)


class RedemptionResubmitSerializer(RedemptionVersionSerializer):
    requested_amount = serializers.CharField(required=False, allow_null=True)
    product_category = serializers.CharField(required=False, allow_null=True)
    note = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    prior_auth_ref = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    prior_auth_date = serializers.DateField(required=False, allow_null=True)


class RedemptionRecordSerializer(serializers.Serializer):
    amount = serializers.CharField()
    execution_date = serializers.DateField()
    reference = serializers.CharField(allow_blank=True)
    evidence_note = serializers.CharField(required=False, allow_blank=True, default="")


class RedemptionVerifySerializer(RedemptionVersionSerializer):
    note = serializers.CharField(required=False, allow_blank=True, default="")
    decision_ref = serializers.CharField(required=False, allow_blank=True, default="")
    exception_reason = serializers.CharField(required=False, allow_blank=True, default="")
    exception_reference = serializers.CharField(required=False, allow_blank=True, default="")


class RedemptionExecutionReasonSerializer(RedemptionVersionSerializer):
    reason = serializers.CharField(allow_blank=True)
    exception_reason = serializers.CharField(required=False, allow_blank=True, default="")
    exception_reference = serializers.CharField(required=False, allow_blank=True, default="")
