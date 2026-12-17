from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from ..models import BusinessCalendar, CalendarDay, DayKind


class CalendarDaySerializer(serializers.ModelSerializer):
    class Meta:
        model = CalendarDay
        fields = ["id", "date", "kind", "name", "created_at"]
        read_only_fields = fields


class CalendarDayCreateSerializer(serializers.Serializer):
    date = serializers.DateField()
    kind = serializers.ChoiceField(choices=DayKind.choices)
    name = serializers.CharField(max_length=120, allow_blank=True)


class CalendarDayUpdateSerializer(serializers.Serializer):
    date = serializers.DateField(required=False)
    kind = serializers.ChoiceField(choices=DayKind.choices, required=False)
    name = serializers.CharField(max_length=120, required=False, allow_blank=True)


class CompanyCalendarSerializer(serializers.ModelSerializer):
    days = CalendarDaySerializer(many=True, read_only=True)
    saturday_rule = serializers.SerializerMethodField()

    class Meta:
        model = BusinessCalendar
        fields = [
            "code",
            "name",
            "weekly_off_weekdays",
            "saturday_working_occurrences",
            "saturday_rule",
            "days",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.DictField())
    def get_saturday_rule(self, obj):
        from .. import services

        return {
            "text": services.SATURDAY_RULE_TEXT,
            "pattern": {str(n): list(p) for n, p in services.SATURDAY_PATTERN.items()},
            "note": "saturday_working_occurrences is kept for history only and is ignored.",
        }


class CalendarMonthSerializer(serializers.Serializer):
    year = serializers.IntegerField()
    month = serializers.IntegerField()
    saturdays_in_month = serializers.IntegerField()
    saturday_rule = serializers.CharField()
    counts = serializers.DictField(child=serializers.IntegerField())
    days = serializers.ListField(child=serializers.DictField())
    upcoming = serializers.ListField(child=serializers.DictField())


class CalendarChangeSerializer(CalendarDaySerializer):
    """A saved entry plus what the change did to future recurring tasks."""

    rescheduled = serializers.DictField(read_only=True)

    class Meta(CalendarDaySerializer.Meta):
        fields = [*CalendarDaySerializer.Meta.fields, "rescheduled"]
        read_only_fields = fields


class WorkingDaysSerializer(serializers.Serializer):
    working_days = serializers.ListField(child=serializers.DateField())
