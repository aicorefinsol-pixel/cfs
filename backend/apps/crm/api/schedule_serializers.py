"""P3/P4 (27 Oct 2026): My Schedule - appointments and scheduled IAP sessions."""

from rest_framework import serializers

from apps.clients.restricted_text import HidesTypedText

from ..models import (
    AppointmentStatus,
    IapScheduledSession,
    IapScheduleStatus,
    MeetingMode,
    RmAppointment,
)


class ScheduleClientRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class ScheduleLeadRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class ScheduleIapRefSerializer(HidesTypedText, serializers.Serializer):
    id = serializers.IntegerField()
    company = serializers.CharField()
    filed_session = serializers.IntegerField(allow_null=True)

    typed_text_fields = ("company",)


class AppointmentSerializer(serializers.ModelSerializer):
    status = serializers.ChoiceField(choices=AppointmentStatus.choices)
    client = serializers.SerializerMethodField()
    lead = serializers.SerializerMethodField()

    class Meta:
        model = RmAppointment
        fields = [
            "id",
            "client",
            "lead",
            "starts_at",
            "ends_at",
            "purpose",
            "mode",
            "location",
            "notes",
            "status",
            "cancel_reason",
            "rescheduled_from",
            "created_at",
            "version",
        ]

    def get_client(self, obj) -> dict | None:
        if not obj.client_id or obj.client.assigned_rm_id != obj.rm_id:  # reassigned: hidden
            return None
        return {"id": obj.client_id, "code": obj.client.client_code, "name": obj.client.name}

    def get_lead(self, obj) -> dict | None:
        if not obj.lead_id or obj.lead.assigned_rm_id != obj.rm_id:
            return None
        return {"id": obj.lead_id, "name": obj.lead.name}


class AppointmentInputSerializer(serializers.Serializer):
    client = serializers.IntegerField(required=False, allow_null=True)
    lead = serializers.IntegerField(required=False, allow_null=True)
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    purpose = serializers.CharField(allow_blank=True)
    mode = serializers.ChoiceField(choices=MeetingMode.choices)
    location = serializers.CharField(required=False, allow_blank=True)
    notes = serializers.CharField(required=False, allow_blank=True)


class RescheduleInputSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()


class CancelInputSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(allow_blank=True)


class VersionInputSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)


class ScheduleEventSerializer(HidesTypedText, serializers.Serializer):
    kind = serializers.ChoiceField(choices=["APPOINTMENT", "IAP"])
    id = serializers.IntegerField()
    title = serializers.CharField()
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    status = serializers.CharField()
    mode = serializers.CharField()
    location = serializers.CharField(allow_blank=True)
    client = ScheduleClientRefSerializer(allow_null=True)
    lead = ScheduleLeadRefSerializer(allow_null=True)
    iap = ScheduleIapRefSerializer(allow_null=True)
    version = serializers.IntegerField()

    typed_text_fields = (
        "title",
        "location",
    )

    def keeps_text(self, instance, field):
        kind = instance["kind"] if isinstance(instance, dict) else instance.kind
        return kind != "IAP"  # an appointment belongs to a client or lead and follows its rules


class IapHandoverSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    submitted_at = serializers.DateTimeField()
    original_filename = serializers.CharField()
    size_bytes = serializers.IntegerField()
    session = serializers.IntegerField(source="session_id")
    r12_counts = serializers.BooleanField()
    r12_reason = serializers.CharField()
    r12_snapshot = serializers.JSONField()
    download_url = serializers.SerializerMethodField()

    def get_download_url(self, obj) -> str:
        return f"/api/v1/crm/iap-handovers/{obj.pk}/file/"


class IapScheduledSessionSerializer(HidesTypedText, serializers.ModelSerializer):
    status = serializers.ChoiceField(choices=IapScheduleStatus.choices)
    iap = serializers.IntegerField(source="engagement_id")
    company = serializers.CharField(source="engagement.company")
    dm_task = serializers.SerializerMethodField()
    handover = serializers.SerializerMethodField()

    def get_dm_task(self, obj) -> dict | None:
        task = obj.dm_task
        if task is None:
            return None
        return {"id": task.pk, "reference": task.reference, "status": task.status}

    def get_handover(self, obj) -> dict | None:
        row = getattr(obj, "handover", None)
        return IapHandoverSerializer(row).data if row is not None else None

    class Meta:
        model = IapScheduledSession
        fields = [
            "id",
            "iap",
            "company",
            "starts_at",
            "ends_at",
            "topic",
            "venue",
            "mode",
            "expected_attendees",
            "notes",
            "status",
            "cancel_reason",
            "filed_session",
            "dm_task",
            "handover",
            "created_at",
            "version",
        ]

    typed_text_fields = (
        "company",
        "topic",
        "venue",
        "notes",
        "cancel_reason",
    )


class IapScheduleInputSerializer(serializers.Serializer):
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    topic = serializers.CharField(required=False, allow_blank=True)
    venue = serializers.CharField(required=False, allow_blank=True)
    mode = serializers.ChoiceField(
        choices=MeetingMode.choices, required=False, default=MeetingMode.IN_PERSON
    )
    expected_attendees = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    notes = serializers.CharField(required=False, allow_blank=True)


class IapFileInputSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    held_on = serializers.DateField()
    attendee_count = serializers.IntegerField(min_value=0)
    attendance_evidence_ref = serializers.CharField(allow_blank=True)
    lead_list_evidence_ref = serializers.CharField(allow_blank=True)
    notes = serializers.CharField(required=False, allow_blank=True)
    # P6: the RM confirms this was a different session from those already filed that day.
    confirm_distinct = serializers.BooleanField(required=False, default=False)


class IapLinkInputSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    session = serializers.IntegerField()


class IapHandoverInputSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    held_on = serializers.DateField()
    attendee_count = serializers.IntegerField(min_value=0)
    file = serializers.FileField()
    notes = serializers.CharField(required=False, allow_blank=True)
    confirm_distinct = serializers.BooleanField(required=False, default=False)
