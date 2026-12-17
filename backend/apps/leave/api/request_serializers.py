"""Serializers of the Leave Phase 4 request API.

Two views of a request: the EMPLOYEE's (own requests only: no reviewer note, no revocation evidence,
no policy digests, no category flags, no event detail) and the REVIEWER's (the complete record).
"""

from rest_framework import serializers

from apps.clients.restricted_text import HidesTypedText

from .. import requests as rq
from ..models import LeaveEscalation, LeaveRequest, LeaveRequestDay, LeaveRequestEvent
from .serializers import _name

# events whose reason the employee is meant to read; every other event reason is internal
EMPLOYEE_VISIBLE_REASON = (rq.EVENT_REJECTED, rq.EVENT_REVOKED, rq.EVENT_PARTIALLY_REVOKED)
EMPLOYEE_VISIBLE_EVENTS = (
    rq.EVENT_SUBMITTED,
    rq.EVENT_WITHDRAWN,
    rq.EVENT_APPROVED,
    rq.EVENT_REJECTED,
    rq.EVENT_PARTIALLY_REVOKED,
    rq.EVENT_REVOKED,
    rq.EVENT_DAY_TAKEN,
    rq.EVENT_COMPLETED,
)


# --- input ---


class RequestDayInputSerializer(serializers.Serializer):
    date = serializers.DateField()
    slot = serializers.ChoiceField(choices=rq.SLOTS, default=rq.FULL)


class RequestSubmitSerializer(serializers.Serializer):
    leave_type = serializers.CharField(max_length=10)
    days = RequestDayInputSerializer(many=True, allow_empty=False)
    client_key = serializers.CharField(max_length=64)
    reason = serializers.CharField(required=False, allow_blank=True, max_length=2000)
    evidence = serializers.CharField(required=False, allow_blank=True, max_length=300)


class RequestVersionSerializer(serializers.Serializer):
    version = serializers.IntegerField(required=False, min_value=1)


class RequestApproveSerializer(RequestVersionSerializer):
    note = serializers.CharField(required=False, allow_blank=True, max_length=2000)


class RequestRejectSerializer(RequestVersionSerializer):
    reason = serializers.CharField(max_length=2000)
    note = serializers.CharField(required=False, allow_blank=True, max_length=2000)


class RequestRevokeSerializer(RequestVersionSerializer):
    reason = serializers.CharField(max_length=2000)
    evidence = serializers.CharField(max_length=300)
    days = serializers.ListField(child=serializers.IntegerField(min_value=1), required=False)


class EscalationResolveSerializer(serializers.Serializer):
    note = serializers.CharField(max_length=2000)


class ReminderModeSerializer(serializers.Serializer):
    reminder_mode = serializers.ChoiceField(choices=rq.REMINDER_MODES)


# --- days and events ---


class EmployeeDaySerializer(HidesTypedText, serializers.ModelSerializer):
    """A day as its own employee sees it."""

    status = serializers.CharField(read_only=True)
    slot = serializers.CharField(read_only=True)

    class Meta:
        model = LeaveRequestDay
        fields = ["id", "leave_date", "slot", "days", "charge_days", "status", "release_reason"]
        read_only_fields = fields

    typed_text_fields = ("release_reason",)


class ReviewerDaySerializer(HidesTypedText, serializers.ModelSerializer):
    status = serializers.CharField(read_only=True)
    slot = serializers.CharField(read_only=True)
    day_kind = serializers.CharField(read_only=True)
    policy_version_number = serializers.IntegerField(
        source="policy_version.version", read_only=True
    )

    class Meta:
        model = LeaveRequestDay
        fields = [
            "id",
            "leave_date",
            "slot",
            "days",
            "day_kind",
            "charge_days",
            "status",
            "year_start",
            "year_end",
            "policy_version",
            "policy_version_number",
            "policy_digest",
            "reserve_entry",
            "consume_entry",
            "release_entry",
            "taken_at",
            "released_at",
            "release_reason",
            "release_evidence",
        ]
        read_only_fields = fields

    typed_text_fields = (
        "release_reason",
        "release_evidence",
    )


class EmployeeEventSerializer(HidesTypedText, serializers.ModelSerializer):
    reason = serializers.SerializerMethodField()

    class Meta:
        model = LeaveRequestEvent
        fields = ["id", "event_type", "from_status", "to_status", "occurred_at", "reason"]
        read_only_fields = fields

    def get_reason(self, event) -> str:
        return event.reason if event.event_type in EMPLOYEE_VISIBLE_REASON else ""

    typed_text_fields = ("reason",)


class ReviewerEventSerializer(HidesTypedText, serializers.ModelSerializer):
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = LeaveRequestEvent
        fields = [
            "id",
            "event_type",
            "from_status",
            "to_status",
            "actor",
            "actor_name",
            "occurred_at",
            "reason",
            "detail",
        ]
        read_only_fields = fields

    def get_actor_name(self, event) -> str | None:
        return _name(event.actor) if event.actor_id else None

    typed_text_fields = (
        "reason",
        "detail",
    )


# --- requests ---


class _RequestBase(serializers.ModelSerializer):
    status = serializers.CharField(read_only=True)
    notice_class = serializers.CharField(read_only=True)
    leave_type_code = serializers.CharField(source="leave_type.code", read_only=True)
    leave_type_name = serializers.CharField(source="leave_type.name", read_only=True)


