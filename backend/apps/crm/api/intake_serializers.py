"""Deferred-check intake API shapes. Two separate families on purpose: what a submitter gets
(IntakeReceipt, MyIntake) never contains a reviewer field, and the review shapes are only
returned by views that refuse every Digital Marketing holder."""

from rest_framework import serializers

from ..models import IntakeStatus, TransactionIntake
from ..services import annualized


def _person(user):
    if user is None:
        return None
    employee = getattr(user, "employee", None)
    return employee.full_name if employee is not None else user.email


class IntakeReceiptSerializer(serializers.Serializer):
    """The whole answer to a restricted submission: the same for every valid one."""

    id = serializers.UUIDField()
    message = serializers.CharField()


class MyIntakeSerializer(serializers.ModelSerializer):
    """The submitter's own entry: what they typed, and one of three generic states. Anything
    refused is simply "Not accepted"."""

    state = serializers.CharField(source="status")
    state_label = serializers.SerializerMethodField()
    client_code = serializers.CharField(source="client.client_code")
    product_category_name = serializers.CharField(source="product_category.name")

    class Meta:
        model = TransactionIntake
        fields = [
            "id",
            "state",
            "state_label",
            "client",
            "client_code",
            "product_category_name",
            "transaction_date",
            "amount",
            "external_ref",
            "submitted_at",
        ]

    def get_state_label(self, obj) -> str:
        return IntakeStatus(obj.status).label


class ReviewIntakeSerializer(serializers.ModelSerializer):
    client_code = serializers.CharField(source="client.client_code")
    client_name = serializers.CharField(source="client.name")
    client_kyc_status = serializers.CharField(source="client.kyc_status")
    rm_name = serializers.CharField(source="rm.full_name")
    product_category = serializers.CharField(source="product_category.code")
    product_category_name = serializers.CharField(source="product_category.name")
    kpi_bucket = serializers.CharField(source="product_category.kpi_bucket")
    frequency = serializers.CharField()
    status = serializers.CharField()
    refusal_code = serializers.CharField()
    annualized_amount = serializers.SerializerMethodField()
    submitted_by_name = serializers.SerializerMethodField()
    decided_by_name = serializers.SerializerMethodField()
    accept_blocked_reason = serializers.SerializerMethodField()

    class Meta:
        model = TransactionIntake
        fields = [
            "id",
            "client",
            "client_code",
            "client_name",
            "client_kyc_status",
            "rm",
            "rm_name",
            "submitted_by_name",
            "submitted_at",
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
            "commission_estimate",
            "status",
            "decided_by_name",
            "decided_at",
            "evidence_ref",
            "reviewer_note",
            "refusal_code",
            "business_transaction",
            "accept_blocked_reason",
            "version",
        ]

    def get_annualized_amount(self, obj) -> str:
        return str(annualized(obj.amount, obj.frequency))

    def get_submitted_by_name(self, obj) -> str:
        return _person(obj.submitted_by)

    def get_decided_by_name(self, obj) -> str | None:
        return _person(obj.decided_by)

    def get_accept_blocked_reason(self, obj) -> str | None:
        """A screen hint from the client's own KYC only; never anything about the reference."""
        from apps.clients import kyc_gate

        if obj.status != IntakeStatus.PENDING:
            return None
        if kyc_gate.blocks(obj.client, kyc_gate.TRANSACTION_VERIFY):
            return kyc_gate.KycNotVerified.message
        return None


class IntakeDecisionSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    decision = serializers.CharField()  # ACCEPT or REFUSE (checked in the service)
    evidence_checked = serializers.BooleanField(required=False, default=False)
    evidence_ref = serializers.CharField(required=False, allow_blank=True)
    note = serializers.CharField(required=False, allow_blank=True)


class IntakeStaffingSerializer(serializers.Serializer):
    category = serializers.CharField()
    label = serializers.CharField()
    eligible_reviewers = serializers.IntegerField()
    pending = serializers.IntegerField()
