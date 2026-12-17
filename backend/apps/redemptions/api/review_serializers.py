"""Portfolio-review declaration serializers (Package 8). Names are prefixed "ReviewRedemption"."""

from rest_framework import serializers


class ReviewRedemptionItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    kind = serializers.CharField()
    status = serializers.CharField()
    product_category = serializers.CharField()
    execution_date = serializers.DateField()
    amount = serializers.DecimalField(max_digits=18, decimal_places=2)
    reference = serializers.CharField()
    declared = serializers.BooleanField()
    evidence_reference = serializers.CharField(allow_blank=True)


class ReviewRedemptionStateSerializer(serializers.Serializer):
    review_status = serializers.CharField()
    stage = serializers.CharField(allow_blank=True)
    can_declare = serializers.BooleanField()
    items = ReviewRedemptionItemSerializer(many=True)


class ReviewRedemptionDeclarationSerializer(serializers.Serializer):
    item = serializers.IntegerField()
    evidence_reference = serializers.CharField(allow_blank=True)


class ReviewRedemptionDeclareSerializer(serializers.Serializer):
    declarations = ReviewRedemptionDeclarationSerializer(many=True)


class ReviewRedemptionWithdrawSerializer(serializers.Serializer):
    item = serializers.IntegerField()