class MyRequestSerializer(HidesTypedText, _RequestBase):
    """The employee's own request: the decision reason only for a rejection."""

    days_detail = EmployeeDaySerializer(source="days", many=True, read_only=True)
    events = serializers.SerializerMethodField()

    class Meta:
        model = LeaveRequest
        fields = [
            "id",
            "status",
            "version",
            "leave_type_code",
            "leave_type_name",
            "first_date",
            "last_date",
            "total_days",
            "charged_days",
            "notice_class",
            "reason",
            "evidence",
            "submitted_at",
            "decided_at",
            "decision_reason",
            "withdrawn_at",
            "days_detail",
            "events",
        ]
        read_only_fields = fields

    def get_events(self, row) -> list:
        events = [e for e in row.events.all() if e.event_type in EMPLOYEE_VISIBLE_EVENTS]
        return EmployeeEventSerializer(events, many=True).data

    typed_text_fields = (
        "reason",
        "evidence",
        "decision_reason",
    )


class MyRequestListSerializer(_RequestBase):
    class Meta:
        model = LeaveRequest
        fields = [
            "id",
            "status",
            "version",
            "leave_type_code",
            "leave_type_name",
            "first_date",
            "last_date",
            "total_days",
            "notice_class",
            "submitted_at",
        ]
        read_only_fields = fields


class LeaveReviewListSerializer(_RequestBase):
    applicant_category = serializers.CharField(read_only=True)
    employee_name = serializers.CharField(source="employee.full_name", read_only=True)
    employee_code = serializers.CharField(source="employee.employee_code", read_only=True)
    beyond_leaving_date = serializers.SerializerMethodField()
    can_decide = serializers.SerializerMethodField()

    class Meta:
        model = LeaveRequest
        fields = [
            "id",
            "status",
            "version",
            "employee",
            "employee_name",
            "employee_code",
            "leave_type_code",
            "leave_type_name",
            "first_date",
            "last_date",
            "total_days",
            "charged_days",
            "notice_class",
            "applicant_category",
            "category_flags",
            "submitted_at",
            "beyond_leaving_date",
            "can_decide",
        ]
        read_only_fields = fields

    def get_beyond_leaving_date(self, row) -> bool:
        leaving = row.employee.date_of_leaving
        return leaving is not None and row.last_date > leaving

    def get_can_decide(self, row) -> bool:
        return row.pk in self.context.get("decidable", set())


class LeaveReviewSerializer(HidesTypedText, LeaveReviewListSerializer):
    reason = serializers.CharField(read_only=True)
    evidence = serializers.CharField(read_only=True)
    reviewer_note = serializers.CharField(read_only=True)
    decision_reason = serializers.CharField(read_only=True)
    decided_by_name = serializers.SerializerMethodField()
    notice_settings = serializers.JSONField(read_only=True)
    notice_policy_digest = serializers.CharField(read_only=True)
    days_detail = ReviewerDaySerializer(source="days", many=True, read_only=True)
    events = ReviewerEventSerializer(many=True, read_only=True)
    open_escalation = serializers.SerializerMethodField()

    class Meta(LeaveReviewListSerializer.Meta):
        fields = [
            *LeaveReviewListSerializer.Meta.fields,
            "reason",
            "evidence",
            "reviewer_note",
            "decision_reason",
            "decided_by",
            "decided_by_name",
            "decided_at",
            "notice_settings",
            "notice_policy_digest",
            "days_detail",
            "events",
            "open_escalation",
        ]
        read_only_fields = fields

    def get_decided_by_name(self, row) -> str | None:
        return _name(row.decided_by) if row.decided_by_id else None

    def get_open_escalation(self, row) -> int | None:
        found = [e.pk for e in row.escalations.all() if e.status == "OPEN"]
        return found[0] if found else None

    typed_text_fields = (
        "reason",
        "evidence",
        "reviewer_note",
        "decision_reason",
    )


class EscalationSerializer(HidesTypedText, serializers.ModelSerializer):
    """Only what is needed to act: who, what, when. No reason, evidence or note of the request."""

    status = serializers.CharField(read_only=True)
    request_id = serializers.IntegerField(read_only=True)
    employee_name = serializers.CharField(source="request.employee.full_name", read_only=True)
    applicant_category = serializers.CharField(source="request.applicant_category", read_only=True)
    leave_type_code = serializers.CharField(source="request.leave_type.code", read_only=True)
    first_date = serializers.DateField(source="request.first_date", read_only=True)
    last_date = serializers.DateField(source="request.last_date", read_only=True)
    request_status = serializers.CharField(source="request.status", read_only=True)
    resolved_by_name = serializers.SerializerMethodField()

    class Meta:
        model = LeaveEscalation
        fields = [
            "id",
            "request_id",
            "status",
            "reason_code",
            "opened_at",
            "resolved_at",
            "resolution",
            "resolution_note",
            "resolved_by_name",
            "employee_name",
            "applicant_category",
            "leave_type_code",
            "first_date",
            "last_date",
            "request_status",
        ]
        read_only_fields = fields

    def get_resolved_by_name(self, row) -> str | None:
        return _name(row.resolved_by) if row.resolved_by_id else None

    typed_text_fields = ("resolution_note",)


class RequestAccessSerializer(serializers.Serializer):
    enabled = serializers.BooleanField()
    can_submit = serializers.BooleanField()
    can_review = serializers.BooleanField()
    can_view_all = serializers.BooleanField()
    can_revoke = serializers.BooleanField()
    can_view_escalations = serializers.BooleanField()
    can_resolve_escalations = serializers.BooleanField()
    can_configure_reminders = serializers.BooleanField()
    reminder_mode = serializers.CharField(allow_null=True)
