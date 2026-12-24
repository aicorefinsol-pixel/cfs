from rest_framework import serializers

from .. import selectors
from ..models import LeadSource, LeadStage
from .call_serializers import serialize_call, serialize_closure_for_marketing


def _rm_name(lead):
    return lead.assigned_rm.full_name if lead.assigned_rm_id else None


class LeadInsuranceTypeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    label = serializers.CharField()
    requires_details = serializers.BooleanField()


class LeadListSerializer(serializers.Serializer):
    """Marketing/Admin row. `source` is present ONLY for holders of leads.view_lead_source."""

    id = serializers.IntegerField()
    ref = serializers.CharField()
    name = serializers.CharField()
    organization_name = serializers.CharField()
    phone = serializers.CharField(source="phone_raw")
    email = serializers.CharField()
    city = serializers.CharField()
    product_interest = serializers.CharField()
    insurance_type = LeadInsuranceTypeSerializer(read_only=True, allow_null=True)
    insurance_type_details = serializers.CharField()
    stage = serializers.ChoiceField(choices=LeadStage.choices)
    assigned_rm = serializers.IntegerField(source="assigned_rm_id", allow_null=True)
    assigned_rm_name = serializers.SerializerMethodField()
    rm_inactive_reason = serializers.SerializerMethodField()
    version = serializers.IntegerField()
    created_at = serializers.DateTimeField()
    closure_pending = serializers.SerializerMethodField()
    source = serializers.SerializerMethodField()

    def get_closure_pending(self, obj) -> bool:
        return bool(getattr(obj, "closure_pending", False))

    def get_assigned_rm_name(self, obj) -> str | None:
        return _rm_name(obj)

    def get_rm_inactive_reason(self, obj) -> str | None:
        return selectors.rm_inactive_reason(obj)

    def get_source(self, obj) -> dict | None:
        user = self.context["request"].user
        if not selectors.can_see_source(user):
            return None
        src = obj.original_source
        return {
            "code": src.source_code,
            "label": LeadSource(src.source_code).label,
            "detail": src.source_detail,
            "campaign": src.campaign,
        }

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not selectors.can_see_source(self.context["request"].user):
            data.pop("source", None)  # the key itself must not exist for other roles
        return data


class LeadDetailSerializer(LeadListSerializer):
    marketing_remarks = serializers.CharField()
    assigned_at = serializers.DateTimeField(allow_null=True)
    received_at = serializers.DateTimeField(allow_null=True)
    do_not_contact = serializers.BooleanField()
    events = serializers.SerializerMethodField()
    assignments = serializers.SerializerMethodField()
    call_history = serializers.SerializerMethodField()
    next_followup_at = serializers.SerializerMethodField()
    closure_requests = serializers.SerializerMethodField()

    def get_closure_requests(self, obj) -> list:
        return [serialize_closure_for_marketing(r) for r in selectors.closure_history(obj)]

    def get_events(self, obj) -> list:
        return [
            {
                "id": e.id,
                "action": e.action,
                "actor": e.actor.get_full_name() or e.actor.email,
                "reason": e.reason,
                "changes": e.changes,
                "created_at": e.created_at,
            }
            for e in obj.events.select_related("actor").all()
        ]

    def get_assignments(self, obj) -> list:
        return [
            {
                "id": a.id,
                "rm": a.rm_id,
                "rm_name": a.rm.full_name,
                "assigned_at": a.assigned_at,
                "ended_at": a.ended_at,
                "reason": a.reason,
            }
            for a in obj.assignments.select_related("rm").all()
        ]

    def get_call_history(self, obj) -> list:
        return [serialize_call(c) for c in selectors.lead_calls(obj)]

    def get_next_followup_at(self, obj) -> str | None:
        return selectors.lead_next_followup(obj)


class LeadCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=150)
    organization_name = serializers.CharField(max_length=150)  # mandatory, never blank (Dec 2026)
    phone = serializers.CharField(max_length=32)
    email = serializers.CharField(max_length=254, required=False, allow_blank=True)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True)
    product_interest = serializers.CharField(max_length=100, required=False, allow_blank=True)
    insurance_type = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    insurance_type_details = serializers.CharField(max_length=200, required=False, allow_blank=True)
    marketing_remarks = serializers.CharField(required=False, allow_blank=True)
    source = serializers.CharField(max_length=16)  # validated against LeadSource in the service
    source_detail = serializers.CharField(max_length=200, required=False, allow_blank=True)
    campaign = serializers.CharField(max_length=120, required=False, allow_blank=True)
    received_at = serializers.DateTimeField(required=False, allow_null=True)
    override_reason = serializers.CharField(required=False, allow_blank=True)


class LeadUpdateSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    reason = serializers.CharField()
    override_reason = serializers.CharField(required=False, allow_blank=True)
    name = serializers.CharField(max_length=150, required=False)
    organization_name = serializers.CharField(max_length=150, required=False)
    phone = serializers.CharField(max_length=32, required=False)
    email = serializers.CharField(max_length=254, required=False, allow_blank=True)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True)
    product_interest = serializers.CharField(max_length=100, required=False, allow_blank=True)
    insurance_type = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    insurance_type_details = serializers.CharField(max_length=200, required=False, allow_blank=True)
    marketing_remarks = serializers.CharField(required=False, allow_blank=True)


class LeadAssignSerializer(serializers.Serializer):
    rm = serializers.IntegerField()
    version = serializers.IntegerField()
    reason = serializers.CharField(required=False, allow_blank=True)


class AssignableRmSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()


class LeadImportUploadSerializer(serializers.Serializer):
    file = serializers.FileField()


class LeadImportRowSerializer(serializers.Serializer):
    row = serializers.IntegerField()
    status = serializers.CharField()
    errors = serializers.ListField(child=serializers.CharField())
    duplicate_of = serializers.CharField(allow_null=True)
    name = serializers.CharField(allow_blank=True)


class LeadImportResultSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    counts = serializers.DictField(child=serializers.IntegerField())
    rows = LeadImportRowSerializer(many=True)
    created = serializers.ListField(child=serializers.DictField(), required=False)
