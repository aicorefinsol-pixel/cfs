"""Response shapes. A table's cells follow the columns sent with it (see core.Column)."""

from rest_framework import serializers

from apps.tasks.api.serializers import MonitoredEmployeeSerializer

from .. import core, people


class DutyCountsSerializer(serializers.Serializer):
    expected = serializers.IntegerField()
    completed = serializers.IntegerField()
    pending = serializers.IntegerField()
    overdue = serializers.IntegerField()
    completed_late = serializers.IntegerField()


class PendingCountsSerializer(serializers.Serializer):
    open = serializers.IntegerField()
    overdue = serializers.IntegerField()


class HeadlineSerializer(serializers.Serializer):
    label = serializers.CharField()
    value = serializers.IntegerField()
    target = serializers.FloatField(allow_null=True)
    tone = serializers.CharField()


class StaffRowSerializer(serializers.Serializer):
    employee = MonitoredEmployeeSerializer()
    role = serializers.ChoiceField(choices=people.ROLES)
    role_label = serializers.CharField()
    first_login_at = serializers.DateTimeField(allow_null=True)
    duties = DutyCountsSerializer()
    headline = HeadlineSerializer(many=True)
    pending = PendingCountsSerializer()


class _RangeSerializer(serializers.Serializer):
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    server_time = serializers.DateTimeField()
    timezone = serializers.CharField()


class StaffOverviewSerializer(_RangeSerializer):
    employees = StaffRowSerializer(many=True)


class ColumnSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    type = serializers.CharField()


class StaffViewSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    empty = serializers.CharField()
    note = serializers.CharField(allow_blank=True)
    state_labels = serializers.DictField(
        child=serializers.CharField(), help_text="This table's own names for some states."
    )


class StaffTabSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    views = StaffViewSerializer(many=True)


class StaffKpiSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    value = serializers.IntegerField()
    now = serializers.BooleanField(help_text="True: the current position, not the date range.")
    tone = serializers.CharField()
    tab = serializers.CharField()
    view = serializers.CharField()


class StaffDaySerializer(serializers.Serializer):
    date = serializers.DateField()
    first_login_at = serializers.DateTimeField(allow_null=True)
    duties_completed = serializers.IntegerField()
    duties_expected = serializers.IntegerField()
    actions = serializers.DictField(child=serializers.IntegerField())


class StaffRecordSerializer(serializers.Serializer):
    id = serializers.CharField()
    state = serializers.ChoiceField(choices=core.STATES)
    cells = serializers.DictField(child=serializers.JSONField(allow_null=True))


class StaffDetailSerializer(_RangeSerializer):
    employee = MonitoredEmployeeSerializer()
    role = serializers.ChoiceField(choices=people.ROLES)
    role_label = serializers.CharField()
    designation = serializers.CharField(allow_blank=True)
    duties = DutyCountsSerializer()
    pending = PendingCountsSerializer()
    kpis = StaffKpiSerializer(many=True)
    tabs = StaffTabSerializer(many=True)
    daily = StaffDaySerializer(many=True)
    attention = StaffRecordSerializer(many=True, help_text="The first pending items.")
    data_notes = serializers.ListField(child=serializers.CharField())


class StaffRecordsSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    columns = ColumnSerializer(many=True)
    states = serializers.DictField(
        child=serializers.IntegerField(), help_text="Rows by state, before the state filter."
    )
    results = StaffRecordSerializer(many=True)


class KraLineSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()
    weight = serializers.FloatField()
    unit = serializers.CharField(allow_blank=True)
    lower_is_better = serializers.BooleanField()
    basis = serializers.CharField()
    measured_by = serializers.CharField()
    target = serializers.FloatField(allow_null=True)
    target_to_date = serializers.FloatField(allow_null=True)
    target_source = serializers.ChoiceField(choices=("PLAN", "OVERRIDE"), allow_null=True)
    override_from = serializers.DateField(allow_null=True)
    override_to = serializers.DateField(allow_null=True)
    actual = serializers.FloatField(allow_null=True)
    achievement_pct = serializers.FloatField(allow_null=True)
    official_points = serializers.FloatField(allow_null=True)
    reason = serializers.CharField(allow_blank=True)


class KraOfficialSerializer(serializers.Serializer):
    status = serializers.CharField()
    final_total = serializers.FloatField(allow_null=True)
    maximum = serializers.FloatField(allow_null=True)
    band = serializers.CharField(allow_blank=True)
    cutoff_date = serializers.DateField(
        allow_null=True, help_text="The last day HR's calculated month covers, when recorded."
    )


class StaffKraSerializer(serializers.Serializer):
    month = serializers.DateField()
    cutoff = serializers.DateTimeField(
        allow_null=True, help_text="Actuals are calculated up to this moment, not to the To date."
    )
    cutoff_date = serializers.DateField(allow_null=True)
    plan = serializers.CharField(allow_null=True)
    plan_reason = serializers.CharField(allow_blank=True)
    provisional = serializers.BooleanField()
    official = KraOfficialSerializer(allow_null=True)
    lines = KraLineSerializer(many=True)
