from rest_framework import serializers

from .. import selectors
from .call_serializers import serialize_call, serialize_closure_for_rm


class RmLeadInsuranceTypeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    label = serializers.CharField()
    requires_details = serializers.BooleanField()


class RmLeadSerializer(serializers.Serializer):
    """What a Relationship Manager may see. No source, no marketing remarks, no marketing history,
    no version/audit data. Call history preserves notes/times but hides other RMs' names."""

    id = serializers.IntegerField()
    ref = serializers.CharField()
    name = serializers.CharField()
    phone = serializers.CharField(source="phone_raw")
    email = serializers.CharField()
    city = serializers.CharField()
    product_interest = serializers.CharField()
    insurance_type = RmLeadInsuranceTypeSerializer(read_only=True, allow_null=True)
    insurance_type_details = serializers.CharField()
    stage = serializers.CharField()
    assigned_at = serializers.DateTimeField(allow_null=True)
    call_history = serializers.SerializerMethodField()
    next_followup_at = serializers.SerializerMethodField()
    closure_pending = serializers.SerializerMethodField()
    last_closure_rejection = serializers.SerializerMethodField()

    def get_call_history(self, obj) -> list:
        me = self._viewer_id()
        return [
            serialize_call(c, actor_label="You" if c.logged_by_id == me else "Previous RM")
            for c in selectors.lead_calls(obj)
        ]

    def _viewer_id(self):
        return getattr(getattr(self.context.get("request"), "user", None), "id", None)

    def get_closure_pending(self, obj) -> dict | None:
        req = selectors.pending_closure(obj)
        return serialize_closure_for_rm(req, self.context["request"].user) if req else None

    def get_last_closure_rejection(self, obj) -> dict | None:
        req = selectors.last_rejected_closure(obj)
        return serialize_closure_for_rm(req, self.context["request"].user) if req else None

    def get_next_followup_at(self, obj) -> str | None:
        return selectors.lead_next_followup(obj)
