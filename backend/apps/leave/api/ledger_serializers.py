"""Serializers of the Leave Phase 3 ledger API (read-only)."""

from rest_framework import serializers

from apps.clients.restricted_text import HidesTypedText

from ..models import LeaveLedgerEntry
from .serializers import _name

ENTRY_LABEL = {
    "CREDIT": "Credit",
    "CREDIT_REVERSAL": "Credit reversed",
    "RESERVE": "Reserved",
    "RELEASE": "Reservation released",
    "CONSUME": "Leave taken",
    "CONSUME_REVERSAL": "Leave taken corrected",
}


class LedgerEntrySerializer(HidesTypedText, serializers.ModelSerializer):
    """The complete entry as HR and Admin see it, with who made it, who verified it, where it came
    from and its digest (the audit detail)."""

    employee_name = serializers.CharField(source="employee.full_name", read_only=True)
    employee_code = serializers.CharField(source="employee.employee_code", read_only=True)
    leave_type_code = serializers.CharField(source="leave_type.code", read_only=True)
    label = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    verified_by_name = serializers.SerializerMethodField()
    policy_version_number = serializers.SerializerMethodField()

    class Meta:
        model = LeaveLedgerEntry
        fields = [
            "id",
            "employee",
            "employee_name",
            "employee_code",
            "leave_type",
            "leave_type_code",
            "year_start",
            "year_end",
            "entry_type",
            "label",
            "days",
            "effective_date",
            "entitlement",
            "reference_entry",
            "source_type",
            "source_id",
            "idempotency_key",
            "policy_version",
            "policy_version_number",
            "policy_digest",
            "reason",
            "evidence",
            "created_by",
            "created_by_name",
            "verified_by",
            "verified_by_name",
            "created_at",
            "entry_digest",
        ]
        read_only_fields = fields

    def get_label(self, obj) -> str:
        return ENTRY_LABEL[obj.entry_type]

    def get_created_by_name(self, obj) -> str | None:
        return _name(obj.created_by)

    def get_verified_by_name(self, obj) -> str | None:
        return _name(obj.verified_by)

    def get_policy_version_number(self, obj) -> int | None:
        return obj.policy_version.version if obj.policy_version_id else None

    typed_text_fields = (
        "reason",
        "evidence",
    )


class MyLedgerEntrySerializer(serializers.Serializer):
    """What the employee sees of their OWN entries: no reason, evidence, reviewer or administrator
    names, digests or internal references - only what the entry is, how many days and when."""

    id = serializers.IntegerField()
    leave_type = serializers.CharField(source="leave_type.code")
    leave_type_name = serializers.CharField(source="leave_type.name")
    year_start = serializers.DateField()
    year_end = serializers.DateField()
    entry_type = serializers.CharField()
    label = serializers.SerializerMethodField()
    days = serializers.CharField()
    effective_date = serializers.DateField()
    created_at = serializers.DateTimeField()

    def get_label(self, obj) -> str:
        return ENTRY_LABEL[obj.entry_type]


class BalanceSerializer(serializers.Serializer):
    employee = serializers.IntegerField()
    employee_name = serializers.CharField()
    employee_code = serializers.CharField(allow_null=True)
    leave_type = serializers.CharField()
    leave_type_name = serializers.CharField()
    year_start = serializers.DateField()
    year_end = serializers.DateField()
    credited = serializers.CharField()
    reserved = serializers.CharField()
    consumed = serializers.CharField()
    expired = serializers.CharField()
    available = serializers.CharField()
