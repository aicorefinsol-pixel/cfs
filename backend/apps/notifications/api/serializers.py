from rest_framework import serializers

from apps.clients.restricted_text import HidesTypedText, is_setup_text

from ..models import Notification


class NotificationSerializer(HidesTypedText, serializers.ModelSerializer):
    task_reference = serializers.SerializerMethodField()
    leave_request_own = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = [
            "id",
            "kind",
            "title",
            "body",
            "task",
            "task_reference",
            "leave_request",
            "leave_request_own",
            "created_at",
            "read_at",
            "email_status",
        ]
        read_only_fields = fields

    def get_task_reference(self, row) -> str | None:
        return f"T-{row.task_id:06d}" if row.task_id else None

    def get_leave_request_own(self, row) -> bool:
        """True when the notification is about the recipient's OWN leave request (the applicant's
        submission confirmation or decision), so the app opens My leave, never the review queue.
        Read-only and derived; it grants nothing and every page still checks its own access."""
        request = row.leave_request
        return request is not None and request.employee.user_id == row.recipient_id

    typed_text_fields = (
        "title",
        "body",
    )

    def keeps_text(self, instance, field):
        if instance.kind.startswith("LEAVE"):
            return False
        # a task notice repeats the task's title: safe only for proven setup text
        return instance.task_id is None or is_setup_text(instance.task, "title")


class UnreadCountSerializer(serializers.Serializer):
    unread = serializers.IntegerField()


class MarkedSerializer(serializers.Serializer):
    marked = serializers.IntegerField()
