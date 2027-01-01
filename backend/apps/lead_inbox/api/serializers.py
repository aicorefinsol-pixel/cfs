from rest_framework import serializers


class UnreadSummarySerializer(serializers.Serializer):
    total = serializers.IntegerField()
    dm = serializers.IntegerField()
    business = serializers.IntegerField()
    dm_ids = serializers.ListField(child=serializers.IntegerField())
    business_ids = serializers.ListField(child=serializers.IntegerField())
