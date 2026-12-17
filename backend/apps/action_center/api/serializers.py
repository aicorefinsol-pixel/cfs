from rest_framework import serializers

# Names are prefixed "ActionCenter" so the OpenAPI components never collide with existing ones
# (tasks.api.serializers already has a WorkCountsSerializer).


class FirstCallRowSerializer(serializers.Serializer):
    lead = serializers.IntegerField()
    name = serializers.CharField()
    assigned_at = serializers.DateTimeField()
    due_at = serializers.DateTimeField()
    state = serializers.ChoiceField(choices=["DUE", "OVERDUE"])


class FirstCallCountsSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    due = serializers.IntegerField()
    overdue = serializers.IntegerField()


class AwaitingFirstCallSerializer(serializers.Serializer):
    limit_seconds = serializers.IntegerField()
    counts = FirstCallCountsSerializer()
    results = FirstCallRowSerializer(many=True)


class ActionCenterWorkCountsSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    completed = serializers.IntegerField()
    pending = serializers.IntegerField()
    overdue = serializers.IntegerField()
    completed_late = serializers.IntegerField()


class MyWorkSerializer(serializers.Serializer):
    date = serializers.DateField()
    responsibilities = ActionCenterWorkCountsSerializer()
    tasks = ActionCenterWorkCountsSerializer()


class PortfolioUpdateCardClientSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class PortfolioUpdateCardRowSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    kind = serializers.CharField()
    status = serializers.CharField()
    client = PortfolioUpdateCardClientSerializer()
    pending_items = serializers.IntegerField()
    outstanding_amount = serializers.DecimalField(max_digits=18, decimal_places=2)
    oldest_outstanding_since = serializers.DateField(allow_null=True)
    next_followup_on = serializers.DateField(allow_null=True)
    business_days_elapsed = serializers.IntegerField()
    stage_due = serializers.CharField(allow_null=True)
    last_stage = serializers.CharField(allow_blank=True)
    overdue = serializers.BooleanField()
    no_recipient = serializers.BooleanField()


class PortfolioUpdateCardCountsSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    overdue = serializers.IntegerField()
    unable = serializers.IntegerField()
    no_recipient = serializers.IntegerField()


class PortfolioUpdatesCardSerializer(serializers.Serializer):
    counts = PortfolioUpdateCardCountsSerializer()
    results = PortfolioUpdateCardRowSerializer(many=True)
