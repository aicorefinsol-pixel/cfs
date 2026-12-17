from rest_framework import serializers

from ..models import IncentivePayment, IncentivePlan, IncentiveSlab, IncentiveStatement


class SlabSerializer(serializers.ModelSerializer):
    class Meta:
        model = IncentiveSlab
        fields = ["id", "kpi_bucket", "basis", "min_amount", "max_amount", "rate_pct"]


class MinimumSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    kpi_bucket = serializers.CharField()
    measure = serializers.CharField()
    threshold = serializers.DecimalField(max_digits=18, decimal_places=2)


class MinimumInputSerializer(serializers.Serializer):
    kpi_bucket = serializers.CharField()
    measure = serializers.ChoiceField(choices=[("AMOUNT", "Amount"), ("COUNT", "Count")])
    threshold = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=0)


class SlabUpdateSerializer(serializers.Serializer):
    kpi_bucket = serializers.CharField(required=False)
    basis = serializers.CharField(required=False)
    min_amount = serializers.DecimalField(
        max_digits=18, decimal_places=2, min_value=0, required=False
    )
    max_amount = serializers.DecimalField(
        max_digits=18, decimal_places=2, min_value=0, required=False, allow_null=True
    )
    rate_pct = serializers.DecimalField(
        max_digits=7, decimal_places=4, min_value=0, max_value=100, required=False
    )


class MinimumUpdateSerializer(serializers.Serializer):
    kpi_bucket = serializers.CharField(required=False)
    measure = serializers.ChoiceField(
        choices=[("AMOUNT", "Amount"), ("COUNT", "Count")], required=False
    )
    threshold = serializers.DecimalField(
        max_digits=18, decimal_places=2, min_value=0, required=False
    )


class RemoveValueSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class NewVersionSerializer(serializers.Serializer):
    effective_from = serializers.DateField()


class PlanSerializer(serializers.ModelSerializer):
    slabs = SlabSerializer(many=True, read_only=True)
    minimums = MinimumSerializer(many=True, read_only=True)
    activation_problems = serializers.SerializerMethodField()

    class Meta:
        model = IncentivePlan
        fields = [
            "id",
            "code",
            "version",
            "name",
            "status",
            "effective_from",
            "effective_to",
            "min_kra_score",
            "requires_finalized_kra",
            "activation_bonus",
            "has_placeholder_values",
            "notes",
            "created_at",
            "activated_at",
            "slabs",
            "minimums",
            "activation_problems",
        ]

    def get_activation_problems(self, obj) -> list[str]:
        from ..services import activation_problems

        return activation_problems(obj) if obj.status == "DRAFT" else []


class PlanInputSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=30)
    name = serializers.CharField(max_length=120)
    effective_from = serializers.DateField()
    effective_to = serializers.DateField(required=False, allow_null=True)
    min_kra_score = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True, min_value=0, max_value=10
    )
    notes = serializers.CharField(required=False, allow_blank=True)
    activation_bonus = serializers.DecimalField(
        max_digits=18, decimal_places=2, min_value=0, required=False, default=0
    )
    requires_finalized_kra = serializers.BooleanField(required=False, default=True)


class PlanConfirmValuesSerializer(serializers.Serializer):
    note = serializers.CharField(max_length=500)


class SlabInputSerializer(serializers.Serializer):
    kpi_bucket = serializers.CharField()
    basis = serializers.ChoiceField(
        choices=[("AMOUNT", "Amount"), ("COMMISSION", "Commission")],
        required=False,
        default="AMOUNT",
    )
    min_amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=0)
    max_amount = serializers.DecimalField(
        max_digits=18, decimal_places=2, required=False, allow_null=True
    )
    rate_pct = serializers.DecimalField(max_digits=7, decimal_places=4, min_value=0, max_value=100)


class PaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = IncentivePayment
        fields = ["id", "amount", "paid_on", "payment_ref", "recorded_at"]


class StatementSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name")
    plan_code = serializers.CharField(source="plan.code")
    plan_version = serializers.IntegerField(source="plan.version")
    payment = serializers.SerializerMethodField()

    class Meta:
        model = IncentiveStatement
        fields = [
            "id",
            "employee",
            "employee_name",
            "year",
            "month",
            "plan",
            "plan_code",
            "plan_version",
            "status",
            "kra_score",
            "eligible",
            "ineligible_reason",
            "total_amount",
            "lines",
            "calculated_at",
            "approved_at",
            "hold_reason",
            "version",
            "payment",
        ]

    def get_payment(self, obj) -> dict | None:
        payment = getattr(obj, "payment", None)
        return PaymentSerializer(payment).data if payment else None


class IncentiveCalculateSerializer(serializers.Serializer):
    employee = serializers.IntegerField()
    year = serializers.IntegerField(min_value=2020, max_value=2100)
    month = serializers.IntegerField(min_value=1, max_value=12)


class IncentiveVersionSerializer(serializers.Serializer):
    version = serializers.IntegerField()


class IncentiveHoldSerializer(IncentiveVersionSerializer):
    reason = serializers.CharField(required=False, allow_blank=True)
    release = serializers.BooleanField(required=False, default=False)


class IncentivePaySerializer(IncentiveVersionSerializer):
    paid_on = serializers.DateField()
    payment_ref = serializers.CharField(allow_blank=True)
