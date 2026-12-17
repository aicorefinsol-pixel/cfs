from rest_framework import serializers

from apps.clients import confidentiality, restricted_text

from ..models import AuditLog


class AuditLogSerializer(serializers.ModelSerializer):
    actor_email = serializers.SerializerMethodField()

    class Meta:
        model = AuditLog
        fields = [
            "id",
            "occurred_at",
            "actor_user",
            "actor_email",
            "action",
            "entity_type",
            "entity_id",
            "old_value",
            "new_value",
            "ip",
            "request_id",
            "context",
        ]
        read_only_fields = fields

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if str(instance.entity_type).startswith("insurance"):
            # A visible Insurance row may list the ids of other clients; drop hidden ones.
            if not hasattr(self, "_hidden_insurance_ids"):
                request = self.context.get("request")
                self._hidden_insurance_ids = confidentiality.hidden_insurance_client_ids(
                    getattr(request, "user", None)
                )
            for field in ("old_value", "new_value", "context"):
                data[field] = confidentiality.without_hidden_clients(
                    data[field], self._hidden_insurance_ids
                )
        if restricted_text.viewer_is_restricted(self.context):
            data = restricted_text.redact_audit_row(instance.entity_type, data)
        return data

    def get_actor_email(self, obj) -> str | None:
        if obj.actor_user_id is None:
            return None
        return obj.context.get("actor_email") or obj.actor_user.email
