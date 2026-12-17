"""Serializers of the Insurance Manager role-grant requests (see apps/accounts/role_grants.py)."""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .. import role_grants
from ..models import RoleGrantRequest

EVENTS = ("REQUESTED", "APPROVED", "REJECTED", "EXECUTED")


class RoleGrantPersonSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()


class RoleGrantTargetSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()
    email = serializers.EmailField()
    department = serializers.CharField()


class RoleGrantHistoryEventSerializer(serializers.Serializer):
    event = serializers.ChoiceField(choices=EVENTS)
    actor = RoleGrantPersonSerializer()
    at = serializers.DateTimeField()
    note = serializers.CharField(allow_blank=True)


def _person(user) -> dict | None:
    if user is None:
        return None
    return {"id": user.pk, "full_name": user.get_full_name()}


class RoleGrantRequestSerializer(serializers.ModelSerializer):
    """The detail shape the screen codes against. can_* are computed for the viewing user."""

    target = serializers.SerializerMethodField()
    requested_by = serializers.SerializerMethodField()
    decided_by = serializers.SerializerMethodField()
    executed_by = serializers.SerializerMethodField()
    history = serializers.SerializerMethodField()
    can_approve = serializers.SerializerMethodField()
    can_reject = serializers.SerializerMethodField()
    can_execute = serializers.SerializerMethodField()

    class Meta:
        model = RoleGrantRequest
        fields = [
            "id",
            "status",
            "requested_role",
            "reason",
            "target",
            "requested_by",
            "created_at",
            "decided_by",
            "decided_at",
            "decision_note",
            "executed_by",
            "executed_at",
            "version",
            "history",
            "can_approve",
            "can_reject",
            "can_execute",
        ]
        read_only_fields = fields

    @extend_schema_field(RoleGrantTargetSerializer())
    def get_target(self, obj) -> dict:
        employee = obj.target_employee
        return {
            "id": obj.target_user_id,
            "full_name": employee.full_name,
            "email": obj.target_user.email,
            "department": employee.department.name,
        }

    @extend_schema_field(RoleGrantPersonSerializer())
    def get_requested_by(self, obj) -> dict:
        return _person(obj.requested_by)

    @extend_schema_field(RoleGrantPersonSerializer(allow_null=True))
    def get_decided_by(self, obj) -> dict | None:
        return _person(obj.decided_by)

    @extend_schema_field(RoleGrantPersonSerializer(allow_null=True))
    def get_executed_by(self, obj) -> dict | None:
        return _person(obj.executed_by)

    @extend_schema_field(RoleGrantHistoryEventSerializer(many=True))
    def get_history(self, obj) -> list[dict]:
        return [{**event, "actor": _person(event["actor"])} for event in role_grants.history(obj)]

    def _caps(self, obj) -> dict:
        return role_grants.capabilities(obj, self.context["request"].user)

    def get_can_approve(self, obj) -> bool:
        return self._caps(obj)["can_approve"]

    def get_can_reject(self, obj) -> bool:
        return self._caps(obj)["can_reject"]

    def get_can_execute(self, obj) -> bool:
        return self._caps(obj)["can_execute"]


class RoleGrantRequestCreateSerializer(serializers.Serializer):
    user = serializers.IntegerField(help_text="Id of the target user.")
    reason = serializers.CharField(allow_blank=False, trim_whitespace=True, max_length=2000)


class RoleGrantApproveSerializer(serializers.Serializer):
    note = serializers.CharField(
        required=False, allow_blank=True, default="", trim_whitespace=True, max_length=2000
    )


class RoleGrantRejectSerializer(serializers.Serializer):
    reason = serializers.CharField(allow_blank=False, trim_whitespace=True, max_length=2000)


class RoleGrantExecuteSerializer(serializers.Serializer):
    """An empty body."""
