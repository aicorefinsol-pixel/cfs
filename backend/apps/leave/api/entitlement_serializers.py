"""Serializers of the Leave Phase 2 entitlement API."""

from rest_framework import serializers

from apps.clients.restricted_text import HidesTypedText

from .. import entitlements as ent
from .. import policy
from ..models import LeaveEntitlement
from .serializers import _name


class EntitlementSerializer(HidesTypedText, serializers.ModelSerializer):
    """One entitlement record. `effective_days` is what it is worth in paid days RIGHT NOW: zero
    unless it is the current VERIFIED, non-revoked record; `lifecycle` is derived (a verified record
    is never rewritten, it is SUPERSEDED when a verified successor exists)."""

    employee_name = serializers.CharField(source="employee.full_name", read_only=True)
    employee_code = serializers.CharField(source="employee.employee_code", read_only=True)
    leave_type_code = serializers.CharField(source="leave_type.code", read_only=True)
    leave_type_name = serializers.CharField(source="leave_type.name", read_only=True)
    policy_version_number = serializers.IntegerField(
        source="policy_version.version", read_only=True
    )
    lifecycle = serializers.SerializerMethodField()
    is_current = serializers.SerializerMethodField()
    effective_days = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    decided_by_name = serializers.SerializerMethodField()
    editor_names = serializers.SerializerMethodField()
    you_prepared_or_edited = serializers.SerializerMethodField()
    you_are_the_employee = serializers.SerializerMethodField()
    warnings = serializers.SerializerMethodField()

    class Meta:
        model = LeaveEntitlement
        fields = [
            "id",
            "employee",
            "employee_name",
            "employee_code",
            "leave_type",
            "leave_type_code",
            "leave_type_name",
            "year_start",
            "year_end",
            "effective_from",
            "joining_date",
            "kind",
            "supersedes",
            "method",
            "days",
            "reason",
            "evidence",
            "policy_version",
            "policy_version_number",
            "policy_digest",
            "facts_digest",
            "status",
            "lifecycle",
            "is_current",
            "effective_days",
            "created_by",
            "created_by_name",
            "editor_names",
            "created_at",
            "updated_at",
            "decided_by",
            "decided_by_name",
            "decided_at",
            "decision_note",
            "you_prepared_or_edited",
            "you_are_the_employee",
            "warnings",
        ]
        read_only_fields = fields

    def _superseded(self, obj) -> bool:
        ids = self.context.get("superseded_ids")
        if ids is not None:
            return obj.id in ids
        return obj.successors.filter(status="VERIFIED").exists()

    def get_lifecycle(self, obj) -> str:
        return ent.lifecycle(obj.status, obj.kind, self._superseded(obj))

    def get_is_current(self, obj) -> bool:
        return obj.status == "VERIFIED" and not self._superseded(obj)

    def get_effective_days(self, obj) -> str:
        paid = obj.status == "VERIFIED" and not self._superseded(obj) and obj.kind != ent.REVOCATION
        return str(obj.days if paid else "0.00")

    def get_created_by_name(self, obj) -> str | None:
        return _name(obj.created_by)

    def get_decided_by_name(self, obj) -> str | None:
        return _name(obj.decided_by)

    def get_editor_names(self, obj) -> list[str]:
        names = self.context.get("user_names") or {}
        return [names.get(int(i), f"User {i}") for i in obj.editor_ids]

    def _user_id(self):
        user = getattr(self.context.get("request"), "user", None)
        return user.pk if user is not None and user.is_authenticated else None

    def get_you_prepared_or_edited(self, obj) -> bool:
        return policy.is_maker(self._user_id(), obj.created_by_id, obj.editor_ids)

    def get_you_are_the_employee(self, obj) -> bool:
        return self._user_id() is not None and obj.employee.user_id == self._user_id()

    def get_warnings(self, obj) -> list[str]:
        return list((self.context.get("warnings") or {}).get(obj.id, []))

    typed_text_fields = (
        "reason",
        "evidence",
        "decision_note",
    )


