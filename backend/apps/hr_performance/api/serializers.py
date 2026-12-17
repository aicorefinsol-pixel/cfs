"""Request and response shapes. State, kind and decision fields are plain strings (validated in the
services) so the OpenAPI schema stays free of enum-name collisions."""

from rest_framework import serializers


class HrpAccessSerializer(serializers.Serializer):
    can_submit = serializers.BooleanField()
    can_verify = serializers.BooleanField()
    can_read_all = serializers.BooleanField()
    scoring_enabled = serializers.BooleanField()


class HrpTotalsSerializer(serializers.Serializer):
    iap_count = serializers.IntegerField()
    attendees = serializers.IntegerField()
    qualified_leads = serializers.IntegerField()
    appointments = serializers.IntegerField()


class HrpMonthRowSerializer(serializers.Serializer):
    year = serializers.IntegerField()
    month = serializers.IntegerField()
    latest_revision_id = serializers.IntegerField(allow_null=True)
    latest_revision_no = serializers.IntegerField(allow_null=True)
    latest_state = serializers.CharField(allow_blank=True)
    baseline_revision_id = serializers.IntegerField(allow_null=True)
    baseline_totals = HrpTotalsSerializer(allow_null=True)


class HrpEntrySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    held_on = serializers.DateField()
    title = serializers.CharField()
    attendees = serializers.IntegerField()
    qualified_leads = serializers.IntegerField()
    appointments = serializers.IntegerField()
    notes = serializers.CharField(allow_blank=True)
    removed = serializers.BooleanField()


class HrpEvidenceSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    entry_id = serializers.IntegerField(allow_null=True)
    kind = serializers.CharField()
    original_filename = serializers.CharField()
    size_bytes = serializers.IntegerField()
    sha256 = serializers.CharField()
    uploaded_by = serializers.CharField(allow_blank=True)
    uploaded_at = serializers.DateTimeField()
    removed = serializers.BooleanField()


class HrpEventSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    kind = serializers.CharField()
    actor = serializers.CharField(allow_blank=True)
    reason = serializers.CharField(allow_blank=True)
    at = serializers.DateTimeField()


class HrpRevisionLineSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    revision_no = serializers.IntegerField()
    state = serializers.CharField()
    submitted_at = serializers.DateTimeField(allow_null=True)


class HrpRevisionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    employee_id = serializers.IntegerField()
    employee_name = serializers.CharField()
    year = serializers.IntegerField()
    month = serializers.IntegerField()
    revision_no = serializers.IntegerField()
    state = serializers.CharField()
    version = serializers.IntegerField()
    corrects_id = serializers.IntegerField(allow_null=True)
    notes = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()
    submitted_at = serializers.DateTimeField(allow_null=True)
    submitted_by = serializers.CharField(allow_blank=True)
    is_baseline = serializers.BooleanField()
    baseline_revision_id = serializers.IntegerField(allow_null=True)
    totals = HrpTotalsSerializer()
    baseline_totals = HrpTotalsSerializer(allow_null=True)
    can_edit = serializers.BooleanField()
    can_decide = serializers.BooleanField()
    entries = HrpEntrySerializer(many=True)
    evidence = HrpEvidenceSerializer(many=True)
    events = HrpEventSerializer(many=True)
    revisions = HrpRevisionLineSerializer(many=True)


class HrpQueueRowSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    employee_name = serializers.CharField()
    year = serializers.IntegerField()
    month = serializers.IntegerField()
    revision_no = serializers.IntegerField()
    state = serializers.CharField()
    is_correction = serializers.BooleanField()
    submitted_at = serializers.DateTimeField(allow_null=True)
    submitted_by = serializers.CharField(allow_blank=True)
    totals = HrpTotalsSerializer()


class HrpNotesInput(serializers.Serializer):
    notes = serializers.CharField(allow_blank=True, max_length=2000)
    expected_version = serializers.IntegerField(required=False)


class HrpEntryInput(serializers.Serializer):
    held_on = serializers.DateField(required=False)
    title = serializers.CharField(required=False, max_length=200)
    attendees = serializers.IntegerField(required=False, min_value=0)
    qualified_leads = serializers.IntegerField(required=False, min_value=0)
    appointments = serializers.IntegerField(required=False, min_value=0)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=2000)
    expected_version = serializers.IntegerField(required=False)


class HrpVersionInput(serializers.Serializer):
    expected_version = serializers.IntegerField(required=False)


class HrpWithdrawInput(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, max_length=500)


class HrpEvidenceUploadInput(serializers.Serializer):
    file = serializers.FileField()
    kind = serializers.CharField(required=False, allow_blank=True, max_length=20)
    entry = serializers.IntegerField(required=False, allow_null=True)


class HrpDecisionInput(serializers.Serializer):
    decision = serializers.CharField(max_length=10)
    reason = serializers.CharField(required=False, allow_blank=True, max_length=1000)


class HrpDecisionResultSerializer(serializers.Serializer):
    revision = HrpRevisionSerializer()
    recalculation_state = serializers.CharField()
    recalculation_message = serializers.CharField(allow_blank=True)