class EntitlementCreateSerializer(serializers.Serializer):
    employee = serializers.IntegerField()
    leave_type = serializers.CharField()
    year_start = serializers.DateField()
    days = serializers.DecimalField(
        max_digits=8,
        decimal_places=2,
        required=False,
        allow_null=True,
        help_text="Manual entitlements only; annual and monthly values come from the policy.",
    )
    reason = serializers.CharField(required=False, allow_blank=True)
    evidence = serializers.CharField(required=False, allow_blank=True)


class EntitlementUpdateSerializer(serializers.Serializer):
    days = serializers.DecimalField(max_digits=8, decimal_places=2, required=False, allow_null=True)
    reason = serializers.CharField(required=False, allow_blank=True)
    evidence = serializers.CharField(required=False, allow_blank=True)
    effective_from = serializers.DateField(required=False, allow_null=True)


class EntitlementVerifySerializer(serializers.Serializer):
    digest = serializers.CharField(help_text="facts_digest of the version that was reviewed")
    note = serializers.CharField(required=False, allow_blank=True)


class EntitlementRejectSerializer(serializers.Serializer):
    reason = serializers.CharField()
    digest = serializers.CharField(required=False, allow_blank=True)


class EntitlementCorrectSerializer(serializers.Serializer):
    days = serializers.DecimalField(max_digits=8, decimal_places=2, required=False, allow_null=True)
    reason = serializers.CharField()
    evidence = serializers.CharField()
    effective_from = serializers.DateField(required=False, allow_null=True)


class EntitlementRevokeSerializer(serializers.Serializer):
    reason = serializers.CharField()
    evidence = serializers.CharField()


class EntitlementPreviewSerializer(serializers.Serializer):
    employee = serializers.IntegerField()
    employee_name = serializers.CharField()
    leave_type = serializers.CharField()
    year_start = serializers.DateField()
    year_end = serializers.DateField()
    joining_date = serializers.DateField()
    earliest_effective_from = serializers.DateField()
    effective_from = serializers.DateField()
    method = serializers.CharField()
    derived_days = serializers.CharField(allow_null=True)
    days_entered_by_hr = serializers.BooleanField()
    reason_and_evidence_required = serializers.BooleanField()
    policy_version = serializers.IntegerField()
    policy_digest = serializers.CharField()
    warnings = serializers.ListField(child=serializers.CharField())
    current_entitlement = serializers.IntegerField(allow_null=True)
    draft_entitlement = serializers.IntegerField(allow_null=True)


class EntitlementEmployeeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()
    employee_code = serializers.CharField(allow_null=True)
    department = serializers.CharField()
    date_of_joining = serializers.DateField(allow_null=True)
    blocked_reason = serializers.CharField(allow_blank=True)
    is_you = serializers.BooleanField()


class MyEntitlementItemSerializer(serializers.Serializer):
    credited = serializers.CharField()
    reserved = serializers.CharField()
    consumed = serializers.CharField()
    available = serializers.CharField()
    leave_type = serializers.CharField()
    leave_type_name = serializers.CharField()
    verified = serializers.BooleanField()
    method = serializers.CharField(allow_blank=True)
    days = serializers.CharField()
    effective_from = serializers.DateField(allow_null=True)
    policy_version = serializers.IntegerField(allow_null=True)
    months_counted = serializers.IntegerField(allow_null=True)
    accrued_to_date = serializers.CharField(allow_null=True)


class MyEntitlementLeaveYearSerializer(serializers.Serializer):
    state = serializers.CharField()
    message = serializers.CharField(allow_blank=True)
    start = serializers.DateField(allow_null=True)
    end = serializers.DateField(allow_null=True)


class MyEntitlementEmployeeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()


class MyEntitlementSerializer(serializers.Serializer):
    employee = MyEntitlementEmployeeSerializer(allow_null=True)
    as_of = serializers.DateField()
    leave_year = MyEntitlementLeaveYearSerializer(allow_null=True)
    entitlements = MyEntitlementItemSerializer(many=True)
